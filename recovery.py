"""Operator-triggered recovery on the local host."""
import os
import platform
import stat
import subprocess

import localrig


def unit_state(unit, cancel):
    text = localrig.run('systemctl', '--user', 'show', unit, '-p', 'LoadState',
                        '-p', 'ActiveState', on_wait=cancel)
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


def start_unit(unit, cancel):
    cancel()
    localrig.run('systemctl', '--user', 'start', unit, timeout=390, on_wait=cancel)


def adapter_path():
    path = localrig.CONFIG / 'recover'
    if not os.path.lexists(path):
        return None
    for entry in (path.parent, path):
        info = entry.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or entry.is_symlink():
            raise localrig.Notice('복구 어댑터의 소유권과 쓰기 권한을 확인하세요')
    if not stat.S_ISREG(info.st_mode) or not os.access(path, os.X_OK):
        raise localrig.Notice('복구 어댑터 실행 권한을 확인하세요')
    return path


def roster(cancel):
    rows = localrig.rig('ps', '--nodes', '-A', '--full', on_wait=cancel)
    result = {(row['rigName'], row['logicalId']): row for row in rows}
    if len(result) != len(rows):
        raise localrig.Notice('좌석 이름이 중복되어 복구를 보류했습니다')
    return result


def eligible(row):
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
    result = localrig.rig(*args, '--snapshot-id', sid, on_wait=cancel)
    if result.get('ok') and restored(row, roster(cancel)[key]):
        return '기존 세션 복구 확인'
    return '복구 결과 확인 필요'


def recover(progress, cancel):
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
    if system == 'Darwin' and hook:
        localrig.local_only(on_wait=poll)
        if adapter_path() != hook:
            raise localrig.Notice('복구 어댑터가 변경되었습니다')
        progress('로컬 좌석 연결 확인 중')
        lines.extend(localrig.run(str(hook),'after',on_wait=poll,timeout=600).splitlines())
    status = localrig.rig('status', on_wait=poll)
    ready = (status.get('kernel') or {}).get('state') == 'ready'
    lines.append('커널 준비 완료' if ready else '커널 상태 확인 필요')
    return lines
