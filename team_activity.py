"""Bounded, local activity samples from the manager's validated team inventories."""
import datetime
import json
from pathlib import Path
import re
import subprocess
import uuid

import localrig

ROLES = {'job': ('lead',), 'build': ('build',), 'checks': ('review','qa'), 'summary': ('lead',)}
TOOLS = {'function_call','function_call_output','custom_tool_call','custom_tool_call_output'}


def last_tool(token, since, now, base=None):
    """Only retain tool timestamps. Ignore redraws, token counts and partial log lines."""
    try:
        session = uuid.UUID(str(token))
        if session.version != 7 or str(session) != token:
            return
        base = base or Path.home()/'.codex/sessions'
        stamp = (session.int >> 80) / 1000
        days = {datetime.datetime.fromtimestamp(stamp).date(),
                datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).date()}
        for day in days:
            for path in (base/day.strftime('%Y/%m/%d')).glob('rollout-*-'+token+'.jsonl'):
                if path.resolve() != path or not path.is_file():
                    continue
                with path.open('rb') as stream:
                    offset = max(0, stream.seek(0,2)-131072)
                    stream.seek(offset)
                    lines = stream.read(131072).split(b'\n')
                for line in reversed(lines[int(bool(offset)):-1]):
                    if b'call' not in line:
                        continue
                    try:
                        entry = json.loads(line)
                        if entry.get('type')!='response_item' or entry['payload'].get('type') not in TOOLS:
                            continue
                        at = datetime.datetime.fromisoformat(entry['timestamp'].replace('Z','+00:00'))
                        if at.tzinfo and since <= at.timestamp() <= now:
                            return at.timestamp()
                    except (AttributeError,KeyError,TypeError,ValueError):
                        continue
    except (OSError,OverflowError,RuntimeError,ValueError):
        return


def testing_parents():
    """Find ancestors of live test runners once per sample. Never persist argv."""
    parents, runners = {}, set()
    try:
        output = localrig.run('ps','-axo','pid=,ppid=,args=',timeout=2)
    except (OSError,subprocess.SubprocessError,UnicodeError):
        return set()
    for line in output.splitlines():
        fields = line.split(None,2)
        if len(fields)!=3 or not all(x.isdigit() for x in fields[:2]):
            continue
        pid, parent = map(int,fields[:2])
        parents[pid] = parent
        args = fields[2].split()
        exe = Path(args[0]).name
        if (exe in ('jest','pytest','vitest','xctest','mocha')
                or (exe in ('xcodebuild','gradlew') and any(a.startswith('test') for a in args[1:]))
                or (exe.startswith('python') and args[1:3] in (['-m','pytest'],['-m','unittest']))
                or (exe in ('yarn','npm','pnpm','go','cargo','swift','gradle') and 'test' in args[1:4])
                or (exe=='node' and args[1:2]==['--test'])
                or (exe=='node' and len(args)>1 and Path(args[1]).name in
                    ('jest','jest.js','vitest.mjs','mocha'))):
            runners.add(pid)
    ancestors = set()
    for pid in runners:
        while pid in parents and pid not in ancestors:
            ancestors.add(pid)
            pid = parents[pid]
    return ancestors


def observe(task, rows, since, now, testers):
    latest, testing = None, False
    for role in ROLES.get(task.get('phase'),()):
        row = rows.get(role) or {}
        seat = task.get('lead') if role=='lead' else task.get('members',{}).get(role)
        identity = row.get('identityVerdict') or {}
        if (not seat or row.get('canonicalSessionName')!=seat or row.get('rigName')!=task.get('name')
                or row.get('sessionStatus')!='running' or identity.get('verdict')!='verified'):
            continue
        pid = (identity.get('evidence') or {}).get('observedPid')
        if type(pid) is int and pid>1 and pid in testers():
            testing = True
        if row.get('runtime')=='codex' and row.get('resumeType')=='codex_id':
            at = last_tool(row.get('resumeToken'),since,now)
            if at and (not latest or at>latest):
                latest = at
    return latest, testing
