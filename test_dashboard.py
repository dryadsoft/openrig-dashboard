import unittest, os
from unittest.mock import Mock, patch
import dashboard as d
import localrig as p

class Tests(unittest.TestCase):
    def setUp(self):
        self.rows={('starter',n):dict(rigId='abc',sessionStatus='running',
            startupStatus='ready',needsAttention=False,activity='idle',canonicalSessionName=n.replace('.','-')+'@starter')
            for n in ['dev.build','dev.qa','dev.review','dev.agy','orch.lead']}
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            d.snapshot()

    def test_queue_preserves_work_and_approval(self):
        row=self.rows[('starter','dev.qa')]
        seat=row['canonicalSessionName']
        job=dict(sourceSession='dashboard@external',destinationSession=seat)
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}), \
                patch.object(p,'queue',return_value=[job]),patch.object(d,'resources',return_value={}):
            self.assertEqual(d.snapshot()[1], [job])
            row['activity']='working'
            d.snapshot()
            self.assertEqual(row['_display'][0],'작업 중')
            row['needsAttention']=True
            d.snapshot()
            self.assertEqual(row['_display'][0],'확인 필요')

    def test_local(self):
        with patch.object(p,'rig',return_value=[dict(id='other',selected=True)]):
            with self.assertRaises(p.Notice): p.fleet()

    def test_previous_installation_is_excluded_except_for_host_safety_checks(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        old = dict(rigName='archive', logicalId='orch.lead', rigId='prior')
        lead = dict(rigName='starter', logicalId='orch.lead', rigId='active')
        with TemporaryDirectory() as folder, patch.object(p, 'HOME', Path(folder)), \
                patch.object(p, 'local_only'), patch.object(p, 'rig', return_value=[lead, old]):
            marker = p.HOME/'.local/state/openrig-dashboard/teams/rigs/archive/owner.json'
            marker.parent.mkdir(parents=True)
            marker.write_text('{"rigId":"prior"}')
            visible = {('starter', 'orch.lead'): lead}
            self.assertEqual(p.fleet(), visible)
            self.assertEqual(d.recovery.roster(None), visible)
            self.assertEqual(len(d.recovery.roster(None, all_local=True)), 2)
            self.assertEqual(marker.read_text(), '{"rigId":"prior"}')

    def test_topology(self):
        self.assertEqual(len(d.keys),5)
        self.assertEqual(d.keys[0],('starter','orch.lead'))
        with self.assertRaises(p.Notice): d.worker(d.keys[0])
        self.assertEqual(p.discover(self.rows,{'starter':['dev.qa']})[1],{('starter','dev.qa')})
        self.assertEqual(d.clip('가나다',5),'가나')

    def test_mac(self):
        output='1 0 10 0.0\n21 1 2048 2.5\n22 21 1024 3.0\n23 22 1024 4.0\n'
        with patch.object(d.sys,'platform','darwin'),patch.object(p,'run',side_effect=['orch-lead@starter 21',output]):
            self.assertEqual(d.resources(),{'orch-lead@starter':(4,9.5)})

    def test_removed_keys_do_not_start_work_or_create_teams(self):
        win = Mock()
        win.getmaxyx.return_value = (24, 94)
        win.get_wch.side_effect = ['q', 'T', 'x']
        with patch.object(d, 'c'), patch.object(d, 'put'), patch.object(d, 'draw'), \
             patch.object(d, 'snapshot', return_value=(self.rows, [], {})), \
             patch.object(d.projects, 'load', return_value=(None, [])), \
             patch.object(d, 'ask') as ask, patch.object(d, 'attach') as attach, \
             patch.object(p, 'rig') as cli:
            d.main(win)
        ask.assert_not_called()
        attach.assert_not_called()
        cli.assert_not_called()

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

    def test_wait_resumes_same_command(self):
        with patch.object(p.subprocess, 'Popen') as start:
            child = start.return_value.__enter__.return_value
            child.communicate.side_effect = [p.subprocess.TimeoutExpired('rig', 0.1),
                                             (None, None)]
            child.returncode = 0
            poll = Mock()
            p.run('rig', 'queue', 'list', on_wait=poll)
        start.assert_called_once()
        poll.assert_called_once()
        self.assertEqual([a.args for a in child.communicate.call_args_list], [(), ()])
        child.kill.assert_not_called()

    def test_command_deadline_is_not_reset_by_polling(self):
        with patch.object(p.subprocess, 'Popen') as start, \
             patch.object(p.time, 'monotonic', side_effect=[0, 0, 25]):
            child = start.return_value.__enter__.return_value
            child.communicate.side_effect = p.subprocess.TimeoutExpired('rig', 0.1)
            child.poll.return_value = None
            with self.assertRaises(p.subprocess.TimeoutExpired):
                p.run('rig', 'queue', 'list', on_wait=Mock(), timeout=25)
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
    def test_worker_close_keys_do_not_reach_seat(self):
        for key in (b'\x1b', b'\x1b\x1b', b'\x03', b'abc\x03', b'abc\x1b'):
            with self.subTest(key=key), patch.object(d.os, 'read', return_value=key), \
                 patch.object(d.select, 'select', return_value=([], [], [])):
                with self.assertRaises(d.CloseDashboard):
                    d.terminal_input()

    def test_detach_is_not_close(self):
        with patch.object(d.os, 'read', return_value=b'\x1d'):
            self.assertEqual(d.terminal_input(), b'')

    def test_lead_escape_closes_without_interrupting_work(self):
        for screen in ('', '› Ask Codex to do anything', 'Working (esc to interrupt)',
                       'enter review · esc close\n› /hooks\nlead · Context 5% used',
                       'enter confirm · esc skip', '› esc back'):
            with self.subTest(screen=screen), patch.object(d.os, 'read', return_value=b'\x1b'), \
                 patch.object(d.select, 'select', return_value=([], [], [])), \
                 patch.object(p, 'run', return_value=screen), self.assertRaises(d.CloseDashboard):
                d.terminal_input(lead_session='lead@test')

    def test_lead_capture_failure_closes_popup(self):
        for error in (OSError(), d.subprocess.TimeoutExpired('tmux', 0.25)):
            with patch.object(p, 'run', side_effect=error):
                self.assertFalse(d.lead_menu_open('lead@test'))

    def test_lead_input_skips_screen_check_for_sequences(self):
        for data in (b'\x1b[A', b'\x1bOP', b'\x1b[200~text\x1b[201~', '한글'.encode()):
            with patch.object(d.os, 'read', return_value=data), patch.object(p, 'run') as capture:
                self.assertEqual(d.terminal_input(lead_session='lead@test'), data)
                capture.assert_not_called()

    def test_lead_ctrl_c_still_closes_the_popup(self):
        with patch.object(d.os, 'read', return_value=b'\x03'), self.assertRaises(d.CloseDashboard):
            d.terminal_input(lead_session='lead@test')

    def test_escape_in_hooks_returns_to_chat_then_closes_only_popup(self):
        lead = ('app-loop', 'product.lead')
        row = dict(sessionStatus='running', runtime='codex', canonicalSessionName='product-lead@app-loop')
        screens = ['space/enter toggle · esc back\n\n', 't trust all · enter review · esc close',
                   '› Ask Codex to do anything\nlead · Context 0% used']
        events = [([0], [], []), ([], [], [])] * len(screens)
        with patch.object(d, 'leaders', {lead}), patch.object(d, 'c'), \
             patch.object(d, 'verified', return_value=row), \
             patch.object(p, 'run', side_effect=screens) as capture, \
             patch.object(d, 'termios'), patch.object(d, 'tty'), \
             patch.object(d, 'signal'), patch.object(d, 'fcntl'), \
             patch.object(d.pty, 'fork', return_value=(1234, 7)), \
             patch.object(d.select, 'select', side_effect=events), \
             patch.object(d, 'os') as system:
            system.read.return_value = b'\x1b'
            with self.assertRaises(d.CloseDashboard):
                d.attach(lead)
            capture.assert_called_with('tmux', 'capture-pane', '-pt', '=product-lead@app-loop:', timeout=0.25)
            self.assertEqual([call.args for call in system.write.call_args_list], [(7, b'\x1b')] * 2)
            system.close.assert_called_once_with(7)
            system.waitpid.assert_called_once_with(1234, 0)

    def test_escape_sequences_and_typing_pass_through(self):
        for data in (b'\x1b[A', b'\x1bOP', b'\x1b[200~paste\x1b[201~', '한글 qX'.encode()):
            with self.subTest(data=data), patch.object(d.os, 'read', return_value=data):
                self.assertEqual(d.terminal_input(), data)

    def test_split_arrow_is_not_escape(self):
        with patch.object(d.os, 'read', side_effect=[b'\x1b', b'[B']), \
             patch.object(d.select, 'select', return_value=([0], [], [])):
            self.assertEqual(d.terminal_input(), b'\x1b[B')

    def test_worker_attach_closes_only_the_temporary_client(self):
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
                    d.attach(('example', 'dev.build'))
                system.write.assert_not_called()
                system.close.assert_called_once_with(7)
                system.waitpid.assert_called_once_with(1234, 0)
                term.tcsetattr.assert_called_once_with(0, term.TCSADRAIN, term.tcgetattr.return_value)
                curses.reset_prog_mode.assert_called_once()


class TextInput(unittest.TestCase):
    def edit(self, sequence, columns=80):
        from unittest.mock import Mock, call
        win = Mock()
        win.getmaxyx.return_value = (15, columns)
        win.get_wch.side_effect = sequence
        with patch.object(d, 'put'), patch.object(d.c, 'curs_set', return_value=0) as cursor:
            result = d.ask(win, '폴더 경로')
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
            self.assertEqual(d.ask(win, '폴더 경로'), '면 화면')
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
            result = d.ask(win, '폴더 경로')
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
                self.assertEqual(d.ask(win, '폴더 경로'), expected)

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
                    result = d.ask(win, '폴더 경로')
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

    def test_corrupt(self):
        p.CONFIG.mkdir()
        for value in ['{', '{"selected":"relative"}', '{"extra":[1]}']:
            (p.CONFIG/'projects.json').write_text(value)
            with self.assertRaises(p.Notice):
                d.projects.load()


class BlockedItems(unittest.TestCase):
    def setUp(self):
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
            p.queue_item(self.row['qitemId'])
        self.cli.assert_not_called()

    def test_detail_is_read_only(self):
        win = Mock()
        win.getmaxyx.return_value = (24, 94)
        win.get_wch.side_effect = ['\n', '\x1b']
        self.cli.side_effect = [[self.row], self.row, [self.row]]
        with patch.object(d, 'put'), patch.object(d, 'ask') as show:
            d.blocked_panel(win)
        self.assertEqual(show.call_args.kwargs['mode'], 'detail')
        self.assertIn(self.row['blockedOn'], show.call_args.args[2])
        self.assertEqual([call.args[:2] for call in self.cli.call_args_list],
                         [('queue', 'list'), ('queue', 'show'), ('queue', 'list')])

    def test_invalid_queue_identifier(self):
        with self.assertRaises(p.Notice):
            p.queue_item('--help')
        self.cli.assert_not_called()


if __name__ == '__main__':
    unittest.main()
