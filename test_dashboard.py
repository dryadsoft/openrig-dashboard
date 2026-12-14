import unittest, os
from unittest.mock import Mock, patch
import dashboard as d
import localrig as p

class Tests(unittest.TestCase):
    def setUp(self):
        self.rows={('starter',n):dict(rigId='abc',sessionStatus='running',
            startupStatus='ready',canonicalSessionName=n.replace('.','-')+'@starter')
            for n in ['dev.build','dev.qa','dev.review','dev.agy','orch.lead']}
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            d.snapshot()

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
        with patch.object(d.Path, 'home', return_value=self.root):
            keys = ['+', d.c.KEY_DOWN, '\n', d.c.KEY_DOWN, d.c.KEY_RIGHT,
                    d.c.KEY_LEFT, '\n', '한', ' ']
            self.assertEqual(self.pick(keys), str(app.resolve()))
            self.assertEqual(d.projects.load(), (str(app.resolve()), [str(app.resolve())]))
            self.assertEqual(self.pick(['+', 'f', '\n', '\n']), str(app.parents[1].resolve()))

    def test_browser_cancel_and_no_match(self):
        with patch.object(d.Path, 'home', return_value=self.root):
            self.assertIsNone(self.pick(list('+missing\n \x1b\x1b')))
            self.assertEqual(d.projects.load(), (None, []))
            self.assertEqual(self.pick(['+', '\n']), str(self.root.resolve()))

    def test_manual(self):
        path = str(self.root.resolve())
        for _ in range(2):
            self.assertEqual(self.pick(list('+\x0c'+path+'\n')), path)
        self.assertEqual(d.projects.load(), (path, [path]))
        with self.assertRaises(p.Notice):
            self.pick(list('+\x0crelative\n'), path)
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

if __name__=='__main__': unittest.main()
