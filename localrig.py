"""Local CLI adapter. No dependency on a host's idle daemon or its source."""
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import subprocess
import time
from pathlib import Path

HOME=Path.home()
CONFIG=HOME/'.config/openrig-dashboard'
RIG=shutil.which('rig') or 'rig'
ROOT=HOME/'.local/state/rig-idle'

class Notice(Exception): pass

def run(*args, on_wait=None, body=None, timeout=95):
    # Keep the terminal exclusively for curses. A slow CLI must not consume
    # keystrokes or prevent the popup from closing.
    stdout = subprocess.DEVNULL if body is not None else subprocess.PIPE
    if on_wait is None:
        return subprocess.run(args, input=body, stdin=None if body is not None else subprocess.DEVNULL,
                              stdout=stdout, stderr=subprocess.DEVNULL, text=True,
                              timeout=timeout, check=True).stdout
    stdin = subprocess.PIPE if body is not None else subprocess.DEVNULL
    with subprocess.Popen(args, stdin=stdin, stdout=stdout,
                          stderr=subprocess.DEVNULL, text=True) as proc:
        deadline = time.monotonic() + timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    output, _ = proc.communicate(body, timeout=min(0.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    # Resume the same child and its buffered I/O, never resubmit.
                    body = None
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

def fleet(on_wait=None):
    local_only(on_wait)
    rows=rig('ps','--nodes','-A',on_wait=on_wait)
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
        if k == ('team-master', 'orch.master'):
            leaders.add(k)
        elif t in overrides:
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


def blocked_snapshot(row):
    fields = ('qitemId', 'tsUpdated', 'destinationSession', 'blockedOn')
    if row.get('state') != 'blocked' or not all(row.get(k) for k in fields):
        raise Notice('보류 상태 변경 또는 정보 부족 · 새로고침하세요')
    return tuple(row[k] for k in fields)


def apply_blocked(row, action, note):
    item_id = row['qitemId']
    note = note.strip()
    if not note or len(note) > 2000:
        raise Notice('처리 근거를 입력하세요')
    if action == 'resume' and not row.get('blockedOn', '').startswith('qitem-'):
        args = ('resolve', item_id, '--decision', note)
    elif action == 'close':
        args = ('update', item_id, '--expect-state', 'blocked', '--state', 'done',
                '--closure-reason', 'no-follow-on', '--resolution', note)
    else:
        raise Notice('선행 작업을 먼저 처리하세요')
    if blocked_snapshot(row) != blocked_snapshot(queue_item(item_id)):
        raise Notice('담당자 또는 보류 사유 변경 · 다시 확인하세요')
    local_only()
    # A timed-out request may already have committed. Never retry a write.
    try:
        response = rig('queue', *args)
        if isinstance(response, dict) and response.get('ok') is False:
            raise Notice('OpenRig 처리 거부 · 큐 상태를 확인하세요')
        current = queue_item(item_id)
    except subprocess.CalledProcessError as exc:
        try:
            code = json.loads(exc.stdout or '{}').get('error')
        except (ValueError, AttributeError):
            code = None
        if isinstance(code, str) and re.fullmatch(r'[a-zA-Z_0-9-]{1,64}', code):
            raise Notice('OpenRig 처리 거부 · '+code) from exc
        raise Notice('처리 결과 미확인 · 큐를 다시 확인하세요') from exc
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise Notice('처리 결과 미확인 · 재시도 전 큐를 확인하세요') from exc
    if action == 'resume' and current.get('state') == 'in-progress':
        return '보류 해제 · 진행 중으로 전환 · 작업 종료 전까지 재시작 보류'
    if (action == 'close' and current.get('state') == 'done'
            and current.get('closureReason') == 'no-follow-on'):
        return '종료 확인 · 후속 작업 없음'
    raise Notice('처리 후 예상 상태와 다릅니다 · 큐를 다시 확인하세요')


OPERATOR = 'operator-human@kernel'


def operator_node():
    local_only()
    rows = [r for r in rig('ps', '--nodes', '-A', '--full')
            if r.get('canonicalSessionName') == OPERATOR]
    if len(rows) == 1:
        r = rows[0]
        if (r.get('logicalId') == 'operator.human' and r.get('rigName') == 'kernel'
                and r.get('nodeKind') == 'infrastructure' and r.get('runtime') == 'terminal'
                and r.get('sessionStatus') == 'running' and r.get('startupStatus') == 'ready'
                and (r.get('identityVerdict') or {}).get('verdict') == 'verified'
                and r.get('nodeId')):
            return r['nodeId']
    raise Notice('operator-human@kernel 연결 확인 필요 · 큐 변경 안 함')


def operator_request(request):
    local_only()
    identity = rig('whoami')['identity']
    if (identity.get('sessionName') != OPERATOR or identity.get('logicalId') != 'operator.human'
            or identity.get('rigName') != 'kernel' or not request.get('node')
            or identity.get('nodeId') != request['node']):
        raise Notice('운영 좌석 신원 불일치 · 큐 변경 안 함')
    row = request['row']
    if request['action'] == 'check':
        if blocked_snapshot(queue_item(row['qitemId'])) != blocked_snapshot(row):
            raise Notice('보류 상태 변경')
        return '운영 좌석 및 보류 항목 확인'
    return apply_blocked(row, request['action'], request['note'])


def handle_blocked(row, action, note):
    # Herdr has no seat identity. Use the actual human terminal's tmux
    # environment without typing into its foreground app or exporting tokens.
    request = dict(node=operator_node(), row=dict(zip(
        ('qitemId','tsUpdated','destinationSession','blockedOn'), blocked_snapshot(row))),
        action=action, note=note)
    request['row']['state'] = 'blocked'
    with tempfile.TemporaryDirectory(prefix='openrig-queue-', dir='/tmp') as tmp:
        folder = Path(tmp)
        (folder/'request').write_text(json.dumps(request))
        command = shlex.join([sys.executable, '-I', str(Path(__file__).resolve()), tmp])
        try:
            run('tmux', 'run-shell', '-t', '='+OPERATOR+':',
                command.replace('#','##')+' >/dev/null 2>&1 || true', timeout=45)
            result = json.loads((folder/'result').read_text())
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise Notice('운영 좌석 응답 미확인 · 다시 처리하기 전에 큐를 확인하세요') from exc
    if 'error' in result:
        raise Notice(result['error'])
    return result['message']


if __name__ == '__main__':
    folder = Path(sys.argv[1])
    try:
        result = {'message': operator_request(json.loads((folder/'request').read_text()))}
    except Notice as exc:
        result = {'error': str(exc)}
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        result = {'error': '운영 좌석 또는 큐 확인 실패 · 새로고침하세요'}
    (folder/'result').write_text(json.dumps(result))
