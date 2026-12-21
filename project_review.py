"""Review one handler in an isolated, short-lived native Codex hook browser."""
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
import tempfile
import time

from localrig import Notice
import project_hook
import project_inventory


def _detail(screen, command, lead=None):
    """Only a single-handler review is eligible for forwarding the user's key."""
    lines = screen.splitlines()
    selected = [s.strip() for s in lines if s.lstrip().startswith('›')]
    if (len(selected) != 1 or not re.match(r'^›\s+\[!\]\s+\d+\s+', selected[0])
            or 'UserPromptSubmit hooks' not in screen
            or not re.search(r'(?m)^\s*Event\s+UserPromptSubmit\s*$', screen)
            or not re.search(r'(?m)^\s*Source\s+Project config - ', screen)
            or not re.search(r'(?m)^\s*t trust · esc back\s*$', screen)
            or 'trust all' in screen):
        return False
    # Do not guess where a long command wraps or accept a truncated prefix.
    commands = [line.strip().split(maxsplit=1) for line in lines if line.strip().startswith('Command ')]
    if commands != [['Command', command]]:
        return False
    if lead is not None:
        sources = re.findall(r'(?m)^\s*Source\s+Project config - (.+)$', screen)
        if len(sources) != 1 or Path(sources[0].strip()).expanduser() != lead / '.codex/hooks.json':
            return False
    return True


@contextmanager
def browser(target):
    """Use a separate socket. Never send commands to an OpenRig terminal."""
    env = project_inventory._env()
    for name in ('TMUX', 'TMUX_PANE', 'CODEX_CI', 'CODEX_TOOL_CALL_ID'):
        env.pop(name, None)
    with tempfile.TemporaryDirectory(prefix='or-', dir='/tmp') as folder:
        socket = str(Path(folder) / 'review')

        def run(*args):
            return subprocess.run(['tmux', '-S', socket, '-f', '/dev/null', *args], env=env,
                                  text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL, check=True, timeout=3).stdout

        args = [target.binary, '--no-daemon', '-c', 'check_for_update_on_startup=false']
        if target.profile:
            args.extend(['-p', target.profile])
        args.extend(['-C', str(target.lead)])
        try:
            run('new-session', '-d', '-s', 'review', '-x', '300', '-y', '60',
                '-c', str(target.lead), *args)
            yield run
        finally:
            try:
                run('kill-server')
            except (OSError, subprocess.SubprocessError):
                pass


def _screen(run):
    return run('capture-pane', '-p', '-t', 'review').strip()


def navigate(run, command, on_wait, lead=None):
    """Navigate only recognized menu states; never choose Trust all."""
    deadline = time.monotonic() + 15
    previous = None
    seen = set()
    while time.monotonic() < deadline:
        if on_wait:
            on_wait()
        screen = _screen(run)
        if _detail(screen, command, lead):
            return screen
        if any(text in screen for text in ('Sign in with ChatGPT', 'Sign in with Device Code',
                                            'Provide your own API key')):
            raise Notice('Codex 로그인이 필요합니다 · 로그인 후 L로 다시 연결하세요')
        if 'Do you trust the contents of this directory' in screen:
            raise Notice('Lead 운영 폴더의 신뢰 설정을 확인한 뒤 L로 다시 연결하세요')
        if screen == previous:
            time.sleep(0.08)
            continue
        focus = next((s.strip() for s in screen.splitlines() if s.lstrip().startswith('›')), '')
        if ('Hooks need review' in screen and focus == '› 1. Review hooks'
                and 'Continue without trusting' in screen):
            key = 'Enter'
        elif ('Lifecycle hooks from config' in screen and 'enter review' in screen
              and re.match(r'^›\s+[A-Za-z]+\s+\d+', focus)):
            key = 'Enter' if focus.split()[1] == 'UserPromptSubmit' else 'Down'
        elif ('UserPromptSubmit hooks' in screen and
              re.match(r'^›\s+\[[!x ]\]\s+\d+\s+', focus)):
            key = 'Down'
        else:
            time.sleep(0.08)
            continue
        marker = (focus, key)
        if marker in seen or len(seen) > 80:
            break
        seen.add(marker)
        run('send-keys', '-t', 'review', key)
        previous = screen
        time.sleep(0.09)
    raise Notice('해당 훅을 열지 못했습니다 · Lead의 /hooks에서 명령을 확인하세요')


def review(target, hook, confirm, recheck, on_wait=None):
    """Relay one physical t from the review screen. Never write Codex trust data."""
    with browser(target) as run:
        screen = navigate(run, hook['command'], on_wait, target.lead)
        key = confirm(screen)
        if key != 't':
            return False
        recheck()
        if (project_hook.inspect(target.lead, target.seat) != hook
                or _screen(run) != screen or not _detail(screen, hook['command'], target.lead)):
            raise Notice('승인 대상이 바뀌었습니다 · L로 다시 확인하세요')
        run('send-keys', '-t', 'review', '-l', key)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            time.sleep(0.15)
            if on_wait:
                on_wait()
            current = _screen(run)
            if re.search(r'(?m)^\s*Trust\s+Trusted\s*$', current):
                if project_inventory.status(target.binary, target.lead, target.profile,
                                            hook['index'], hook['handler'], on_wait) == 'trusted':
                    return True
        raise Notice('승인 저장을 확인하지 못했습니다 · L로 다시 확인하세요')
