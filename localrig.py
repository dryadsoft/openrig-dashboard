"""Local CLI adapter. No dependency on a host's idle daemon or its source."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

HOME=Path.home()
CONFIG=HOME/'.config/openrig-dashboard'
RIG=shutil.which('rig') or 'rig'
ROOT=HOME/'.local/state/rig-idle'

class Notice(Exception): pass

def run(*args):
    return subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          text=True,timeout=95,check=True).stdout

def rig(*args):
    return json.loads(run(RIG,*args,'--json'))

def local_only():
    hosts=rig('host','ls')
    if not isinstance(hosts,list) or any(h.get('selected') and h.get('id')!='local' for h in hosts):
        raise Notice('원격 호스트 선택됨 · rig host select local 확인')

def fleet():
    local_only()
    rows=rig('ps','--nodes','-A')
    if not isinstance(rows,list): raise Notice('로컬 OpenRig 응답을 확인하세요')
    result={}
    for r in rows:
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

def target(k,leaders):
    if k in leaders: return k
    candidates=[x for x in leaders if x[0]==k[0]]
    if len(candidates)==1: return candidates[0]
    if not candidates: raise Notice('Lead 미확인 · leads.json에서 지정하세요')
    raise Notice('여러 Lead가 있습니다 · 대상 Lead 행에서 Q를 누르세요')

def queue():
    rows=rig('queue','list','-A','--limit','1000')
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
