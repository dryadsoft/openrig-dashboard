"""Install the Dashboard prompt hook in one verified Lead directory."""
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import stat
import tempfile

from localrig import Notice

FILES = ('lead_project.py', 'projects.py', 'localrig.py')
STATUS = 'OpenRig · 선택 프로젝트 전달'
EVENT = 'UserPromptSubmit'


def _safe(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if directory:
        valid = stat.S_ISDIR(info.st_mode)
    else:
        valid = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise Notice(f'안전하지 않은 경로 · {path}')
    return True


def _read(path):
    return path.read_bytes() if _safe(path) else None


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Notice(f'훅 설정 키 중복 · {key}')
        result[key] = value
    return result


def _reject_constant(value):
    raise Notice(f'훅 설정 JSON 오류 · {value}')


def _command(path, seat):
    return f'/usr/bin/python3 -IB {shlex.quote(str(path))} --hook {seat}'


def _commands(path, seat):
    # Accept only literal commands with known quoting or a quoted HOME prefix.
    # Never execute a candidate or expand arbitrary shell expressions.
    value = str(path)
    quoted = '"' + re.sub(r'([\\"$`])', r'\\\1', value) + '"'
    paths = {shlex.quote(value), quoted}
    try:
        suffix = '/' + str(path.relative_to(Path.home()))
    except ValueError:
        pass
    else:
        suffix = re.sub(r'([\\"$`])', r'\\\1', suffix)
        paths.update({'"$HOME' + suffix + '"', '"${HOME}' + suffix + '"'})
    return {f'{python} -IB {argument} --hook {seat}'
            for python in ('python3', '/usr/bin/python3') for argument in paths}


def _validate(lead, seat):
    if (not isinstance(seat, str) or not re.fullmatch(
            r'[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9_][A-Za-z0-9_.-]*', seat)):
        raise Notice('Lead 좌석 주소 확인 필요')
    if (not isinstance(lead, Path) or not lead.is_absolute() or not str(lead).isprintable()
            or lead in (Path('/'), Path.home(), Path.home()/'.codex')
            or lead.resolve(strict=True) != lead or not _safe(lead, directory=True)):
        raise Notice('Lead 운영 폴더 확인 필요')
    codex = lead / '.codex'
    _safe(codex, directory=True)
    _safe(codex / 'dashboard', directory=True)
    return codex


def _inspect(lead, seat):
    codex = _validate(lead, seat)
    folder = codex / 'dashboard'
    copies = {name: Path(__file__).with_name(name).read_bytes() for name in FILES}
    installed = {name: _read(folder / name) for name in FILES}
    settings = codex / 'hooks.json'
    raw = _read(settings)
    data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject_constant) if raw is not None else {}
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise Notice('훅 설정 형식 확인 필요')
    events = data.setdefault('hooks', {})
    matches = []
    commands = _commands(folder / FILES[0], seat)
    for event, groups in events.items():
        if not isinstance(groups, list):
            raise Notice('훅 그룹 형식 확인 필요')
        for index, group in enumerate(groups):
            if not isinstance(group, dict) or not isinstance(group.get('hooks'), list):
                raise Notice('훅 그룹 형식 확인 필요')
            for handler, hook in enumerate(group['hooks']):
                if not isinstance(hook, dict):
                    raise Notice('훅 명령 형식 확인 필요')
                command = hook.get('command', '')
                if not isinstance(command, str):
                    raise Notice('훅 명령 형식 확인 필요')
                if 'lead_project.py' not in command and hook.get('statusMessage') != STATUS:
                    continue
                if (event != EVENT or command not in commands or hook.get('type') != 'command'
                        or group.get('matcher') not in (None, '')
                        or set(hook) - {'type', 'command', 'timeout', 'statusMessage'}
                        or ('timeout' in hook and (type(hook['timeout']) is not int or hook['timeout'] <= 0))
                        or hook.get('statusMessage') not in (None, STATUS)):
                    raise Notice('기존 Dashboard 훅 명령 충돌')
                matches.append(dict(index=index, handler=handler, command=command,
                                    named=hook.get('statusMessage') == STATUS))
    if len(matches) > 1:
        raise Notice('Dashboard 훅 중복')
    if matches:
        if installed != copies:
            raise Notice('기존 Dashboard 훅 파일 충돌 또는 누락')
        result = dict(state='ready', detail='Dashboard 훅 파일 및 명령 확인', **matches[0])
    else:
        if any(content is not None for content in installed.values()):
            raise Notice('Dashboard 훅 파일은 있으나 명령 없음')
        result = dict(state='missing', detail='Dashboard 훅 설치 가능')
    return result, copies, raw, data


def inspect(lead: Path, seat: str):
    try:
        return _inspect(lead, seat)[0]
    except (Notice, OSError, ValueError, RuntimeError) as exc:
        return dict(state='conflict', detail=str(exc))


def _write(path, data, expected):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            if _read(path) != expected:
                raise Notice(f'파일 변경됨 · {path}')
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def install(lead: Path, seat: str):
    """Serialize installers for this Lead, keep existing trusted hooks byte-exact."""
    try:
        codex = _validate(lead, seat)
        lock = os.open(lead, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _install(lead, seat, codex)
        finally:
            os.close(lock)
    except (Notice, OSError, ValueError, RuntimeError) as exc:
        return dict(state='conflict', detail=str(exc))


def _install(lead, seat, codex):
    result, copies, raw, data = _inspect(lead, seat)
    if result['state'] == 'ready':
        return result
    folder = codex / 'dashboard'
    settings = codex / 'hooks.json'
    command = _command(folder / FILES[0], seat)
    groups = data['hooks'].setdefault(EVENT, [])
    groups.append({'hooks': [{'type': 'command', 'command': command,
                              'timeout': 5, 'statusMessage': STATUS}]})
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
    created_dirs = []
    written = []
    backup = None
    try:
        for directory in (codex, folder):
            if not _safe(directory, directory=True):
                directory.mkdir(mode=0o700)
                created_dirs.append(directory)
        if raw is not None:
            with tempfile.NamedTemporaryFile(prefix='hooks.json.', suffix='.bak', dir=codex,
                                             delete=False) as tmp:
                backup = Path(tmp.name)
                tmp.write(raw)
                tmp.flush()
                os.fsync(tmp.fileno())
        for name, content in copies.items():
            path = folder / name
            _write(path, content, None)
            written.append((path, content, None))
        _write(settings, encoded, raw)
        written.append((settings, encoded, raw))
        result = _inspect(lead, seat)[0]
        if result['state'] != 'ready':
            raise Notice('Dashboard 훅 설치 검증 실패')
    except Exception:
        for path, content, previous in reversed(written):
            if _read(path) == content:
                if previous is None:
                    path.unlink()
                else:
                    _write(path, previous, content)
        for directory in reversed(created_dirs):
            if not any(directory.iterdir()):
                directory.rmdir()
        raise
    if backup is not None:
        result['backup'] = str(backup)
    return result
