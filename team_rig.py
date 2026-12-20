"""Local OpenRig lifecycle for dashboard-owned, generation-bound rigs."""
import contextlib
import fcntl
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import localrig
import recovery


PODS = {'master': 'orch', 'lead': 'orch', 'build': 'dev', 'qa': 'dev', 'review': 'dev'}


def require(condition, message):
    if not condition:
        raise localrig.Notice(message)


def write_json(path, obj):
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def check_children(pid):
    """Keep task subprocesses alive, including those below a runtime helper."""
    require(type(pid) is int and pid > 0, '좌석 프로세스 확인 필요')
    processes = {}
    pids = set()
    for line in localrig.run('ps', '-axo', 'pid=,ppid=,args=').splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3:
            continue
        child, parent = map(int, fields[:2])
        pids.add(child)
        processes.setdefault(parent, []).append((child, fields[2]))
    require(pid in pids, '좌석 프로세스 변경')
    pending = [pid]
    while pending:
        for child, command in processes.get(pending.pop(), []):
            helpers = (
                r'.*/node_repl(?: --[^ ]+)*',
                r'.*/SkyComputerUseClient computer-history mcp(?: --[^ ]+)*',
                r'.*/codex-code-mode-host(?: .*)?',
                r'(?:.*/)?node [^ ]*/rea mcp',
                r'npm exec @(?:upstash/context7-mcp@latest|modelcontextprotocol/server-sequential-thinking) ?',
                r'(?:.*/)?node [^ ]*/(?:context7-mcp|mcp-server-sequential-thinking)',
            )
            require(any(re.fullmatch(pattern, command) for pattern in helpers),
                    '실행 중인 자식 프로세스 보호')
            pending.append(child)


class Rig:
    def __init__(self, root, unattended=None):
        self.root = Path(root).resolve()
        self.progress_rows = {}
        self.unattended = unattended
        if unattended is None:
            owner = self.root/'team-master'/'owner.json'
            self.unattended = owner.is_file() and self._state('team-master').get('unattended') is True

    def _dir(self, name):
        require(re.fullmatch(r'team-(?:master|[0-9a-f]{16})', name), '관리 팀 이름 오류')
        return self.root / name

    @contextlib.contextmanager
    def _lock(self, name):
        path = self._dir(name)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (path / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield path

    def address(self, name, role):
        self._dir(name)
        return PODS[role] + '-' + role + '@' + name

    def prepare(self, name, cwd, profiles, instructions):
        cwd = Path(cwd).resolve(strict=True)
        require(cwd.is_dir() and set(profiles) == set(instructions), '팀 작업 경로 또는 역할 오류')
        roles = set(profiles)
        require(roles == {'master'} if name == 'team-master' else
                'lead' in roles and roles <= {'lead', 'build', 'review', 'qa'}, '팀 역할 오류')
        import team_seats
        agy,pin = team_seats.preflight(self.root,self.unattended,profiles)
        pods = {}
        files = {}
        for role,profile in sorted(profiles.items()):
            member = team_seats.member(name,role,profile,cwd,instructions[role],self.unattended,files)
            pods.setdefault(PODS[role], []).append(member)
        files['rig.yaml'] = json.dumps({'version': '0.2', 'name': name, 'pods': [
            {'id': pod, 'label': pod, 'members': members, 'edges': []}
            for pod, members in pods.items()], 'edges': [
                {'kind': 'delegates_to', 'from': 'orch.lead', 'to': 'dev.' + role}
                for role in sorted(roles - {'master', 'lead'})]})
        with self._lock(name) as path:
            if (path/'owner.json').exists():
                require(self._state(name).get('agy',{})==agy,'AGY 프로필 변경 · 기존 좌석 유지')
                require(self._state(name).get('requested_version')==pin,'팀 런타임 지정 변경')
                require(bool(self._state(name).get('unattended')) == self.unattended,
                        '기존 팀의 승인 정책을 변경할 수 없습니다')
            for leaf, content in files.items():
                dest = path / leaf
                if dest.exists():
                    require(dest.read_text() == content, '기존 팀 정의와 충돌')
                else:
                    require(not (path / 'owner.json').exists(), '기존 팀 정의 누락')
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(content)
            if not (path / 'owner.json').exists():
                write_json(path / 'owner.json', dict(operation=str(uuid.uuid4()), cwd=str(cwd),
                                                     roles=sorted(roles), agy=agy, requested_version=pin, launched=[], unattended=self.unattended))
        return path / 'rig.yaml'

    def _state(self, name):
        return json.loads((self._dir(name) / 'owner.json').read_text())

    def _inventory(self, name, state):
        localrig.local_only()
        rigs = [r for r in localrig.rig('ps', '--include-archived') if r['rigName'] == name]
        if not rigs:
            require(not state.get('rigId'), '기존 팀 기록 누락')
            return None, {}
        require(len(rigs) == 1 and rigs[0]['rigId'] == state.get('rigId') and
                rigs[0]['isArchived'] is False, '팀 소유권 확인 실패')
        rows = localrig.rig('ps', '--nodes', '--full', '--rig', name)
        require(len(rows) == len(state['roles']) and
                {r['nodeId'] for r in rows} == set(state['nodes']), '좌석 세대 불일치')
        by_role = {}
        for role in state['roles']:
            matches = [r for r in rows if r['logicalId'] == PODS[role] + '.' + role]
            require(len(matches) == 1, '좌석 역할 불일치')
            row = matches[0]
            virgin = (row['canonicalSessionName'] is None and row['sessionStatus'] is None
                      and role not in state['launched'] and not row.get('intentionallyStopped'))
            managed = role in state.get('agy',{})
            cwd = str(self._dir(name)/('agy-'+role)) if managed else state['cwd']
            require((virgin or row['canonicalSessionName'] == self.address(name, role)) and
                    row['rigId'] == state['rigId'] and row['cwd'] == cwd and
                    row['runtime'] == ('agy-managed' if managed else 'codex'), '좌석 소유권 또는 경로 불일치')
            by_role[role] = row
        return rigs[0], by_role

    def status(self, name):
        self.progress_rows.pop(name, None)
        try:
            state = self._state(name) if (self._dir(name) / 'owner.json').exists() else {}
            rig, rows = self._inventory(name, state)
            if not rig:
                return 'absent'
            self.progress_rows[name] = rows
            leader = (rows['build'] if 'build' in state['launched'] and 'lead' not in state['launched']
                      else rows.get('lead') or rows['master'])
            if not state['launched'] and leader['sessionStatus'] is None:
                return 'materialized'
            if rig['lifecycleState'] == 'stopped' or leader.get('intentionallyStopped'):
                return 'stopped'
            if leader['sessionStatus'] == 'running' and leader['startupStatus'] == 'ready':
                if leader.get('runtime')=='agy-managed':
                    import team_agy
                    team_agy.verify(leader,state['agy'][leader['logicalId'].split('.')[-1]])
                    return 'ready'
                return 'ready' if leader['identityVerdict']['verdict'] == 'verified' else 'unsafe'
            return 'starting'
        except (localrig.Notice, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
            return 'unsafe'

    def pending_import(self, name):
        state = self._state(name)
        return bool(state.get('materializing') and not state.get('rigId'))

    def plan(self, name):
        state = self._state(name)
        rig, _ = self._inventory(name, state)
        require(not rig, '기존 팀 새 실행 차단')
        result = localrig.rig('up', str(self._dir(name) / 'rig.yaml'), '--plan')
        require(result.get('status') == 'planned', '팀 계획 확인 실패')
        return result

    def check_runtime(self, state):
        import runtime_compat
        if state.get('agy'):
            import team_agy
            team_agy.check_preset()
            for profile in state['agy'].values():
                team_agy.binary(profile)
            if set(state['agy'])==set(state['roles']):
                return None
        pin = state.get('runtime_version') or state.get('requested_version')
        if self.unattended or pin or runtime_compat.managed():
            return runtime_compat.launch_version(pin)

    def reconcile_master(self, actual):
        import runtime_compat
        with self._lock('team-master') as path:
            state = self._state('team-master')
            require(not state.get('requested_version') or state['requested_version']==actual,
                    'Master 지정 버전 불일치')
            state['runtime_version'] = runtime_compat.launch_version(actual)
            write_json(path/'owner.json',state)

    def start(self, name, *, solo=False):
        with self._lock(name) as path:
            state = self._state(name)
            version = self.check_runtime(state)
            if version:
                state['runtime_version'] = version
                write_json(path / 'owner.json',state)
            if not state.get('rigId'):
                if not state.get('materializing'):
                    self.plan(name)
                    state['materializing'] = True
                    write_json(path / 'owner.json', state)
                localrig.local_only()
                receipt = localrig.rig('import', str(path / 'rig.yaml'), '--rig-root', str(path),
                                       '--materialize-only', '--operation-id', state['operation'])
                op = receipt['operation']
                require(op['operationId'] == state['operation'] and op['rigId'] and
                        len(op['nodeIds']) == len(state['roles']), '팀 생성 영수증 오류')
                state.update(rigId=op['rigId'], nodes=op['nodeIds'])
                write_json(path / 'owner.json', state)
        role = 'master' if name=='team-master' else 'build' if solo else 'lead'
        return self.start_member(name,role)

    def runtime_lock(self, state):
        if self.unattended or state.get('runtime_version') or state.get('requested_version'):
            import versions
            return versions.lock(versions.ROOT)
        return contextlib.nullcontext()

    def start_member(self, name, role):
        with self._lock(name) as path, self.runtime_lock(self._state(name)):
            state = self._state(name)
            rig, rows = self._inventory(name, state)
            require(rig and role in rows and (not state['launched'] or rig['lifecycleState'] != 'stopped'),
                    '중지된 팀 보호')
            row = rows[role]
            require(not row.get('intentionallyStopped'), '수동 중지 좌석 보호')
            if row['sessionStatus'] == 'running':
                return
            require(role not in state['launched'], '기존 좌석의 대화 복원 확인 필요')
            self.check_runtime(state)
            state['launched'].append(role)
            write_json(path / 'owner.json', state)
            result = localrig.rig('launch', state['rigId'], row['logicalId'])
            require(result.get('ok') is True, '좌석 실행 미확인')
            return result

    def restore(self, name):
        with self._lock(name) as path, self.runtime_lock(self._state(name)):
            state = self._state(name)
            rig, rows = self._inventory(name, state)
            require(rig and state.get('snapshot'), '팀 복원 기록 확인 필요')
            if not state.get('restore_attempt'):
                require(rig['lifecycleState'] == 'stopped' and
                        all(r['sessionStatus'] != 'running' for r in rows.values()), '팀 복원 조건 미충족')
                self.check_runtime(state)
                result = localrig.run(localrig.RIG, 'restore', state['snapshot'], '--rig', state['rigId'])
                match = re.search(r'^Restore attempt id: ([a-zA-Z0-9_-]+)$', result, re.M)
                require(match, '복원 시도 ID 미확인')
                state.update(restore_attempt=match[1], stop_intent=False)
                write_json(path / 'owner.json', state)
            receipt = self._receipt(state)
            require(receipt['snapshotSelection']['snapshotId'] == state['snapshot']
                    and receipt.get('rigId') == state['rigId']
                    and receipt.get('currentIntendedSetVerdict') == 'fully_restored',
                    '팀 대화 복원 미확인 · 시도 ' + state['restore_attempt'])
            _, current = self._inventory(name, state)
            import team_agy
            require(all(r['sessionStatus']=='running' and r['startupStatus']=='ready'
                        and (team_agy.verify(r,state['agy'][role]) if role in state.get('agy',{}) else
                             (r.get('identityVerdict') or {}).get('verdict')=='verified')
                        for role,r in current.items() if role in state.get('intended',state['launched'])),
                    '복원 좌석 확인 필요')
            state['last_restore'] = state.pop('restore_attempt')
            write_json(path / 'owner.json', state)
            return receipt

    @staticmethod
    def _receipt(state):
        # OpenRig reports a pending restore as exit 1 until the final event.
        # Poll the saved attempt only. Never relaunch on a read timeout.
        attempt = state['restore_attempt']
        deadline = time.monotonic() + 240
        while True:
            localrig.local_only()
            result = subprocess.run([localrig.RIG, 'restore', 'status', attempt,
                                     '--rig', state['rigId'], '--json'],
                                    stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, timeout=15)
            if result.returncode == 0:
                return json.loads(result.stdout)
            require(result.returncode == 1 and
                    (result.stderr + result.stdout).strip() ==
                    f'Restore attempt {attempt} has no terminal completion event',
                    '복원 상태 조회 실패 · 시도 ' + attempt)
            require(time.monotonic() < deadline, '복원 대기 시간 초과 · 시도 ' + attempt)
            time.sleep(2)

    @staticmethod
    def _intentional_partial(rig, rows, state):
        # OpenRig reports degraded even when only the requested subset was launched.
        launched = set(state['launched'])
        if not (state.get('unattended') is True and rig.get('lifecycleState') == 'degraded'
                and rig.get('status') == 'partial' and launched and launched < set(rows)
                and rig.get('runningCount') == len(launched) and rig.get('attentionCount') == 0):
            return False
        for role, row in rows.items():
            if row.get('intentionallyStopped') is not False:
                return False
            if role in launched:
                if (row.get('lifecycleState') != 'running' or row['sessionStatus'] != 'running'
                        or row.get('startupStatus') != 'ready'):
                    return False
            elif (row.get('lifecycleState') != 'detached' or row['sessionStatus'] is not None
                  or row['canonicalSessionName'] is not None or row.get('startupStatus') is not None):
                return False
        return True

    def devices_idle(self, name):
        """Check work ownership without detaching an idle Herdr viewer."""
        state = self._state(name)
        group, rows = self._inventory(name,state)
        if (not group or group['lifecycleState']!='running' or state.get('stop_intent')
                or state.get('restore_attempt') or set(rows)!={'lead','build','review','qa'}):
            return False
        seats = {self.address(name,role) for role in rows}
        if any(seats.intersection((q.get('sourceSession'),q.get('destinationSession')))
               for q in localrig.queue()):
            return False
        for row in rows.values():
            activity = row.get('activityState') or {}
            identity = row.get('identityVerdict') or {}
            if (row.get('runtime')!='codex' or row.get('sessionStatus')!='running'
                    or row.get('startupStatus')!='ready' or identity.get('verdict')!='verified'
                    or row.get('needsAttention') is not False or row.get('terminalActive') is not False
                    or activity.get('activity')!='idle-at-prompt' or activity.get('backgroundWork')
                    or (activity.get('needsInput') or {}).get('count')!=0
                    or any(row.get(k)!=0 for k in ('assignedWorkCount','inProgressWorkCount',
                                                   'pendingWorkCount','blockedWorkCount'))):
                return False
            check_children(identity['evidence']['observedPid'])
        return True

    def _safe_stop(self, name, state):
        rig, rows = self._inventory(name, state)
        require(rig and (rig['lifecycleState'] == 'running' or self._intentional_partial(rig, rows, state)),
                '실행 중인 관리 팀 확인 필요')
        if state.get('unattended') is True and any(
                (r.get('agentActivity') or {}).get('reason')=='window_activity_motion'
                for r in rows.values() if r.get('runtime')=='codex'):
            # Start only after a fresh, stable sample. Never authorize a stop from motion.
            time.sleep(3)
            rig, rows = self._inventory(name,state)
            require(rig and (rig['lifecycleState']=='running' or self._intentional_partial(rig,rows,state)),
                    '팀 상태 변경 · 다음 주기에 종료 재확인')
            require(not any((r.get('agentActivity') or {}).get('reason')=='window_activity_motion'
                            for r in rows.values() if r.get('runtime')=='codex'),
                    '터미널 활동 감지 · 다음 주기에 종료 재확인')
        addresses = {self.address(name, role) for role in rows}
        require(all(not addresses.intersection((q.get('sourceSession'), q.get('destinationSession')))
                    for q in localrig.queue()), '연결된 작업 보호')
        for role, row in rows.items():
            if row['sessionStatus'] == 'running':
                if role in state.get('agy',{}):
                    import team_agy
                    team_agy.verify(row,state['agy'][role],idle=True)
                    continue
                # Detached unattended Codex seats may redraw after the same verified Stop event.
                # An empty tile still requires zero clients and rechecks attachment after probing.
                detached = state.get('unattended') is True and row.get('runtime')=='codex'
                require(recovery.session_plan(row,tile=() if detached else None)=='stop','사용 중인 좌석 보호')
                pid = row['identityVerdict']['evidence']['observedPid']
                check_children(pid)
            else:
                require(role not in state['launched'] or row.get('intentionallyStopped') is True,
                        '종료 상태 미확인')
        return rows

    def stop(self, name):
        with self._lock(name) as path:
            state = self._state(name)
            if state.get('stop_intent') and self.status(name) == 'stopped':
                rig, rows = self._inventory(name, state)
                if rig['lifecycleState'] == 'stopped' and all(r['sessionStatus'] != 'running' for r in rows.values()):
                    return state['snapshot']
            rows = self._safe_stop(name, state)
            intended = ','.join(row['logicalId'] for row in rows.values() if row['sessionStatus'] == 'running')
            require(intended, '실행 중인 좌석 없음')
            result = localrig.run(localrig.RIG, 'snapshot', state['rigId'], '--intended-seats', intended)
            match = re.search(r'^Snapshot created: ([A-Z0-9]{26})$', result, re.M)
            require(match, '스냅샷 생성 확인 실패')
            sid = match[1]
            listing = localrig.run(localrig.RIG, 'snapshot', 'list', state['rigId'])
            require(re.search(r'^' + re.escape(sid) + r'\s+manual\s+complete\s', listing, re.M),
                    '스냅샷 완료 미확인')
            for row in rows.values():
                if row['sessionStatus'] != 'running':
                    continue
                p = localrig.rig('launch', state['rigId'], row['logicalId'], '--snapshot-id', sid, '--plan')
                require(p['ok'] and p['planOnly'] and p['snapshotSelection']['snapshotId'] == sid and
                        [n['nodeId'] for n in p['targetNodes']] == [row['nodeId']] and
                        p['nonTargetEffects']['mode'] == 'unchanged' and not p['nonTargetEffects']['affected'],
                        '스냅샷 복원 계획 오류')
            fresh = self._safe_stop(name, state)
            fields = ('nodeId', 'sessionStatus', 'sessionStartedAt', 'resumeToken')
            require(all(all(fresh[k].get(f) == r.get(f) for f in fields) for k, r in rows.items()),
                    '스냅샷 이후 좌석 상태 변경')
            if state.get('unattended') is True:
                for role,row in rows.items():
                    if row['sessionStatus']=='running' and row.get('runtime')=='codex':
                        require(recovery.session_identity(row,batch=True)==
                                recovery.session_identity(fresh[role],batch=True),'스냅샷 이후 작업 변경')
            state.pop('restore_attempt', None)
            state.update(snapshot=sid, stop_intent=True,
                         intended=[role for role,row in rows.items() if row['sessionStatus']=='running'])
            write_json(path / 'owner.json', state)
            localrig.rig('down', state['rigId'])
            rig, rows = self._inventory(name, state)
            require(rig['lifecycleState'] == 'stopped' and
                    all(r['sessionStatus'] != 'running' for r in rows.values()), '팀 종료 미확인')
            return sid
