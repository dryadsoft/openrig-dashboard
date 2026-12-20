import unittest, os
from unittest.mock import Mock, patch
import tempfile
from pathlib import Path
import team_manager as tm
import dashboard as d
import localrig as p

class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(tm, 'ROOT', Path(folder.name).resolve())
        root.start()
        self.addCleanup(root.stop)
        ledger = patch.object(tm, 'Ledger')
        self.ledger = ledger.start()
        self.addCleanup(ledger.stop)
        self.rows={('starter',n):dict(rigId='abc',sessionStatus='running',
            startupStatus='ready',needsAttention=False,activity='idle',canonicalSessionName=n.replace('.','-')+'@starter')
            for n in ['dev.build','dev.qa','dev.review','dev.agy','orch.lead']}
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            d.snapshot()

    def test_pickup_display_preserves_work_and_approval(self):
        row=self.rows[('starter','dev.qa')]
        seat=row['canonicalSessionName']
        job=dict(sourceSession='dashboard@external',destinationSession=seat)
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}), \
                patch.object(p,'queue',return_value=[job]),patch.object(d,'resources',return_value={}), \
                patch('team_progress.pickup_display',return_value={seat:('복구 중',4)}):
            d.snapshot()
            self.assertEqual(row['_display'][0],'복구 중')
            row['activity']='working'
            d.snapshot()
            self.assertEqual(row['_display'][0],'작업 중')
            row['needsAttention']=True
            d.snapshot()
            self.assertEqual(row['_display'][0],'확인 필요')

    def test_local(self):
        with patch.object(p,'rig',return_value=[dict(id='other',selected=True)]):
            with self.assertRaises(p.Notice): p.fleet()

    def test_topology(self):
        self.assertEqual(len(d.keys),5)
        self.assertEqual(d.keys[0],('starter','orch.lead'))
        self.assertEqual(p.target(d.keys[-1],d.leaders),d.keys[0])
        with self.assertRaises(p.Notice): d.worker(d.keys[0])
        with self.assertRaises(p.Notice): p.target(d.keys[-1],set())
        with self.assertRaises(p.Notice): p.target(d.keys[-1],{d.keys[0],d.keys[1]})
        self.assertEqual(p.discover(self.rows,{'starter':['dev.qa']})[1],{('starter','dev.qa')})
        self.assertEqual(d.clip('가나다',5),'가나')

    def test_mac(self):
        output='1 0 10 0.0\n21 1 2048 2.5\n22 21 1024 3.0\n23 22 1024 4.0\n'
        with patch.object(d.sys,'platform','darwin'),patch.object(p,'run',side_effect=['orch-lead@starter 21',output]):
            self.assertEqual(d.resources(),{'orch-lead@starter':(4,9.5)})

    def test_assign(self):
        with patch.dict(os.environ,{'OPENRIG_SESSION_NAME':''}),patch.object(d,'verified',return_value=self.rows[d.keys[0]]),patch.object(d.subprocess,'run') as call:
            d.assign(d.keys[0],'시장 조사 $(echo test)','dashboard-test')
            self.assertIn('orch-lead@starter',call.call_args.args[0])
            self.assertEqual(call.call_args.kwargs['input'],'시장 조사 $(echo test)')
            with self.assertRaises(d.Notice): d.assign(d.keys[1],'bad','test')
            self.assertEqual(call.call_count,1)

    def test_master_assignment_uses_local_ledger(self):
        (tm.ROOT / 'enabled').touch()
        win = Mock()
        win.getmaxyx.return_value = (24, 80)
        win.get_wch.side_effect = ['q', '일', '\n', '승', '인', '\n', 'x']
        project = str(tm.ROOT)
        with patch.dict(os.environ, {'OPENRIG_DASHBOARD_SMOKE':'0'}), \
                patch.object(d, 'c'), patch.object(d, 'put'), patch.object(d, 'draw'), \
                patch.object(d.projects, 'load', return_value=(project, [project])), \
                patch.object(d, 'snapshot', return_value=(self.rows, [], {})), \
                patch.object(p, 'local_only') as local, patch.object(d, 'assign') as assign:
            d.main(win)
        local.assert_called_once()
        assign.assert_not_called()
        request = self.ledger.return_value.request
        request.assert_called_once()
        self.assertEqual(request.call_args.args[::2], (project, '일'))
        self.ledger.return_value.db.close.assert_called_once()

    def test_assignment_popup(self):
        for confirm,error,reads in [('y',None,4), ('n',None,5), ('Y',p.Notice('등록 미확인'),5)]:
            with self.subTest(confirm=confirm,error=error):
                win=Mock()
                win.getmaxyx.return_value=(24,80)
                win.get_wch.side_effect=['q','일','\n',confirm,'x']
                with patch.dict(os.environ,{'OPENRIG_DASHBOARD_SMOKE':'0'}), \
                     patch.object(d,'c'), patch.object(d,'put') as put, patch.object(d,'draw'), \
                     patch.object(d.projects,'load',return_value=(None,[])), \
                     patch.object(d,'snapshot',return_value=(self.rows,[],{})), \
                     patch.object(d,'attach') as attach, \
                     patch.object(d,'assign',side_effect=error) as assign:
                    d.main(win)
                attach.assert_not_called()
                self.assertEqual(win.get_wch.call_count,reads)
                self.assertEqual(assign.call_count,0 if confirm=='n' else 1)
                if error:
                    self.assertIn(str(error), [a.args[3] for a in put.call_args_list])

    def test_enter_in_task_flow_never_attaches_to_seat(self):
        error = p.Notice('등록 미확인 · dashboard-test')
        for sequence, failure, submissions, queue in [
            ('q\r\n\n한글\n\n\ny', None, 1, False),
            ('Q작업\r\n\r\x1b', None, 0, False),
            ('q작업\ny\n\ny\x1b', error, 1, False),
            ('q작업\ny\n\t', error, 1, True),
        ]:
            with self.subTest(sequence=sequence):
                win = Mock()
                win.getmaxyx.return_value = (20, 50)
                win.get_wch.side_effect = list(sequence + 'x')
                with patch.dict(os.environ, {'OPENRIG_DASHBOARD_SMOKE':'0'}), \
                     patch.object(d, 'c'), patch.object(d, 'put') as put, \
                     patch.object(d, 'draw') as draw, patch.object(d, 'attach') as attach, \
                     patch.object(d.projects, 'load', return_value=(None, [])), \
                     patch.object(d, 'snapshot', return_value=(self.rows, [], {})), \
                     patch.object(d, 'assign', side_effect=failure) as assign:
                    d.main(win)
                attach.assert_not_called()
                self.assertEqual(assign.call_count, submissions)
                self.assertEqual(draw.call_args.args[3], queue)
                self.assertEqual(win.get_wch.call_count, len(sequence) + int(queue))
                if failure:
                    self.assertIn(str(failure), [a.args[3] for a in put.call_args_list])
                elif submissions:
                    self.assertEqual(assign.call_args.args[:2], (d.keys[0], '한글'))

    def test_close_during_assignment(self):
        for close in ('x', 'X', '\x1b', '\x03'):
            with self.subTest(close=close):
                win = Mock()
                win.getmaxyx.return_value = (15, 60)
                win.get_wch.side_effect = ['q', '일', '\n', 'y', 'y', 'q', d.c.KEY_RESIZE, close]
                with patch.dict(os.environ, {'OPENRIG_SESSION_NAME':'', 'OPENRIG_DASHBOARD_SMOKE':'0'}), \
                     patch.object(d, 'c', KEY_RESIZE=d.c.KEY_RESIZE, error=d.c.error), \
                     patch.object(d, 'put') as put, patch.object(d, 'draw'), \
                     patch.object(d.projects, 'load', return_value=(None, [])), \
                     patch.object(d, 'snapshot', return_value=(self.rows, [], {})) as snapshot, \
                     patch.object(d, 'verified', return_value=self.rows[d.keys[0]]), \
                     patch.object(p.subprocess, 'Popen') as start:
                    child = start.return_value.__enter__.return_value
                    child.communicate.side_effect = p.subprocess.TimeoutExpired('rig', 0.1)
                    child.poll.return_value = None
                    d.main(win)
                start.assert_called_once()
                self.assertEqual(start.call_args.args[0][1:3], ('queue', 'create'))
                self.assertEqual(child.communicate.call_args.args, ('일',))
                child.kill.assert_called_once()
                snapshot.assert_called_once()
                win.timeout.assert_called_with(250)
                lines = [a.args[3] for a in put.call_args_list]
                self.assertEqual(lines.count('작업 등록 중…'), 2)
                self.assertIn('Esc / X  창 닫기', lines)

    def test_close_during_lead_verification_does_not_submit(self):
        win = d.DashboardWindow(Mock())
        win.getmaxyx.return_value = (10, 48)
        win.screen.get_wch.return_value = 'x'
        with patch.object(d, 'put'), patch.object(p, 'run') as run:
            def stalled(*args, on_wait):
                on_wait()
            run.side_effect = stalled
            with self.assertRaises(d.CloseDashboard), win.responsive_wait('dashboard-test') as poll:
                d.assign(d.keys[0], '작업', 'dashboard-test', on_wait=poll)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[1:3], ('host', 'ls'))

    def test_close_during_refresh(self):
        win = Mock()
        win.get_wch.return_value = '\x1b'
        with patch.object(d, 'c'), patch.object(d, 'put'), \
             patch.object(d.projects, 'load', return_value=(None, [])), \
             patch.object(p, 'run', side_effect=lambda *args, on_wait: on_wait()) as run:
            d.main(win)
        run.assert_called_once()
        win.get_wch.assert_called_once()
        win.timeout.assert_called_with(250)

    def test_refresh_preserves_typing_and_navigation(self):
        screen = Mock()
        win = d.DashboardWindow(screen)
        keys = [d.c.KEY_DOWN, 'q', '한', '글', '\n']
        screen.get_wch.side_effect = keys + [d.c.error()]
        with win.responsive_wait() as poll:
            poll()
        self.assertEqual([win.get_wch() for _ in keys], keys)

    def test_wait_resumes_same_command_and_sends_body_once(self):
        with patch.object(p.subprocess, 'Popen') as start:
            child = start.return_value.__enter__.return_value
            child.communicate.side_effect = [p.subprocess.TimeoutExpired('rig', 0.1),
                                             (None, None)]
            child.returncode = 0
            poll = Mock()
            p.run('rig', 'queue', 'create', body='요청', on_wait=poll)
        start.assert_called_once()
        poll.assert_called_once()
        self.assertEqual([a.args for a in child.communicate.call_args_list], [('요청',), (None,)])
        child.kill.assert_not_called()

    def test_command_deadline_is_not_reset_by_polling(self):
        with patch.object(p.subprocess, 'Popen') as start, \
             patch.object(p.time, 'monotonic', side_effect=[0, 0, 25]):
            child = start.return_value.__enter__.return_value
            child.communicate.side_effect = p.subprocess.TimeoutExpired('rig', 0.1)
            child.poll.return_value = None
            with self.assertRaises(p.subprocess.TimeoutExpired):
                p.run('rig', 'queue', 'create', on_wait=Mock(), timeout=25)
        child.kill.assert_called_once()

    def test_redraw_only_affects_display(self):
        row = dict(self.rows[d.keys[1]], runtime='codex', activity='working',
                   hasAssignedWork=False, assignedWorkCount=0, pendingWorkCount=0,
                   agentActivity={'state':'running'})
        for now, expected in ((0,'확인 중'),(1,'확인 중'),(5,'작업 중')):
            with patch.object(d.time,'monotonic',return_value=now):
                d.display_states({1:row},[])
                self.assertEqual(row['_display'][0],expected)
                self.assertEqual(row['activity'],'working')
        row.update(activity='idle')
        d.display_states({1:row},[])
        self.assertEqual(row['_display'][0],'대기')
        row.update(activity='working',hasAssignedWork=True)
        d.display_states({1:row},[])
        self.assertEqual(row['_display'][0],'작업 중')

    def test_batch_excludes_lead_busy_and_unverified(self):
        import recovery
        rows = {k:dict(v,nodeKind='agent',runtime='codex') for k,v in self.rows.items()}
        with patch.object(p,'fleet',return_value=rows), patch.object(p,'load_roles',return_value={}), \
             patch.object(p,'free',side_effect=[False,True,True,True]), patch.object(p,'plan',return_value=True), \
             patch.object(recovery,'roster',return_value=rows),patch.object(recovery,'idle_tile',return_value=()), \
             patch.object(recovery,'session_plan',side_effect=['stop','clean',p.Notice('보호')]):
            ready, skipped = d.batch_candidates()
            self.assertEqual([k for k,_,_ in ready],[d.keys[2]])
            self.assertEqual(len(skipped),3)

    def test_batch_resamples_a_pulse_once(self):
        k = d.keys[1]
        pulse = dict(self.rows[k],runtime='codex',activity='working',hasAssignedWork=False,
                     pendingWorkCount=0,assignedWorkCount=0)
        first = dict(self.rows)
        first[k] = pulse
        with patch.object(p,'fleet',side_effect=[first,self.rows,first,first]), \
             patch.object(p,'load_roles',return_value={}),patch.object(d.time,'sleep') as wait:
            self.assertEqual(d.batch_fleet(k)[0][k]['activity'],'idle')
            self.assertEqual(d.batch_fleet(k)[0][k]['activity'],'working')
            self.assertEqual(wait.call_count,2)

    def test_batch_cancel_and_recheck(self):
        import recovery, tempfile
        ready = [(k,self.rows[k],()) for k in d.keys[1:4]]
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'ROOT',d.Path(tmp)), \
             patch.object(p,'HOME',d.Path(tmp)),patch.object(p,'CONFIG',d.Path(tmp)),patch.object(d,'put'),patch.object(d,'c'), \
             patch.object(d,'batch_candidates',return_value=(ready,[])),patch.object(d,'ask',side_effect=[False,True,False]), \
             patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}), \
             patch.object(p,'free',side_effect=[False,True,True]),patch.object(p,'plan',return_value=True), \
             patch.object(recovery,'end_session',side_effect=[p.Notice('변경'),'완료']) as end:
            self.assertIn('취소',d.batch_stop(Mock()))
            end.assert_not_called()
            self.assertIn('1/3',d.batch_stop(Mock()))
            self.assertEqual([a.args[0] for a in end.call_args_list],[r for _,r,_ in ready[1:]])

    def test_only_unattended_herdr_tile(self):
        import recovery
        with patch.object(recovery.time,'time',return_value=2000):
            for client in ('a 9 1999','a 9 1\na 8 2','b 9 1'):
                with patch.object(p,'run',return_value=client), self.assertRaises(p.Notice):
                    recovery.idle_tile('a')
            for owner in ('bash','herdr'):
                with patch.object(p,'run',side_effect=['a 9 1','8','7 /bin/sh -c cmd openrig-tile a /bin/tmux',owner]):
                    if owner == 'herdr':
                        self.assertEqual(recovery.idle_tile('a'),('9','1','8','7'))
                    else:
                        with self.assertRaises(p.Notice): recovery.idle_tile('a')

    def test_busy(self):
        with patch.object(d,'verified',return_value={'lifecycleState':'running','sessionStatus':'running','startupStatus':'ready','activity':'working'}):
            with self.assertRaises(d.Notice): d.can_stop(d.keys[1])

    def test_empty(self):
        with patch.object(p,'fleet',return_value={}),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            self.assertEqual(d.snapshot(),({},[],{}))
            self.assertFalse(d.keys)

class SeatTerminal(unittest.TestCase):
    def test_close_keys_do_not_reach_seat(self):
        for key in (b'\x1b', b'\x1b\x1b', b'\x03', b'abc\x03', b'abc\x1b'):
            with self.subTest(key=key), patch.object(d.os, 'read', return_value=key), \
                 patch.object(d.select, 'select', return_value=([], [], [])):
                with self.assertRaises(d.CloseDashboard):
                    d.terminal_input()

    def test_detach_is_not_close(self):
        with patch.object(d.os, 'read', return_value=b'\x1d'):
            self.assertEqual(d.terminal_input(), b'')

    def test_escape_sequences_and_typing_pass_through(self):
        for data in (b'\x1b[A', b'\x1bOP', b'\x1b[200~paste\x1b[201~', '한글 qX'.encode()):
            with self.subTest(data=data), patch.object(d.os, 'read', return_value=data):
                self.assertEqual(d.terminal_input(), data)

    def test_split_arrow_is_not_escape(self):
        with patch.object(d.os, 'read', side_effect=[b'\x1b', b'[B']), \
             patch.object(d.select, 'select', return_value=([0], [], [])):
            self.assertEqual(d.terminal_input(), b'\x1b[B')

    def test_attach_closes_only_the_temporary_client(self):
        for key in (b'\x1b', b'\x03'):
            with self.subTest(key=key), patch.object(d, 'c') as curses, \
                 patch.object(d, 'verified', return_value={'sessionStatus':'running'}), \
                 patch.object(d, 'termios') as term, patch.object(d, 'tty'), \
                 patch.object(d, 'signal'), patch.object(d, 'fcntl'), \
                 patch.object(d.pty, 'fork', return_value=(1234, 7)), \
                 patch.object(d.select, 'select', side_effect=[([0], [], []), ([], [], [])]), \
                 patch.object(d, 'os') as system:
                system.read.return_value = key
                with self.assertRaises(d.CloseDashboard):
                    d.attach(('example', 'lead'))
                system.write.assert_not_called()
                system.close.assert_called_once_with(7)
                system.waitpid.assert_called_once_with(1234, 0)
                term.tcsetattr.assert_called_once_with(0, term.TCSADRAIN, term.tcgetattr.return_value)
                curses.reset_prog_mode.assert_called_once()


class TaskInput(unittest.TestCase):
    def edit(self, sequence, columns=80):
        from unittest.mock import Mock, call
        win = Mock()
        win.getmaxyx.return_value = (15, columns)
        win.get_wch.side_effect = sequence
        with patch.object(d, 'put'), patch.object(d.c, 'curs_set', return_value=0) as cursor:
            result = d.ask(win, '작업 입력')
        self.assertEqual(cursor.call_args_list, [call(1), call(0)])
        win.timeout.assert_called_with(250)
        return result, win

    def test_korean_cursor(self):
        result, win = self.edit(list('한글 ABC\n'))
        self.assertEqual(result, '한글 ABC')
        win.move.assert_called_with(3, 10)
        win.erase.assert_called_once()

    def test_composition_and_backspace(self):
        result, win = self.edit(list('지우기\x15한글!\x7f 수정\n'))
        self.assertEqual(result, '한글 수정')
        win.move.assert_called_with(3, 11)

    def test_mobile_ime_replaces_syllable_without_intermediate_cursor_move(self):
        result, win = self.edit(list('ABCㅎ\x7f하\b한  글\n'), 10)
        self.assertEqual(result, 'ABC한  글')
        # Each replacement stays at the right edge until the next line starts.
        self.assertEqual(win.refresh.call_count, 10)
        self.assertEqual(win.redrawln.call_count, 2)
        win.move.assert_called_with(4, 6)

    def test_mobile_mode_waits_for_idle_and_shows_received_keys_only_in_prompt(self):
        win = Mock()
        win.getmaxyx.return_value = (18, 50)
        win.get_wch.side_effect = [*'\tㅇ\x7fㅁ\x7f며\x7f면 ', d.c.error(), *'화면\ny']
        with patch.object(d, 'put') as put, patch.object(d.c, 'curs_set', return_value=0):
            self.assertEqual(d.ask(win, '작업 입력', mode='assignment'), '면 화면')
        self.assertEqual(win.refresh.call_count, 3)
        win.timeout.assert_any_call(d.MOBILE_IDLE_MS)
        put.assert_any_call(win, 15, 2, '모바일 수신키 ㅇ<ㅁ<며<면_', 3)
        self.assertEqual(win.get_wch(), 'y')

    def test_termius_ten_key_trace_preserves_draft_and_repaints_append(self):
        win = Mock()
        win.getmaxyx.return_value = (18, 50)
        trace = 'ㄱ\b기\b깃\b깅\b기ㅎ\b후'
        win.get_wch.side_effect = [*'\t앱에 경로찾', d.c.error(), *trace, d.c.error(), '\n']
        with patch.object(d, 'put') as put, patch.object(d.c, 'curs_set', return_value=0):
            result = d.ask(win, '작업 입력', mode='assignment')
        self.assertEqual(result, '앱에 경로찾기후')
        put.assert_any_call(win, 3, 2, '앱에·경로찾기후')
        put.assert_any_call(win, 15, 2, '모바일 수신키 ㄱ<기<깃<깅<기ㅎ<후', 3)
        put.assert_any_call(win, 2, 2, 'U+ C571 C5D0 0020 ACBD B85C CC3E AE30 D6C4', 4)
        self.assertEqual(win.redrawln.call_count, 2)
        win.move.assert_called_with(3, 17)

    def test_mobile_clear_toggle_and_cancel(self):
        for keys, expected in [('\t연\x15면\t 화면\n', '면 화면'), ('\t면\x1b', ''),
                               ('\t들어가면  화면이\n', '들어가면  화면이')]:
            win = Mock()
            win.getmaxyx.return_value = (18, 50)
            win.get_wch.side_effect = list(keys)
            with patch.object(d, 'put'), patch.object(d.c, 'curs_set', return_value=0):
                self.assertEqual(d.ask(win, '작업 입력', mode='assignment'), expected)

    def test_ten_key_araea_replacement_does_not_leave_initials(self):
        # A ten-key keyboard cycles through araea and double araea before ㅕ.
        syllable = '\u1106\u119e\x7f\u1106\u11a2\x7f며\x7f면'
        for prefix in ('', '\t'):
            with self.subTest(mobile=bool(prefix)):
                win = Mock()
                win.getmaxyx.return_value = (18, 50)
                keys = prefix + '들어가' + syllable + ' 화' + syllable + 'ㅇ\x7f이'
                win.get_wch.side_effect = [*keys, *([d.c.error()] if prefix else []), '\n']
                with patch.object(d, 'put'), patch.object(d.c, 'curs_set', return_value=0):
                    result = d.ask(win, '작업 입력', mode='assignment')
                self.assertEqual(result, '들어가면 화면이')
                win.move.assert_called_with(3, 17)

    def test_delete_only_the_pending_hangul_cluster(self):
        for initial in ('ᄀ', 'ᄆ', 'ᄒ'):
            for vowel in ('\u119e', '\u11a2'):
                result, _ = self.edit(['앞', ' ', initial, vowel, d.c.KEY_BACKSPACE, '\n'])
                self.assertEqual(result, '앞')
        for literal in ('ㅁㅁ면', 'ᄆ면', 'A', '한', '  B'):
            result, _ = self.edit(list('앞' + literal + '\u119e\b\n'))
            self.assertEqual(result, '앞' + literal)

    def test_mobile_myeon_at_wrap_boundary(self):
        for syllable in ('면', '면', 'ㅁ\x7f며\x7f면', 'ㅁ\b머\b며\b면'):
            with self.subTest(syllable=syllable):
                result, win = self.edit(list('들어가' + syllable + ' 화' + syllable + '이\n'), 12)
                self.assertEqual(result, '들어가면 화면이')
                win.move.assert_called_with(5, 4)

    def test_mobile_ime_backspace_timeout_and_repeated_delete(self):
        result, win = self.edit(['가', '나', '다', d.c.KEY_BACKSPACE, d.c.error(),
                                 '라', '\x7f', '\x7f', '면', '\n'])
        self.assertEqual(result, '가면')
        win.move.assert_called_with(3, 6)
        win.timeout.assert_any_call(d.IME_REPLACE_MS)

    def test_backspace_before_review_or_cancel(self):
        self.assertEqual(self.edit(list('한글\x7f\n'))[0], '한')
        self.assertEqual(self.edit(list('한글\x7f\x1b'))[0], '')

    def test_wrap_and_resize(self):
        result, win = self.edit(['한','글','a',d.c.KEY_RESIZE,'끝','\n'], 10)
        self.assertEqual(result, '한글a끝')
        win.move.assert_called_with(4, 4)
        self.assertEqual(win.erase.call_count, 2)

    def test_cancel(self):
        result, _ = self.edit(list('취소\x1b'))
        self.assertEqual(result, '')


class Projects(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(tm, 'ROOT', Path(folder.name).resolve())
        root.start()
        self.addCleanup(root.stop)
        ledger = patch.object(tm, 'Ledger')
        self.ledger = ledger.start()
        self.addCleanup(ledger.stop)
        from tempfile import TemporaryDirectory
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = d.Path(self.temp.name)
        env = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root/'xdg')})
        env.start()
        self.addCleanup(env.stop)
        which = patch.object(d.projects.shutil, 'which', return_value=None)
        which.start()
        self.addCleanup(which.stop)
        cfg = patch.object(p, 'CONFIG', self.root/'settings')
        cfg.start()
        self.addCleanup(cfg.stop)
        self.app = self.root/'group'/'factory'/'apps'/'한글 app'
        self.app.mkdir(parents=True)
        (self.app/'.git').touch()
        (self.app.parents[1]/'.git').mkdir()

    def test_manual_only(self):
        path = str(self.app.resolve())
        d.projects.save(path, [])
        self.assertEqual(d.projects.load(), (None, []))
        with patch.object(d.Path, 'iterdir', side_effect=AssertionError('unexpected scan')):
            self.assertIsNone(self.pick(['\x1b']))

    def test_unregister(self):
        path = str(self.app.resolve())
        other = str(self.root.resolve())
        d.projects.save(path, [path, other])
        self.assertEqual(self.pick(['\x18', 'n', '\x1b'], path), path)
        self.assertEqual(d.projects.load(), (path, [path, other]))
        self.assertIsNone(self.pick(['\x18', 'y', '\x1b'], path))
        self.assertEqual(d.projects.load(), (None, [other]))
        self.assertTrue(self.app.is_dir())

    def pick(self, sequence, current=None):
        from unittest.mock import Mock
        win = Mock()
        win.getmaxyx.return_value = (15, 80)
        win.get_wch.side_effect = sequence
        with patch.object(d, 'put'):
            return d.pick_project(win, current)

    def test_select_and_clear(self):
        self.assertEqual(d.projects.load(), (None, []))
        path = str(self.app.resolve())
        d.projects.save(None, [path])
        self.assertEqual(self.pick(list('APP\n')), path)
        self.assertEqual(d.projects.load(), (path, [path]))
        self.assertEqual(self.pick(['\x1b'], path), path)
        self.assertIsNone(self.pick(['\x04'], path))
        self.assertEqual(d.projects.load(), (None, [path]))

    def test_folder_navigation(self):
        base = self.root/'Documents/workspace'
        app = base/'factory'/'apps'/'한글 앱'
        app.mkdir(parents=True)
        (base/'file.txt').touch()
        with patch('project_browser._start_folder', return_value=base.resolve()):
            keys = ['+', d.c.KEY_DOWN, '\n', d.c.KEY_DOWN, d.c.KEY_RIGHT,
                    d.c.KEY_LEFT, '\n', '한', ' ', d.c.KEY_F2, '\n']
            self.assertEqual(self.pick(keys), str(app.resolve()))
            self.assertEqual(d.projects.load(), (str(app.resolve()), [str(app.resolve())]))
            self.assertEqual(self.pick(['+', 'f', '\n', '\n']), str(app.parents[1].resolve()))

    def test_browser_cancel_and_no_match(self):
        with patch('project_browser._start_folder', return_value=self.root.resolve()):
            self.assertIsNone(self.pick(list('+missing\n \x1b\x1b')))
            self.assertEqual(d.projects.load(), (None, []))
            self.assertEqual(self.pick(['+', '\n']), str(self.root.resolve()))

    def test_manual(self):
        path = str(self.root.resolve())
        for _ in range(2):
            self.assertEqual(self.pick(list('+\x0c'+path+'\n')), path)
        self.assertEqual(d.projects.load(), (path, [path]))
        self.assertEqual(self.pick(list('+\x0crelative\n\x1b\x1b'), path), path)
        self.assertEqual(d.projects.load(), (path, [path]))

    def test_request(self):
        path = str(self.app.resolve())
        body = '조사 $(echo test)'
        self.assertEqual(d.projects.task(None, body), body)
        self.assertEqual(d.projects.task(path, body), f'프로젝트 경로: {path}\n작업 요청: {body}')
        self.app.rename(self.app.parent/'moved')
        with self.assertRaises(p.Notice):
            d.projects.task(path, body)
        self.app.symlink_to(self.root)
        with self.assertRaises(p.Notice):
            d.projects.task(path, body)

    def test_corrupt(self):
        p.CONFIG.mkdir()
        for value in ['{', '{"selected":"relative"}', '{"extra":[1]}']:
            (p.CONFIG/'projects.json').write_text(value)
            with self.assertRaises(p.Notice):
                d.projects.load()


class BlockedItems(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(tm, 'ROOT', Path(folder.name).resolve())
        root.start()
        self.addCleanup(root.stop)
        ledger = patch.object(tm, 'Ledger')
        self.ledger = ledger.start()
        self.addCleanup(ledger.stop)
        self.row = dict(qitemId='qitem-123-abc', destinationSession='advisor-lead@kernel',
                        state='blocked', blockedOn='external:codex-hook-review', tsUpdated='2026-01-02')
        local = patch.object(p, 'local_only')
        self.local = local.start()
        self.addCleanup(local.stop)
        cli = patch.object(p, 'rig')
        self.cli = cli.start()
        self.addCleanup(cli.stop)

    def test_kernel_included_without_team_filter(self):
        self.cli.return_value = [self.row, dict(self.row, state='pending')]
        self.assertEqual(p.blocked_items(), [self.row])
        self.assertIn('-A', self.cli.call_args.args)

    def test_remote_rejected(self):
        self.local.side_effect = p.Notice('remote')
        with self.assertRaises(p.Notice):
            p.apply_blocked(self.row,'close','reason')
        self.cli.assert_not_called()

    def test_resume_records_decision_and_reads_back(self):
        self.cli.side_effect = [self.row, {}, dict(self.row,state='in-progress')]
        self.assertIn('진행 중',p.apply_blocked(self.row,'resume','확인 완료'))
        self.assertEqual(self.cli.call_args_list[1].args,
                         ('queue','resolve',self.row['qitemId'],'--decision','확인 완료'))
        self.assertEqual(self.cli.call_args.args, ('queue','show',self.row['qitemId']))

    def test_close_is_conditional(self):
        self.cli.side_effect = [self.row, {}, dict(self.row,state='done',closureReason='no-follow-on')]
        self.assertIn('종료 확인',p.apply_blocked(self.row,'close','후속 없음'))
        self.assertEqual(self.cli.call_args_list[1].args,
                         ('queue','update',self.row['qitemId'],'--expect-state','blocked',
                          '--state','done','--closure-reason','no-follow-on','--resolution','후속 없음'))

    def test_concurrent_changes_block_write(self):
        for changes in [dict(destinationSession='new'),dict(blockedOn='external:new'),
                        dict(tsUpdated='later'),dict(state='done')]:
            self.cli.reset_mock()
            self.cli.return_value = dict(self.row,**changes)
            with self.assertRaises(p.Notice):
                p.apply_blocked(self.row,'close','완료')
            self.cli.assert_called_once_with('queue','show',self.row['qitemId'])

    def test_missing_reason_or_queue_dependency(self):
        with self.assertRaises(p.Notice):
            p.apply_blocked(self.row,'close',' ')
        with self.assertRaises(p.Notice):
            p.apply_blocked(dict(self.row,blockedOn='qitem-child'),'resume','test')
        self.cli.assert_not_called()

    def test_unconfirmed_result_never_retried(self):
        self.cli.side_effect = [self.row, {}, self.row]
        with self.assertRaises(p.Notice):
            p.apply_blocked(self.row,'close','test')
        self.assertEqual(self.cli.call_count,3)

    @patch.object(d.c,'flushinp')
    @patch.object(d,'put')
    @patch.object(d,'read_line',return_value='test')
    @patch.object(d,'ask',return_value=False)
    def test_cancel_from_close_confirmation(self, ask, *_):
        win = Mock()
        win.getmaxyx.return_value = (24,48)
        win.get_wch.side_effect = [d.c.KEY_UP,'\n','\x1b']
        self.assertEqual(d.blocked_detail(win,self.row),'')
        self.assertIn('종료',ask.call_args.args[1])
        self.cli.assert_not_called()



    def test_operator_identity_must_match_local_node(self):
        identity = dict(sessionName=p.OPERATOR, logicalId='operator.human', rigName='kernel', nodeId='node')
        request = dict(action='close', row=self.row, note='완료', node='node')
        for field in identity:
            self.cli.return_value = {'identity':dict(identity, **{field:'different'})}
            with self.assertRaisesRegex(p.Notice,'신원 불일치'):
                p.operator_request(request)
            self.cli.assert_called_once_with('whoami')
            self.cli.reset_mock()

    def test_operator_refuses_unverified_session(self):
        self.cli.return_value = [dict(canonicalSessionName=p.OPERATOR,identityVerdict={'verdict':'mismatch'})]
        with patch.object(p,'run') as run:
            with self.assertRaises(p.Notice):
                p.handle_blocked(self.row,'close','test')
            run.assert_not_called()

    def test_operator_passes_user_input_as_data(self):
        self.cli.return_value = [dict(canonicalSessionName=p.OPERATOR,rigName='kernel',logicalId='operator.human',
                                     nodeKind='infrastructure',runtime='terminal',sessionStatus='running',
                                     startupStatus='ready',identityVerdict={'verdict':'verified'},nodeId='node')]
        note = '후속 없음 $(echo test) #{pane_id}'
        def dispatch(*cmd, **kwargs):
            self.assertEqual(cmd[:4], ('tmux','run-shell','-t','=operator-human@kernel:'))
            self.assertNotIn(note,cmd[-1])
            folder = p.Path(p.shlex.split(cmd[-1])[3])
            request = p.json.loads((folder/'request').read_text())
            self.assertEqual(request,dict(action='close',node='node',row=self.row,note=note))
            (folder/'result').write_text('{"message":"ok"}')
        with patch.object(p,'run',side_effect=dispatch):
            self.assertEqual(p.handle_blocked(self.row,'close',note),'ok')

    def test_verified_operator_closes_and_verifies(self):
        identity = dict(sessionName=p.OPERATOR, logicalId='operator.human', rigName='kernel', nodeId='node')
        self.cli.side_effect = [{'identity':identity}, self.row, {}, dict(self.row,state='done',closureReason='no-follow-on')]
        result = p.operator_request(dict(action='close', row=self.row, note='완료', node='node'))
        self.assertIn('종료 확인',result)

    def test_refusal_code_visible_without_body(self):
        failure = p.subprocess.CalledProcessError(1,'rig',output='{"error":"qitem_state_changed","message":"private"}')
        self.cli.side_effect = [self.row,failure]
        with self.assertRaisesRegex(p.Notice,'qitem_state_changed') as caught:
            p.apply_blocked(self.row,'close','test')
        self.assertNotIn('private',str(caught.exception))


if __name__=='__main__': unittest.main()
