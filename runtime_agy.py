"""AGY continuity checks delegated to the native on-demand service adapters."""
import hashlib
import platform
import re
import subprocess
import time

import localrig
from localrig import Notice
from runtime_base import Runtime


RUNTIMES = {name: Runtime('agy', 'AGY', 'community:' + name,
                          frozenset({'inspect', 'wake', 'sleep', 'batch', 'continuity'}))
            for name in ('agy-plain', 'antigravity')}


def empty_prompt(screen):
    lines = screen.rstrip().splitlines()
    if len(lines) < 4 or not lines[-1].startswith('? for shortcuts'):
        return False
    plain = lines[-3] == '>' and set(lines[-4]) == set(lines[-2]) == {'─'}
    auto = lines[-3] == '> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)'
    return (plain or auto) and not any(text in screen.lower() for text in (
        'esc to interrupt', 'esc to cancel', 'run this command?', 'press up to edit queued messages'))


def validate(row):
    runtime = RUNTIMES.get(row.get('runtime'))
    if not runtime or not runtime.restorable(row) or not re.fullmatch(
            r'[a-zA-Z0-9_-]+', row['resumeToken']):
        raise Notice('AGY 대화 복원 정보 미확인')
    if (row.get('nodeKind') != 'agent' or row.get('rigName') == 'kernel'
            or not row.get('canonicalSessionName') or not row.get('nodeId')):
        raise Notice('AGY 좌석 정보 미확인')


def proof(row, action, bridge=None):
    """Read-only saved/live/idle proof. Never substitute an idle label for a process check."""
    validate(row)
    name = row['canonicalSessionName']
    try:
        if row['runtime'] == 'agy-plain' and platform.system() == 'Darwin':
            import mac_idle
            identity = mac_idle.identity(row)
            if action == 'prepare':
                return mac_idle.manual_agy_guard(row)
            if action == 'live' and not mac_idle.agy_verified(row, name):
                raise Notice('AGY 실행 대화 불일치')
            if action not in ('saved', 'live'):
                raise Notice('AGY 검증 방식 미지원')
            return identity
        if row['runtime'] == 'antigravity' and platform.system() == 'Linux' and bridge:
            digest = hashlib.sha256(row['resumeToken'].encode()).hexdigest()
            value = localrig.run(str(bridge), action, name, row['rigId'], row['nodeId'], digest).strip()
            if action == 'prepare' and re.fullmatch('[0-9a-f]{64}', value):
                return value
            if action in ('live', 'saved') and value == action:
                return value
        raise Notice('AGY 연동 또는 검증 결과 미확인')
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError) as exc:
        raise Notice('AGY 대화·프로세스·입력 상태 검증 실패 · 작업 보류') from exc


def recoverable(row):
    return (row.get('sessionStatus') in ('exited','lost') and row.get('intentionallyStopped') is False
            and row.get('needsAttention') is False and not row.get('heldReason')
            and not row.get('arbitratedNeedsInput') and not row.get('terminalActive')
            and row.get('hasAssignedWork') is False and all(row.get(k) == 0 for k in (
                'assignedWorkCount','pendingWorkCount','blockedWorkCount','inProgressWorkCount')))


def check_repair(row):
    name = row['canonicalSessionName']
    if not recoverable(row) or any(name in (q.get('sourceSession'), q.get('destinationSession'),
                                         q.get('returnRoute'), q.get('handedOffTo')) for q in localrig.queue()):
        raise Notice('진행 중인 작업 또는 좌석 상태 확인 필요')
    status = localrig.rig('seat','status',name)
    typing = status.get('typingGuard') or {}
    if (status.get('origin') != 'launched' or (status.get('nativeInput') or {}).get('unresolved') != []
            or typing.get('pending') is not False or typing.get('heldCount') != 0
            or localrig.rig('seat','held-messages',name).get('total') != 0):
        raise Notice('입력·보류 메시지 또는 좌석 신원 미확인')


def wake(row, lookup, bridge, *, repair=False):
    localrig.local_only()
    if repair:
        check_repair(row)
    elif (row['sessionStatus'] != 'exited' or row.get('heldReason') or row.get('needsAttention')
            or not row.get('intentionallyStopped')):
        raise Notice('AGY 중지 상태 미확인 · 복구 메뉴에서 점검하세요')
    proof(row, 'saved', bridge)
    team, node = row['rigName'], row['logicalId']
    plan = localrig.rig('launch', team, node, '--plan')
    snapshot = (plan.get('snapshotSelection') or {}).get('snapshotId')
    if (not snapshot or plan.get('ok') is not True or plan.get('planOnly') is not True
            or [(t['nodeId'], t['logicalId']) for t in plan['targetNodes']] != [(row['nodeId'], node)]
            or plan['nonTargetEffects']['mode'] != 'unchanged' or plan['nonTargetEffects']['affected']):
        raise Notice('AGY 개별 복원 계획 미확인')
    current = lookup()
    if (not same_conversation(row, current) or current.get('sessionStatus') != row['sessionStatus']
            or current.get('intentionallyStopped') != row['intentionallyStopped']
            or current.get('needsAttention') or current.get('heldReason')):
        raise Notice('AGY 호출 전 좌석 상태 변경')
    if repair:
        check_repair(current)
    sessions = localrig.run('tmux', 'list-sessions', '-F', '#{session_name}').splitlines()
    if row['canonicalSessionName'] in sessions:
        raise Notice('AGY 터미널이 남아 있습니다 · 중복 호출 보류')
    localrig.local_only()
    # Pinning an automatic periodic snapshot disables its stopped-seat carry.
    localrig.run(localrig.RIG, 'launch', team, node)
    for delay in (0, 1, 2, 4, 8, 12, 15):
        time.sleep(delay)
        current = lookup()
        if not same_conversation(row, current):
            raise Notice('AGY 대화 변경 · 재호출하지 말고 확인하세요')
        if current.get('sessionStatus') == 'running' and current.get('startupStatus') == 'ready':
            proof(current, 'live', bridge)
            return 'AGY 호출 및 기존 대화 확인 완료'
    raise Notice('AGY 호출 결과 미확인 · R로 다시 확인하세요')


def same_conversation(before, after):
    return bool(after and all(before.get(k) == after.get(k) for k in (
        'rigId', 'nodeId', 'logicalId', 'canonicalSessionName', 'runtime', 'resumeType',
        'resumeToken', 'restorePolicy', 'cwd')))
