"""Resolve local Codex Leads and check the selection hook without touching seats."""
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import lead_project
import localrig
from localrig import Notice
import project_hook
import project_inventory
import recovery
import versions

ERRORS = (Notice, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


@dataclass(frozen=True)
class Target:
    seat: str
    lead: Path
    profile: str
    binary: str
    rig_id: str
    node_id: str
    session: str
    started: str


def lead_key(selected, leaders):
    if selected in leaders:
        return selected
    options = [k for k in leaders if k[0] == selected[0]]
    if len(options) != 1:
        raise Notice('좌석 목록에서 연결할 Lead를 선택하세요')
    return options[0]


def resolve(key, expected, on_wait=None):
    localrig.local_only(on_wait)
    rows = recovery.roster(on_wait, all_local=True)
    row = rows.get(key)
    if (not row or key[0] == 'kernel' or row.get('nodeKind') == 'infrastructure'
            or not localrig.managed_nodes([row])
            or key not in localrig.discover(rows, localrig.load_roles())[1]
            or not row.get('rigId') or not row.get('nodeId')
            or not row.get('canonicalSessionName')
            or any(row.get(k) != expected.get(k) for k in ('rigId','canonicalSessionName','runtime'))):
        raise Notice('Lead 구성이 바뀌었습니다 · R로 다시 확인하세요')
    if row['runtime'] != 'codex':
        raise Notice('Codex Lead에서 프로젝트를 연결할 수 있습니다')
    lead = Path(row['cwd'])
    if (not lead.is_absolute() or lead.resolve(strict=True) != lead or not lead.is_dir()
            or lead in (Path.home(), Path('/'), Path.home()/'.codex')
            or lead.stat().st_uid != os.getuid() or lead.stat().st_mode & 0o022):
        raise Notice('Lead 전용 운영 폴더의 경로와 권한을 확인하세요')
    for other in rows.values():
        if other is not row and other.get('cwd') and Path(other['cwd']).resolve() == lead:
            raise Notice('여러 좌석이 같은 폴더를 사용합니다 · Lead 전용 폴더를 확인하세요')
    profile = row.get('codexConfigProfile') or ''
    if profile and not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_-]*', profile):
        raise Notice('Lead Codex 프로필 이름을 확인하세요')
    pinned = versions.ROOT/'bin/codex'
    binary = str(pinned) if os.access(pinned, os.X_OK) else shutil.which('codex')
    if not binary or not Path(binary).is_absolute():
        raise Notice('Codex 실행 파일을 확인하세요')
    return Target(row['canonicalSessionName'], lead, profile, binary, row['rigId'],
                  row['nodeId'], row.get('sessionStatus'), row.get('sessionStartedAt'))


LABELS = {
    'missing': ('○ 미연결', 3),
    'pending': ('◐ 승인 필요', 4),
    'trusted': ('● 연결됨', 2),
    'restart': ('◐ 재시작 대기', 4),
    'offline': ('◐ 호출 대기', 3),
    'disabled': ('○ 사용 중지', 4),
    'unavailable': ('○ 훅 미감지', 4),
    'unknown': ('○ 확인 필요', 4),
    'conflict': ('○ 설정 확인', 4),
    'choose': ('○ Lead 선택', 3),
}

DETAILS = {
    'missing': '이 Lead에만 프로젝트 전달 훅을 설치합니다. 다음 화면에서 명령을 검토하세요.',
    'pending': '설치는 끝났습니다. 이 훅의 실행을 허용하려면 명령을 검토하세요.',
    'trusted': '프로필의 승인과 연결 설정을 확인했습니다. 새 요청에서 선택한 경로를 사용합니다.',
    'restart': '승인 완료 · 기존 작업을 마친 뒤 대화를 유지해 Lead를 재시작하세요. 그전에는 요청에 프로젝트 경로를 적으세요.',
    'offline': '승인 완료 · 다음 Lead 호출부터 적용됩니다.',
    'disabled': 'Codex에서 훅이 꺼져 있습니다. Lead의 /hooks에서 설정을 확인하세요.',
    'unavailable': 'Codex가 이 폴더의 훅을 찾지 못했습니다. Lead의 프로젝트 신뢰와 /hooks를 확인하세요.',
    'unknown': '승인 상태를 확인할 수 없습니다. Lead의 프로필과 /hooks를 확인하세요.',
}


def _stamp(path):
    try:
        info = path.stat()
        return info.st_ino, info.st_mtime_ns, info.st_size
    except FileNotFoundError:
        return None


def check_project(project):
    if lead_project.current() != {'status': 'selected', 'path': project}:
        raise Notice('프로젝트가 바뀌었습니다 · P로 다시 선택하세요')


class Connection:
    """Keep Codex out of the 250 ms redraw loop; R forces a fresh inventory."""
    def __init__(self):
        self.cache = None

    def state(self, target, hook, on_wait=None, force=False):
        if hook['state'] != 'ready':
            return hook['state']
        home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
        settings = target.lead/'.codex/hooks.json'
        profile = home/(target.profile + '.config.toml' if target.profile else 'config.toml')
        signature = (target, _stamp(settings), _stamp(profile), _stamp(home/'config.toml'),
                     _stamp(target.lead/'.codex/config.toml'), _stamp(Path(target.binary)))
        if (not force and self.cache and signature == self.cache[0]
                and time.monotonic() < self.cache[1]):
            return self.cache[2]
        state = project_inventory.status(target.binary, target.lead, target.profile,
                                         hook['index'], hook['handler'], on_wait)
        if state == 'trusted':
            if target.session != 'running':
                state = 'offline'
            else:
                try:
                    start = datetime.fromisoformat(target.started.replace('Z', '+00:00')).timestamp()
                    if settings.stat().st_mtime > start:
                        state = 'restart'
                except (AttributeError, ValueError, OSError):
                    state = 'unknown'
        self.cache = signature, time.monotonic() + (5 if state == 'unknown' else 60), state
        return state

    def inspect(self, key, row, on_wait=None, force=False):
        target = resolve(key, row, on_wait)
        hook = project_hook.inspect(target.lead, target.seat)
        return target, hook, self.state(target, hook, on_wait, force)

    def label(self, key, seats, on_wait=None, force=False):
        try:
            return self.inspect(key, seats[key], on_wait, force)[2]
        except ERRORS:
            return 'unknown'
