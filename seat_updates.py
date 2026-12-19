"""Local Codex update receipts. A deferred restart belongs to one live process."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time

import recovery
import localrig
import versions

TEAMS = Path.home()/'.local/state/openrig-dashboard/teams'
TTL = 24*3600


def directory():
    return versions.ROOT/'seat-updates'


def load():
    path = directory()/'state.json'
    if not path.exists():
        return {'pending': {}, 'events': []}
    return json.loads(path.read_text())


def save(data):
    directory().mkdir(mode=0o700, parents=True, exist_ok=True)
    versions.atomic_write(directory()/'state.json', json.dumps(data, ensure_ascii=False)+'\n', 0o600)


def binding(row):
    evidence = (row.get('identityVerdict') or {}).get('evidence') or {}
    values = [row.get(k) for k in ('rigId','nodeId','canonicalSessionName','sessionStartedAt','resumeToken')]
    values.append(evidence.get('observedPid'))
    if not all(values) or row.get('resumeType')!='codex_id' or row.get('runtime')!='codex':
        return None
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def master_blocker(target):
    owner = TEAMS/'rigs/team-master/owner.json'
    if not owner.exists():
        return 'Master 소유권 확인 필요' if (TEAMS/'enabled').is_file() else None
    try:
        return ledger_blocker(owner, target)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        return 'Master 작업 기록 확인 필요'


def ledger_blocker(owner, target):
    spec = json.loads(owner.read_text())
    if spec.get('requested_version') not in (None, target):
        return 'Master 지정 버전 불일치'
    path = TEAMS/'master/tasks.sqlite'
    if not path.is_file():
        return 'Master 작업 기록 확인 필요'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        if any(json.loads(row[0])['state'] not in ('archived','cancelled')
               for row in db.execute('SELECT data FROM tasks')):
            return 'Master 미완료 작업'
    return None


def record(data, seat, target, reason, row=None):
    pending = data['pending']
    old = pending.pop(seat, None)
    now = time.time()
    identity = binding(row) if row else None
    if identity and (TEAMS/'enabled').is_file():
        expiry = now + TTL
        if old and old['target']==target and old['binding']==identity:
            expiry = old['expires']
        pending[seat] = dict(target=target, binding=identity, expires=expiry, reason=reason)
        if old==pending[seat]:
            return True
        reason += ' · 유휴 시 재시도'
    data['events'] = (data['events']+[dict(at=now,seat=seat,target=target,reason=reason)])[-200:]
    save(data)
    return seat in pending


def cancel_pending():
    with versions.lock(directory()):
        data = load()
        for seat,entry in list(data['pending'].items()):
            record(data,seat,entry['target'],'사용자가 재시도 취소')


def lines():
    data = load()
    result = [f"자동 재시도 대기 {len(data['pending'])}개"]
    for seat,item in data['pending'].items():
        result.append(f"{seat} → {item['target']} · {item['reason']}")
    for entry in reversed(data['events'][-30:]):
        stamp = time.strftime('%m-%d %H:%M:%S', time.localtime(entry['at']))
        result.append(f"{stamp}  {entry['seat']}  {entry['target']} · {entry['reason']}")
    return result


def retry():
    if not (directory()/'state.json').exists() or not load()['pending']:
        return
    import fleet_codex as fleet
    import runtime_compat
    localrig.local_only()
    with versions.lock(directory()), versions.lock(versions.ROOT):
        data = load()
        active = versions.status(versions.ROOT)['active']
        for seat,item in list(data['pending'].items()):
            if item['target']!=active or time.time()>=item['expires']:
                record(data,seat,item['target'],'재시도 만료 또는 목표 변경')
        if not data['pending'] or not (TEAMS/'enabled').is_file():
            return
        try:
            runtime_compat.launch_version(active)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            for seat in list(data['pending']):
                record(data,seat,active,'런타임 검증 실패 · 재시도 취소')
            return
        fleet.migrate(fleet.output, lambda _:None, lambda:None, journal=data, automatic=True,
                      expected=active)


def automatic_blocker(row):
    name = row['canonicalSessionName']
    if row.get('assignedWorkCount') != 0 or (row.get('agentActivity') or {}).get('state') not in ('idle','unknown'):
        return '작업 또는 활동 상태 확인 필요'
    try:
        status = localrig.rig('seat','status',name)
        guard = status.get('typingGuard') or {}
        if (status.get('origin')!='launched' or (status.get('nativeInput') or {}).get('unresolved')!=[]
                or guard.get('heldCount')!=0 or guard.get('pending') is not False
                or localrig.rig('seat','held-messages',name).get('total')!=0):
            return '관리 세션 또는 입력 확인 필요'
        try:
            recovery.idle_tile(name)
        except localrig.Notice:
            return '터미널 연결 또는 최근 입력 감지'
    except (localrig.Notice, OSError, ValueError, subprocess.SubprocessError):
        return '관리 세션 조회 실패'
    return None
