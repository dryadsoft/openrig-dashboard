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
import seat_updates as updates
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
            code = error.get('code') or (error.get('error') or {}).get('code')
            if code=='settings_drift' and 'codex home' in str(error.get('message','')).lower():
                code += ' · CODEX_HOME 불일치'
            elif code=='settings_drift' and 'sandbox_workspace_write.writable_roots' in str(error.get('message','')):
                code += ' · 쓰기 허용 경로 설정 차이 · 현재 좌석 유지'
        except (ValueError,AttributeError):
            code = None
        raise RuntimeError(code or 'OpenRig 응답을 확인하세요')
    return proc.stdout


def all_rows(run):
    data = json.loads(run('rig','ps','--nodes','-A','--full','--json'))
    if not isinstance(data,list):
        raise RuntimeError('로컬 좌석 조회 실패')
    return data


def rows(run):
    return [r for r in all_rows(run) if r['runtime']=='codex']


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
        except localrig.Notice:
            return '대기 큐 조회 실패'
        except (ValueError, OSError, subprocess.SubprocessError):
            return '대기 큐 조회 실패'
    return None


def idle(r):
    return seat_blocker(r) is None


def restart_command(seat):
    return ['rig','seat','restart',seat,'--keep-conversation','--json']


def resume_failure(row):
    evidence = (row.get('identityVerdict') or {}).get('evidence') or {}
    if evidence.get('observedCommand') not in ('zsh', 'bash', 'sh', 'fish'):
        return None
    try:
        localrig.local_only()
        screen = localrig.run('tmux', 'capture-pane', '-pt',
                              '='+row['canonicalSessionName']+':', timeout=4)
    except (localrig.Notice, OSError, subprocess.SubprocessError):
        return None
    # Never show terminal contents or replay a command into a shell.
    if 'Cannot confirm --add-dir in the current workspace before resuming.' in ''.join(screen.splitlines()):
        return '--add-dir 오류 · Codex 종료 · 기존 대화 재개 후 rig reconcile-session 필요'
    return None


def resume_guard(plan, active='0.178.0'):
    pid = (plan.get('oldProcess') or {}).get('pid')
    if type(pid) is not int or pid <= 1:
        return '재시작 대상 PID 미확인'
    try:
        args = localrig.run('ps', '-ww', '-p', str(pid), '-o', 'command=', timeout=4).split()
        if not args:
            return '기존 실행 옵션 미확인'
        if not any(a == '--add-dir' or a.startswith('--add-dir=') for a in args):
            return None
        if any(a.startswith('--add-dir=') for a in args) or any(
                i+1 == len(args) or not os.path.isabs(args[i+1])
                for i,a in enumerate(args) if a == '--add-dir'):
            return '--add-dir 경로 형식 미확인 · 기존 버전 유지'
        settings = (plan.get('settings') or {}).get('effective') or {}
        sandbox = settings.get('sandbox')
        roots = [x for x in settings.get('config', []) if x.startswith('sandbox_workspace_write.writable_roots=')]
        supported = sandbox == 'danger-full-access' or (
            sandbox == 'workspace-write' and roots == ['sandbox_workspace_write.writable_roots=[]'])
        if not sandbox and settings.get('profile') == 'openrig-auto' and not roots:
            profile = localrig.HOME/'.codex/openrig-auto.config.toml'
            lines = profile.read_text().splitlines()
            supported = ('sandbox_mode = "workspace-write"' in lines
                         and not any('writable_roots' in line for line in lines))
        if not supported:
            return active+' 대화 복원과 --add-dir 충돌 · 기존 버전 유지'
        if BIN.read_text() != v.launcher_for(active):
            return '전용 실행기 갱신 필요 · 기존 버전 유지'
    except (OSError, ValueError, subprocess.SubprocessError):
        return '실행 옵션 또는 전용 실행기 확인 실패 · 기존 버전 유지'
    return None


def plan_refusal(run, cmd, active=None):
    try:
        plan = json.loads(run(*cmd,'--plan'))
        if plan.get('ok') is True:
            return resume_guard(plan,active) if active in v.RESUME_FIX else None
        code = plan.get('code') or '계획 확인 실패'
    except (RuntimeError,ValueError,subprocess.SubprocessError) as exc:
        code = str(exc)[:80]
    if code=='resume_binding_unverified':
        return '실행 중인 대화와 저장된 대화의 연결 미확인 · 재시작 보류'
    if code=='claimed_session':
        return '외부 세션으로 연결됨 · OpenRig 관리 세션으로 복구 필요'
    if code=='settings_drift':
        return 'settings_drift · 실행 설정 불일치'
    return code


def dynamic(name):
    return bool(re.fullmatch(r'team-[0-9a-f]{16}',name or ''))


TRANSIENT = {'동적 팀 실행 중','Master 미완료 작업','작업 또는 입력·승인 대기','진행·보류 작업 확인 필요'}


def master_guard(targets, active):
    if any(dynamic(x['rigName']) and x['sessionStatus']=='running' for x in targets):
        return '동적 팀 실행 중'
    return updates.master_blocker(active)


def migrate(output, progress, cancel, *, expected=None, journal=None, automatic=False):
    if expected is not None and journal is None:
        with v.lock(updates.directory()), v.lock(v.ROOT):
            return migrate(output, progress, cancel, expected=expected, journal=updates.load(),
                           automatic=automatic)
    active = require_pin()
    if expected is not None and active!=expected:
        raise RuntimeError('전용 버전 변경 감지')
    report = []
    targets = sorted(rows(output),key=lambda r:r.get('rigName')=='team-master')
    if journal is not None:
        names = {r.get('canonicalSessionName') for r in targets}
        for key,item in list(journal['pending'].items()):
            if key not in names:
                updates.record(journal,key,item['target'],'좌석 사라짐 · 재시도 취소')
    if not targets:
        return ['보류 · 조회된 Codex 좌석 없음']
    for index,r in enumerate(targets,1):
        cancel()
        seat = r.get('canonicalSessionName') or r['logicalId']+'@'+r['rigName']
        name = r.get('rigName','')
        master = name=='team-master'

        def note(reason, defer=False):
            return journal is not None and updates.record(journal,seat,active,reason,r if defer else None)

        def hold(reason, defer=False):
            scheduled = note('보류 · '+reason, defer)
            report.append(seat+' 보류 · '+reason+(' · 유휴 시 재시도' if scheduled else ''))

        if automatic:
            item = journal['pending'].get(seat)
            if not item:
                continue
            if (item['target']!=active or item['binding']!=updates.binding(r)
                    or time.time()>=item['expires']):
                note('대상 변경 또는 만료 · 재시도 취소')
                continue
        progress(f"{index}/{len(targets)}  {seat} 확인 중")
        if r['sessionStatus']!='running':
            note('다음 실행 시 적용')
            report.append(seat+' 다음 실행 시 적용')
            continue
        if dynamic(name):
            hold('동적 팀 실행 중')
            continue
        current_version = actual(r)
        if current_version in ('미확인', '확인 필요'):
            hold(resume_failure(r) or '버전 미확인')
            continue
        if master:
            reason = master_guard(targets,active)
            if reason:
                hold(reason,current_version!=active and reason in TRANSIENT)
                continue
        if current_version==active:
            note('일치')
            report.append(seat+' 일치')
            continue
        blocker = seat_blocker(r)
        if blocker:
            hold(blocker,blocker in TRANSIENT)
            continue
        if automatic:
            blocker = updates.automatic_blocker(r)
            if blocker:
                hold(blocker,True)
                continue
            v.verify_staged(v.ROOT,active)
        progress(seat+' 대화 유지 재시작 검사')
        cmd = restart_command(seat)
        reason = plan_refusal(output,cmd,active)
        if reason:
            # The CLI can include raw diagnostics. Store only a known category.
            category = next((key for key in ('CODEX_HOME','settings_drift','--add-dir','대화','외부 세션',
                                              '전용 실행기','PID','실행 옵션') if key in reason), '원인 확인 필요')
            note('계획 보류 · '+category)
            report.append(seat+' 보류 '+reason)
            if 'CODEX_HOME' in reason and sys.platform=='darwin':
                report.append('데몬 재시작 후 원인 확인을 다시 실행하세요.')
            continue

        def current(live):
            return next((x for x in live if x['nodeId']==r['nodeId']),None)

        live = rows(output)
        x = current(live)
        if (not x or x.get('canonicalSessionName')!=seat or x.get('resumeToken')!=r['resumeToken']
                or updates.binding(x)!=updates.binding(r) or not ready(x)
                or x['identityVerdict']['evidence']['observedPid']!=r['identityVerdict']['evidence']['observedPid']
                or require_pin()!=active):
            hold('변경 감지')
            continue
        reason = seat_blocker(x) or (master and master_guard(live,active))
        if reason:
            hold(reason,reason in TRANSIENT)
            continue
        if automatic:
            reason = updates.automatic_blocker(x)
            if reason:
                hold(reason,True)
                continue
            if time.time()>=item['expires'] or not (updates.TEAMS/'enabled').is_file():
                note('만료 또는 서비스 중지 · 재시도 취소')
                continue
        cancel()
        note('대화 유지 재시작 요청')
        try:
            result = json.loads(output(*cmd,'--reason','Herdr Codex '+active))
            if not result.get('ok'):
                raise RuntimeError(result.get('code','restart failed'))
            for _ in range(15):
                y = current(rows(output))
                if (y and ready(y) and y.get('canonicalSessionName')==seat
                        and y.get('rigId')==r.get('rigId') and y.get('resumeType')=='codex_id'
                        and y.get('resumeToken')==r['resumeToken'] and actual(y)==active
                        and y['identityVerdict']['evidence']['observedPid']!=r['identityVerdict']['evidence']['observedPid']):
                    note('대화·버전 확인')
                    report.append(seat+' '+active+' 확인')
                    break
                time.sleep(1)
            else:
                raise RuntimeError('대화 또는 실행 버전 미확인')
        except (RuntimeError, ValueError, KeyError, OSError, localrig.Notice, subprocess.SubprocessError) as exc:
            note('재시작 결과 확인 필요')
            detail = str(exc)[:180]
            try:
                last = current(rows(output))
                if last:
                    detail = resume_failure(last) or detail
                    if (ready(last) and last.get('resumeToken') == r['resumeToken']
                            and actual(last) == current_version):
                        detail = '기존 버전 실행 확인 · '+current_version+' · '+detail
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, localrig.Notice):
                pass
            return report+[seat+' 이후 적용 중단',detail]
        if automatic:
            break
    return report
