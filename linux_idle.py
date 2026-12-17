"""One-minute existing timer and immediate, targeted on-demand resume."""

import datetime as dt
import fcntl
import json
import os
from contextlib import closing
from pathlib import Path
import re
import sys
import time

# The host adapter owns local paths, CLI integration and topology policy.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from linux_host import (
    ACTIVE,
    BASE,
    CLOSED,
    HOME,
    RIG,
    STATE,
    clean_file,
    db,
    epoch,
    fleet,
    lesson,
    nowstamp,
    require,
    rig,
    roster_notice,
    rows,
    run,
    sha,
    slug,
    topology,
)

TIMEOUT = 900
TRACK_QUIET = False


def generation(n):
    with closing(db()) as c:
        row = c.execute(
            """select s.id,s.created_at,s.resume_token,s.origin,s.intentionally_stopped,
                        s.resume_last_probe_status, n.account_home from sessions s join nodes n on n.id=s.node_id
                        where n.id=? order by s.created_at desc,s.rowid desc limit 1""",
            (n["uid"],),
        ).fetchone()
        require(
            row and row[3] == "launched" and bool(row[4]) == n["intentionallyStopped"],
            "unowned or stale seat",
        )
        event = c.execute(
            """select seq, json_extract(payload,'$.sessionId')=?,
            (json_extract(payload,'$.reason') like 'rig-idle: 15m %' or json_extract(payload,'$.reason') like 'OpenRig Dashboard batch sleep %')
            from events where node_id=? and type='session.stopped' order by seq desc limit 1""",
            (row[0], n["uid"]),
        ).fetchone()
    token = row[2]
    ok = False
    if token and re.fullmatch("[a-zA-Z0-9_-]+", token):
        if n["resumeType"] == "codex_id":
            base = Path(row[6]) if row[6] else HOME / ".codex"
            ok = row[5] in ("resumable", None) and any(
                f.is_file() and not f.is_symlink() and f.stat().st_size
                for f in (base / "sessions").glob("*/*/*/*-" + token + ".jsonl")
            )
        if n["resumeType"] == "community:antigravity":
            ok = any(
                f.is_file() and f.stat().st_size
                for f in (HOME / ".gemini/antigravity-cli/conversations").glob(
                    token + ".*"
                )
            )
    require(ok and n.get("resumeTokenPresent"), "native conversation unconfirmed")
    return row[0], row[1], sha(token.encode()), event


def managed(n, g):
    marker = clean_file(STATE / n["canonicalSessionName"], True)
    ev = g[3]
    if not (marker.is_file() and ev and ev[1]):
        return False
    value = marker.read_text().strip()
    proof = clean_file(STATE / ("sleep-" + slug(n["uid"])), True)
    if value == n["rigId"] and ev[2] and proof.exists():
        return proof.read_text() == sha((g[0] + " " + str(ev[0])).encode())
    initial = json.loads((BASE / "adopted.json").read_text())
    return value == n["rigId"] and initial.get(n["uid"]) == [g[1], ev[0]]


def verified(n):
    return (
        n["sessionStatus"] == "running"
        and n["startupStatus"] == "ready"
        and n.get("identityVerdict", {}).get("verdict") == "verified"
        and n.get("resumeTokenPresent")
        and not n["needsAttention"]
    )


def no_work(n):
    return not (n["hasAssignedWork"] or n["assignedWorkCount"] or n["pendingWorkCount"])


def free(n):
    return (
        n["lifecycleState"] == "running"
        and verified(n)
        and no_work(n)
        and n["activity"] == "idle"
        and n["agentActivity"]["state"] in ("idle", "unknown")
    )


def evidence_window(active=None):
    # Keep unfinished work even when old. Include short jobs between timer ticks.
    cutoff = dt.datetime.fromtimestamp(
        time.time() - TIMEOUT - 5, dt.timezone.utc
    ).isoformat()
    return (rows() if active is None else active) + rows(True, since=cutoff)


def process_tree(pid, n):
    expected = {"codex": "codex", "antigravity": "agy"}.get(n["runtime"])
    require(expected, "unsupported runtime identity")
    key = ("OPENRIG_SESSION_NAME=" + n["canonicalSessionName"]).encode()
    pending = [pid]
    found = []
    while pending:
        p = Path("/proc", pending.pop())
        require(p.stat().st_uid == os.getuid(), "process owner changed")
        proc = (p / "comm").read_text().strip()
        if proc == expected and key in (p / "environ").read_bytes().split(b"\0"):
            found.append(
                (p.name, (p / "stat").read_text().rsplit(")", 1)[1].split()[19])
            )
            continue
        for child in (p / "task").glob("*/children"):
            pending.extend(child.read_text().split())
        require(len(pending) < 64, "unexpected process tree")
    require(len(found) == 1, "ambiguous process")
    return found[0]


def quiet_sample(path, key, now):
    previous = json.loads(path.read_text()) if path.is_file() else {}
    same = (
        previous.get("key") == key
        and 0 <= now - previous["seen"] <= 150
        and previous["start"] <= previous["seen"]
    )
    start = previous["start"] if same else now
    tmp = clean_file(path.with_suffix(".tmp"), True)
    with tmp.open("w") as f:
        json.dump(dict(key=key, start=start, seen=now), f)
    tmp.replace(path)
    return start


def codex_quiet(n, process, paneid, inp):
    name = n["canonicalSessionName"]
    screen = run("tmux", "capture-pane", "-pt", "=" + name + ":")
    prompts = [s.strip() for s in screen.splitlines() if s.lstrip().startswith("›")]
    require(
        prompts
        and prompts[-1] in ("›", "› Ask Codex to do anything")
        and "esc to interrupt" not in screen.lower()
        and "background terminal" not in screen.lower(),
        "nonempty or active prompt",
    )
    with closing(db()) as c:
        event = c.execute(
            "select seq,json_extract(payload,'$.activity.rawEvent') from events where node_id=? and type='agent.activity' order by seq desc limit 1",
            (n["uid"],),
        ).fetchone()
    require(event and event[1] == "Stop", "no stopped turn")
    clients = run(
        "tmux",
        "list-clients",
        "-t",
        "=" + name,
        "-F",
        "#{client_pid} #{client_activity}",
    )
    key = sha(json.dumps([process, paneid, inp, event[0], clients, screen]).encode())
    path = clean_file(STATE / ("quiet-" + slug(n["uid"]) + ".json"), True)
    return quiet_sample(path, key, int(time.time()))


def pane(n):
    panes = run(
        "tmux",
        "list-panes",
        "-s",
        "-t",
        "=" + n["canonicalSessionName"],
        "-F",
        "#{window_activity} #{session_activity} #{pane_in_mode} #{pane_dead} #{pane_pid} #{pane_id}",
    ).splitlines()
    require(len(panes) == 1, "ambiguous pane")
    out, inp, mode, dead, pid, paneid = panes[0].split()
    require(
        mode == dead == "0" and Path("/proc", pid).stat().st_uid == os.getuid(),
        "pane unavailable",
    )
    process = process_tree(pid, n)
    if n["runtime"] == "codex" and TRACK_QUIET and int(out) > time.time() - TIMEOUT:
        try:
            out = codex_quiet(n, process, paneid, inp)
        except ValueError:
            # A draft, missing hook or unverified prompt cannot authorize a stop.
            clean_file(STATE / ("quiet-" + slug(n["uid"]) + ".json"), True).unlink(
                missing_ok=True
            )
            out = int(time.time())
    return max(int(out), int(inp)), process, paneid


def ready_prompt(n):
    name = n["canonicalSessionName"]
    s = rig("seat", "status", name)
    a = s["activityState"]
    return (
        s["origin"] == "launched"
        and a["activity"] == "idle-at-prompt"
        and a["needsInput"]["count"] == 0
        and rig("seat", "held-messages", name)["total"] == 0
    )


def related(group, q):
    return any(
        q.get(k) in group
        for k in ("destinationSession", "sourceSession", "returnRoute", "handedOffTo")
        if isinstance(q.get(k), str)
    )


def clear(group, items, now):
    for q in items:
        if roster_notice(q) or not related(group, q):
            continue
        if (
            q["state"] not in CLOSED
            or not q.get("tsUpdated")
            or epoch(q["tsUpdated"]) > now - TIMEOUT
        ):
            return False
    return all(no_work(n) and (not n["leader"] or free(n)) for n in group.values())


def idle_proof(group, items, now):
    if not clear(group, items, now):
        return None
    live = [n for n in group.values() if n["sessionStatus"] == "running"]
    if not any(n["leader"] for n in live) or not all(map(free, live)):
        return None
    evidence = {n["canonicalSessionName"]: pane(n) for n in live}
    if not all(0 < t <= now - TIMEOUT for t, p, i in evidence.values()):
        return None
    if not all(map(ready_prompt, live)):
        return None
    return evidence


def plan(n):
    require(not n.get("cliOnly") and not n["needsAttention"], "unverified posture")
    p = rig("launch", n["rigId"], n["logicalId"], "--plan")
    require(
        p["ok"]
        and p["nonTargetEffects"]["mode"] == "unchanged"
        and [(t["logicalId"], t["nodeId"]) for t in p["targetNodes"]]
        == [(n["logicalId"], n["uid"])]
        and p["snapshotSelection"].get("snapshotId"),
        "no safe narrow restore",
    )


def wake(n, apply, required=None):
    name = n["canonicalSessionName"]
    if n["sessionStatus"] == "running":
        return "ready" if verified(n) else "keep"
    if n["leader"] and n["intentionallyStopped"]:
        return "manual stop"
    if n["sessionStatus"] != "exited" or n.get("cliOnly") or n["needsAttention"]:
        return "protected"
    g = generation(n)
    if not n["leader"] and (not n["intentionallyStopped"] or not managed(n, g)):
        return "manual stop"
    plan(n)
    if not apply:
        return "would resume"
    current = fleet()[name]
    current.update(uid=n["uid"])
    require(
        current["rigId"] == n["rigId"]
        and current["sessionStatus"] == "exited"
        and generation(current) == g
        and not current["needsAttention"],
        "state changed",
    )
    if required and not any(
        q["destinationSession"] == name and not roster_notice(q) for q in rows()
    ):
        return "canceled"
    start = time.monotonic()
    # A failed start is not attempted again on every timer tick.
    hold = clean_file(STATE / ("attempt-" + slug(n["uid"])), True)
    if hold.exists() and hold.read_text() == g[0]:
        return "reconcile previous attempt"
    if required is not None:
        hold.write_text(g[0])
    run(RIG, "launch", n["rigId"], n["logicalId"], timeout=105)
    for delay in (0, 1, 2, 4, 8, 12, 15):
        if delay:
            time.sleep(delay)
        cur = fleet()[name]
        if verified(cur):
            cur.update(uid=n["uid"])
            require(
                cur["rigId"] == n["rigId"] and generation(cur)[2] == g[2],
                "conversation changed",
            )
            st = rig("seat", "status", name)
            require(
                st["origin"] == "launched" and st["restore_outcome"] == "resumed",
                "resume unconfirmed",
            )
            if required is not None:
                hold.unlink(missing_ok=True)
            return "resumed verified %.3fs" % (time.monotonic() - start)
    raise ValueError("ready or identity unconfirmed")


def stop(n, group, proof):
    plan(n)
    name = n["canonicalSessionName"]
    g = generation(n)
    require(not n["leader"] and free(n), "protected")
    team = topology(fleet())[n["rigName"]]
    fresh = team[name]
    require(
        fresh["uid"] == n["uid"]
        and not fresh["leader"]
        and generation(fresh) == g
        and idle_proof(team, evidence_window(), time.time()) == proof,
        "demand or identity changed",
    )
    # Recheck input after status/held-message checks. No force option or fallback signal.
    require(
        clear(team, rows(), time.time())
        and all(pane(team[k]) == v for k, v in proof.items()),
        "input changed",
    )
    marker = clean_file(STATE / name, True)
    # Preserve the last marker until a successful stop is confirmed.
    with clean_file(STATE / ("prior-" + slug(n["uid"])), True).open("w") as backup:
        backup.write(marker.read_text() if marker.exists() else "")
    run(
        RIG,
        "seat",
        "stop",
        name,
        "--reason",
        "rig-idle: 15m team quiet, handoff clear, verified resume",
    )
    cur = fleet()[name]
    cur.update(uid=n["uid"])
    require(cur["intentionallyStopped"], "stop unconfirmed")
    after = generation(cur)
    require(
        after[0] == g[0] and after[3] and after[3][1] and after[3][2], "stop mismatch"
    )
    receipt = clean_file(STATE / ("sleep-" + slug(n["uid"])), True)
    receipt.write_text(sha((g[0] + " " + str(after[3][0])).encode()))
    if not marker.exists() or marker.read_text() != n["rigId"]:
        marker.write_text(n["rigId"])
    require(managed(cur, after), "marker mismatch")


def dashboard(action, name, rigid, uid, digest, ticket=None):
    """The dashboard holds STATE/lock throughout its confirmation recheck and stop."""
    require(action in ("prepare", "register"), "unknown action")
    group = next((g for g in topology(fleet()).values() if name in g), {})
    n = group.get(name)
    require(
        n
        and n["runtime"] == "codex"
        and not n["leader"]
        and not n.get("cliOnly")
        and n["rigId"] == rigid
        and n["uid"] == uid
        and no_work(n)
        and not n["needsAttention"]
        and any(s["leader"] and verified(s) for s in group.values()),
        "unmanaged or busy",
    )
    g = generation(n)
    require(g[2] == digest, "changed conversation")
    expected = sha(
        ("dashboard " + rigid + " " + uid + " " + g[0] + " " + digest).encode()
    )
    plan(n)
    if action == "prepare":
        require(
            free(n) and ready_prompt(n) and not n["intentionallyStopped"], "not idle"
        )
        return expected
    require(
        ticket == expected
        and n["sessionStatus"] == "exited"
        and n["intentionallyStopped"]
        and g[3]
        and g[3][1]
        and g[3][2],
        "stop not verified",
    )
    with closing(db()) as c:
        event = c.execute(
            "select json_extract(payload,'$.reason') from events where node_id=? and seq=? and type='session.stopped'",
            (uid, g[3][0]),
        ).fetchone()
    require(
        event and event[0] == "OpenRig Dashboard batch sleep " + ticket,
        "different stop",
    )
    marker = clean_file(STATE / name, True)
    receipt = clean_file(STATE / ("sleep-" + slug(uid)), True)
    receipt.write_text(sha((g[0] + " " + str(g[3][0])).encode()))
    marker.write_text(rigid)
    require(managed(n, g), "marker mismatch")
    return "registered"


def demands(n, items):
    return any(
        q["destinationSession"] == n["canonicalSessionName"]
        and not roster_notice(q)
        and q["state"] in ACTIVE
        for q in items
    )


def sync(nodes):
    for n in nodes.values():
        if n["runtime"] == "terminal":
            continue
        p = lesson(n)
        if not p.exists():
            lesson(n, True)
            print("created", p, "sha256", sha(p.read_bytes()), flush=True)


def local_only():
    hosts = rig("host", "ls")
    require(isinstance(hosts, list) and not any(
        h.get("selected") and h.get("id") != "local" for h in hosts
    ), "remote host selected")


def immediate(name):
    local_only()
    with (STATE / "lock").open("r") as f:
        for delay in (0, 0.15, 0.4, 0.9, 1.6, 2.4):
            time.sleep(delay)
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
        else:
            raise ValueError("schedule busy, check queue before retry")
        groups = topology(fleet())
        group = next((g for g in groups.values() if name in g), {})
        actor = os.getenv("OPENRIG_SESSION_NAME")
        require(
            name in group
            and not group[name]["leader"]
            and any(verified(s) and s["leader"] for s in group.values()),
            "not managed",
        )
        if actor:
            require(actor in group and group[actor]["leader"], "not local Lead")
        # Read lock descriptor only. Concurrent independent seats have separate locks.
        with lesson(group[name]).open("r") as seatlock:
            fcntl.flock(seatlock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            action = wake(group[name], True)
        require(action == "ready" or action.startswith("resumed"), action)
        return action


def observe(nodes):
    """Optional, single delayed status sample on the next scheduled tick."""
    request = STATE / "observe-once.json"
    if not request.exists():
        return
    params = json.loads(clean_file(request).read_text())
    if time.time() < params["after"]:
        return
    names = params["seats"]
    fields = (
        "sessionStatus",
        "intentionallyStopped",
        "resumeTokenPresent",
        "hasAssignedWork",
        "activity",
        "needsAttention",
    )
    sample = {
        name: {k: nodes[name].get(k) for k in fields} for name in names if name in nodes
    }
    result = clean_file(STATE / "observed-once.json", True)
    with result.open("x") as f:
        json.dump({"checked": nowstamp(), "seats": sample}, f, indent=2)
    request.unlink()


def main(mode):
    global TRACK_QUIET
    TRACK_QUIET = mode == "apply"
    require(mode in ("inspect", "boot", "apply", "sync"), "invalid mode")
    local_only()
    apply = mode != "inspect"
    with (STATE / "lock").open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        nodes = fleet()
        teams = topology(nodes)
        if apply:
            sync(nodes)
            sys.path.insert(0, str(BASE))
            import managed

            managed.inherit(teams)
        if mode == "sync":
            return 0
        work = rows() if mode != "boot" else []
        failed = False
        recent = None
        for team, group in teams.items():
            try:
                for name, n in group.items():
                    if n["leader"]:
                        action = (
                            wake(n, apply, False)
                            if n["sessionStatus"] != "running"
                            else "running"
                        )
                        if not apply or action != "running":
                            print(name, action, flush=True)
                if mode == "boot" or not any(
                    n["leader"] and verified(n) for n in group.values()
                ):
                    continue
                live = []
                for name, n in group.items():
                    if n["leader"]:
                        continue
                    if n["sessionStatus"] == "running":
                        live.append(n)
                        continue
                    action = "asleep" if not demands(n, work) else wake(n, apply, True)
                    if not apply or action.startswith("resumed"):
                        print(name, action, flush=True)
                if live:
                    proof = None
                    if clear(group, work, time.time()):
                        if recent is None:
                            recent = evidence_window(work)
                        proof = idle_proof(group, recent, time.time())
                    for n in live:
                        action = "keep"
                        if proof:
                            if apply:
                                stop(n, group, proof)
                            action = "sleep" if apply else "would sleep"
                        if not apply or action != "keep":
                            print(n["canonicalSessionName"], action, flush=True)
                        if apply and proof:
                            # A sibling disappearing changes the process set. Each next
                            # stop must prove the remaining team is still idle.
                            proof.pop(n["canonicalSessionName"])
            except Exception as e:
                print(team, "protected", type(e).__name__, flush=True)
                failed = True
        if mode == "apply":
            observe(nodes)
        return int(failed)


def bridge_status():
    result = {}
    for group in topology(fleet()).values():
        for name, node in group.items():
            if node["sessionStatus"] != "exited" or not node["intentionallyStopped"]:
                continue
            try:
                owned = not node["leader"] and managed(node, generation(node))
                result[name] = dict(rigId=node["rigId"], managed=owned)
            except (ValueError, KeyError, OSError):
                continue
    return result


def cli(args):
    if args[:1] == ["bridge"]:
        local_only()
        os.umask(0o077)
        if args[1:] == ["status"]:
            print(json.dumps(bridge_status()))
        else:
            print(dashboard(*args[1:]))
        return 0
    require(len(args) <= 1, "invalid arguments")
    return main(args[0] if args else "inspect")


if __name__ == "__main__":
    try:
        sys.exit(cli(sys.argv[1:]))
    except Exception as exc:
        print("protected", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
