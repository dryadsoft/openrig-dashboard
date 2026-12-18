"""Local OpenRig adapter. Queue, launch and stop always use the installed CLI."""

import datetime as dt
import functools, hashlib, json, os, re, shutil, sqlite3, stat, subprocess, time
from pathlib import Path
from collections import defaultdict
from contextlib import closing

HOME = Path.home()
BASE = HOME / ".openrig/ops"
STATE = HOME / ".local/state/rig-idle"
RIG = shutil.which("rig") or str(HOME / ".npm-global/bin/rig")
ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}")
ACTIVE = {"pending", "blocked", "in-progress"}
CLOSED = {"done", "canceled", "failed", "handed-off", "denied"}


def require(b, why):
    if not b:
        raise ValueError(why)


def slug(x):
    require(isinstance(x, str) and ID.fullmatch(x), "unsafe identifier")
    return x


def sha(b):
    return hashlib.sha256(b).hexdigest()


def run(*args, timeout=20, data=None):
    result = subprocess.run(
        args,
        text=True,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if result.returncode:
        try:
            code = slug(json.loads(result.stdout)["error"]["code"])
        except Exception:
            code = "exit-" + str(result.returncode)
        raise RuntimeError(Path(args[0]).name + " " + str(args[1]) + " " + code)
    return result.stdout


def rig(*args, **kw):
    return json.loads(run(RIG, *args, "--json", **kw))


@functools.lru_cache(1)
def config():
    return rig("config")


def db():
    # CLI omits stop generation/reason, keep_alive and stored startup file references.
    conn = sqlite3.connect(
        Path(config()["db"]["path"]).as_uri() + "?mode=ro", uri=True, timeout=2
    )
    conn.execute("PRAGMA query_only=on")
    return conn


def epoch(s):
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp()


def nowstamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def rows(history=False, limit=1000, full=False, since=None):
    items = rig(
        "queue",
        "list",
        "-A",
        *(["-a"] if history else []),
        *(["--full"] if full else []),
        *(["--updated-since", since] if since else []),
        "--limit",
        str(limit),
    )
    require(len(items) < limit, "queue page incomplete")
    return items


def roster_notice(q):
    return (
        q["state"] == "pending"
        and q.get("sourceSession", "").startswith("daemon@")
        and "roster-ready" in (q.get("tags") or [])
    )


def fleet():
    # Dynamic seats can be materialized before their first session. Their
    # lifecycle belongs to the dashboard. The persistent Master still needs
    # the boot timer and its normal manual-stop protection.
    owners = {}
    nodes = []
    for node in rig("ps", "--nodes", "-A"):
        name = node["rigName"]
        if re.fullmatch(r"team-[0-9a-f]{16}", name):
            if name not in owners:
                path = HOME / ".local/state/openrig-dashboard/teams/rigs" / name / "owner.json"
                owners[name] = json.loads(path.read_text()) if path.is_file() else {}
            owner = owners[name]
            if owner.get("rigId") and owner["rigId"] == node["rigId"]:
                continue
        nodes.append(node)
    result = {
        n["canonicalSessionName"]: n for n in nodes if n.get("canonicalSessionName")
    }
    require(len(result) == len(nodes), "incomplete or ambiguous seat identity")
    return result


def system(n):
    reserved = json.loads((BASE / "protected.json").read_text())
    return (
        n["rigName"] in reserved["rigs"]
        or n["logicalId"].split(".")[0] in reserved["pods"]
        or n["runtime"] == "terminal"
        or bool(n.get("keepAlive"))
    )


def topology(nodes):
    """Prefer live delegation edges. Isolated roots are never idle-stop targets."""
    incoming = defaultdict(set)
    try:
        with closing(db()) as c:
            meta = {
                (r, l): (uid, keep, role or label or "", ref or "")
                for r, l, uid, keep, role, label, ref in c.execute(
                    "select rig_id,logical_id,id,keep_alive,role,label,agent_ref from nodes"
                )
            }
            edges = list(
                c.execute(
                    "select source_id,target_id from edges where kind='delegates_to'"
                )
            )
        for n in nodes.values():
            uid, k, role, ref = meta[n["rigId"], n["logicalId"]]
            n.update(uid=uid, keepAlive=k, role=role, ref=ref.rsplit("/", 1)[-1])
        for a, b in edges:
            incoming[b].add(a)
    except (OSError, KeyError, sqlite3.Error):
        # Plans and guidance can still run with CLI data. No lifecycle writes.
        for n in nodes.values():
            w = rig("whoami", "--session", n["canonicalSessionName"])
            n.update(uid=w["identity"]["nodeId"], keepAlive=False, cliOnly=True)
            for e in w["edges"]["incoming"]:
                if e["kind"] == "delegates_to":
                    incoming[n["uid"]].add(e["from"]["sessionName"])
    teams = defaultdict(dict)
    for name, n in nodes.items():
        slug(n["rigName"])
        slug(n["logicalId"])
        require(
            name.count("@") == 1 and name.endswith("@" + n["rigName"]), "non-local seat"
        )
        slug(name.split("@")[0])
        n["leader"] = not incoming[n["uid"]]
        if not system(n):
            teams[n["rigName"]][name] = n
    for group in teams.values():
        # A flat, edgeless pod may still declare an unambiguous lead.
        for pod in {n["logicalId"].split(".")[0] for n in group.values()}:
            part = [n for n in group.values() if n["logicalId"].split(".")[0] == pod]
            if all(n["leader"] for n in part):
                lead = [
                    n
                    for n in part
                    if re.search(
                        r"(^|[. _-])(lead|orchestrator|coordinator|manager)$",
                        n["logicalId"] + "",
                        re.I,
                    )
                ]
                if len(lead) == 1:
                    for n in part:
                        n["leader"] = n in lead
    return dict(teams)


def clean_file(p, may_missing=False):
    p = Path(p)
    require(
        p.is_absolute() and p.is_relative_to(HOME) and ".." not in p.parts,
        "outside home",
    )
    for a in [*reversed(p.parents), p]:
        if not a.is_relative_to(HOME):
            continue
        require(not a.is_symlink(), "symlink refused")
        if not a.exists():
            require(may_missing, "missing file")
            continue
        s = a.lstat()
        require(s.st_uid == os.getuid() and not (s.st_mode & 2), "unsafe owner/mode")
        if a != p:
            require(stat.S_ISDIR(s.st_mode), "invalid parent")
        else:
            require(
                stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "irregular or linked file"
            )
    return p


def lesson(n, create=False):
    seat = slug(n["canonicalSessionName"].split("@")[0])
    root = Path(config()["topology"]["root"])
    p = clean_file(
        root / "rigs" / slug(n["rigName"]) / "seats" / seat / "LEARNED.md", True
    )
    if create and not p.exists():
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        clean_file(p, True)
        try:
            with p.open("x") as f:
                f.write("# " + seat + "\n")
        except FileExistsError:
            pass
        clean_file(p)
    return p
