"""Keep the selected release distinct from running local Codex processes."""
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import localrig
import recovery
import versions as v

DAEMON = Path.home()/'.openrig/daemon.json'
BIN = v.ROOT/'bin/codex'


def pinned():
    try:
        pid = int(json.loads(DAEMON.read_text())['pid'])
        if pid <= 1:
            return False
        if sys.platform == 'darwin':
            raw = subprocess.check_output(['/bin/ps','eww','-p',str(pid),'-o','command='],
                                          stderr=subprocess.DEVNULL)
            match = re.search(rb' PATH=([^ ]+)', raw)
        else:
            raw = Path(f'/proc/{pid}/environ').read_bytes()
            match = re.search(rb'(?:^|\0)PATH=([^\0]+)', raw)
        return bool(match and shutil.which('codex',path=os.fsdecode(match[1])) == str(BIN))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False


def output(*args):
    localrig.local_only()
    if args[0] != 'rig':
        raise ValueError('OpenRig 명령만 지원합니다')
    proc = subprocess.run([localrig.RIG,*args[1:]], text=True, capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=150)
    if proc.returncode:
        try:
            error = json.loads(proc.stdout)
            code = error.get('code')
            if code=='settings_drift' and 'codex home' in str(error.get('message','')).lower():
                code += ' · CODEX_HOME 불일치'
        except (ValueError,AttributeError):
            code = None
        raise RuntimeError(code or 'OpenRig 응답을 확인하세요')
    return proc.stdout


def rows(run):
    data = json.loads(run('rig','ps','--nodes','-A','--full','--json'))
    if not isinstance(data,list):
        raise RuntimeError('로컬 좌석 조회 실패')
    return [r for r in data if r['runtime']=='codex']


@lru_cache(maxsize=32)
def binary_hash(path, inode, modified, size):
    # A global npm update can unlink a running executable. Never execute a PID path.
    with open(path,'rb') as stream:
        return v.digest(stream,'sha256').hexdigest()


def linux_version(pid):
    exe = Path(f'/proc/{pid}/exe')
    stat = exe.stat()
    digest = binary_hash(exe,stat.st_ino,stat.st_mtime_ns,stat.st_size)
    for receipt in (v.ROOT/'receipts').glob('*.json'):
        if json.loads(receipt.read_text()).get('bin/codex') == digest:
            return v.version(receipt.stem)
    return '미확인'


def ready(r):
    return (r['sessionStatus']=='running' and r.get('startupStatus')=='ready'
            and not r.get('needsAttention')
            and (r.get('identityVerdict') or {}).get('verdict')=='verified')


def actual(r):
    if not ready(r):
        return '확인 필요' if r['sessionStatus']=='running' else '중지'
    pid = r['identityVerdict']['evidence']['observedPid']
    if sys.platform.startswith('linux'):
        try:
            return linux_version(int(pid))
        except (ValueError, OSError):
            return '미확인'
    result = subprocess.run(['/usr/sbin/lsof','-a','-p',str(int(pid)),'-d','txt','-Fn'],
                            text=True,capture_output=True,timeout=6)
    for line in result.stdout.splitlines():
        if line.startswith(('n'+str(v.ROOT/'releases')+'/', 'n'+str(v.CASK)+'/')):
            m = re.search(r'/(\d+\.\d+\.\d+)(?:\.upgrading)?/bin/codex$',line)
            if m:
                return m[1]
    return '미확인'


def require_pin():
    active = v.status(v.ROOT)['active']
    if not pinned() or not active:
        raise RuntimeError('전용 경로 적용 대기 중입니다. 데몬 시작 경로를 확인하세요.')
    if subprocess.check_output([str(BIN),'--version'],text=True,timeout=8).strip() != 'codex-cli '+active:
        raise RuntimeError('전용 Codex 버전 불일치')
    return active


def seat_blocker(r):
    """Permit queued deliveries only after checking their state and destination."""
    a = r.get('activityState') or {}
    if not ready(r) or r.get('resumeType')!='codex_id' or not r.get('resumeToken'):
        return '대화 또는 실행 상태 확인 필요'
    if (a.get('activity')!='idle-at-prompt' or a.get('backgroundWork')
            or (a.get('needsInput') or {}).get('count')!=0 or r.get('terminalActive') is not False
            or r.get('heldReason') or r.get('arbitratedNeedsInput')):
        return '작업 또는 입력·승인 대기'
    if r.get('inProgressWorkCount')!=0 or r.get('blockedWorkCount')!=0:
        return '진행·보류 작업 확인 필요'
    count = r.get('pendingWorkCount')
    if (type(count) is not int or count<0 or count!=r.get('assignedWorkCount')
            or r.get('hasAssignedWork') is not bool(count)):
        return '배정 상태 불일치'
    if count:
        try:
            localrig.local_only()
            items = [item for item in localrig.queue()
                     if item.get('destinationSession')==r['canonicalSessionName']]
            if recovery.pending_only(items)!=count:
                return '대기 큐 변경 · 새로고침 필요'
            status = localrig.rig('seat','status',r['canonicalSessionName'])
            guard = status.get('typingGuard') or {}
            if (status.get('origin')!='launched' or (status.get('nativeInput') or {}).get('unresolved')!=[]
                    or guard.get('heldCount')!=0 or guard.get('pending') is not False):
                return '세션 또는 입력 상태 확인 필요'
        except localrig.Notice as exc:
            return str(exc)
        except (ValueError, OSError, subprocess.SubprocessError):
            return '대기 큐 조회 실패'
    return None


def idle(r):
    return seat_blocker(r) is None


def restart_command(seat):
    return ['rig','seat','restart',seat,'--keep-conversation','--json']


def plan_refusal(run, cmd):
    try:
        plan = json.loads(run(*cmd,'--plan'))
        if plan.get('ok') is True:
            return None
        code = plan.get('code') or '계획 확인 실패'
    except (RuntimeError,ValueError,subprocess.SubprocessError) as exc:
        code = str(exc)[:80]
    if code=='settings_drift':
        return 'settings_drift · 실행 설정 불일치'
    return code


def migrate(output, progress, cancel):
    active = require_pin()
    report = []
    targets = rows(output)
    if not targets:
        return ['보류 · 조회된 Codex 좌석 없음']
    for index,r in enumerate(targets,1):
        cancel()
        progress(f"{index}/{len(targets)}  {r['canonicalSessionName']} 확인 중")
        seat = r['canonicalSessionName']
        if r['sessionStatus']!='running':
            report.append(seat+' 다음 실행 시 적용')
            continue
        current_version = actual(r)
        if current_version in ('미확인', '확인 필요'):
            report.append(seat+' 버전 미확인 · 보류')
            continue
        if current_version==active:
            report.append(seat+' 일치')
            continue
        blocker = seat_blocker(r)
        if blocker:
            report.append(seat+' 보류 · '+blocker)
            continue
        progress(seat+' 대화 유지 재시작 검사')
        cmd = restart_command(seat)
        reason = plan_refusal(output,cmd)
        if reason:
            report.append(seat+' 보류 '+reason)
            if 'CODEX_HOME' in reason and sys.platform=='darwin':
                report.append('데몬 재시작 후 원인 확인을 다시 실행하세요.')
            continue
        def current():
            return next((x for x in rows(output) if x['nodeId']==r['nodeId']),None)
        x = current()
        if (not x or not idle(x) or x['resumeToken']!=r['resumeToken'] or
                x['identityVerdict']['evidence']['observedPid']!=r['identityVerdict']['evidence']['observedPid']
                or require_pin()!=active):
            report.append(seat+' 변경 감지로 보류')
            continue
        cancel()
        try:
            result = json.loads(output(*cmd,'--reason','Herdr Codex '+active))
            if not result.get('ok'):
                raise RuntimeError(result.get('code','restart failed'))
            for _ in range(15):
                y = current()
                if y and ready(y) and y['resumeToken']==r['resumeToken'] and actual(y)==active and y['identityVerdict']['evidence']['observedPid']!=r['identityVerdict']['evidence']['observedPid']:
                    report.append(seat+' '+active+' 확인')
                    break
                time.sleep(1)
            else:
                raise RuntimeError('대화 또는 실행 버전 미확인')
        except RuntimeError as exc:
            return report+[seat+' 이후 적용 중단',str(exc)[:180]]
    return report
