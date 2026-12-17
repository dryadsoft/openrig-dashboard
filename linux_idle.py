"""One-minute existing timer and immediate, targeted on-demand resume."""

import datetime as dt
import fcntl
import json
import os
from contextlib import closing
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time

# The host adapter owns local paths, CLI integration and topology policy.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_agy import empty_prompt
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
PROC = Path("/proc")


def generation(n):
    with closing(db()) as c:
        row = c.execute(
            """select s.id,s.created_at,s.resume_token,s.origin,s.intentionally_stopped,
                        s.resume_last_probe_status, n.account_home, n.restore_policy from sessions s join nodes n on n.id=s.node_id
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
        if agy(n) and row[7] == "resume_if_possible":
            store = Path(row[6]) if row[6] else HOME
            path = clean_file(store / ".gemini/antigravity-cli/conversations" / (token + ".db"))
            # Read only the durable file. WAL-only conversation evidence cannot prove a restore.
            try:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as native:
                    ok = native.execute("select 1 from trajectory_meta where cascade_id=? limit 1",
                                        (token,)).fetchone() is not None
            except sqlite3.DatabaseError:
                ok = False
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


def agy(n):
    return n.get("runtime") == "antigravity" and n.get("resumeType") == "community:antigravity"


def verified(n):
    return (
        n["sessionStatus"] == "running"
        and n["startupStatus"] == "ready"
        and n.get("resumeTokenPresent")
        and not n["needsAttention"]
        and (n.get("identityVerdict") or {}).get("verdict") != "mismatch"
        and (agy_live(n) if agy(n) else (n.get("identityVerdict") or {}).get("verdict") == "verified")
    )


def no_work(n):
    return not (n["hasAssignedWork"] or n["assignedWorkCount"] or n["pendingWorkCount"])


def free(n):
    return (
        n["lifecycleState"] == "running"
        and verified(n)
        and no_work(n)
        and ((n["activity"] == "idle" and (n.get("agentActivity") or {}).get("state") in ("idle", "unknown"))
             or (agy(n) and n["activity"] == "working" and idle_redraw(n)))
    )


def idle_redraw(n):
    # Compact ps omits the evidence behind working. Re-read it before relying on
    # ready_prompt, which also validates a detached, empty, child-free pane.
    activity = rig("seat", "status", n["canonicalSessionName"])["activityState"]
    return (activity.get("decidedBy") == "window-sampling" and activity.get("activity") == "working"
            and not activity.get("backgroundWork") and activity["needsInput"]["count"] == 0)


def evidence_window(active=None):
    # Keep unfinished work even when old. Include short jobs between timer ticks.
    cutoff = dt.datetime.fromtimestamp(
        time.time() - TIMEOUT - 5, dt.timezone.utc
    ).isoformat()
    return (rows() if active is None else active) + rows(True, since=cutoff)


def process_tree(pid, n, quiet=False):
    expected = {"codex": "codex", "antigravity": "agy"}.get(n["runtime"])
    require(expected, "unsupported runtime identity")
    key = ("OPENRIG_SESSION_NAME=" + n["canonicalSessionName"]).encode()
    digest = generation(n)[2] if agy(n) else None
    pending = [pid]
    seen = set()
    found = []
    children_of_agent = set()
    while pending:
        p = PROC / pending.pop()
        require(p.name.isdecimal() and p.name not in seen and len(seen) < 256, "unexpected process tree")
        seen.add(p.name)
        require(p.stat().st_uid == os.getuid(), "process owner changed")
        proc = (p / "comm").read_text().strip()
        if proc == expected and key in (p / "environ").read_bytes().split(b"\0"):
            if digest:
                executable = (p / "exe").resolve(strict=True)
                args = (p / "cmdline").read_bytes().split(b"\0")
                binaries = [HOME / ".local/bin/agy"]
                installed = shutil.which("agy")
                if installed:
                    binaries.append(Path(installed))
                # AGY renames its still-running binary during a background update.
                # Only recognize the original command path and its own sibling backup.
                rotated = (args[0] == os.fsencode(HOME / ".local/bin/agy")
                           and executable.parent == (HOME / ".local/bin").resolve()
                           and re.fullmatch(r"agy[.][0-9]{19}[.]old", executable.name)
                           and executable.stat().st_uid == os.getuid()
                           and executable.parent.stat().st_uid == os.getuid()
                           and not executable.parent.stat().st_mode & 0o002
                           and executable.samefile(p / "exe"))
                require((rotated or any(binary.is_file() and binary.samefile(executable) for binary in binaries))
                        and executable.stat().st_uid in (0, os.getuid())
                        and not executable.stat().st_mode & 0o022, "AGY executable mismatch")
                if (not quiet and p.name in children_of_agent and args[1:] == [
                        b"--bg-updater", b"--app_data_dir=antigravity-cli", b"--gemini_dir=.gemini", b""]):
                    # This short-lived helper is not a second native conversation.
                    # An idle check still rejects all children of the conversation.
                    require(not any(child.read_text().split() for child in (p / "task").glob("*/children")),
                            "unexpected updater child")
                    continue
                require(agy_args_match(args, digest), "AGY conversation process mismatch")
            found.append(
                (p.name, (p / "stat").read_text().rsplit(")", 1)[1].split()[19])
            )
            if not digest:
                continue
        elif quiet and digest:
            require(not found and proc in ("sh", "zsh", "bash", "dash"), "AGY background process")
        children = [pid for child in (p / "task").glob("*/children") for pid in child.read_text().split()]
        if digest and found and p.name == found[0][0]:
            children_of_agent.update(children)
        if quiet and digest:
            require(len(children) == (0 if proc == expected else 1), "AGY background process")
        pending.extend(children)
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


def agy_args_match(args, digest):
    refs = []
    for i, arg in enumerate(args):
        key, eq, value = arg.partition(b"=")
        if key in (b"--conversation", b"--resume", b"-r"):
            if not eq and i + 1 >= len(args):
                return False
            refs.append(value if eq else args[i + 1])
        if key in (b"--continue", b"-c"):
            return False
    return len(refs) == 1 and sha(refs[0]) == digest


def agy_live(n):
    try:
        pane(n, track=False)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def pane(n, quiet=False, track=True):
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
        mode == dead == "0" and (PROC / pid).stat().st_uid == os.getuid(),
        "pane unavailable",
    )
    process = process_tree(pid, n, quiet)
    if agy(n) and TRACK_QUIET and track and not quiet and no_work(n):
        # AGY redraws can keep window_activity fresh while the prompt is idle.
        # Only count identical empty screens and uninterrupted samples.
        path = clean_file(STATE / ("quiet-agy-" + slug(n["uid"]) + ".json"), True)
        screen = run("tmux", "capture-pane", "-pt", "=" + n["canonicalSessionName"] + ":")
        try:
            require(empty_prompt(screen) and ready_prompt(n), "AGY not quiet")
            key = sha(json.dumps([process, paneid, inp, screen, generation(n)[2]]).encode())
            out = quiet_sample(path, key, int(time.time()))
        except (ValueError, OSError, RuntimeError):
            path.unlink(missing_ok=True)
            out = int(time.time())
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
    if agy(n):
        if run("tmux", "list-clients", "-t", "=" + name, "-F", "#{client_session}").strip():
            return False
        guard = s.get("typingGuard") or {}
        if ((s.get("nativeInput") or {}).get("unresolved") != []
                or guard.get("pending") is not False or guard.get("heldCount") != 0
                or a.get("backgroundWork")):
            return False
        pane(n, quiet=True)
        screen = run("tmux", "capture-pane", "-pt", "=" + name + ":")
        if not empty_prompt(screen):
            return False
    return (
        s["origin"] == "launched"
        and (a["activity"] == "idle-at-prompt" or (agy(n) and a.get("decidedBy") == "window-sampling"
            and a["activity"] == "working"))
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
    live = [n for n in group.values() if n["sessionStatus"] == "running"]
    if not any(n["leader"] for n in live) or not all(map(free, live)):
        return None
    evidence = {n["canonicalSessionName"]: pane(n) for n in live}
    # Collect quiet evidence while recent closed work ages out. Both clocks
    # cover the same 15 minutes. Current work still blocks the stop.
    if not clear(group, items, now) or not all(0 < t <= now - TIMEOUT for t, p, i in evidence.values()):
        return None
    if not all(map(ready_prompt, live)):
        return None
    return evidence


def plan(n):
    require(not n.get("cliOnly") and not n["needsAttention"], "unverified posture")
    p = rig("launch", n["rigId"], n["logicalId"], "--plan")
    require(
        p["ok"]
        and p["planOnly"]
        and p["nonTargetEffects"]["mode"] == "unchanged"
        and p["nonTargetEffects"]["affected"] == []
        and [(t["logicalId"], t["nodeId"]) for t in p["targetNodes"]]
        == [(n["logicalId"], n["uid"])]
        and p["snapshotSelection"].get("snapshotId"),
        "no safe narrow restore",
    )
    return p["snapshotSelection"]["snapshotId"]


def preboot_lead(n, digest):
    if not n["leader"] or n["sessionStatus"] != "detached":
        return False
    import recovery
    recovery.localrig.local_only()
    row = recovery.roster(None).get((n["rigName"], n["logicalId"])) or {}
    return (row.get("rigId") == n["rigId"] and row.get("nodeId") == n["uid"]
            and row.get("canonicalSessionName") == n["canonicalSessionName"]
            and sha((row.get("resumeToken") or "").encode()) == digest
            and recovery.detached_lead(row))


def wake(n, apply, required=None):
    name = n["canonicalSessionName"]
    if n["sessionStatus"] == "running":
        return "ready" if verified(n) else "keep"
    if n["leader"] and n["intentionallyStopped"]:
        return "manual stop"
    detached = n["sessionStatus"] == "detached" and n["leader"] and n["runtime"] == "codex"
    if (n["sessionStatus"] != "exited" and not detached) or n.get("cliOnly") or n["needsAttention"]:
        return "protected"
    g = generation(n)
    if detached and not preboot_lead(n, g[2]):
        return "protected"
    if not n["leader"] and (not n["intentionallyStopped"] or not managed(n, g)):
        return "manual stop"
    plan(n)
    if not apply:
        return "would resume"
    current = topology(fleet())[n["rigName"]][name]
    require(
        current["rigId"] == n["rigId"] and current["uid"] == n["uid"]
        and current["sessionStatus"] == n["sessionStatus"]
        and generation(current) == g
        and (not detached or preboot_lead(current, g[2]))
        and not current["needsAttention"],
        "state changed",
    )
    if required and not demands(n, rows()):
        return "canceled"
    start = time.monotonic()
    # A failed start is not attempted again on every timer tick.
    hold = clean_file(STATE / ("attempt-" + slug(n["uid"])), True)
    if hold.exists() and hold.read_text() == g[0]:
        return "reconcile previous attempt"
    if required is not None:
        hold.write_text(g[0])
    # Explicit snapshot IDs disable OpenRig's periodic resume source for a
    # stopped occupant. Let launch select it as in the read-only plan.
    run(RIG, "launch", n["rigId"], n["logicalId"], timeout=105)
    for delay in (0, 1, 2, 4, 8, 12, 15):
        if delay:
            time.sleep(delay)
        cur = topology(fleet())[n["rigName"]][name]
        require(cur["uid"] == n["uid"], "seat changed")
        if verified(cur):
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
    require(action in ("prepare", "register", "saved", "live"), "unknown action")
    group = next((g for g in topology(fleet()).values() if name in g), {})
    n = group.get(name)
    require(
        n
        and (agy(n) or n["runtime"] == "codex")
        and not n.get("cliOnly")
        and n["rigId"] == rigid
        and n["uid"] == uid
        and not n["needsAttention"],
        "unmanaged or busy",
    )
    g = generation(n)
    require(g[2] == digest, "changed conversation")
    if action == "saved":
        require(agy(n) and n["sessionStatus"] in ("exited", "lost"), "seat is not stopped")
        return "saved"
    if action == "live":
        require(agy(n) and verified(n), "live conversation unconfirmed")
        return "live"
    require(not n["leader"] and (no_work(n) or (agy(n) and action == "register"))
            and any(s["leader"] and verified(s) for s in group.values()),
            "unmanaged or busy")
    if action == "prepare" and agy(n):
        require(not any(related({name}, q) and not roster_notice(q) for q in rows()), "linked queue work")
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
