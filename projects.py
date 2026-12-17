"""Machine-local project choices for Dashboard assignments."""
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile

import localrig as policy
from localrig import Notice


def valid_path(value):
    return isinstance(value, str) and value.isprintable() and Path(value).is_absolute()


def resolve(value):
    try:
        path = Path(value).expanduser()
        if valid_path(str(path)) and path.is_dir():
            canonical = str(path.resolve(strict=True))
            if valid_path(canonical):
                return canonical
    except (OSError, ValueError, RuntimeError):
        pass
    raise Notice('폴더를 확인하세요 · 절대 경로 또는 ~/ 경로를 사용하세요')


def check_folder(selected):
    if resolve(selected) != selected:
        raise Notice('프로젝트 경로가 변경되었습니다 · P로 다시 선택하세요')


def task(selected, body):
    if selected is None:
        return body
    check_folder(selected)
    return f'프로젝트 경로: {selected}\n작업 요청: {body}'


COLORS = ('yellow', 'cyan', 'green', 'blue', 'magenta', 'red', 'white', 'gray', 'black', 'terminal')
FIELDS = ('path', 'label', 'group', 'order')


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Notice(f'{path.name} 읽기 실패') from exc


def _object(raw, fallback):
    try:
        value = json.loads(raw) if raw is not None else fallback
    except ValueError as exc:
        raise Notice('프로젝트 설정 JSON 오류') from exc
    if not isinstance(value, dict):
        raise Notice('프로젝트 설정 형식 오류')
    return value


def _entries(rows):
    if not isinstance(rows, list):
        raise Notice('프로젝트 목록 형식 오류')
    seen = set()
    result = []
    for row in rows:
        if not isinstance(row, dict) or not valid_path(row.get('path')) or row['path'] in seen:
            raise Notice('프로젝트 경로 중복 또는 형식 오류')
        seen.add(row['path'])
        for field in ('label', 'group'):
            if field == 'label' or field in row:
                value = row.get(field)
                if not isinstance(value, str) or not value.strip() or not value.isprintable():
                    raise Notice('프로젝트 이름 또는 그룹 형식 오류')
        if 'order' in row and (type(row['order']) is not int or not 0 <= row['order'] < 2**53):
            raise Notice('프로젝트 순서 형식 오류')
        entry = {key: row[key] for key in FIELDS if key in row}
        if 'group' in entry:
            entry['group'] = entry['group'].strip()
        result.append(entry)
    return result


def _entry(path):
    return dict(path=path, label=Path(path).name or path)


def _write(path, data, expected):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            if _read(path) != expected:
                raise Notice('프로젝트 설정이 변경되었습니다 · 다시 여세요')
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _backup(path, raw):
    if raw is None:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + '.backup-', delete=False) as tmp:
        tmp.write(raw)


def _encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()


class Catalog:
    def __init__(self):
        self.local_path = policy.CONFIG / 'projects.json'
        base = os.getenv('XDG_CONFIG_HOME', '').strip() or '~/.config'
        self.pj_path = Path(base).expanduser().absolute() / 'my-tui' / 'config.json'
        self.local_raw = _read(self.local_path)
        self.pj_raw = _read(self.pj_path)
        self.shared = self.pj_raw is not None or bool(shutil.which('pj'))
        self.local = _object(self.local_raw, {})
        extra = self.local.get('extra', [])
        selected = self.local.get('selected')
        if not isinstance(extra, list) or not all(map(valid_path, extra)) or (
                selected is not None and not valid_path(selected)):
            raise Notice('projects.json 형식 오류 · 파일을 확인하세요')
        local_rows = self.local.get('projects', [_entry(p) for p in dict.fromkeys(extra)])
        entries = _entries(local_rows)
        if not self.local.get('sharedCatalog') and selected not in [e['path'] for e in entries]:
            selected = None
        self.pj = _object(self.pj_raw, dict(version=2, projects=[]))
        rows = []
        self.color = self.local.get('groupColor', 'yellow')
        if self.shared:
            version = self.pj.get('version')
            if type(version) is not int or version not in (1, 2):
                raise Notice('pj 설정 버전 오류')
            rows = self.pj.get('roots' if version == 1 else 'projects')
            shared_entries = _entries(rows)
            shared_paths = {e['path'] for e in shared_entries}
            entries = shared_entries + [e for e in entries if e['path'] not in shared_paths]
            self.color = self.pj.get('groupColor', self.color if self.pj_raw is None else 'yellow')
        if isinstance(self.color, str):
            self.color = self.color.strip().lower()
        if self.color not in COLORS:
            raise Notice('그룹 색상 형식 오류')
        self.raw_rows = {e['path']: e for e in local_rows + rows}
        self.entries = entries
        self.selected = selected if any(e['path'] == selected for e in entries) else None
        self.original = deepcopy(entries), self.color
        self.recent = []
        if self.shared:
            try:
                recent = json.loads(_read(self.pj_path.with_name('recent.json')) or b'[]')
                if isinstance(recent, list):
                    self.recent = [p for p in recent if valid_path(p)]
            except (ValueError, Notice):
                pass

    def commit(self, entries, color, selected):
        entries = _entries(entries)
        if color not in COLORS or (selected is not None and selected not in [e['path'] for e in entries]):
            raise Notice('색상 또는 선택 경로를 확인하세요')
        try:
            self.local_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (self.local_path.parent / '.projects.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self._commit(entries, color, selected)
                self.__init__()
        except OSError as exc:
            raise Notice('프로젝트 설정 저장 실패') from exc

    def _commit(self, entries, color, selected):
        if _read(self.local_path) != self.local_raw or _read(self.pj_path) != self.pj_raw:
            raise Notice('프로젝트 설정이 변경되었습니다 · 다시 여세요')
        changed = (entries, color) != self.original
        local = dict(self.local, selected=selected)
        if self.shared:
            local['sharedCatalog'] = True
        else:
            local.pop('sharedCatalog', None)
        pj_bytes = None
        if changed:
            rows = []
            for entry in entries:
                original = self.raw_rows.get(entry['path'], {})
                metadata = {key: value for key, value in original.items() if key not in FIELDS}
                rows.append({**metadata, **entry})
            if self.shared:
                pj = dict(self.pj, version=2, projects=rows, groupColor=color)
                if self.pj['version'] == 1:
                    pj.pop('roots', None)
                pj_bytes = _encode(pj)
                if self.local.get('extra') or self.local.get('projects') or self.pj['version'] == 1:
                    _backup(self.local_path, self.local_raw)
                    _backup(self.pj_path, self.pj_raw)
                local.update(extra=[])
                local.pop('projects', None)
                local.pop('groupColor', None)
            else:
                if self.local.get('extra') and 'projects' not in self.local:
                    _backup(self.local_path, self.local_raw)
                local.update(extra=[e['path'] for e in entries], projects=rows, groupColor=color)
        elif self.shared:
            # Retire legacy duplicates already present in pj even on selection-only saves.
            shared_paths = {e['path'] for e in self.pj.get('projects', self.pj.get('roots', []))}
            for field in ('extra', 'projects'):
                if field in local:
                    local[field] = [v for v in local[field]
                                    if (v if field == 'extra' else v['path']) not in shared_paths]
            if any(local.get(k) != self.local.get(k) for k in ('extra', 'projects')):
                _backup(self.local_path, self.local_raw)
        if pj_bytes is not None:
            _write(self.pj_path, pj_bytes, self.pj_raw)
        try:
            if local != self.local:
                _write(self.local_path, _encode(local), self.local_raw)
        except (Notice, OSError):
            if pj_bytes is not None and _read(self.pj_path) == pj_bytes:
                if self.pj_raw is None:
                    self.pj_path.unlink()
                else:
                    _write(self.pj_path, self.pj_raw, pj_bytes)
            raise


def load():
    catalog = Catalog()
    return catalog.selected, [e['path'] for e in catalog.entries]


def save(selected, extra):
    catalog = Catalog()
    if not isinstance(extra, list) or not all(map(valid_path, extra)):
        raise Notice('프로젝트 목록 형식 오류')
    by_path = {e['path']: e for e in catalog.entries}
    entries = [by_path.get(p, _entry(p)) for p in dict.fromkeys(extra)]
    catalog.commit(entries, catalog.color, selected if selected in extra else None)
