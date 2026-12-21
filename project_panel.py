"""Dashboard prompts for the selected team's project connection."""
import curses
import subprocess

from localrig import Notice
import project_hook
import project_link as link
import project_review


def _show(win, ui, title, lines, action=''):
    # Only a fresh keystroke on the last page may install or approve a hook.
    win.pending.clear()
    try:
        curses.flushinp()
    except curses.error:
        pass
    page = 0
    win.timeout(-1)
    try:
        while True:
            h, w = win.getmaxyx()
            win.erase()
            ui.put(win, 1, 2, title, 1, True)
            body = [part for line in lines for part in (ui.wrap(line, w - 5) or [''])]
            size = max(1, h - 6)
            pages = max(1, (len(body) + size - 1) // size)
            page = min(page, pages - 1)
            for i, line in enumerate(body[page*size:(page+1)*size]):
                ui.put(win, 3+i, 2, line)
            if pages > 1:
                ui.put(win, h-3, 2, f'← →  {page+1}/{pages}', 3)
            if page < pages - 1:
                hint = '→ 다음   Esc 닫기'
            else:
                hint = {'install': 'Enter 연결하기   Esc 나중에',
                        'review': 'Enter 승인 화면 열기   Esc 나중에',
                        'trust': 't 이 훅만 신뢰   Esc 나중에'}.get(action, 'Enter / Esc 돌아가기')
            ui.put(win, h-2, 2, hint, 4, True)
            win.refresh()
            key = win.get_wch()
            if key in ('\x1b', '\x03', 'x'):
                return None
            if key == curses.KEY_LEFT:
                page = max(0, page-1)
            if key == curses.KEY_RIGHT:
                page = min(pages-1, page+1)
                continue
            if page == pages-1 and h >= 10 and w >= 48:
                if action == 'trust' and key == 't':
                    return key
                if action != 'trust' and key in ('\r','\n',curses.KEY_ENTER):
                    return 'enter'
    finally:
        win.timeout(250)


def connect(win, ui, connection, selected, project, *, automatic=False):
    """Keep a saved project even if its Lead is unavailable or the user defers."""
    if not project:
        return '먼저 P에서 프로젝트를 선택하세요'
    h, w = win.getmaxyx()
    if h < 10 or w < 48:
        return '화면을 키운 뒤 L로 연결하세요'
    try:
        key = link.lead_key(selected, ui.leaders)
        row = ui.roster[key]
        link.check_project(project)
        with win.responsive_wait() as poll:
            target, hook, state = connection.inspect(key, row, poll, force=True)
        if automatic and state not in ('missing', 'pending'):
            if state in ('trusted', 'offline'):
                return ''
            return link.LABELS[state][0] + ' · L 연결 상태와 다음 단계'

        def recheck(poll):
            if link.resolve(key, row, poll) != target:
                raise Notice('Lead가 바뀌었습니다 · 다시 선택하세요')
            link.check_project(project)

        info = [f'대상      {target.seat}', f'프로젝트  {project}',
                f'프로필    {target.profile or "기본"}', f'운영 폴더 {target.lead}']
        action = {'missing': 'install', 'pending': 'review'}.get(state, '')
        lines = [*info, '', link.DETAILS.get(state, hook['detail'])]
        if not hook.get('named', True):
            lines.append('기존 훅 · 선택 프로젝트 전달 (Codex의 Unnamed hook)')
        title = '프로젝트 연결   ' + link.LABELS[state][0]
        if not _show(win, ui, title, lines, action) or not action:
            return '프로젝트 선택 유지 · L로 연결하세요' if action else ''
        with win.responsive_wait() as poll:
            recheck(poll)
        if state == 'missing':
            hook = project_hook.install(target.lead, target.seat)
            if hook['state'] != 'ready':
                raise Notice(hook['detail'])
            hook.pop('backup', None)
            with win.responsive_wait() as poll:
                state = connection.state(target, hook, poll, force=True)
        if state != 'pending':
            return link.LABELS[state][0] + ' · L 상세'

        def confirm(_screen):
            lines = [*info, '', 'UserPromptSubmit · 요청마다 선택한 프로젝트 경로를 읽습니다.',
                     '신뢰한 명령은 샌드박스 밖에서 실행될 수 있습니다.', '', hook['command']]
            try:
                return _show(win, ui, 'Codex 승인   ' + project_hook.STATUS, lines, 'trust')
            finally:
                win.timeout(0)

        win.erase()
        ui.put(win, 2, 2, 'Codex 승인 화면을 여는 중…   Esc 취소', 1, True)
        win.refresh()
        with win.responsive_wait() as poll:
            accepted = project_review.review(target, hook, confirm, lambda: recheck(poll), poll)
        if not accepted:
            return '승인 보류 · L로 이어서 연결하세요'
        with win.responsive_wait() as poll:
            state = connection.state(target, hook, poll, force=True)
        if state == 'restart':
            return '승인 완료 · Lead 재시작 대기 · L 상세'
        return link.LABELS[state][0] + ' · L 상세'
    except Notice as exc:
        return str(exc)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return '연결 확인 실패 · L로 다시 확인하세요'
    finally:
        win.timeout(250)
        win.clear()
