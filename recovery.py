"""Operator-triggered recovery on the local host."""
from datetime import datetime, timezone
import json
import os
import platform
import re
import stat
import subprocess
import time

import localrig
import runtime_agy
import runtime_registry as runtimes
from runtime_codex import live_codex_identity


def unit_state(unit, cancel):
    text = localrig.run('systemctl', '--user', 'show', unit, '-p', 'LoadState',
                        '-p', 'ActiveState', '-p', 'KillMode', on_wait=cancel)
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


def start_unit(unit, cancel):
    cancel()
    localrig.run('systemctl', '--user', 'start', unit, timeout=390, on_wait=cancel)


def trusted_executable(path):
    if not os.path.lexists(path):
        return None
    for entry in (path.parent, path):
        info = entry.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or entry.is_symlink():
            raise localrig.Notice('복구 어댑터의 소유권과 쓰기 권한을 확인하세요')
    if not stat.S_ISREG(info.st_mode) or not os.access(path, os.X_OK):
        raise localrig.Notice('복구 어댑터 실행 권한을 확인하세요')
    return path


def adapter_path():
    return trusted_executable(localrig.CONFIG / 'recover')


def roster(cancel, *, all_local=False):
    rows = localrig.rig('ps', '--nodes', '-A', '--full', on_wait=cancel)
    # A shared daemon restart or binary replacement also affects unmanaged seats.
    if not all_local:
        rows = localrig.managed_nodes(rows)
    result = {(row['rigName'], row['logicalId']): row for row in rows}
    if len(result) != len(rows):
        raise localrig.Notice('좌석 이름이 중복되어 복구를 보류했습니다')
    return result


def boot_time():
    if platform.system() == 'Darwin':
        value = localrig.run('sysctl','-n','kern.boottime')
        match = re.search(r'\bsec\s*=\s*(\d+)', value)
    elif platform.system() == 'Linux':
        with open('/proc/stat', encoding='ascii') as f:
            match = re.search(r'^btime (\d+)$', f.read(), re.M)
    else:
        return None
    return int(match[1]) if match else None


def detached_lead(row):
    """Only recover a managed Codex Lead left behind by an earlier OS boot."""
    if (row.get('sessionStatus') != 'detached' or row.get('rigName') == 'kernel'
            or row.get('lifecycleState') != 'recoverable' or row.get('runtime') != 'codex'
            or row.get('resumeType') != 'codex_id' or not row.get('resumeToken')
            or row.get('restorePolicy') != 'resume_if_possible'
            or row.get('intentionallyStopped') is not False or row.get('needsAttention') is not False
            or row.get('heldReason') or row.get('terminalActive') or row.get('arbitratedNeedsInput')
            or row.get('hasAssignedWork') is not False or any(row.get(k) != 0 for k in
                ('assignedWorkCount','pendingWorkCount','inProgressWorkCount','blockedWorkCount'))):
        return False
    try:
        key = (row['rigName'], row['logicalId'])
        if key not in localrig.discover({key:row}, localrig.load_roles())[1]:
            return False
        start = datetime.fromisoformat(row['sessionStartedAt'].replace('Z','+00:00'))
        boot = boot_time()
        if not boot or not start.tzinfo or not 0 < start.timestamp() < boot <= time.time():
            return False
        localrig.local_only()
        name = row['canonicalSessionName']
        if (localrig.rig('status').get('kernel') or {}).get('state') != 'ready':
            return False
        status = localrig.rig('seat','status',name)
        typing = status.get('typingGuard') or {}
        sessions = localrig.run('tmux','list-sessions','-F','#{session_name}').splitlines()
        return bool(sessions and name not in sessions and status.get('origin') == 'launched'
                    and (status.get('nativeInput') or {}).get('unresolved') == []
                    and typing.get('heldCount') == 0 and typing.get('pending') is False
                    and localrig.rig('seat','held-messages',name).get('total') == 0)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, localrig.Notice, subprocess.SubprocessError):
        return False


def eligible(row):
    if row.get('sessionStatus') == 'detached':
        return detached_lead(row)
    checkpoint = (row['rigName'] == 'kernel' and row.get('nodeKind') == 'infrastructure'
                  and row.get('runtime') == 'terminal' and row['restorePolicy'] == 'checkpoint_only')
    continuity = row['restorePolicy'] == 'resume_if_possible' and bool(row.get('resumeToken'))
    return (row['sessionStatus'] in ('exited', 'lost') and row['intentionallyStopped'] is False
            and row['needsAttention'] is False and row['heldReason'] is None
            and (checkpoint or continuity))


def restored(original, current):
    verified = (current.get('nodeKind') == 'infrastructure' or (
        current.get('restoreOutcome') == 'resumed'
        and (current.get('identityVerdict') or {}).get('verdict') == 'verified'))
    return (verified and current['nodeId'] == original['nodeId'] and current['sessionStatus'] == 'running'
            and current['startupStatus'] == 'ready'
            and current.get('resumeToken') == original.get('resumeToken'))


def restore_one(key, row, cancel):
    args = ('launch', row['rigId'], row['logicalId'])
    plan = localrig.rig(*args, '--plan', on_wait=cancel)
    sid = (plan.get('snapshotSelection') or {}).get('snapshotId')
    effects = plan.get('nonTargetEffects') or {}
    if (not sid or not plan.get('ok') or not plan.get('planOnly')
            or [(n['nodeId'], n['logicalId']) for n in plan['targetNodes']]
            != [(row['nodeId'], row['logicalId'])]
            or effects.get('mode') != 'unchanged' or effects.get('affected') != []):
        return '단일 좌석 복구 계획 확인 실패'
    current = roster(cancel)[key]
    if not eligible(current) or any(current.get(k) != row.get(k) for k in ('rigId', 'nodeId', 'resumeToken')):
        return '상태 변경으로 보류'
    localrig.local_only(on_wait=cancel)
    cancel()
    # Let OpenRig select its periodic resume source for a preboot session.
    if row.get('sessionStatus') == 'detached':
        result = localrig.rig(*args, on_wait=cancel)
    else:
        result = localrig.rig(*args, '--snapshot-id', sid, on_wait=cancel)
    if result.get('ok') and restored(row, roster(cancel)[key]):
        return '기존 세션 복구 확인'
    return '복구 결과 확인 필요'


def recover(progress, cancel, *, reconcile_workers=True):
    """Return display lines. Cancellation exceptions propagate to the panel."""
    def poll():
        if cancel():
            raise KeyboardInterrupt

    poll()
    progress('로컬 복구 설정 확인 중')
    system = platform.system()
    # Host selection applies to every path, including a locally installed hook.
    localrig.local_only(on_wait=poll)
    lines = []
    if system == 'Darwin':
        hook = adapter_path()
        if hook:
            progress('로컬 복구 어댑터 실행 중')
            output = localrig.run(str(hook), on_wait=poll, timeout=600)
            lines.extend(output.splitlines() or ['로컬 복구 어댑터 실행 완료'])

    service = False
    if system == 'Linux':
        try:
            daemon = unit_state('openrig-daemon.service', poll)
            if daemon.get('LoadState') == 'loaded' and daemon.get('ActiveState') in ('inactive', 'failed'):
                progress('OpenRig 사용자 서비스 시작 중')
                start_unit('openrig-daemon.service', poll)
            service = unit_state('rig-leads.service', poll).get('LoadState') == 'loaded'
        except (FileNotFoundError, subprocess.CalledProcessError):
            # Some installations run the daemon without systemd. Its API below
            # still has to be reachable before any seat can be restored.
            pass

    rows = roster(poll)
    _, leads = localrig.discover({k: r for k, r in rows.items() if k[0] != 'kernel'},
                                 localrig.load_roles())
    targets = sorted(k for k in rows if k[0] == 'kernel' or k in leads)
    waiting = []
    for key in targets:
        poll()
        row = rows[key]
        name = row['canonicalSessionName']
        if row['sessionStatus'] == 'running':
            state = '실행 중' if row['startupStatus'] == 'ready' else '실행 중 · 준비 확인 필요'
            lines.append(name + ' · ' + state)
        elif not eligible(row):
            lines.append(name + ' · 복구 보류')
        elif key in leads and service:
            waiting.append(key)
        else:
            progress(name + ' 복구 중')
            try:
                outcome = restore_one(key, row, poll)
            except subprocess.SubprocessError:
                outcome = 'CLI 응답 실패 · 복구 상태 확인 필요'
            lines.append(name + ' · ' + outcome)
    if waiting:
        progress('사용자 서비스로 Lead 복구 중')
        localrig.local_only(on_wait=poll)
        start_unit('rig-leads.service', poll)
        current = roster(poll)
        for key in waiting:
            state = '기존 세션 복구 확인' if key in current and restored(rows[key], current[key]) else '복구 보류'
            lines.append(rows[key]['canonicalSessionName'] + ' · ' + state)
    if system == 'Darwin' and hook and reconcile_workers:
        localrig.local_only(on_wait=poll)
        if adapter_path() != hook:
            raise localrig.Notice('복구 어댑터가 변경되었습니다')
        progress('로컬 좌석 연결 확인 중')
        lines.extend(localrig.run(str(hook),'after',on_wait=poll,timeout=600).splitlines())
    status = localrig.rig('status', on_wait=poll)
    ready = (status.get('kernel') or {}).get('state') == 'ready'
    lines.append('커널 준비 완료' if ready else '커널 상태 확인 필요')
    return lines


def unattended_console(row, pid, cancel):
    # The kernel topology viewer keeps node in the foreground even when unused.
    if (row.get('rigName'), row.get('logicalId'), row.get('nodeKind'),
            row.get('runtime'), row.get('restorePolicy')) != (
            'kernel','operator.human','infrastructure','terminal','checkpoint_only'):
        return False
    target = '=' + row['canonicalSessionName']
    panes = localrig.run('tmux','list-panes','-s','-t',target,'-F',
                         '#{pane_pid} #{pane_current_command} #{session_attached} #{pane_in_mode}',
                         on_wait=cancel)
    if panes.splitlines() != [f'{pid} node 0 0']:
        return False
    screen = localrig.run('tmux','capture-pane','-pt',target+':',on_wait=cancel)
    return screen.rstrip().endswith('\n[kernel] topology')


def pending_only(items):
    """Queued deliveries survive daemon restart. Never change ownership or state."""
    for item in items:
        state = item.get('state')
        if state == 'pending' and not any(item.get(k) for k in
                ('blockedOn','humanQuestions','claimedAt')):
            continue
        name = item.get('destinationSession') or '대상 미확인'
        reason = {'in-progress':'작업 진행 중', 'blocked':'작업 보류',
                  'pending':'입력·승인 또는 담당 상태 확인 필요'}.get(state,'큐 상태 미확인')
        if item.get('blockedOn'):
            reason += ' · '+str(item['blockedOn'])[:96]
        raise localrig.Notice(f"{name} · {reason} · {item.get('qitemId','ID 미확인')}")
    return len(items)


def restart_stamp(cancel, summary=None):
    localrig.local_only(on_wait=cancel)
    pending_only(localrig.queue(on_wait=cancel))
    rows = roster(cancel, all_local=True)
    if not rows:
        raise localrig.Notice('좌석 목록을 확인할 수 없습니다')
    stamp = {}
    for key, row in rows.items():
        name = row['canonicalSessionName']

        def block(reason):
            raise localrig.Notice(name+' · '+reason)

        if row.get('inProgressWorkCount') != 0:
            block('진행 중인 작업 또는 진행 상태 미확인')
        if row.get('blockedWorkCount') != 0 or row.get('heldReason'):
            block('보류된 작업 또는 좌석 잠금')
        if row.get('needsAttention') is not False or row.get('arbitratedNeedsInput'):
            block('입력·승인 또는 시작 상태 확인 필요')
        count = row.get('assignedWorkCount')
        if (type(count) is not int or count < 0 or count != row.get('pendingWorkCount')
                or row.get('hasAssignedWork') is not bool(count)):
            block('배정 건수와 대기 건수 불일치')
        if row['sessionStatus'] == 'exited' and row.get('intentionallyStopped') is True:
            stamp[key] = (row['nodeId'], 'stopped')
            continue
        verdict = row.get('identityVerdict') or {}
        activity = row.get('activityState') or {}
        pid = (verdict.get('evidence') or {}).get('observedPid')
        if (row['sessionStatus'] != 'running' or row.get('startupStatus') != 'ready'
                or row.get('intentionallyStopped') is not False or verdict.get('verdict') != 'verified'
                or not pid):
            block('실행 상태 또는 프로세스 신원 미확인')
        if (activity.get('needsInput') or {}).get('count') != 0:
            block('입력·승인 상태 확인 필요')
        if activity.get('backgroundWork'):
            block('백그라운드 작업 진행 중')
        if ((row.get('terminalActive') is not False or activity.get('activity') != 'idle-at-prompt')
                and not unattended_console(row, pid, cancel)):
            block('터미널 사용 중 또는 유휴 상태 미확인')
        try:
            observed = datetime.fromisoformat(verdict['observedAt'].replace('Z', '+00:00'))
            age = (datetime.now(timezone.utc) - observed).total_seconds()
        except (KeyError, TypeError, ValueError, AttributeError):
            block('프로세스 확인 시각 미확인')
        if age < 0:
            block('프로세스 확인 시각 오류')
        if row.get('runtime') == 'codex' and row.get('resumeType') == 'codex_id':
            if not live_codex_identity(row, cancel):
                block('현재 대화 재확인 실패 · 실행 명령과 저장된 대화 ID 확인 필요')
        elif age > 180 and not unattended_console(row, pid, cancel):
            block('프로세스 확인 시각 만료 · 현재 대화 재확인 실패')
        status = localrig.rig('seat', 'status', name, on_wait=cancel)
        typing = status.get('typingGuard') or {}
        if status.get('origin') != 'launched':
            block('외부 세션으로 연결됨 · OpenRig 관리 세션으로 복구 필요')
        if ((status.get('nativeInput') or {}).get('unresolved') != []
                or typing.get('heldCount') != 0 or typing.get('pending') is not False):
            block('미처리 입력 또는 승인 요청')
        stamp[key] = (row['nodeId'], pid, row.get('resumeToken'), activity.get('seq'))
    # Work can be claimed while individual processes are being inspected.
    pending = pending_only(localrig.queue(on_wait=cancel))
    if summary is not None:
        summary.append(f'진행 중 0건 · 단순 대기 {pending}건 보존')
    return stamp


def mac_start_command(hook, cancel):
    """Use an explicit default only where the daemon already resolves that home."""
    default = localrig.HOME / '.codex'
    command = [str(hook)]
    homes = set()
    for row in roster(cancel, all_local=True).values():
        if row.get('runtime')!='codex' or row.get('sessionStatus')!='running':
            continue
        name = row['canonicalSessionName']
        status = localrig.rig('seat','status',name,on_wait=cancel)
        runtime = status.get('runtime_home') or {}
        if runtime.get('source') != 'native_default':
            continue
        if (runtime.get('variable')!='CODEX_HOME' or runtime.get('home')!=str(default)
                or not default.is_dir() or os.environ.get('CODEX_HOME') not in (None,'',str(default))):
            raise localrig.Notice(name+' · 기본 CODEX_HOME 확인 필요')
        homes.add(runtime['home'])
    if homes:
        command = ['/usr/bin/env', 'CODEX_HOME='+str(default), str(hook)]
    return command


def restart(progress, cancel):
    """Restart only the daemon, using its existing authenticated local configuration."""
    def poll():
        if cancel():
            raise KeyboardInterrupt

    poll()
    progress('재시작 전 좌석과 큐 확인 중')
    first = restart_stamp(poll)
    system = platform.system()
    if system == 'Darwin':
        hook = trusted_executable(localrig.HOME / '.openrig/private/start-fleet-daemon')
        if not hook:
            raise localrig.Notice('인증된 데몬 시작 스크립트가 없습니다')
        command = mac_start_command(hook,poll)
    elif system == 'Linux':
        unit = unit_state('openrig-daemon.service', poll)
        if (unit.get('LoadState'), unit.get('ActiveState'), unit.get('KillMode')) != ('loaded','active','process'):
            raise localrig.Notice('데몬 전용 사용자 서비스 설정을 확인하세요')
    else:
        raise localrig.Notice('지원하는 데몬 재시작 경로가 없습니다')
    if restart_stamp(poll) != first:
        raise localrig.Notice('좌석 상태가 변경되어 재시작을 보류했습니다')
    poll()
    progress('데몬 재시작 중')
    if system == 'Darwin':
        localrig.run(localrig.RIG, 'daemon', 'stop', timeout=30)
        try:
            localrig.run(*command, timeout=150)
        except (OSError, subprocess.SubprocessError) as exc:
            raise localrig.Notice('데몬 정지 후 시작 실패 · 복구 메뉴에서 상태를 확인하세요') from exc
    else:
        localrig.run('systemctl','--user','restart','openrig-daemon.service',timeout=150)
    progress('재시작한 데몬 응답 확인 중')
    for attempt in range(30):
        poll()
        try:
            status = localrig.rig('status', on_wait=poll)
            if isinstance(status.get('kernel'), dict):
                break
        except (subprocess.SubprocessError, ValueError):
            pass
        if attempt < 29:
            time.sleep(1)
    else:
        raise localrig.Notice('재시작 후 데몬 응답을 확인할 수 없습니다')
    lines = recover(progress, cancel, reconcile_workers=False)
    return ['데몬 재시작 완료'] + lines


def agy_continuity(row):
    if (row.get('sessionStatus') != 'running' or row.get('startupStatus') != 'ready'
            or row.get('needsAttention') or row.get('heldReason')):
        return 'AGY 실행 상태 확인 필요'
    if localrig.rig('seat','status',row['canonicalSessionName']).get('origin') != 'launched':
        return 'AGY 외부 세션 · 복구 보류'
    runtime_agy.proof(row, 'live', idle_bridge())
    return ''


def agy_repair(progress, confirm):
    """Inspect every AGY seat, and offer a narrow launch only for unexpected outages."""
    import fcntl
    from contextlib import ExitStack
    localrig.local_only()
    results = []
    for key, row in roster(None).items():
        if runtimes.family(row) != 'agy':
            continue
        name = row['canonicalSessionName']
        progress(name+' · AGY 대화 확인 중')
        try:
            if row['sessionStatus'] == 'running':
                message = agy_continuity(row) or '실행 중 · 대화 ID 일치'
            elif row.get('intentionallyStopped'):
                runtime_agy.proof(row, 'saved', idle_bridge())
                message = '저장된 대화 확인 · 중지 유지'
            else:
                runtime_agy.check_repair(row)
                runtime_agy.proof(row, 'saved', idle_bridge())
                if not localrig.plan(*key):
                    raise localrig.Notice('개별 복원 계획 미확인')
                if not confirm('AGY 대화 복구', [name, '비정상 종료된 좌석만 기존 대화로 다시 호출합니다.']):
                    message = '복구 취소'
                else:
                    with ExitStack() as locks:
                        localrig.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
                        paths = [localrig.ROOT/'lock']
                        if (demand_root()/'manager.py').is_file():
                            paths.append(demand_root()/'manager.lock')
                        for path in paths:
                            lock = locks.enter_context(path.open('a'))
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        message = runtime_agy.wake(row, lambda: roster(None).get(key), idle_bridge(), repair=True)
        except localrig.Notice as exc:
            message = str(exc)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            message = 'AGY 복구 결과 미확인 · 재시도 전 상태 확인 필요'
        results.append(name+' · '+message)
    return results or ['AGY 좌석 없음']


def continuity_report(progress, issues=None):
    """Read-only. A running pane alone does not establish a durable resume binding."""
    localrig.local_only()
    results = []
    checked = failed = skipped = 0
    for row in roster(None).values():
        if not runtimes.adapter(row).supports('continuity'):
            continue
        name = row['canonicalSessionName']
        if row.get('intentionallyStopped') is True and row.get('sessionStatus') == 'exited':
            skipped += 1
            continue
        progress(name+' 대화 연결 확인 중')
        checked += 1
        try:
            if runtimes.family(row) == 'agy':
                reason = agy_continuity(row)
            elif not row.get('resumeToken') or row.get('restorePolicy') != 'resume_if_possible':
                reason = '저장된 대화 또는 복구 정책 미확인'
            elif (row.get('sessionStatus') != 'running' or row.get('startupStatus') != 'ready'
                  or (row.get('identityVerdict') or {}).get('verdict') != 'verified'):
                reason = '실행 상태 미확인 · 복구 필요'
            elif localrig.rig('seat', 'status', name).get('origin') != 'launched':
                reason = '외부 세션 · OpenRig 관리 세션으로 복구 필요'
            elif not live_codex_identity(row, None):
                reason = '현재 대화와 저장 ID 연결 미확인'
            else:
                reason = ''
        except (OSError, ValueError, subprocess.SubprocessError, localrig.Notice):
            reason = '좌석 조회 실패'
        if reason and issues is not None:
            issues.append(name+' · '+reason)
        failed += bool(reason)
        results.append(name+' · '+(reason or '대화 ID 일치'))
    return [f'대화 연결 {checked-failed}/{checked} · 확인 필요 {failed} · 중지 {skipped}',
            '읽기 전용 · 재실행 및 큐 변경 없음'] + results


def session_rows():
    localrig.local_only()
    return sorted((r for r in roster(None).values()
                   if r.get('runtime') == 'codex' and r.get('canonicalSessionName')
                   and not (r.get('sessionStatus') == 'exited' and r.get('intentionallyStopped'))),
                  key=lambda r: (r.get('sessionStatus') == 'running', r['canonicalSessionName']))


def session_identity(row, *, batch=False):
    # tmux redraws advance the sampling sequence even across identical idle prompts.
    stamp = ('seq', (row.get('activityState') or {}).get('seq'))
    hook = row.get('agentActivity') or {}
    event = tuple(hook.get(k) for k in ('generation','turnId','eventSeq','eventAt'))
    if (batch and hook.get('rawEvent') == 'Stop' and hook.get('evidenceSource') == 'runtime_hook'
            and hook.get('reason') != 'generation_mismatch' and all(event)):
        stamp = ('stop', *event)
    evidence = (row.get('identityVerdict') or {}).get('evidence') or {}
    return (row['rigId'], row['nodeId'], row['canonicalSessionName'], row.get('sessionStartedAt'),
            row.get('sessionStatus'), row.get('resumeToken'), evidence.get('registeredPane'),
            evidence.get('observedPid'), stamp)


def idle_tile(name):
    """Only an unattended OpenRig tile in Herdr may stay attached during batch stop."""
    clients = localrig.run('tmux','list-clients','-t','='+name,'-F',
                           '#{client_session} #{client_pid} #{client_activity}').splitlines()
    if not clients:
        return ()
    if len(clients) == 1:
        session, pid, stamp = clients[0].split()
        if session == name and pid.isdigit() and 0 < int(stamp) <= time.time()-900:
            parent = localrig.run('ps','-p',pid,'-o','ppid=').strip()
            owner, command = localrig.run('ps','-ww','-p',parent,'-o','ppid=,command=').split(None,1)
            args = command.split()
            if (os.path.basename(args[0]) == 'sh' and args[-3:-1] == ['openrig-tile',name]
                    and os.path.basename(args[-1]) == 'tmux'
                    and os.path.basename(localrig.run('ps','-p',owner,'-o','comm=').strip()) == 'herdr'):
                return (pid, stamp, parent, owner)
    raise localrig.Notice('터미널 접속 또는 최근 입력 감지')


def session_plan(selected, *, tile=None):
    """Check the exact local seat again, including jobs outside the dashboard filter."""
    localrig.local_only()
    name = selected['canonicalSessionName']
    key = selected['rigName'],selected['logicalId']
    row = roster(None).get(key)
    batch = tile is not None
    # A repaint can temporarily replace an idle Stop hook with a motion sample.
    # Never accept motion as idle. Wait for the exact original hook, then run all checks.
    if tile==() and selected.get('runtime')=='codex' and session_identity(selected,batch=True)[-1][0]=='stop':
        for _ in range(3):
            hook = (row or {}).get('agentActivity') or {}
            if (not row or session_identity(row,batch=True)[:-1]!=session_identity(selected,batch=True)[:-1]
                    or hook.get('reason')!='window_activity_motion'
                    or hook.get('evidenceSource')!='terminal_activity'):
                break
            time.sleep(1)
            row = roster(None).get(key)
    if (not row or not runtimes.adapter(row).supports('sleep')
            or row.get('runtime') != selected.get('runtime')
            or session_identity(row, batch=batch) != session_identity(selected, batch=batch)
            or not name or name.startswith('-') or os.getenv('OPENRIG_SESSION_NAME') == name):
        raise localrig.Notice('세션 변경 또는 현재 세션 · 목록을 갱신하세요')
    if (row.get('assignedWorkCount') != 0 or row.get('inProgressWorkCount') != 0
            or row.get('blockedWorkCount') != 0 or row.get('pendingWorkCount') != 0
            or row.get('hasAssignedWork') is not False or row.get('heldReason')
            or row.get('arbitratedNeedsInput') or any(
                name in (q.get('sourceSession'),q.get('destinationSession')) for q in localrig.queue())):
        raise localrig.Notice('연결된 작업 또는 보류 항목이 있어 보호합니다')
    status = localrig.rig('seat','status',name)
    guard = status.get('typingGuard') or {}
    if (status.get('origin') != 'launched' or (status.get('nativeInput') or {}).get('unresolved') != []
            or guard.get('pending') is not False or guard.get('heldCount') != 0
            or localrig.rig('seat','held-messages',name).get('total') != 0):
        raise localrig.Notice('관리 세션 신원, 입력 또는 보류 메시지를 확인하세요')
    if runtimes.family(row) == 'agy':
        if tile or row.get('sessionStatus') != 'running' or row.get('startupStatus') != 'ready':
            raise localrig.Notice('AGY 실행 상태 또는 연결된 터미널 확인 필요')
        activity = row.get('activityState') or {}
        redraw = activity.get('decidedBy') == 'window-sampling' and activity.get('activity') == 'working'
        if row.get('needsAttention') or (row.get('terminalActive') and not redraw) or row.get('intentionallyStopped'):
            raise localrig.Notice('AGY 입력 또는 실행 상태 확인 필요')
        if not runtime_agy.same_conversation(selected, row):
            raise localrig.Notice('AGY 대화 변경')
        runtime_agy.proof(row, 'prepare', idle_bridge())
        return 'stop'
    # The native clean operation also probes all historical bindings before writing.
    try:
        sessions = localrig.run('tmux','list-sessions','-F','#{session_name}').splitlines()
    except subprocess.CalledProcessError:
        # After a reboot tmux may have no server. Only offer native clean for
        # an already non-running seat; OpenRig independently checks liveness.
        if row.get('sessionStatus') in ('exited','lost','detached'):
            return 'clean'
        raise localrig.Notice('tmux 조회 실패 · 실행 중인 좌석 보호')
    if name not in sessions:
        if row.get('sessionStatus') not in ('exited','lost','detached','running'):
            raise localrig.Notice('세션 상태 미확인 · 정리 보류')
        return 'clean'
    activity = row.get('activityState') or {}
    if (row.get('sessionStatus') != 'running' or row.get('startupStatus') != 'ready'
            or row.get('needsAttention') is not False or row.get('terminalActive') is not False
            or row.get('intentionallyStopped') is not False or activity.get('backgroundWork')
            or activity.get('activity') != 'idle-at-prompt' or (activity.get('needsInput') or {}).get('count') != 0
            or (row.get('agentActivity') or {}).get('state') not in ('idle','unknown')
            or (row.get('identityVerdict') or {}).get('verdict') != 'verified'):
        raise localrig.Notice('실행 중이거나 유휴 상태 미확인 · 종료 보류')
    panes = localrig.run('tmux','list-panes','-s','-t','='+name,'-F',
                         '#{session_attached} #{pane_in_mode} #{pane_dead}').splitlines()
    if panes != (['1 0 0'] if tile else ['0 0 0']):
        raise localrig.Notice('터미널 연결 또는 여러 창 감지 · 종료 보류')
    if not live_codex_identity(row,None):
        raise localrig.Notice('현재 대화와 저장 ID 연결 미확인 · 종료 보류')
    screen = localrig.run('tmux','capture-pane','-pt','='+name+':')
    prompts = [line.strip() for line in screen.splitlines() if line.lstrip().startswith('›')]
    if (not prompts or prompts[-1] not in ('›','› Ask Codex to do anything')
            or 'esc to interrupt' in screen.lower() or 'background terminal' in screen.lower()):
        raise localrig.Notice('빈 입력창 확인 실패 · 종료 보류')
    if tile is not None and idle_tile(name) != tile:
        raise localrig.Notice('터미널 연결 변경 · 종료 보류')
    return 'stop'



def demand_root():
    return localrig.HOME/'.local/share/openrig/on-demand'


def sleep_labels(rows, on_wait=None):
    """Use the manager's registration, never the stop flag alone, as wake evidence."""
    import hashlib
    stopped = [r for r in rows if r.get('sessionStatus') == 'exited' and r.get('intentionallyStopped')]
    if not stopped:
        return {}
    labels = {}
    try:
        root = demand_root()
        bridge = idle_bridge()
        if not (root/'manager.py').is_file():
            if not bridge:
                return {r['canonicalSessionName']:'수동 중지' for r in stopped}
            reply = json.loads(localrig.run(str(bridge),'status',timeout=5,on_wait=on_wait))
            for r in stopped:
                name = r['canonicalSessionName']
                item = reply.get(name) if isinstance(reply,dict) else None
                if (isinstance(item,dict) and item.get('rigId') == r['rigId']
                        and item.get('managed') in (True,False)):
                    labels[name] = '휴면' if item['managed'] else '수동 중지'
            return labels
        full = None
        if any('nodeId' not in r or 'resumeToken' not in r for r in stopped):
            full = {r['canonicalSessionName']:r for r in
                    localrig.rig('ps','--nodes','-A','--full',on_wait=on_wait)}
    except (localrig.Notice, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return {}
    for seat in stopped:
        name = seat['canonicalSessionName']
        if not name or '/' in name:
            continue
        try:
            r = full[name] if full is not None else seat
            if (r['rigId'] != seat['rigId'] or r['sessionStatus'] != 'exited'
                    or not r['intentionallyStopped'] or r.get('heldReason')):
                continue
            path = root/(name+'.json')
            if path.is_symlink():
                continue
            try:
                record = json.loads(path.read_text())
            except FileNotFoundError:
                labels[name] = '수동 중지'
                continue
            if record['phase'] in ('cancelled','awake','armed'):
                labels[name] = '수동 중지'
            elif record['phase'] == 'stopped' and all(record.get(k) for k in ('snapshot','item','since')):
                identity = [r['rigId'],r['nodeId'],r['logicalId'],r['cwd'],
                            hashlib.sha256(r['resumeToken'].encode()).hexdigest()]
                if identity == record['id']:
                    labels[name] = '휴면'
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return labels


def seat_state(row, labels):
    if row.get('needsAttention'):
        return '확인 필요',4
    if row['sessionStatus'] != 'running':
        if row['sessionStatus'] != 'exited' or not row.get('intentionallyStopped'):
            return '오프라인',4
        label = labels.get(row.get('canonicalSessionName'),'확인 필요')
        return label,3 if label == '휴면' else 4
    if row['startupStatus'] != 'ready':
        return '시작 중',4
    activity = row.get('activity') or (row.get('activityState') or {}).get('display')
    if activity == 'working' or row.get('inProgressWorkCount'):
        return '작업 중',1
    if activity == 'idle':
        return '대기',2
    return '확인 중',4


_motion = {}

def display_states(rows, jobs=(), on_wait=None):
    # Debounce only ambiguous Codex samples. Never feed display labels into stop checks.
    now = time.monotonic()
    linked = {q[field] for q in jobs for field in ('sourceSession','destinationSession')}
    pending = {}
    labels = sleep_labels(rows,on_wait)
    for r in rows:
        label = seat_state(r,labels)
        name = r.get('canonicalSessionName')
        if (label[0] == '작업 중' and r.get('runtime') == 'codex' and name and name not in linked
                and r.get('hasAssignedWork') is False and r.get('assignedWorkCount') == 0
                and r.get('pendingWorkCount') == 0 and (r.get('agentActivity') or {}).get('state') in ('unknown','running')):
            key = (r['rigId'], name)
            pending[key] = _motion.get(key, now)
            if now - pending[key] < 4:
                label = ('확인 중', 3)
        if (label[0] == '작업 중' and runtimes.family(r) == 'agy' and name and name not in linked
                and r.get('hasAssignedWork') is False and r.get('assignedWorkCount') == 0
                and r.get('pendingWorkCount') == 0 and not r.get('inProgressWorkCount')
                and not r.get('arbitratedNeedsInput') and not r.get('heldReason')):
            try:
                screen = localrig.run('tmux','capture-pane','-pt','='+name+':',on_wait=on_wait,timeout=3)
                if runtime_agy.empty_prompt(screen):
                    label = ('대기',2)
            except (OSError,subprocess.SubprocessError,localrig.Notice):
                pass
        r['_display'] = label
    _motion.clear()
    _motion.update(pending)


def demand_identity(row):
    import hashlib
    if not runtimes.adapter(row).restorable(row):
        raise localrig.Notice('대화 복원 정보 미확인')
    return [row['rigId'], row['nodeId'], row['logicalId'], row['cwd'],
            hashlib.sha256(row['resumeToken'].encode()).hexdigest()]


def demand_record(row):
    name = row['canonicalSessionName']
    team = row['rigName']
    from mac_idle import is_worker_name
    if not is_worker_name(name) or name.split('@')[1] != team:
        raise localrig.Notice('자동 호출 대상이 아닌 좌석')
    path = demand_root()/(name+'.json')
    if not path.is_file() or path.is_symlink():
        raise localrig.Notice('기존 자동 호출 등록 없음')
    state = json.loads(path.read_text())
    if (state.get('phase') not in ('armed','awake','cancelled','stopped')
            or state.get('id') != demand_identity(row) or not state.get('item')):
        raise localrig.Notice('자동 호출 기록 또는 대화 변경')
    return path, state


def idle_bridge():
    return trusted_executable(localrig.CONFIG/'idle-bridge')


def bridge_worker(row, tile, bridge):
    """The host validates its own session generation and records the stop receipt."""
    name = row['canonicalSessionName']
    localrig.local_only()
    if idle_bridge() != bridge or session_plan(row, tile=tile) != 'stop':
        raise localrig.Notice('자동 호출 연동 또는 좌석 상태 변경')
    args = (name,row['rigId'],row['nodeId'],demand_identity(row)[-1])
    ticket = localrig.run(str(bridge),'prepare',*args).strip()
    if len(ticket) != 64 or any(c not in '0123456789abcdef' for c in ticket):
        raise localrig.Notice('자동 호출 사전 검증 실패')
    end_session(row,'stop',tile=tile,reason='OpenRig Dashboard batch sleep '+ticket)
    if idle_bridge() != bridge or localrig.run(str(bridge),'register',*args,ticket).strip() != 'registered':
        raise localrig.Notice('종료 후 자동 호출 등록 미확인')
    return name+' · 휴면 및 자동 호출 등록 완료'


def sleep_worker(row, tile):
    """Caller holds manager.lock. Only publish stopped after verified native stop."""
    import re
    import tempfile
    path, state = demand_record(row)
    localrig.local_only()
    team, name = row['rigName'], row['canonicalSessionName']
    if session_plan(row, tile=tile) != 'stop':
        raise localrig.Notice('휴면 전 상태 변경')
    agy = runtimes.family(row) == 'agy'
    if agy:
        stamp = runtime_agy.proof(row, 'prepare')
    created = localrig.run(localrig.RIG,'snapshot',team)
    match = re.search(r'^Snapshot created: ([A-Z0-9]{26})$',created,re.M)
    if not match:
        raise localrig.Notice('복원 스냅샷 저장 실패')
    sid = match[1]
    plan = localrig.rig('launch',team,row['logicalId'],'--snapshot-id',sid,'--plan')
    if (not plan['ok'] or not plan['planOnly'] or plan['snapshotSelection']['snapshotId'] != sid
            or [t['nodeId'] for t in plan['targetNodes']] != [row['nodeId']]
            or plan['nonTargetEffects']['mode'] != 'unchanged' or plan['nonTargetEffects']['affected']):
        raise localrig.Notice('개별 복원 계획 미확인')
    record = dict(phase='stopped',id=state['id'],snapshot=sid,item=state['item'],
                  since=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z'))
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as tmp:
        json.dump(record,tmp,indent=2)
    try:
        if agy and runtime_agy.proof(row, 'prepare') != stamp:
            raise localrig.Notice('AGY 활동 변경 · 종료 보류')
        end_session(row,'stop',tile=tile)
        current = roster(None).get((team,row['logicalId']))
        if (not current or current['sessionStatus'] != 'exited' or not current['intentionallyStopped']
                or current['needsAttention'] or current.get('heldReason')
                or demand_identity(current) != state['id']):
            raise localrig.Notice('종료 후 자동 호출 등록 보류 · 상태 확인 필요')
        os.replace(tmp.name,path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    return name+' · 휴면 및 자동 호출 등록 완료'


def end_session(row, action, *, tile=None, reason=None):
    if action not in ('clean','stop') or session_plan(row, tile=tile) != action:
        raise localrig.Notice('상태 변경 · 종료하지 않았습니다')
    name = row['canonicalSessionName']
    localrig.local_only()
    try:
        result = localrig.rig('seat',action,name,'--reason',reason or 'Herdr operator confirmed session '+action)
        if result.get('ok') is not True:
            raise localrig.Notice('OpenRig가 처리를 거부했습니다 · 목록을 갱신하세요')
        current = roster(None).get((row['rigName'],row['logicalId']))
        if (not current or current.get('nodeId') != row['nodeId']
                or current.get('sessionStatus') not in ('exited','lost','detached')
                or (action == 'stop' and current.get('intentionallyStopped') is not True)):
            raise localrig.Notice('종료 상태 미확인 · 다시 실행하기 전에 목록을 갱신하세요')
    except subprocess.CalledProcessError as exc:
        try:
            code = json.loads(exc.stdout or '{}').get('code')
        except (ValueError, AttributeError):
            code = None
        if code == 'nothing_to_clean':
            return name+' · 정리할 연결 기록 없음'
        raise localrig.Notice('종료 결과 미확인 · 목록을 갱신하세요') from exc
    return name+(' · 끊긴 연결 정리 완료' if action == 'clean' else ' · 종료 확인')
