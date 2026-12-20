"""Restore local macOS daemon connectivity and Herdr seat panels."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

import fleet_codex as fleet
import localrig
import recovery

SESSION = os.environ.get("HERDR_SESSION_NAME") or "default"


def output(*command):
    if command[0] == "rig":
        return fleet.output(*command)
    if command[0] == "herdr":
        return localrig.run(os.environ.get("HERDR_BIN_PATH") or "herdr", *command[1:])
    return localrig.run(*command)


def rows():
    for delay in (0, 2, 5):
        if delay:
            time.sleep(delay)
        try:
            return json.loads(output("rig", "ps", "--nodes", "-A", "--full", "--json"))
        except RuntimeError as exc:
            if str(exc) not in ("timeout", "request_timeout", "daemon_timeout") or delay == 5:
                raise


def start_if_needed():
    try:
        roster = rows()
    except RuntimeError as exc:
        if str(exc) != "daemon_not_running":
            raise
        starter = recovery.trusted_executable(Path.home() / ".openrig/private/start-fleet-daemon")
        if starter is None:
            raise RuntimeError("Mac 인증 데몬 시작 설정을 확인하세요") from exc
        print("인증 설정으로 OpenRig 데몬 시작 중", flush=True)
        localrig.run(str(starter))
        roster = rows()
    seats = {(r["rigName"], r["logicalId"]): r for r in roster if r["rigName"] != "kernel"}
    _, leads = localrig.discover(seats, localrig.load_roles())
    for key in leads:
        lead = seats[key]
        if lead["runtime"] == "codex" and lead["sessionStatus"] == "running" and not fleet.ready(lead):
            raise RuntimeError(lead["canonicalSessionName"] + " · Lead 대화 확인 필요. 기존 창을 유지합니다.")


def recover_pending():
    manager = recovery.demand_root() / "manager.py"
    result = []
    for row in rows():
        if (row["runtime"] != "codex" or not row["logicalId"].startswith("dev.")
                or fleet.ready(row) or not (row.get("pendingWorkCount") or row.get("inProgressWorkCount"))
                or (row.get("inProgressWorkCount") and row["sessionStatus"] == "running")):
            continue
        seat = row["canonicalSessionName"]
        if not manager.is_file():
            result.append(seat + " · 자동 호출 관리자 설치 필요")
            continue
        localrig.local_only()
        active = fleet.require_pin()
        proc = subprocess.run([sys.executable, str(manager), "recover", seat],
                              env=dict(os.environ, OPENRIG_RECOVERY_PINNED="1",
                                       OPENRIG_RECOVERY_VERSION=active),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=390)
        result.append(seat + (" 복구 완료" if proc.returncode == 0 else " 복구 보류"))
    return result


def seat_panels(socket):
    # Match actual tmux clients in Herdr Agents, including renamed panes.
    clients = {}
    for line in output("tmux", "-S", socket, "list-clients", "-F",
                       "#{client_pid} #{session_name}").splitlines():
        pid, seat = line.split(" ", 1)
        if "@" in seat:
            clients[int(pid)] = seat
    if not clients:
        return {}, set()
    herdr = ["herdr", "--session", SESSION]
    agents = json.loads(output(*herdr, "agent", "list"))["result"]["agents"]
    agent_ids = {a["pane_id"] for a in agents}
    panels = {}
    for pane in json.loads(output(*herdr, "pane", "list"))["result"]["panes"]:
        pane_id = pane["pane_id"]
        info = json.loads(output(*herdr, "pane", "process-info",
                                 "--pane", pane_id))["result"]["process_info"]
        for process in info["foreground_processes"]:
            if process["pid"] in clients:
                panels.setdefault(clients[process["pid"]], []).append(pane_id)
    return panels, {seat for seat, ids in panels.items() if agent_ids.intersection(ids)}


def herdr_result(*command):
    return json.loads(output("herdr", "--session", SESSION, *command))["result"]


def separate_spaces(socket, live):
    panels, _ = seat_panels(socket)
    agents = {a["pane_id"]: a for a in herdr_result("agent", "list")["agents"]}
    for seat in sorted(live):
        name = seat.rsplit("@", 1)[0]
        ids = panels.get(seat, [])
        pane_id = next((pid for pid in ids if agents.get(pid, {}).get("name") == name),
                       next((pid for pid in ids if pid in agents), None))
        if pane_id is None:
            raise RuntimeError(f"{seat} Agents 연결을 확인할 수 없습니다.")
        agent = agents[pane_id]
        space = herdr_result("workspace", "get", agent["workspace_id"])["workspace"]
        if space["tab_count"] != 1 or space["pane_count"] != 1:
            moved = herdr_result("pane", "move", pane_id, "--new-workspace", "--label", name,
                                 "--tab-label", name, "--no-focus")
            pane_id = moved["move_result"]["pane"]["pane_id"]
        else:
            if space["label"] != name:
                herdr_result("workspace", "rename", space["workspace_id"], name)
            tab = herdr_result("tab", "get", agent["tab_id"])["tab"]
            if tab["label"] != name:
                herdr_result("tab", "rename", tab["tab_id"], name)
        if agent.get("name") != name:
            herdr_result("agent", "rename", pane_id, name)
        # Dedicated Spaces follow their attached terminal when its size changes.
        tmux = ("tmux", "-S", socket)
        target = "=" + seat + ":"
        output(*tmux, "set-option", "-w", "-t", target, "window-size", "latest")
    return [f"에이전트 {len(live)}개를 개별 Space에 연결했습니다."]


def viewer_command(seat, runtime, pane_id):
    # Herdr can submit this before the new shell leaves canonical mode on macOS.
    # Keep the whole line below MAX_CANON. Retry only a quick attach failure,
    # never type a second command into a possibly attached client.
    agent = {"agy-plain":"agy", "agy-managed":"agy", "claude-code":"claude"}.get(runtime,runtime)
    if (not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9_][a-zA-Z0-9_.-]*",seat)
            or not re.fullmatch(r"[a-zA-Z0-9_:-]+",pane_id)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+",agent)):
        raise ValueError("연결 대상 확인 필요")
    script = ('start=$(date +%s); "$1" terminal attach "$2" || { '
              '[ $(($(date +%s)-start)) -lt 5 ] || exit 1; sleep 1; '
              'exec "$1" terminal attach "$2"; }')
    command = shlex.join(["env", "HERDR_AGENT="+agent, "OPENRIG_TILE="+pane_id,
                          "/bin/sh", "-c", script, "openrig-view", localrig.RIG, seat])
    if len(command.encode()) >= 900 or not command.isprintable():
        raise ValueError("연결 명령 길이 또는 경로 확인 필요")
    return command


def open_viewer(seat, runtime):
    localrig.local_only()
    label = seat.split("@",1)[0]
    viewer_command(seat,runtime,"new")
    pane = herdr_result("workspace","create","--cwd",str(Path.home()),
                        "--label",label,"--no-focus")["root_pane"]
    pid = pane["pane_id"]
    command = viewer_command(seat,runtime,pid)
    herdr_result("tab","rename",pane["tab_id"],label)
    current = herdr_result("pane","get",pid)["pane"]
    if (current.get("focused") is not False or not pane.get("terminal_id")
            or current.get("terminal_id")!=pane["terminal_id"] or current.get("agent")):
        raise RuntimeError(f"{seat} 새 패널 변경 감지 · 입력 보류")
    output("herdr","--session",SESSION,"pane","run",pid,command)
    return pid


def show_missing(separate=False):
    roster = rows()
    live = {r["canonicalSessionName"]: r for r in roster
            if r["rigName"] != "kernel" and r.get("nodeKind") != "infrastructure" and r["sessionStatus"] == "running"
            and (r.get("runtime") != "codex" or fleet.ready(r))}
    if not live:
        return ["실행 중인 작업 좌석이 없습니다."]
    provider = json.loads(output("rig", "terminal", "status", "--provider", "herdr",
                                 "--session", SESSION, "--json"))
    socket = provider["tmux"]["socketPath"]
    panels, visible = seat_panels(socket)
    missing = live.keys() - visible
    if not missing and not separate:
        return [f"실행 중인 {len(live)}개 좌석이 모두 Agents에 표시됩니다."]
    opened = {}
    for seat in sorted(missing - panels.keys(), key=lambda s:(s!="orch-master@team-master",s)):
        print(f"{seat} 연결 중", flush=True)
        opened[seat] = open_viewer(seat, live[seat]["runtime"])
    deadline = time.monotonic() + 8
    while True:
        panels, visible = seat_panels(socket)
        remaining = missing - visible
        if not remaining or time.monotonic() >= deadline:
            break
        time.sleep(0.4)
    failed = [seat for seat,pid in opened.items() if pid not in panels.get(seat,[])]
    if failed:
        raise RuntimeError("실제 터미널 연결 미확인 · " + ", ".join(failed))
    # Report identity only for an attached viewer that Herdr did not detect.
    for seat in sorted(remaining.intersection(panels)):
        runtime = live[seat]["runtime"]
        output("herdr", "--session", SESSION, "pane", "report-agent", panels[seat][0],
               "--source", "openrig-dashboard", "--agent", "agy" if runtime == "agy-plain" else runtime,
               "--state", "unknown")
    if remaining:
        _, visible = seat_panels(socket)
        remaining = missing - visible
    if separate:
        return separate_spaces(socket, live)
    status = ["Agents 표시 확인"] + sorted(missing - remaining) if missing - remaining else []
    if remaining:
        status.append("패널 연결 후 Agents 감지 대기  " + ", ".join(sorted(remaining)))
    return status


def main(args):
    if args not in ([], ["after"], ["show"]):
        return 2
    try:
        localrig.local_only()
        if not args:
            start_if_needed()
        else:
            if args == ["after"]:
                try:
                    for line in recover_pending():
                        print(line)
                except RuntimeError as exc:
                    print("작업 좌석 복구 보류", str(exc)[:100])
            for line in show_missing(separate=args == ["after"]):
                print(line)
        return 0
    except (RuntimeError, localrig.Notice, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
