#!/usr/bin/python3
"""Herdr popup for local OpenRig teams."""
import curses as c
import http.client
import fcntl, json, os, pty, getpass, select, signal, subprocess, sys
import termios, time, tty, unicodedata, uuid
from collections import deque
from contextlib import contextmanager, ExitStack
from pathlib import Path

import projects
import recovery
import runtime_agy
import runtime_registry as runtimes
import localrig as policy
from localrig import RIG, Notice

ESCAPE_DELAY_MS = 150
IME_REPLACE_MS = 30
MOBILE_IDLE_MS = 350

class CloseDashboard(Exception):
    pass

keys=[]
leaders=set()
roster={}
addresses=set()
def display_address(k, row):
    if row.get('canonicalSessionName'):
        return row['canonicalSessionName']
    logical = k[1].replace('.', '-') if k[0].startswith('team-') else k[1]
    return logical+'@'+k[0]

def address(k):
    return display_address(k, roster[k])

def worker(k):
    if k in leaders: raise Notice('Lead는 종료할 수 없습니다')
    if not any(t==k[0] for t,n in leaders): raise Notice('Lead 미확인 · 종료 잠금')

def running(r):
    return r['sessionStatus']=='running'

previous = {}
def resources(on_wait=None):
    # Follow descendants of each tmux pane, counting shared pages proportionally.
    roots = {}
    for line in policy.run('tmux','list-panes','-a','-F','#{session_name} #{pane_pid}',on_wait=on_wait).splitlines():
        name,pid=line.rsplit(' ',1)
        if name in addresses: roots.setdefault(name,[]).append(int(pid))
    if sys.platform=='darwin':
        return policy.darwin_stats(roots,policy.run('/bin/ps','-axo','pid=,ppid=,rss=,pcpu=',on_wait=on_wait))
    children,ticks = {},{}
    for file in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields=file.read_text().rsplit(')',1)[1].split()
            pid=int(file.parent.name)
            children.setdefault(int(fields[1]),[]).append(pid)
            ticks[pid]=(fields[19],int(fields[11])+int(fields[12]))
        except (ValueError,IndexError,OSError): pass
    now=time.monotonic()
    result={}
    for name,stack in roots.items():
        mem=delta=0
        seen=set()
        stamp,old=previous.get(name,(now,{}))
        while stack:
            pid=stack.pop()
            if pid in seen or pid not in ticks: continue
            seen.add(pid)
            stack.extend(children.get(pid,[]))
            start,total=ticks[pid]
            if pid in old and old[pid][0]==start: delta+=max(0,total-old[pid][1])
            try:
                with open(f'/proc/{pid}/smaps_rollup') as f:
                    for line in f:
                        if line.startswith('Pss:'):
                            mem+=int(line.split()[1])
                            break
            except OSError: pass
        previous[name]=now,{i:ticks[i] for i in seen}
        cpu=delta*100/os.sysconf('SC_CLK_TCK')/(now-stamp) if now>stamp else None
        result[name]=(round(mem/1024) if mem else None,cpu)
    return result

def display_states(seats, jobs, on_wait=None):
    recovery.display_states(seats.values(),jobs,on_wait)


def snapshot(on_wait=None):
    global keys,leaders,roster,addresses
    seats=policy.fleet(on_wait=on_wait)
    order,roles=policy.discover(seats,policy.load_roles())
    active={r['canonicalSessionName'] for r in seats.values() if r['canonicalSessionName']}
    visible=active | {display_address(k,r) for k,r in seats.items() if k[0].startswith('team-')}
    jobs=[q for q in policy.queue(on_wait=on_wait) if {q['sourceSession'],q['destinationSession']} & visible]
    display_states(seats,jobs,on_wait)
    if jobs:
        import team_progress
        alerts = team_progress.pickup_display(jobs,Path.home()/'.local/state/openrig-dashboard/teams/master/tasks.sqlite')
        for row in seats.values():
            seat = row.get('canonicalSessionName')
            if seat in alerts and row.get('_display',('',))[0] in ('대기','확인 중'):
                row['_display'] = alerts[seat]
    keys,leaders,roster,addresses=order,roles,seats,active
    try: stats=resources(on_wait)
    except (OSError,ValueError,subprocess.SubprocessError): stats={}
    return seats,jobs,stats

def verified(k,on_wait=None):
    current=policy.fleet(on_wait=on_wait)
    r=current.get(k)
    if (not r or r['rigId']!=roster[k]['rigId'] or not r['canonicalSessionName']
        or r.get('runtime')!=roster[k].get('runtime')
        or r['canonicalSessionName']!=address(k) or '/' in address(k)
        or any(x.startswith('-') for x in (*k,address(k)))
        or policy.discover(current,policy.load_roles())[1]!=leaders):
        raise Notice('좌석이나 구성이 변경됨 · R로 갱신하세요')
    return r

def can_stop(k):
    r=verified(k)
    name=address(k)
    worker(k)
    if not policy.free(r): raise Notice('대기 상태와 복원 정보를 확인하세요')
    if any(name in (q['sourceSession'],q['destinationSession']) for q in policy.queue()):
        raise Notice('연결된 작업이 남아 있습니다')
    d=policy.rig('seat','status',name)
    a=d['activityState']
    if (d['origin']!='launched' or a['activity']!='idle-at-prompt' or a['needsInput']['count']
        or policy.rig('seat','held-messages',name)['total']):
        raise Notice('입력 또는 메시지 확인이 필요합니다')
    panes=policy.run('tmux','list-panes','-s','-t','='+name,'-F','#{pane_in_mode} #{session_attached}').strip()
    if panes!='0 0': raise Notice('연결된 터미널을 분리한 뒤 시도하세요')
    return r

def agy_change(k, observed, wake):
    # The caller holds the same idle lock used by Linux dashboard registration.
    manager = recovery.demand_root()
    managed = (manager/'manager.py').is_file()
    bridge = None if managed else recovery.idle_bridge()
    with ExitStack() as stack:
        if managed:
            lock = stack.enter_context((manager/'manager.lock').open('r+'))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Notice('자동 호출 관리자 실행 중 · 다시 시도하세요')
        def lookup():
            row = recovery.roster(None).get(k)
            if not row or any(row.get(f) != observed.get(f) for f in
                              ('rigId', 'canonicalSessionName', 'runtime')):
                raise Notice('AGY 좌석 변경 · 목록을 갱신하세요')
            return row
        row = lookup()
        if wake:
            return runtime_agy.wake(row, lookup, bridge)
        worker(k)
        if not policy.plan(*k) or not sleep_candidate(verified(k)):
            raise Notice('AGY 유휴 상태 또는 복원 계획 미확인')
        if managed:
            return recovery.sleep_worker(row, ())
        if bridge:
            return recovery.bridge_worker(row, (), bridge)
        raise Notice('AGY 자동 호출 연동 미확인 · 종료 보류')


def sleep_candidate(row):
    if runtimes.family(row) != 'agy':
        return policy.free(row)
    # AGY may lack the native identityVerdict. session_plan additionally checks
    # the host-specific live process, conversation, queue and terminal input.
    return (row.get('lifecycleState') == 'running' and running(row)
            and row.get('startupStatus') == 'ready' and row.get('needsAttention') is False
            and row.get('resumeTokenPresent') is True and row.get('hasAssignedWork') is False
            and row.get('assignedWorkCount') == row.get('pendingWorkCount') == 0
            and (row.get('identityVerdict') or {}).get('verdict') != 'mismatch')


def change(k,wake):
    policy.ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (policy.ROOT/'lock').open('w') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Notice('자동 점검 중입니다. 잠시 후 다시 시도하세요')
        r=verified(k)
        marker=policy.ROOT/address(k)
        if wake and running(r): raise Notice('이미 실행 중입니다')
        if not runtimes.adapter(r).supports('wake' if wake else 'sleep'):
            raise Notice('직접 호출·종료를 지원하지 않는 런타임입니다')
        if runtimes.family(r) == 'agy':
            return agy_change(k, r, wake)
        if not wake: worker(k)
        if not policy.plan(*k): raise Notice('개별 복원 계획을 확인할 수 없습니다')
        if wake:
            policy.run(RIG,'launch',*k)
            if not running(verified(k)): raise Notice('호출 결과를 확인하세요')
            marker.unlink(missing_ok=True)
            return '호출 완료'
        r=can_stop(k)
        if not policy.free(verified(k)): raise Notice('상태가 변경되어 중단했습니다')
        if (Path.home()/'.local/bin/rig-idle').is_file(): marker.write_text(r['rigId'])
        policy.run(RIG,'seat','stop',address(k),'--reason','Dashboard idle worker sleep')
        if not verified(k)['intentionallyStopped']: raise Notice('종료 결과를 확인하세요')
        return '휴면 전환 완료'

def batch_fleet(target=None):
    # Never treat a displayed idle label as permission to stop. Sample again
    # once if a queue-free Codex seat may be in the middle of a redraw.
    current = policy.fleet()
    order, roles = policy.discover(current, policy.load_roles())
    for k in order:
        if k in roles or (target is not None and k != target):
            continue
        r = current[k]
        if (r.get('runtime') == 'codex' and r.get('activity') == 'working'
                and r.get('needsAttention') is False and r.get('hasAssignedWork') is False
                and r.get('assignedWorkCount') == 0 and r.get('pendingWorkCount') == 0):
            time.sleep(5)
            current = policy.fleet()
            order, roles = policy.discover(current, policy.load_roles())
            break
    return current, order, roles


def batch_candidates(*, managed=False):
    current, order, roles = batch_fleet()
    rows = recovery.roster(None)
    ready, skipped = [], []
    for k in order:
        r = current[k]
        if k in roles or not running(r):
            continue
        name = r['canonicalSessionName']
        try:
            if not any(team == k[0] for team, _ in roles):
                raise Notice('Lead 미확인')
            row = rows[k]
            if (not name or name.startswith('-') or '/' in name or row['rigId'] != r['rigId']
                    or row['canonicalSessionName'] != name or row['nodeKind'] != 'agent'
                    or row.get('runtime') != r.get('runtime')
                    or not runtimes.adapter(row).supports('batch') or not sleep_candidate(r)):
                raise Notice('유휴 상태 또는 지원 런타임 미확인')
            if runtimes.family(row) == 'agy' and not managed and not recovery.idle_bridge():
                raise Notice('AGY 자동 호출 연동 없음')
            if managed:
                recovery.demand_record(row)
            tile = recovery.idle_tile(name)
            if recovery.session_plan(row, tile=tile) != 'stop' or not policy.plan(*k):
                raise Notice('종료 또는 복원 계획 미확인')
            ready.append((k, row, tile))
        except Notice as exc:
            skipped.append(f'{name} · {exc}')
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
            skipped.append(f'{name} · 검사 실패')
    return ready, skipped


def batch_stop(win):
    win.erase()
    put(win,2,1,'로컬 팀원 일괄 종료 검사 중…',1)
    win.refresh()
    root = recovery.demand_root()
    manager = root/'manager.lock'
    managed = (root/'manager.py').is_file()
    bridge = None if managed else recovery.idle_bridge()
    if managed and not manager.is_file():
        raise Notice('자동 호출 관리자 잠금 파일 미확인')
    ready, skipped = batch_candidates(managed=managed)
    lines = [row['canonicalSessionName'] + ' · ' + runtimes.label(row) + (' · Herdr 연결 종료' if tile else '')
             for _, row, tile in ready]
    if skipped:
        lines += ['', '보호 대상', *skipped]
    if not ready:
        ask(win,'종료 가능한 유휴 팀원이 없습니다','\n'.join(lines) or '실행 중인 팀원이 없습니다.',mode='detail')
        return '종료 대상 없음'
    if managed:
        lines.insert(0, '저장된 대화를 유지하고 Lead의 새 on-demand 작업이 오면 자동 호출합니다.')
    elif bridge:
        lines.insert(0, '저장된 대화를 유지하고 새 작업 배정 시 서버에서 자동 호출합니다.')
    else:
        lines.insert(0, '자동 호출 연동 없음 · 종료 후 W로 직접 호출하세요.')
    win.pending.clear()
    c.flushinp()
    action = '일괄 휴면' if managed or bridge else '일괄 종료'
    if not ask(win,f'유휴 팀원 {len(ready)}개 {action}', '\n'.join(lines)):
        return '일괄 종료 취소'
    results = []
    done = 0
    policy.ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    with ExitStack() as locks:
        paths = [policy.ROOT/'lock']
        if managed:
            paths.append(manager)
        for path in paths:
            lock = locks.enter_context(path.open('a'))
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise Notice('자동 점검 또는 다른 종료 작업 진행 중 · 다시 시도하세요')
        for i,(k,row,tile) in enumerate(ready,1):
            name = row['canonicalSessionName']
            win.erase()
            put(win,2,1,f'{i}/{len(ready)} 재검사 및 종료 · {name}',1)
            win.refresh()
            try:
                current, _, roles = batch_fleet(k)
                if (k in roles or not any(t == k[0] for t,_ in roles)
                        or current[k]['rigId'] != row['rigId'] or current[k]['canonicalSessionName'] != name
                        or current[k].get('runtime') != row.get('runtime')
                        or not sleep_candidate(current[k]) or not policy.plan(*k)):
                    raise Notice('역할 또는 상태 변경')
                if managed:
                    results.append(recovery.sleep_worker(row,tile))
                elif bridge:
                    results.append(recovery.bridge_worker(row,tile,bridge))
                else:
                    results.append(recovery.end_session(row,'stop',tile=tile))
                done += 1
            except Notice as exc:
                results.append(f'{name} · {exc}')
            except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
                results.append(f'{name} · 결과 미확인')
    label = '자동 호출 등록' if managed or bridge else '종료 확인'
    summary = f'{label} {done}/{len(ready)} · 사전 제외 {len(skipped)}'
    if done < len(ready):
        summary += ' · 미종료/미확인 '+str(len(ready)-done)
    ask(win,summary,'\n'.join(results),mode='detail')
    return summary


def assign(k,body,job_id,on_wait=None):
    if k not in leaders or not body.strip(): raise Notice('Lead와 작업 내용을 확인하세요')
    r=verified(k,on_wait)
    if not running(r) or r['startupStatus']!='ready': raise Notice('Lead가 준비되지 않았습니다')
    if os.getenv('OPENRIG_SESSION_NAME'): raise Notice('관리 좌석 내부에서는 배정할 수 없습니다')
    args=[RIG,'queue','create','--source',getpass.getuser()+'@external','--destination',address(k),
          '--id',job_id,'--tags','dashboard','--body','-','--json']
    try:
        policy.run(*args,body=body,timeout=25,on_wait=on_wait)
    except (OSError,subprocess.SubprocessError):
        raise Notice('등록 미확인 · 재전송 전 큐 확인\n'+job_id)

def terminal_input():
    """Handle popup shortcuts before any raw input reaches the seat."""
    data = os.read(0, 8192)
    while data:
        if b'\x03' in data:
            raise CloseDashboard
        if b'\x1d' in data:
            return b''
        if not data.endswith(b'\x1b'):
            return data
        # SSH can split a cursor or function key just after its Esc prefix.
        if not select.select([0], [], [], ESCAPE_DELAY_MS / 1000)[0]:
            raise CloseDashboard
        more = os.read(0, 8192)
        if not more:
            return b''
        data += more
    return b''


def attach(k, on_wait=None):
    if not running(verified(k,on_wait)): raise Notice('먼저 W로 호출하세요')
    # Only the temporary client owns this PTY. The seat has its own terminal.
    c.def_prog_mode()
    c.endwin()
    old=termios.tcgetattr(0)
    handler=signal.getsignal(signal.SIGWINCH)
    pid,fd=pty.fork()
    if pid==0:
        try:
            os.environ.pop('TMUX',None)
            os.execv(RIG,[RIG,'terminal','attach',address(k)])
        finally: os._exit(1)
    def resize(*_): fcntl.ioctl(fd,termios.TIOCSWINSZ,fcntl.ioctl(0,termios.TIOCGWINSZ,bytes(8)))
    try:
        resize()
        signal.signal(signal.SIGWINCH,resize)
        tty.setraw(0)
        while True:
            for src in select.select([0,fd],[],[])[0]:
                data=terminal_input() if src==0 else os.read(fd,8192)
                if not data: return
                os.write(fd if src==0 else 1,data)
    except OSError: pass
    finally:
        signal.signal(signal.SIGWINCH,handler)
        os.close(fd)
        termios.tcsetattr(0,termios.TCSADRAIN,old)
        os.waitpid(pid,0)
        c.reset_prog_mode()

def clean(s):
    return ''.join(ch if ch.isprintable() else ' ' for ch in str(s))
def width(ch): return 2 if unicodedata.east_asian_width(ch) in 'WF' else 1
def clip(s,n):
    out=[]
    for ch in clean(s):
        n-=width(ch)
        if n<0: break
        out.append(ch)
    return ''.join(out)
def wrap(s,n):
    result=[]
    while s and n>2:
        part=clip(s,n)
        result.append(part)
        s=s[len(part):]
    return result

def put(win,y,x,s,color=0,bold=False):
    h,w=win.getmaxyx()
    if 0<=y<h and 0<=x<w-1:
        try: win.addstr(y,x,clip(s,w-x-1),c.color_pair(color)|(c.A_BOLD if bold else 0))
        except c.error: pass


class DashboardWindow:
    """Keep keys typed during a refresh in order, including wide characters."""

    def __init__(self, win):
        self.screen = win
        self.pending = deque()

    def __getattr__(self, name):
        return getattr(self.screen, name)

    def get_wch(self):
        return self.pending.popleft() if self.pending else self.screen.get_wch()

    def show_progress(self, job_id):
        h, _ = self.getmaxyx()
        self.erase()
        put(self, 0, 1, '작업 등록 중…', 1, True)
        put(self, 1, 1, job_id, 3)
        put(self, 3, 1, '다시 보내기 전에 작업 큐를 확인하세요.', 4)
        put(self, h-1, 1, 'Esc / X  창 닫기', 1, True)
        self.refresh()

    @contextmanager
    def responsive_wait(self, job_id=None):
        def poll():
            # Return to the CLI deadline even during a large paste.
            for _ in range(64):
                try:
                    key = self.screen.get_wch()
                except c.error:
                    return
                if key in ('x', 'X', '\x1b', '\x03'):
                    raise CloseDashboard
                if job_id is None:
                    self.pending.append(key)
                elif key == c.KEY_RESIZE:
                    self.show_progress(job_id)

        self.timeout(0)
        try:
            if job_id is not None:
                # Do not replay any buffered actions after submitting a task.
                self.pending.clear()
                self.show_progress(job_id)
            yield poll
        finally:
            self.timeout(250)


def input_lines(text, columns):
    # Keep a margin for the terminal's composition cursor at the right edge.
    lines = []
    start = used = 0
    for i, ch in enumerate(text):
        cells = width(ch)
        if used + cells > columns:
            lines.append(text[start:i])
            start, used = i, 0
        used += cells
    lines.append(text[start:])
    return lines


def delete_input_character(text):
    # Ten-key IMEs replace a consonant + araea (or double araea) with
    # one backspace. Unlike modern syllables, NFC leaves this pair split.
    if (len(text) >= 2 and '\u1100' <= text[-2] <= '\u1112'
            and text[-1] in ('\u119e', '\u11a2')):
        return text[:-2]
    return text[:-1]


def read_line(win, title, *, require_text=False):
    text = ''
    geometry = None
    previous = []
    mobile = False
    recent = deque(maxlen=12)
    old_cursor = None
    win.timeout(-1)
    try:
        try:
            old_cursor = c.curs_set(1)
        except c.error:
            pass
        while True:
            h, w = win.getmaxyx()
            if geometry != (h, w):
                geometry = (h, w)
                previous = []
                win.erase()
                put(win, 1, 2, title, 1, True)
                put(win, h-2, 2, 'Enter  검토   Ctrl+U  지우기   Esc  취소', 4)
            if h >= 7 and w >= 10:
                # Keep diagnostics out of the draft, including on narrow screens.
                show_codes = mobile and h >= 8
                if show_codes:
                    win.move(2, 2)
                    win.clrtoeol()
                    codes = []
                    remaining = w - 6
                    for ch in reversed(text[-8:]):
                        code = f'{ord(ch):04X}'
                        if len(code) > remaining:
                            break
                        codes.append(code)
                        remaining -= len(code) + 1
                    put(win, 2, 2, 'U+ ' + ' '.join(reversed(codes)), 4)
                display = text.replace(' ', '·') if mobile else text
                lines = input_lines(display, w-5)[-max(1, h-6):]
                # Keep the real terminal cursor at the edit point, including
                # when the input method sends a key with no committed text.
                for i in range(max(len(lines), len(previous))):
                    line = lines[i] if i < len(lines) else ''
                    old = previous[i] if i < len(previous) else ''
                    if line != old:
                        win.move(3+i, 2)
                        win.clrtoeol()
                        if line:
                            put(win, 3+i, 2, line)
                        # Repaint overwritten wide cells, including the trailing half.
                        if mobile or (not line.startswith(old) and any(width(ch) == 2 for ch in old)):
                            win.redrawln(3+i, 1)
                if require_text:
                    if mobile:
                        win.move(h-3, 2)
                        win.clrtoeol()
                        put(win, h-3, 2, '모바일 수신키 ' + ''.join(recent), 3)
                    else:
                        put(win, h-3, 2, 'Tab  모바일 입력 · 수신키 표시', 3)
                previous = lines
                win.move(2+len(lines), 2+sum(width(ch) for ch in lines[-1]))
            win.refresh()
            key = win.get_wch()
            while True:
                if key == c.KEY_RESIZE:
                    geometry = None
                    break
                if key == '\x1b':
                    return ''
                if key in ('\n', '\r', c.KEY_ENTER):
                    if text.strip() or not require_text:
                        return text.strip()
                    break
                if key == '\t' and require_text:
                    mobile = not mobile
                    recent.clear()
                    geometry = None
                    break
                if key == '\x15':
                    text = ''
                    recent.clear()
                    break
                deleting = key in (c.KEY_BACKSPACE, '\x7f', '\b')
                if deleting:
                    text = delete_input_character(text)
                elif isinstance(key, str) and key.isprintable():
                    # Compose conjoining Hangul jamo without rewriting unrelated
                    # parts of a task, such as a literal file name.
                    if '\u1161' <= key <= '\u1175' or '\u11a8' <= key <= '\u11c2':
                        candidate = text[:-1] + unicodedata.normalize('NFC', text[-1:] + key)
                    else:
                        candidate = text + key
                    if len(candidate) <= 2000:
                        text = candidate
                else:
                    break

                # In mobile mode leave the terminal untouched throughout a
                # burst, including the first jamo and all intermediate edits.
                if mobile:
                    recent.append('<' if deleting else '_' if key == ' ' else key)
                elif not deleting:
                    break
                win.timeout(MOBILE_IDLE_MS if mobile else IME_REPLACE_MS)
                try:
                    key = win.get_wch()
                except c.error:
                    break
                finally:
                    win.timeout(-1)
    finally:
        if old_cursor is not None:
            c.curs_set(old_cursor)
        win.timeout(250)


def conversation(win, question, body, *, project_input=False):
    """A fresh typed reply on the last page is the only affirmative input."""
    reply = ''
    page = 0
    if isinstance(win,DashboardWindow):
        win.pending.clear()
        c.flushinp()
    win.timeout(-1)
    try:
        while True:
            h,w = win.getmaxyx()
            win.erase()
            if h<10 or w<38:
                put(win,0,0,'38열 × 10행 이상 필요 · Esc 보류',4)
                win.refresh()
                if win.get_wch() in ('\x1b','\x03'):
                    return None
                continue
            lines = [part for line in body.split('\n') for part in (wrap(line,w-5) or [''])]
            lines.extend(['',*wrap('Master  '+question,w-5)])
            size = h-6
            last = (len(lines)-1)//size
            page = min(page,last)
            put(win,0,1,f'Master Lead 대화  {page+1}/{last+1}',1,True)
            for i,line in enumerate(lines[page*size:(page+1)*size]):
                put(win,2+i,2,line)
            tail = clip(reply[::-1],w-12)[::-1] if project_input else reply
            put(win,h-3,2,'나  › '+tail+'▏' if page==last else '→ 다음 페이지',1,True)
            hint = 'Enter 입력 · Esc 종료' if project_input else '승인 / 거절 + Enter · Esc 보류'
            put(win,h-2,2,hint if page==last else '← → 이동 · Esc 보류',4)
            win.refresh()
            key = win.get_wch()
            if key in ('\x1b','\x03'):
                return None
            if key in (c.KEY_LEFT,c.KEY_RIGHT,c.KEY_RESIZE):
                reply = ''
                if key!=c.KEY_RESIZE:
                    page = max(0,min(last,page+(1 if key==c.KEY_RIGHT else -1)))
            elif page==last:
                if key in ('\n','\r',c.KEY_ENTER):
                    if project_input:
                        if reply.strip():
                            return reply.strip()
                        continue
                    answer = reply.strip().lower()
                    if answer in ('승인','approve','거절','reject'):
                        return answer in ('승인','approve')
                    reply = ''
                elif key in (c.KEY_BACKSPACE,'\x7f','\b'):
                    reply = delete_input_character(reply)
                elif key=='\x15':
                    reply = ''
                elif isinstance(key,str) and key.isprintable() and len(reply)<(2100 if project_input else 12):
                    reply = unicodedata.normalize('NFC',reply+key)
    finally:
        win.timeout(250)


def ask(win,title,body=None,*,mode='confirm'):
    if body is None:
        return read_line(win, title, require_text=mode=='assignment')
    if mode=='conversation':
        return conversation(win,title,body)
    hint = {
        'confirm': 'Y  확인   그 외  취소',
        'detail': '아무 키나 눌러 돌아가기',
        'assignment': 'Y 등록   N 목록   Esc / X 닫기',
        'assignment_error': 'Tab 작업 큐   N 목록   Esc / X 닫기',
    }[mode]
    page=0
    win.timeout(-1)
    try:
        while True:
            h,w=win.getmaxyx()
            win.erase()
            put(win,1,2,title,1,True)
            lines=[
                part for line in body.split('\n') for part in (wrap(line,w-5) or [''])]
            size=max(1,h-6)
            pages=max(1,(len(lines)+size-1)//size)
            page=min(page,pages-1)
            visible=lines[page*size:(page+1)*size]
            for i,line in enumerate(visible): put(win,3+i,2,line)
            if pages>1: put(win,h-3,2,f'← →  {page+1}/{pages}',3)
            put(win,h-2,2,hint,4)
            win.refresh()
            key=win.get_wch()
            if key==c.KEY_RESIZE: continue
            if key==c.KEY_RIGHT:
                page=min(pages-1,page+1)
                continue
            if key==c.KEY_LEFT:
                page=max(0,page-1)
                continue
            if mode in ('assignment', 'assignment_error'):
                # Extra line endings from the task must never reach seat Enter.
                if key in ('\x1b', '\x03', 'x', 'X'): raise CloseDashboard
                if key in ('n', 'N'): return False
                if mode=='assignment' and key in ('y', 'Y'): return True
                if mode=='assignment_error' and key=='\t': return True
                continue
            return key in ('Y','y')
    finally: win.timeout(250)

def pick_project(win, current):
    import project_picker
    return project_picker.pick(win, current, ui=sys.modules[__name__])


def draw(win,data,idx,queue_mode,pos,msg,project=None):
    seats,jobs,stats=data
    h,w=win.getmaxyx()
    win.erase()
    n=sum(running(r) for r in seats.values())
    mem=sum(x[0] or 0 for x in stats.values())
    put(win,0,1,'OPENRIG  /  M 복구·업데이트  B 보류',1,True)
    if w>=50: put(win,0,w-12,time.strftime('%H:%M:%S'),3)
    metric='RSS' if sys.platform=='darwin' else 'PSS'
    total=str(mem) if mem else '—'
    put(win,1,1,f'일반 좌석 실행 {n}/{len(seats)}  열린 큐 {len(jobs)}  {metric} {total} MiB  {os.uname().nodename.split(".")[0]}',2)
    if h<10 or w<48:
        put(win,3,1,'M 관리 · 48열 × 10행 이상으로 늘려 주세요',4)
        put(win,h-1,1,'Esc / X 닫기',1)
        win.refresh()
        return
    label=project or '미선택'
    if project and clip(label,w-16)!=label:
        label='…/'+Path(project).name
    put(win,2,1,'P 프로젝트  '+label,1,True)
    if queue_mode:
        put(win,3,1,'작업 큐   /   B 전체 보류 항목 관리',1,True)
        if not jobs: put(win,5,2,'열린 작업이 없습니다.',3)
        size=max(1,h-10)
        start=max(0,pos-size+1)
        for i,q in enumerate(jobs[start:start+size],start):
            put(win,4+i-start,1,('› ' if i==pos else '  ')+
                f"{q['state']:<12} {q['destinationSession']}  {q.get('summary') or q['qitemId']}",5 if i==pos else 0)
        if jobs:
            q=jobs[pos]
            put(win,h-6,1,q['qitemId'],1)
            put(win,h-5,1,f"{q['sourceSession']} → {q['destinationSession']}",3)
            put(win,h-4,1,q.get('summary') or q.get('displayText') or '')
        put(win,h-1,1,'↑↓ 이동   Enter 상세   Tab 좌석   R 갱신   X 닫기',1)
    else:
        put(win,3,2,'팀 / 좌석',3)
        put(win,3,25,'상태',3)
        put(win,3,36,'작업',3)
        put(win,3,41,'런타임' if w < 68 else '  MiB',3)
        if w >= 68:
            put(win,3,51,'CPU',3)
            put(win,3,61,'런타임',3)
        size=h-8
        start=max(0,min(idx-size//2,len(keys)-size))
        for i,k in enumerate(keys[start:start+size],start):
            y=i-start+4
            team,node=k
            r=seats[k]
            lead=k in leaders
            role=('  └ '+node if any(t==team for t,n in leaders) else team+' / '+node)
            if lead:
                role='★ '+team+(' / '+node if len(team)+len(node)<=17 else ' Lead')
            label,color=r.get('_display') or recovery.seat_state(r,{})
            if team.startswith('team-') and r.get('sessionStatus') is None and not r.get('canonicalSessionName'):
                label,color='기동 전',3
            count=sum(q['destinationSession']==address(k) for q in jobs)
            ram,cpu=stats.get(address(k),(None,None))
            if i==idx: put(win,y,0,' '*(w-1),5)
            def cell(x,s,p=0): put(win,y,x,s,5 if i==idx else p,lead)
            cell(0,'›' if i==idx else ' ')
            cell(2,clip(role,22),1 if lead else 0)
            cell(25,label,color)
            cell(36,str(count) if count else '·',4 if count else 3)
            if w >= 68:
                cell(41,f'{ram:5}' if ram is not None else '    ·',3)
                cell(49,f'{cpu:5.1f}%' if cpu is not None else '    ·',3)
            cell(61 if w >= 68 else 41,runtimes.label(r),3)
        if keys:
            put(win,h-4,1,address(keys[idx]),3)
            if not msg:
                put(win,h-3,1,'접속 중 Esc / Ctrl+C 닫기 · Ctrl+] 목록',3)
        else: put(win,5,1,'표시할 로컬 작업 좌석이 없습니다.',3)
        put(win,h-2,1,'T 팀 관리  Q 배정  Enter 접속  W 호출  S 휴면',1)
        put(win,h-1,1,'A 일괄 휴면  ↑↓ 이동  Tab 큐  R 갱신  X 닫기',1)
    if msg: put(win,h-3,1,msg,4,True)
    win.refresh()

def queue_text(value):
    return ''.join(ch if ch.isprintable() else ' ' for ch in str(value or ''))


def blocked_detail(win, row):
    item_id = row['qitemId']
    blocker = queue_text(row.get('blockedOn'))
    lines = [item_id, '담당  '+queue_text(row.get('destinationSession')),
             '요청  '+queue_text(row.get('sourceSession')), '보류  '+blocker,
             '변경  '+queue_text(row.get('tsUpdated'))]
    if blocker == 'external:codex-hook-review':
        for tag in row.get('tags') or []:
            if tag.startswith('prompt-destination:'):
                lines.append('검토 대상  '+queue_text(tag.split(':',1)[1]))
                break
        lines += ['Codex Hook 검토 요청 · 대상 좌석에서 확인하세요.',
                  '여기서 처리해도 Hook은 승인되지 않습니다.']
    if blocker.startswith('qitem-'):
        lines.append('선행 작업이 끝나야 재개할 수 있습니다.')
    lines.append(queue_text(row.get('body') or row.get('summary') or row.get('displayText')))
    if row.get('bodyTruncated'):
        lines.append('본문 일부 생략 · rig queue show '+item_id+' --full')
    actions = [('back', '목록으로 돌아가기')]
    if blocker and not blocker.startswith('qitem-'):
        actions.append(('resume', '보류 해제 · 담당자에게 재개 요청'))
    actions.append(('close', '종료 · 후속 작업 없음'))
    index = offset = 0
    while True:
        h, w = win.getmaxyx()
        win.erase()
        put(win, 0, 1, '보류 항목 처리', 1, True)
        for i, (_, label) in enumerate(actions):
            put(win, i+2, 1, ('› ' if i == index else '  ')+label, 5 if i == index else 1)
        parts = [part for line in lines for part in wrap(line, w-3)]
        size = max(1, h-8)
        offset = min(offset, max(0, len(parts)-size))
        for i, part in enumerate(parts[offset:offset+size]):
            put(win, i+6, 1, part, 3)
        put(win, h-1, 1, '↑↓ 선택  Enter 검토  ←→ 본문  Esc 목록', 1)
        win.refresh()
        win.timeout(-1)
        key = win.get_wch()
        if key in ('\x1b','x','X','\x03'):
            return ''
        if key in (c.KEY_RIGHT, c.KEY_LEFT, c.KEY_NPAGE, c.KEY_PPAGE):
            offset = max(0, offset + (size if key in (c.KEY_RIGHT,c.KEY_NPAGE) else -size))
        if key in (c.KEY_DOWN, c.KEY_UP, '\t'):
            index = (index + (-1 if key == c.KEY_UP else 1)) % len(actions)
        if key not in ('\n','\r',c.KEY_ENTER):
            continue
        action, label = actions[index]
        if action == 'back':
            return ''
        policy.blocked_snapshot(row)
        note = read_line(win, '해제 근거 입력' if action == 'resume' else '종료 사유 입력', require_text=True)
        if not note:
            continue
        effect = ('진행 중으로 전환하고 담당자에게 알림을 요청합니다.' if action == 'resume'
                  else '이 항목을 완료 처리합니다. 재개 요청은 보내지 않습니다.')
        win.pending.clear()
        c.flushinp()
        if ask(win, label, '\n'.join([effect, '처리 좌석  '+policy.OPERATOR, *lines[:4], '처리 근거  '+note])):
            return policy.handle_blocked(row, action, note)


def blocked_panel(win):
    index = 0
    message = ''
    refresh = True
    try:
        while True:
            if refresh:
                rows = policy.blocked_items()
                index = min(index, max(0, len(rows)-1))
                refresh = False
            h, w = win.getmaxyx()
            win.erase()
            put(win, 0, 1, f'보류 항목  {len(rows)}건  /  Kernel · 일반 좌석', 1, True)
            size = max(1, (h-6)//2)
            start = max(0, index-size+1)
            if not rows:
                put(win, 3, 1, '보류된 큐 항목이 없습니다.', 2)
            for i, row in enumerate(rows[start:start+size], start):
                y = 2 + (i-start)*2
                title = queue_text(row['destinationSession'])+'  '+queue_text(row.get('tsUpdated'))[:10]
                put(win, y, 1, ('› ' if i == index else '  ')+title, 5 if i == index else 1)
                put(win, y+1, 3, queue_text(row.get('blockedOn') or row.get('summary') or row['qitemId']), 3)
            for i, part in enumerate(wrap(message, w-3)[:2]):
                put(win, h-3+i, 1, part, 2)
            put(win, h-1, 1, '↑↓ 선택  Enter 상세·처리  R 갱신  Esc 뒤로', 1)
            win.refresh()
            win.timeout(-1)
            key = win.get_wch()
            if key in ('\x1b','x','X','\x03'):
                return
            if key in ('r','R'):
                refresh = True
                message = ''
            if key in (c.KEY_DOWN,c.KEY_UP,'\t') and rows:
                index = (index + (-1 if key == c.KEY_UP else 1)) % len(rows)
            if key in ('\n','\r',c.KEY_ENTER) and rows:
                selected = rows[index]
                row = policy.queue_item(selected['qitemId'])
                if row.get('state') != 'blocked':
                    message = '이미 변경된 항목입니다.'
                else:
                    try:
                        message = blocked_detail(win, row)
                    except Notice as exc:
                        message = str(exc)
                refresh = True
    finally:
        win.timeout(250)


def session_panel(win):
    index = 0
    message = ''
    refresh = True
    try:
        while True:
            if refresh:
                rows = recovery.session_rows()
                index = min(index, max(0,len(rows)-1))
                refresh = False
            h,w = win.getmaxyx()
            win.erase()
            put(win,0,1,'세션 종료·정리  /  로컬 Codex',1,True)
            put(win,1,1,'연결이 끊겨도 자동 종료하지 않습니다.',3)
            size = max(1,h-8)
            start = max(0,index-size+1)
            if not rows:
                put(win,3,1,'정리할 세션이 없습니다.',2)
            for i,row in enumerate(rows[start:start+size],start):
                if row['sessionStatus'] != 'running':
                    state = '끊김'
                elif (row.get('identityVerdict') or {}).get('verdict') != 'verified':
                    state = '점검'
                elif row.get('assignedWorkCount') or row.get('terminalActive'):
                    state = '보호'
                else:
                    state = '실행'
                title = state+'  '+queue_text(row['canonicalSessionName'])
                put(win,3+i-start,1,('› ' if i == index else '  ')+title,5 if i == index else 1)
            if rows:
                selected = rows[index]
                put(win,h-5,1,'시작  '+queue_text(selected.get('sessionStartedAt') or '미확인'),3)
            for i,part in enumerate(wrap(message or 'Enter로 작업·입력·터미널 상태를 검사합니다.',w-3)[:3]):
                put(win,h-4+i,1,part,2)
            put(win,h-1,1,'↑↓ 선택  Enter 검사  R 갱신  Esc 뒤로',1)
            win.refresh()
            win.timeout(-1)
            key = win.get_wch()
            if key in ('\x1b','x','X','\x03'):
                return
            if key in ('r','R'):
                refresh = True
                message = ''
            if key in (c.KEY_DOWN,c.KEY_UP,'\t') and rows:
                index = (index+(-1 if key == c.KEY_UP else 1)) % len(rows)
                message = ''
            if key not in ('\n','\r',c.KEY_ENTER) or not rows:
                continue
            try:
                action = recovery.session_plan(selected)
                if action == 'clean':
                    title = '끊긴 연결 기록 정리'
                    detail = '남은 연결 정보를 정리합니다. 좌석은 다시 실행하지 않습니다.'
                else:
                    title = '실행 중인 세션 종료'
                    detail = '이 좌석의 Codex와 tmux를 종료합니다. 직접 다시 시작할 때까지 중지될 수 있습니다.'
                lines = [queue_text(selected['canonicalSessionName']), detail,
                         '저장된 대화와 좌석 등록은 삭제하지 않습니다.']
                if selected['rigName'] == 'kernel':
                    lines.append('Kernel 기능 일부를 사용할 수 없게 됩니다.')
                win.pending.clear()
                c.flushinp()
                if ask(win,title,'\n'.join(lines)):
                    message = recovery.end_session(selected,action)
                else:
                    message = '취소했습니다.'
            except Notice as exc:
                message = str(exc)
            except (KeyError,ValueError,OSError,subprocess.SubprocessError):
                message = '세션 상태 미확인 · 목록을 다시 확인하세요.'
            refresh = True
    finally:
        win.timeout(250)


def agy_action(win, action, title, progress, confirm):
    import agy_versions
    progress('AGY 설치 버전 및 공식 배포 버전 조회 중…')
    if action == 'agy_status':
        return agy_versions.status_lines()
    operation = {'agy_update':'update', 'agy_rollback':'rollback'}[action]
    try:
        plan = agy_versions.prepare(operation)
    except agy_versions.NoPrevious:
        if operation != 'rollback':
            raise
        version = read_line(win, '백업 없음 · 복원할 AGY 버전 입력 (x.y.z)')
        if not version:
            return []
        progress('AGY 이전 배포 버전 확인 중…')
        plan = agy_versions.prepare(operation, version=version)
    if not confirm(title, plan.lines):
        return []
    progress('AGY 다운로드 및 설치 파일 검증 중…')
    return agy_versions.apply(plan)


def management_panel(win,dedicated=False):
    import management as mg
    import fleet_codex as fleet

    def progress(message):
        win.erase()
        put(win,0,1,'OPENRIG   /   로컬 관리',1,True)
        for i,line in enumerate(wrap(message,win.getmaxyx()[1]-3)):
            put(win,i+2,1,line,2,True)
        win.refresh()

    def cancel():
        return False

    def confirm(title,lines):
        win.pending.clear()
        c.flushinp()
        return ask(win,title,'\n'.join(lines))

    section=''
    selected=follow=""
    offset=0
    result=[]
    refresh=True
    next_check=0
    data=None
    try: c.mousemask(c.BUTTON1_CLICKED | c.BUTTON1_PRESSED)
    except c.error: pass
    try:
        while True:
            if refresh or time.monotonic()>=next_check:
                last = data
                try:
                    data=mg.info()
                except (OSError,ValueError,KeyError) as exc:
                    result=['전용 버전 설정 확인 필요',type(exc).__name__]
                    data=(None,None,None,False)
                if refresh or data!=last:
                    progress('이 장비의 Kernel 및 일반 좌석 확인 중…')
                report=mg.seats(fleet.output,data[0])
                sampled=time.strftime('%H:%M:%S')
                try:
                    held_count = str(len(policy.blocked_items()))+'건'
                except (Notice, ValueError, KeyError, OSError, subprocess.SubprocessError):
                    held_count = '조회 실패'
                refresh=False
                next_check=time.monotonic()+15
            labels=mg.menu(data,report,held_count,section,follow)
            idx=next((i for i,pair in enumerate(labels) if pair[0]==selected),0)
            selected=labels[idx][0]
            h,w=win.getmaxyx()
            win.erase()
            put(win,0,1,'OPENRIG   /   '+('macOS' if sys.platform=='darwin' else 'Linux')+'   /   '+mg.section_title(section),1,True)
            if w>=52: put(win,0,w-10,sampled,3)
            agy_menu = section=='agy_versions'
            header = (['AGY 좌석  '+str(report.agy)+'개', '설치 경로  ~/.local/bin/agy',
                       '작업을 마친 뒤 AGY를 휴면 처리하세요.'] if agy_menu else mg.header(data)+report.summary)
            compact = section in ('updates', 'codex', 'master_pj')
            if compact:
                header = ['업데이트 대상을 선택하세요.' if section=='updates' else 'Codex  · '+mg.update_status(data, report)]
            if section=='master_pj':
                header = ['Master 전용 프로젝트 선택 · $pj']
            for i,line in enumerate(header):
                warning = (i==2 and not data[3] and not agy_menu) or (i==3 and (report.pending or report.unknown))
                put(win,1+i,1,line,4 if warning else 2 if i==3 else 0,i in (0,3,4))
            top=3 if compact else 5 if agy_menu else (7 if h>=len(labels)+12 else 6)
            for i,(_,label) in enumerate(labels):
                put(win,top+i,1,('› ' if i==idx else '  ')+label,5 if i==idx else 1,i==idx)
            start=top+len(labels)+1
            help_lines = (['설치 파일을 바꾸기 전에 대상 버전을 확인합니다.',
                           '복원 후 AGY가 자체 업데이트될 수 있습니다.'] if agy_menu else report.lines)
            if compact:
                help_lines = []
            lines=[part for line in (result or help_lines) for part in wrap(line,w-3)]
            size=max(1,h-start-1)
            offset=min(offset,max(0,len(lines)-size))
            for i,line in enumerate(lines[offset:offset+size]):
                put(win,start+i,1,line,3 if i else 2,i==0)
            hint='↑↓ 선택  Enter 실행  R 갱신'
            if not section and held_count=='0건' and len(lines)<=size: hint+='  B 보류'
            if len(lines)>size: hint+='  PgDn'
            hint+=('  Esc 목록' if result or section else '  X 닫기' if dedicated else '  Esc 뒤로')
            put(win,h-1,1,hint,1)
            win.refresh()
            win.timeout(1000)
            try: key=win.get_wch()
            except c.error: continue
            if isinstance(key,str): key=key.lower()
            if key in ('x','\x1b','\x03'):
                if result:
                    result,offset,follow=[],0,''
                    continue
                if section:
                    section,selected=mg.parent_menu(section)
                    continue
                if dedicated and key=='\x1b':
                    continue
                return
            if key in (c.KEY_NPAGE,c.KEY_PPAGE):
                offset=max(0,offset+(size if key==c.KEY_NPAGE else -size))
                continue
            if key in (c.KEY_DOWN,c.KEY_UP,'\t'):
                idx=(idx+(-1 if key==c.KEY_UP else 1))%len(labels)
                selected=labels[idx][0]
                continue
            if key==c.KEY_MOUSE:
                try: _,x,y,_,state=c.getmouse()
                except c.error: continue
                if not (state and top<=y<top+len(labels) and x>0): continue
                idx=y-top
            elif key=='r':
                result,offset,refresh,follow,selected=[],0,True,'',''
                continue
            elif key not in ('b','\n','\r',c.KEY_ENTER): continue
            action,title=('blocked','보류 항목') if key=='b' else labels[idx]
            result,offset,selected,follow=[],0,'',''
            if action in mg.SECTIONS:
                section=action
                refresh=action in ('updates','codex_versions','codex_seats')
                continue
            if action=='back':
                section,selected=mg.parent_menu(section)
                continue
            try:
                if action in ('guide','resume'):
                    result,follow=mg.guided(data,fleet.output,progress,cancel,confirm,action=='resume')
                elif action=='blocked':
                    blocked_panel(win)
                    follow='retry'
                elif action=='recover':
                    if confirm(title,['이 장비의 데몬과 Kernel, Lead를 복구합니다.',
                                      '실행 중인 좌석은 유지합니다.']):
                        result=recovery.recover(progress,cancel)
                elif action=='sessions':
                    session_panel(win)
                    follow='retry'
                elif action=='continuity':
                    issues=[]
                    result=recovery.continuity_report(progress,issues)
                    if issues: follow='sessions'
                elif action=='update_history':
                    selected=action
                    result=mg.seat_updates.lines()
                elif action=='cancel_updates':
                    if confirm(title,['이 장비에서 대기 중인 Codex 자동 재시도를 모두 취소합니다.']):
                        mg.seat_updates.cancel_pending()
                        selected='update_history'
                        result=mg.seat_updates.lines()
                elif action=='diagnose':
                    result=mg.diagnose(data,fleet.output,progress)
                    follow=mg.next_step(data,result)
                elif action=='restart':
                    progress('재시작 가능 여부 확인 중 · 변경 없음')
                    summary=[]
                    recovery.restart_stamp(cancel,summary)
                    if confirm(title,summary+['이 장비의 OpenRig 연결이 일시 중단됩니다.',
                                      '진행 중인 작업과 입력·승인 대기는 재시작을 막습니다.',
                                      '기존 좌석은 이전 버전으로 남을 수 있습니다.',
                                      '복구 후 미적용 좌석을 별도로 업데이트하세요.']):
                        result=recovery.restart(progress,cancel)
                        follow='retry'
                elif action=='show':
                    policy.local_only()
                    hook=recovery.adapter_path()
                    if not hook: raise Notice('로컬 어댑터를 확인하세요.')
                    progress('실행 중인 에이전트 연결 중')
                    result=policy.run(str(hook),'show').splitlines()
                elif action in ('pj_status','pj_repair'):
                    import pj_link
                    selected=action
                    policy.local_only()
                    if action=='pj_status':
                        result=pj_link.inspect_link()
                    elif conversation(win,'Master의 $pj 연결을 복구할까요?',
                                      '관리 중인 스킬과 실행 파일을 동기화하고 누락된 훅을 연결합니다. '
                                      '사용자 파일과 실행 중인 좌석을 유지합니다.'):
                        result=pj_link.inspect_link(write=True,repair=True)
                elif action=='compat':
                    selected=action
                    import runtime_compat
                    progress('런타임별 버전과 검증 기록 확인 중')
                    result=runtime_compat.lines()
                elif action in ('agy_status','agy_update','agy_rollback'):
                    result=agy_action(win,action,title,progress,confirm)
                elif action=='agy_repair':
                    result=recovery.agy_repair(progress,confirm)
                elif action=='rig':
                    selected=action
                    progress('OpenRig CLI 설치 버전 및 npm 배포 버전 조회 중…')
                    pair=mg.rig_versions()
                    result=['OpenRig CLI    '+pair[0]+'   /   npm    '+pair[1]]
                    if not mg.newer(*pair):
                        result.append('업데이트 없음')
                    elif confirm(title,result+['npm 전역 설치를 변경합니다. 실행 중인 데몬은 중지하지 않습니다.']):
                        progress('OpenRig CLI 업데이트 준비 중')
                        result=mg.upgrade_rig(pair)
                elif action=='refresh':
                    selected='refresh'
                elif action in ('update','apply','rollback'):
                    if confirm(title,mg.confirm(action,data)):
                        result=mg.execute(action,data,fleet.output,progress,cancel)
                refresh=True
            except (Notice,RuntimeError,ValueError,OSError,KeyError,subprocess.SubprocessError,http.client.HTTPException) as exc:
                reason=str(exc) if isinstance(exc,(Notice,RuntimeError,ValueError)) else type(exc).__name__
                label='데몬 재시작 보류' if action=='restart' and isinstance(exc,Notice) else '처리 결과 확인 필요'
                result=[label,reason[:240]]
                if section in ('agy_versions','updates','codex_versions','codex_seats','master_pj'):
                    selected=action
                elif '작업 보류' in reason or '보류된 작업' in reason:
                    follow='blocked'
                elif '대화' in reason or '프로세스' in reason:
                    follow='sessions'
                else:
                    follow='retry'
                refresh=True
            finally:
                if follow:
                    section=''
                    selected=follow if follow in ('blocked','sessions') else ''
                c.flushinp()
    finally:
        try: c.mousemask(0)
        except c.error: pass
        win.timeout(250)


def main(win):
    win = DashboardWindow(win)
    c.curs_set(0)
    if hasattr(c, 'set_escdelay') and 'ESCDELAY' not in os.environ:
        c.set_escdelay(ESCAPE_DELAY_MS)
    c.use_default_colors()
    for i,fg in enumerate([c.COLOR_CYAN,c.COLOR_GREEN,c.COLOR_WHITE,c.COLOR_YELLOW,c.COLOR_BLACK],1):
        c.init_pair(i,fg,c.COLOR_CYAN if i==5 else -1)
    win.timeout(250)
    pj_notice=''
    if __name__=='__main__' and os.getenv('OPENRIG_DASHBOARD_SMOKE')!='1':
        import pj_link
        state=pj_link.auto_connect()
        if pj_link.TRUST in state:
            pj_notice=pj_link.TRUST
        elif state[0]=='Master $pj 연결 보류':
            pj_notice='Master $pj 연결 보류 · M → 업데이트 관리 → Codex → Master $pj'

    if __name__=='__main__' and sys.argv[1:]==['manage']:
        management_panel(win, dedicated=True)
        return
    idx=pos=0
    queue_mode=False
    data=None
    msg=pj_notice
    try:
        project,_=projects.load()
    except Notice as exc:
        project=None
        msg=str(exc)
    due=0
    valid=False
    put(win,1,2,'좌석 확인 중…   Esc / X 닫기',1)
    win.refresh()
    while True:
        if time.monotonic()>=due:
            try:
                selected=keys[idx] if keys else None
                with win.responsive_wait() as poll:
                    data=snapshot(on_wait=poll)
                idx=keys.index(selected) if selected in keys else 0
                valid=True
                if msg.startswith('조회 실패'): msg=''
                pos=min(pos,max(0,len(data[1])-1))
            except CloseDashboard:
                return
            except Exception as exc:
                valid=False
                msg='조회 실패 · '+(str(exc) if isinstance(exc,Notice) else type(exc).__name__)
            due=time.monotonic()+5
            if os.getenv('OPENRIG_DASHBOARD_SMOKE')!='1':
                import team_panel
                try:
                    msg=team_panel.pending_dialog(sys.modules[__name__],win) or msg
                except Exception as exc:
                    msg='Master 대화 확인 필요 · '+str(exc)
        if data: draw(win,data,idx,queue_mode,pos,msg,project)
        else:
            put(win,0,1,'M 복구·업데이트   R 재시도   X 닫기',1,True)
            put(win,3,1,msg,4)
            win.refresh()
        if os.getenv('OPENRIG_DASHBOARD_SMOKE')=='1':
            if not valid: raise RuntimeError('no snapshot')
            policy.CONFIG.mkdir(mode=0o700,parents=True,exist_ok=True)
            (policy.CONFIG/'smoke.ok').write_text(str(len(data[0])))
            return
        try: key=win.get_wch()
        except c.error: continue
        if isinstance(key,str): key=key.lower()
        if key in ('x','\x1b','\x03'): return
        if key=='b':
            try:
                blocked_panel(win)
                msg=''
            except (Notice,ValueError,KeyError,OSError,subprocess.SubprocessError) as exc:
                msg=str(exc) if isinstance(exc,Notice) else '보류 항목 조회 실패'
            due=0
            win.clear()
            continue
        if key=='t':
            try:
                import team_panel
                team_panel.panel(sys.modules[__name__], win, project)
            except CloseDashboard:
                return
            except Exception as exc:
                msg='팀 관리 확인 필요 · '+str(exc)
            due=0
            win.clear()
            continue
        if key=='m':
            management_panel(win)
            due=0
            win.clear()
            continue
        if key=='r': due=0
        if key=='p':
            try:
                project=pick_project(win,project)
                msg=''
            except (Notice,OSError) as exc:
                msg=str(exc)
                try:
                    project,_=projects.load()
                except Notice:
                    project=None
            due=0
            continue
        if not data or not keys: continue
        if win.getmaxyx()[0]<10 or win.getmaxyx()[1]<48: continue
        if key=='\t': queue_mode=not queue_mode
        if key in (c.KEY_UP,c.KEY_DOWN,'j','k'):
            step=1 if key in (c.KEY_DOWN,'j') else -1
            if queue_mode: pos=(pos+step)%max(1,len(data[1]))
            else: idx=(idx+step)%len(keys)
            if valid: msg=''
        enter=key in ('\n','\r',c.KEY_ENTER)
        if queue_mode:
            if enter and data[1]:
                q=data[1][pos]
                ask(win,q['qitemId'],str(q.get('displayText') or q.get('summary') or q['state']),mode='detail')
            continue
        if not valid or not (enter or key in ('w','s','q','a')): continue
        k=keys[idx]
        try:
            if key=='a':
                msg=batch_stop(win)
            elif key=='q':
                msg=''
                import team_manager as tm
                if (tm.ROOT/'enabled').is_file():
                    policy.local_only()
                    if not project:
                        raise Notice('P에서 프로젝트를 선택하세요')
                    body=ask(win,'작업 입력  →  Master Lead',mode='assignment')
                    if body:
                        import team_panel
                        projects.task(project,body)
                        ledger=tm.Ledger()
                        try:
                            msg=team_panel.register(sys.modules[__name__],win,ledger,project,body)
                        finally:
                            ledger.db.close()
                    continue
                lead=policy.target(k,leaders)
                label=Path(project).name if project else '프로젝트 미선택'
                body=ask(win,'작업 입력  →  '+address(lead)+' · '+label,mode='assignment')
                if body:
                    request=projects.task(project,body)
                    if ask(win,'작업 배정  →  '+address(lead),request,mode='assignment'):
                        projects.task(project,body)  # Recheck the folder after the review dialog.
                        job_id='dashboard-'+uuid.uuid4().hex[:16]
                        with win.responsive_wait(job_id) as poll:
                            assign(lead,request,job_id,on_wait=poll)
                        return
            elif enter:
                with win.responsive_wait() as poll:
                    attach(k,on_wait=poll)
                # Keys buffered before raw mode belong to the old screen.
                win.pending.clear()
                win.clear()
                msg='대시보드로 돌아왔습니다'
            else:
                wake=key=='w'
                if not wake: worker(k)
                if ask(win,address(k),'이 좌석을 호출할까요?' if wake else '이 유휴 팀원을 종료할까요? W로 다시 호출할 수 있습니다.'):
                    win.erase()
                    put(win,2,2,'처리 중  ·  '+address(k),1)
                    win.refresh()
                    msg=change(k,wake)
        except CloseDashboard: return
        except (Notice,ValueError) as exc: msg=str(exc)
        except Exception as exc: msg='실행 결과 확인 필요 · '+type(exc).__name__
        if key=='q':
            if msg:
                try:
                    queue_mode=ask(win,'작업 배정 확인 필요',msg,mode='assignment_error')
                except CloseDashboard:
                    return
            draw(win,data,idx,queue_mode,pos,msg,project)
        due=0

if __name__=='__main__':
    try: c.wrapper(main)
    except KeyboardInterrupt: pass
