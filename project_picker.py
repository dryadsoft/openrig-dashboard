"""Dashboard project selector. Only explicit save actions change the catalog."""
import curses as c
import os
from pathlib import Path

import project_browser
import project_grid as grid
import projects

ENTER = ('\n', '\r', c.KEY_ENTER)
CANCEL = ('\x1b', '\x03')
ACTIONS = [
    ('+', '+ 폴더 등록'), ('\x06', 'Ctrl+F 프로젝트 탐색'),
    ('\x07', 'Ctrl+G 그룹 지정'), ('\x0e', 'Ctrl+N 그룹 이름 변경'),
    ('\x12', 'Ctrl+R 그룹 안 순서'), ('\x13', 'Ctrl+S 그룹 색상'),
    ('\x05', 'Ctrl+E 프로젝트 이름'), ('\x18', 'Ctrl+X 등록 해제'),
    ('\x04', 'Ctrl+D 선택 해제'), ('\x15', 'Ctrl+U 검색 초기화'),
]


def palette(name):
    if os.getenv('NO_COLOR') or name == 'terminal':
        return 0
    try:
        fg = 8 if name == 'gray' and c.COLORS > 8 else getattr(c, 'COLOR_' + name.upper(), 7)
        c.init_pair(6, fg, -1)
        return 6
    except (AttributeError, ValueError, c.error):
        return 4


def menu(win, ui, title, items, index=0, *, reorder=False, colors=False):
    win.timeout(-1)
    while True:
        h, _ = win.getmaxyx()
        win.erase()
        ui.put(win, 0, 1, title, 1, True)
        size = max(1, h - 3)
        start = max(0, min(index - size // 2, len(items) - size))
        for i in range(start, min(len(items), start + size)):
            ui.put(win, 1 + i - start, 1, ('› ' if i == index else '  ') + items[i],
                   5 if i == index else 3)
        if colors:
            ui.put(win, h - 2, 1, '▸ 그룹 미리보기', palette(items[index]), True)
        ui.put(win, h - 1, 1, '↑↓ 순서 변경  Enter 저장  Esc 취소' if reorder
               else '↑↓ 이동  Enter 선택  Esc 취소', 1)
        win.refresh()
        key = win.get_wch()
        if key in CANCEL:
            return None
        if key in ENTER:
            return index
        if key in (c.KEY_UP, c.KEY_DOWN):
            target = (index + (1 if key == c.KEY_DOWN else -1)) % len(items)
            if reorder:
                items.insert(target, items.pop(index))
            index = target


def edit(win, ui, key, cat, focus, targets):
    entries = [dict(e) for e in cat.entries]
    active = next(e for e in entries if e['path'] == focus)
    group = active.get('group', '')
    groups = sorted({e['group'] for e in entries if 'group' in e})
    if key == '\x05':
        name = ui.ask(win, '프로젝트 표시 이름 · ' + active['label']).strip()
        if name:
            active['label'] = name
    elif key == '\x07':
        i = menu(win, ui, f'{len(targets)}개 그룹 지정', ['+ 새 그룹', '그룹 해제'] + groups)
        if i is None:
            return
        name = ui.ask(win, '새 그룹 이름').strip() if i == 0 else (groups[i-2] if i > 1 else '')
        if i == 0 and not name:
            return
        for entry in entries:
            if entry['path'] in targets and entry.get('group', '') != name:
                entry.pop('order', None)
                if name:
                    entry['group'] = name
                else:
                    entry.pop('group', None)
    elif key == '\x0e':
        if not group:
            ui.ask(win, '미분류 프로젝트', 'Ctrl+G로 그룹을 먼저 지정하세요.', mode='detail')
            return
        name = ui.ask(win, '그룹 이름 변경 · ' + group).strip()
        if not name or name == group:
            return
        if name in groups:
            ui.ask(win, '이미 있는 그룹', '그룹을 합치려면 Ctrl+G를 사용하세요.', mode='detail')
            return
        for entry in entries:
            if entry.get('group') == group:
                entry['group'] = name
    else:
        members = [e for g, row in grid.layout(entries, '', 1, cat.recent) if g == group for e in row]
        labels = [e['label'] for e in members]
        index = members.index(active)
        target = menu(win, ui, '순서 변경 · ' + (group or '미분류'), labels, index, reorder=True)
        if target is None or target == index:
            return
        members.insert(target, members.pop(index))
        for order, entry in enumerate(members):
            entry['order'] = order
    if entries != cat.entries:
        cat.commit(entries, cat.color, cat.selected)


def render(win, ui, cat, rows, focus, marked, query):
    h, w = win.getmaxyx()
    win.erase()
    lines = []
    cursor = count = 0
    for group, cells in rows:
        if not lines or lines[-1][0] != group:
            lines.append((group, None))
        if any(e['path'] == focus for e in cells):
            cursor = len(lines)
        lines.append((group, cells))
        count += len(cells)
    source = 'pj 공유' if cat.shared else '이 기기'
    marks = f' · 체크 {len(marked)}' if marked else ''
    ui.put(win, 0, 1, f'프로젝트 {count}/{len(cat.entries)} · {source}{marks}', 1, True)
    ui.put(win, 1, 1, '검색  ' + (query or '이름 · 경로 · 초성'), 2 if query else 3)
    if not lines:
        ui.put(win, 3, 1, '검색 결과 없음' if query else '+ 폴더 등록   Ctrl+F 탐색', 4)
    size = max(1, h - 6)
    start = max(0, cursor - size + 1)
    if start and lines[start][1] and size > 1:
        lines[start] = (lines[start][0], None)
    cell_width = max(1, (w - 2) // grid.column_count(w))
    color = palette(os.getenv('PJ_GROUP_COLOR') or cat.color)
    for y, (group, cells) in enumerate(lines[start:start + size], 2):
        if cells is None:
            ui.put(win, y, 1, '▸ ' + (group or '미분류'), color, True)
            continue
        for col, entry in enumerate(cells):
            path = entry['path']
            here = focus == path
            prefix = ('›' if here else ' ') + ('+' if path in marked else '★' if path == cat.selected else ' ')
            label = ui.clip(prefix + ' ' + entry['label'], cell_width - 1)
            label += ' ' * (cell_width - 1 - sum(map(ui.width, label)))
            ui.put(win, y, 1 + col * cell_width, label, 5 if here else 3, here)
    path = focus or ''
    if sum(map(ui.width, path)) > w - 3:
        path = '…' + ui.clip(path[::-1], w - 4)[::-1]
    ui.put(win, h - 4, 1, path, 2)
    ui.put(win, h - 3, 1, 'Enter 선택  + 등록  ? 메뉴  Esc 닫기', 1)
    check = 'Ctrl+T' if query else 'Space'
    ui.put(win, h - 2, 1, f'방향키 이동  Tab 그룹  {check} 체크', 1)
    ui.put(win, h - 1, 1, '^G 그룹  ^F 탐색  ^U 검색 초기화' if w < 54 else 'Ctrl+G 그룹 지정  Ctrl+F 탐색  Ctrl+U 검색 초기화', 1)
    win.refresh()


def choose(win, current, ui):
    cat = projects.Catalog()
    focus = current or cat.selected
    query = ''
    marked = set()
    while True:
        win.timeout(-1)
        w = win.getmaxyx()[1]
        rows = grid.layout(cat.entries, query, w, cat.recent)
        if not any(e['path'] == focus for _, cells in rows for e in cells):
            focus = grid.move(rows, '', 'down')
        render(win, ui, cat, rows, focus, marked, query)
        key = win.get_wch()
        if key in CANCEL:
            return cat.selected, False
        if key in ('?', c.KEY_F1):
            i = menu(win, ui, '프로젝트 관리', [title for _, title in ACTIONS])
            if i is None:
                continue
            key = ACTIONS[i][0]
        single = grid.column_count(w) == 1
        directions = {c.KEY_UP: 'up', c.KEY_DOWN: 'down', '\t': 'next', c.KEY_BTAB: 'prev',
                      c.KEY_LEFT: 'prev' if single else 'left', c.KEY_RIGHT: 'next' if single else 'right'}
        targets = marked or {focus}
        if key in directions:
            focus = grid.move(rows, focus, directions[key])
        elif focus and (key == '\x14' or (key == ' ' and not query)):
            marked.symmetric_difference_update([focus])
        elif key in ENTER or key == '\x04':
            if key in ENTER and not focus:
                continue
            selected = None if key == '\x04' else focus
            if selected:
                projects.check_folder(selected)
            cat.commit(cat.entries, cat.color, selected)
            return selected, selected is not None
        elif key in ('+', '\x06', '\x18'):
            old = {e['path']: e for e in cat.entries}
            if key == '\x18':
                paths, quick = [p for p in old if p not in targets], None
            else:
                result = project_browser.browse(win, list(old), focus, ui=ui, scan=key == '\x06')
                if result is None:
                    continue
                paths, quick = result
            removed = old.keys() - set(paths)
            if removed:
                source = 'pj 공유 목록' if cat.shared else '이 기기 목록'
                if not ui.ask(win, f'{source}에서 {len(removed)}개 등록 해제',
                              '폴더는 유지됩니다.\n' + '\n'.join(sorted(removed))):
                    continue
            for path in set(paths) - old.keys():
                projects.check_folder(path)
            entries = [old.get(p, dict(path=p, label=Path(p).name or p)) for p in paths]
            if quick:
                projects.check_folder(quick)
            if entries != cat.entries or quick:
                cat.commit(entries, cat.color, quick or (cat.selected if cat.selected in paths else None))
            if quick:
                return quick, True
            focus = next((p for p in paths if p not in old), focus)
            marked.clear()
            query = ''
        elif key in ('\x13', c.KEY_F2):
            i = menu(win, ui, '그룹 색상', list(projects.COLORS), projects.COLORS.index(cat.color), colors=True)
            if i is not None and projects.COLORS[i] != cat.color:
                cat.commit(cat.entries, projects.COLORS[i], cat.selected)
        elif focus and key in ('\x07', '\x0e', '\x12', '\x05'):
            edit(win, ui, key, cat, focus, targets)
            marked.clear()
        elif key in (c.KEY_BACKSPACE, '\x7f', '\b', '\x15'):
            query = '' if key == '\x15' else ui.delete_input_character(query)
            focus = ''
        elif isinstance(key, str) and key.isprintable():
            query += key
            focus = ''


def pick(win, current, *, ui, report=False):
    # Raw mode prevents terminal flow control from swallowing Ctrl+S.
    try:
        c.savetty()
        c.raw()
    except c.error:
        pass
    try:
        selected, confirmed = choose(win, current, ui)
        return (selected, confirmed) if report else selected
    finally:
        try:
            c.noraw()
            c.cbreak()
            c.resetty()
        except c.error:
            pass
        win.timeout(250)
