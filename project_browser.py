"""Stage local project registrations in a curses folder picker."""
import curses as c
from collections import deque
import os
from pathlib import Path
import unicodedata

import projects


SCAN_MAX_DIRS = 3000
SCAN_MAX_ENTRIES = 50_000
SCAN_MAX_DEPTH = 15
SCAN_EXCLUDED = frozenset({
    'node_modules', 'dist', 'build', 'Pods', 'vendor', 'target', 'coverage',
    'DerivedData', '__pycache__', 'venv',
})
SCAN_MARKERS = (
    ('.git', 'Git'), ('package.json', 'Node.js'), ('pyproject.toml', 'Python'),
    ('Cargo.toml', 'Rust'), ('go.mod', 'Go'),
)
SCAN_MARKER_NAMES = frozenset(marker for marker, _ in SCAN_MARKERS)
ENTER = ('\n', '\r', c.KEY_ENTER)


def scan_projects(root):
    """Return marker matches, unreadable folders and whether a scan limit was hit."""
    root = projects.resolve(root)
    pending = deque([(root, 0)])
    matches = {}
    skipped = entries = visited = 0
    limited = False
    while pending and entries < SCAN_MAX_ENTRIES and visited < SCAN_MAX_DIRS:
        folder, depth = pending.popleft()
        visited += 1
        markers = set()
        try:
            if str(Path(folder).resolve(strict=True)) != folder:
                continue
            with os.scandir(folder) as children:
                for child in children:
                    if entries >= SCAN_MAX_ENTRIES:
                        limited = True
                        break
                    entries += 1
                    if child.name in SCAN_MARKER_NAMES:
                        if child.is_file(follow_symlinks=False) or (
                            child.name == '.git' and child.is_dir(follow_symlinks=False)
                        ):
                            markers.add(child.name)
                    if (child.name.startswith('.') or not child.name.isprintable()
                            or child.name in SCAN_EXCLUDED or not child.is_dir(follow_symlinks=False)):
                        continue
                    if depth >= SCAN_MAX_DEPTH or visited + len(pending) >= SCAN_MAX_DIRS:
                        limited = True
                    else:
                        pending.append((child.path, depth + 1))
        except OSError:
            if folder == root:
                raise
            skipped += 1
            continue
        for marker, kind in SCAN_MARKERS:
            if marker in markers:
                matches[folder] = kind
                break
    ordered = sorted(matches, key=lambda path: (Path(path).name.casefold(), path))
    return {path: matches[path] for path in ordered}, skipped, limited or bool(pending)


def _start_folder(paths, current):
    options = []
    if paths:
        parents = [str(Path(path).parent) for path in paths]
        common = os.path.commonpath(parents)
        if common != '/':
            options.append(common)
    if current:
        options.append(str(Path(current).parent))
    for value in options:
        try:
            return Path(projects.resolve(value))
        except projects.Notice:
            continue
    for get_folder in (Path.cwd, Path.home):
        try:
            folder = Path(projects.resolve(str(get_folder())))
            if get_folder == Path.cwd and folder == Path(__file__).resolve().parent:
                # The plugin launcher changes into its own installation directory.
                continue
            return folder
        except (projects.Notice, OSError, RuntimeError):
            continue
    return Path('/')


def _child_folders(folder):
    with os.scandir(folder) as entries:
        names = sorted((entry.name for entry in entries
                        if not entry.name.startswith('.') and entry.name.isprintable()
                        and (entry.is_symlink() or entry.is_dir(follow_symlinks=False))),
                       key=lambda name: (name.casefold(), name))
    result = {}
    for name in names:
        try:
            result.setdefault(projects.resolve(str(folder / name)), name)
        except projects.Notice:
            continue
    return result


def browse(win, paths, current, *, ui, scan=False):
    """Return the proposed registrations and optional quick-registration focus."""
    # Existing registrations retain their identity even if a symlink changed.
    original = dict.fromkeys(paths)
    selected = original.copy()
    folder = _start_folder(original, current)
    folders = {}
    candidates = None
    selected_panel = False
    query = error = scan_status = ''
    index = 0
    reveal = None
    reload_folders = True
    history = []

    def result(focus=None):
        # Reselecting an existing registration keeps its original position.
        return [path for path in dict.fromkeys([*original, *selected]) if path in selected], focus

    def stage(path):
        try:
            canonical = projects.resolve(path)
        except projects.Notice as exc:
            return None, str(exc)
        selected[canonical] = None
        return canonical, ''

    win.timeout(-1)
    try:
        while True:
            if reload_folders:
                try:
                    folders = _child_folders(folder)
                except OSError:
                    folders = {}
                    error = '폴더를 읽을 수 없습니다 · ← 상위 폴더'
                reload_folders = False
                if reveal is not None:
                    child_paths = list(folders)
                    index = child_paths.index(reveal) + 1 if reveal in folders else 0
                    reveal = None

            current_folder = str(folder)
            choosing_scope = scan and candidates is None and not selected_panel
            browsing = candidates is None and not selected_panel
            if selected_panel:
                entries = {path: Path(path).name or path for path in selected
                           if not scan or path in (candidates or {})}
            elif candidates is not None:
                entries = {path: f'{Path(path).name or path} · {kind}'
                           for path, kind in candidates.items()}
            else:
                entries = folders
            search = query.casefold()
            rows = [(path, label) for path, label in entries.items()
                    if search in label.casefold() or search in path.casefold()]
            if browsing and not query:
                label = '[현재 폴더 검색]' if choosing_scope else '[현재 폴더 등록]'
                rows = [(current_folder, label), *rows]
            index = min(index, max(0, len(rows) - 1))
            active = rows[index][0] if rows else None

            h, w = win.getmaxyx()
            size = max(0, h - 8)
            start = max(0, min(index - size // 2, len(rows) - size))
            title = '프로젝트 탐색 범위' if choosing_scope else '프로젝트 폴더 등록'
            if candidates is not None:
                title = '프로젝트 탐색 결과'
            if selected_panel:
                title = '선택한 프로젝트'
            win.erase()
            ui.put(win, 0, 1, f'{title} · {len(selected)}개 선택', 1, True)
            ui.put(win, 1, 1, current_folder, 2)
            ui.put(win, 2, 1, '검색  ' + query + '▏', 3)
            for i, (path, label) in enumerate(rows[start:start + size], start):
                mark = ('[x] ' if path in selected else '[ ] ') if not choosing_scope else ''
                ui.put(win, 3 + i - start, 1, ('› ' if i == index else '  ') + mark + label,
                       5 if i == index else 0)
            empty = ('검색 결과 없음' if query else
                     '선택한 프로젝트 없음' if selected_panel else '프로젝트 후보 없음')
            detail = error or (active or empty)
            if active and browsing and len(rows) == 1 and active == current_folder:
                detail = error or '하위 폴더 없음'
            if w >= 6 and active == detail and ui.clip(active, w - 3) != active:
                tail = active
                while tail and ui.clip(tail, w - 4) != tail:
                    tail = tail[1:]
                detail = '…' + tail
            ui.put(win, h - 5, 1, detail, 4 if error else 3)
            if choosing_scope:
                hint = 'Ctrl+F 검색  Enter 열기  ← 상위'
            elif selected_panel:
                hint = 'Enter 위치  Space 해제  Tab 목록'
            elif candidates is not None:
                hint = 'Space 선택  Tab 목록  ← 범위'
            else:
                hint = 'Enter 열기/등록  ← 상위  ↑↓ 이동'
            ui.put(win, h - 4, 1, hint, 1)
            if candidates is None and not scan and not selected_panel:
                ui.put(win, h - 3, 1, 'Space 선택  Tab 목록  Ctrl+F 검색', 1)
            elif scan_status:
                ui.put(win, h - 3, 1, scan_status, 4)
            ui.put(win, h - 2, 1, ('Ctrl+L 경로  Esc 취소' if choosing_scope else
                                   'F2/Ctrl+S 저장  Esc 취소'), 1)
            if not choosing_scope:
                ui.put(win, h - 1, 1, 'Ctrl+L 경로  Ctrl+A/D 일괄', 3)
            win.refresh()
            key = win.get_wch()
            if key in ('\x1b', '\x03'):
                return None
            if key == c.KEY_RESIZE:
                continue
            error = ''
            if key in ('\x13', c.KEY_F2):
                return result()
            if key == '\x0c':
                value = ui.ask(win, '탐색 범위 폴더 경로' if scan else
                               '프로젝트 폴더 · 절대 경로 또는 ~/ 경로')
                win.timeout(-1)
                if value and not scan:
                    focus, error = stage(value)
                    if focus:
                        return result(focus)
                elif value:
                    try:
                        folder = Path(projects.resolve(value))
                    except projects.Notice as exc:
                        error = str(exc)
                        continue
                    candidates = None
                    selected_panel = False
                    query = scan_status = ''
                    index = 0
                    history.clear()
                    reload_folders = True
            elif key == '\x06' or (choosing_scope and active == current_folder and key in ENTER):
                win.erase()
                ui.put(win, 1, 1, '프로젝트 검색 중…', 1)
                ui.put(win, 2, 1, current_folder, 2)
                win.refresh()
                try:
                    candidates, skipped, limited = scan_projects(current_folder)
                except (OSError, projects.Notice):
                    error = '탐색 범위를 읽을 수 없습니다'
                    continue
                scan = True
                scan_status = ' · '.join(part for part in (
                    '탐색 한도 도달' if limited else '',
                    f'읽지 못한 폴더 {skipped}개' if skipped else '',
                ) if part)
                selected_panel = False
                query = ''
                index = 0
            elif key in ('\t', c.KEY_BTAB):
                selected_panel = not selected_panel
                query = ''
                index = 0
            elif rows and key in (c.KEY_DOWN, c.KEY_UP):
                index = (index + (1 if key == c.KEY_DOWN else -1)) % len(rows)
            elif key == c.KEY_LEFT:
                if selected_panel:
                    selected_panel = False
                    query = ''
                    index = 0
                elif candidates is not None:
                    candidates = None
                    query = scan_status = ''
                    index = 0
                    reload_folders = True
                else:
                    folder, query, index = history.pop() if history else (folder.parent, '', 0)
                    reload_folders = True
            elif active is not None and key in (*ENTER, c.KEY_RIGHT):
                if selected_panel or (candidates is not None and key == c.KEY_RIGHT):
                    folder = Path(active).parent
                    candidates = None
                    selected_panel = False
                    query = scan_status = ''
                    index = 0
                    history.clear()
                    reload_folders = True
                    reveal = active
                elif candidates is not None:
                    _, error = stage(active)
                elif active == current_folder:
                    if key in ENTER and not scan:
                        focus, error = stage(active)
                        if focus:
                            return result(focus)
                else:
                    history.append((folder, query, index))
                    folder = Path(active)
                    query = ''
                    index = 0
                    reload_folders = True
            elif key == ' ' or key in ('\x01', '\x04'):
                if choosing_scope:
                    continue
                targets = ([active] if active else []) if key == ' ' else [
                    path for path, _ in rows if not browsing or path != current_folder]
                for path in targets:
                    if key == '\x04' or (key == ' ' and path in selected):
                        selected.pop(path, None)
                    else:
                        _, problem = stage(path)
                        error = error or problem
            elif key in (c.KEY_BACKSPACE, '\x7f', '\b', '\x15'):
                query = '' if key == '\x15' else query[:-1]
                index = 0
            elif isinstance(key, str) and key.isprintable():
                query = unicodedata.normalize('NFC', query + key)
                index = 0
    finally:
        win.timeout(250)
