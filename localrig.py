"""Local CLI adapter. No dependency on a host's idle daemon or its source."""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

HOME=Path.home()
CONFIG=HOME/'.config/openrig-dashboard'
RIG=shutil.which('rig') or 'rig'
ROOT=HOME/'.local/state/rig-idle'

class Notice(Exception): pass

def run(*args, on_wait=None, timeout=95):
    # Keep the terminal exclusively for curses. A slow CLI must not consume
    # keystrokes or prevent the popup from closing.
    if on_wait is None:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=True).stdout
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as proc:
        deadline = time.monotonic() + timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    output, _ = proc.communicate(timeout=min(0.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    on_wait()
        finally:
            if proc.poll() is None:
                proc.kill()
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, args)
        return output

def rig(*args, on_wait=None):
    return json.loads(run(RIG,*args,'--json',on_wait=on_wait))

def local_only(on_wait=None):
    hosts=rig('host','ls',on_wait=on_wait)
    if not isinstance(hosts,list) or any(h.get('selected') and h.get('id')!='local' for h in hosts):
        raise Notice('원격 호스트 선택됨 · rig host select local 확인')

def managed_nodes(rows, home=None):
    """Exclude seats owned by a previous installation without reserving rig names."""
    root = (home or HOME) / '.local/state/openrig-dashboard/teams/rigs'
    if not root.is_dir():
        return rows
    owners = {}
    result = []
    for row in rows:
        name = row.get('rigName')
        if name and re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*', name):
            if name not in owners:
                marker = root / name / 'owner.json'
                owners[name] = json.loads(marker.read_text()).get('rigId') if marker.is_file() else None
            if owners[name] and row.get('rigId') == owners[name]:
                continue
        result.append(row)
    return result


def fleet(on_wait=None):
    local_only(on_wait)
    rows=rig('ps','--nodes','-A',on_wait=on_wait)
    if not isinstance(rows,list): raise Notice('로컬 OpenRig 응답을 확인하세요')
    result={}
    for r in managed_nodes(rows):
        t,n=r['rigName'],r['logicalId']
        if t=='kernel' or r.get('nodeKind')=='infrastructure': continue
        if not t or not n or (t,n) in result: raise Notice('팀 또는 좌석 식별 오류')
        result[t,n]=r
    return result

def load_roles():
    path=CONFIG/'leads.json'
    return json.loads(path.read_text()) if path.exists() else {}

def discover(rows,overrides):
    # Explicit per-rig lists also support custom names and multiple pods.
    leaders=set()
    for k,r in rows.items():
        t,n=k
        if t in overrides:
            if not isinstance(overrides[t],list): raise Notice('leads.json 배열 형식 확인')
            if n in overrides[t]: leaders.add(k)
        elif (r.get('role') or '').lower()=='lead' or re.search(r'(^|[._-])lead($|[._-])',n,re.I):
            leaders.add(k)
    return sorted(rows,key=lambda k:(k[0],k not in leaders,k[1])),leaders

def queue(on_wait=None):
    rows=rig('queue','list','-A','--limit','1000',on_wait=on_wait)
    if len(rows)>=1000: raise Notice('큐 1000개 이상 · 종료 잠금')
    return [q for q in rows if not (q['sourceSession']=='daemon@kernel' and
            'roster-ready' in (q.get('tags') or []) and q['state']=='pending')]

def free(r):
    return (r['lifecycleState']=='running' and r['sessionStatus']=='running'
            and r['startupStatus']=='ready' and r['activity']=='idle'
            and r['needsAttention'] is False and r['resumeTokenPresent'] is True
            and r['hasAssignedWork'] is False and r['assignedWorkCount']==0
            and r['pendingWorkCount']==0 and r['agentActivity']['state'] in ('idle','unknown')
            and r['identityVerdict']['verdict']!='mismatch')

def plan(team,node):
    p=rig('launch',team,node,'--plan')
    return (p['ok'] and p['nonTargetEffects']['mode']=='unchanged'
            and [t['logicalId'] for t in p['targetNodes']]==[node])

def darwin_stats(roots,output):
    children,usage={},{}
    for line in output.splitlines():
        try:
            pid,parent,mem,cpu=line.split()
            usage[int(pid)]=(int(mem),float(cpu.replace(',','.')))
            children.setdefault(int(parent),[]).append(int(pid))
        except ValueError: continue
    result={}
    for name,pids in roots.items():
        stack=list(pids)
        seen=set()
        while stack:
            pid=stack.pop()
            if pid in seen or pid not in usage: continue
            seen.add(pid)
            stack.extend(children.get(pid,[]))
        if seen:
            result[name]=(round(sum(usage[i][0] for i in seen)/1024),sum(usage[i][1] for i in seen))
    return result


def blocked_items():
    """Include Kernel and stopped seats, independent of the visible team filter."""
    local_only()
    rows = rig('queue', 'list', '-A', '--state', 'blocked', '--limit', '1000')
    if not isinstance(rows, list) or len(rows) >= 1000:
        raise Notice('보류 목록 확인 필요 · 최대 999건')
    return [row for row in rows if row['state'] == 'blocked']


def queue_item(item_id):
    if not re.fullmatch(r'qitem-[a-zA-Z0-9_-]+', item_id):
        raise Notice('큐 항목 ID 확인 필요')
    local_only()
    row = rig('queue', 'show', item_id)
    if not isinstance(row, dict) or row.get('qitemId') != item_id:
        raise Notice('큐 항목 확인 실패')
    return row
