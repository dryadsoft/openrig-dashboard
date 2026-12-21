from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from localrig import Notice
import project_review


COMMAND = "/usr/bin/python3 -IB '/tmp/lead/.codex/dashboard/lead_project.py' --hook orch-lead@starter"
DETAIL = f"""UserPromptSubmit hooks
  [!] 1 echo foreign
› [!] 2 Dashboard
Event UserPromptSubmit
Source Project config - /tmp/lead/.codex/hooks.json
Command {COMMAND}
Trust Needs review
t trust · esc back"""
START = """Hooks need review
› 1. Review hooks
  2. Continue without trusting"""
MENU_OTHER = """Lifecycle hooks from config
› Stop 1
  UserPromptSubmit 2
enter review"""
MENU_TARGET = """Lifecycle hooks from config
  Stop 1
› UserPromptSubmit 2
enter review"""
OTHER_DETAIL = DETAIL.replace('  [!] 1 echo foreign\n› [!] 2 Dashboard',
                              '› [!] 1 echo foreign\n  [!] 2 Dashboard').replace(COMMAND, 'echo foreign')


def fake_run(*screens):
    values = iter(screens)
    run = Mock()
    run.side_effect = lambda *args: next(values) if args[0] == 'capture-pane' else ''
    return run


class ProjectReviewTests(unittest.TestCase):
    def setUp(self):
        self.target = SimpleNamespace(binary='/fake/codex', profile='lead',
                                      lead=Path('/tmp/lead'), seat='orch-lead@starter')
        self.hook = dict(state='ready', detail='hook', index=0, handler=1,
                         named=True, command=COMMAND)
        self.confirm = Mock(return_value='t')
        self.recheck = Mock()
        self.addCleanup(patch.stopall)
        patch.object(project_review.time, 'sleep').start()
        self.clock = patch.object(project_review.time, 'monotonic', side_effect=range(100)).start()

    def setup_review(self, *screens):
        self.run = fake_run(*screens)

        @contextmanager
        def browser(target):
            self.assertEqual(target, self.target)
            yield self.run

        patch.object(project_review, 'browser', browser).start()
        self.inspect = patch.object(project_review.project_hook, 'inspect', return_value=self.hook).start()
        self.status = patch.object(project_review.project_inventory, 'status', return_value='trusted').start()

    def review(self):
        return project_review.review(self.target, self.hook, self.confirm, self.recheck)

    def sent(self):
        return [entry for entry in self.run.call_args_list if entry.args[0] == 'send-keys']

    def test_detail_requires_exact_single_pending_handler(self):
        self.assertTrue(project_review._detail(DETAIL, COMMAND))
        self.assertFalse(project_review._detail(DETAIL, COMMAND, Path('/other')))
        variants = [
            DETAIL + '\nCommand ' + COMMAND,
            DETAIL.replace(COMMAND, COMMAND + ' --extra'),
            DETAIL.replace(COMMAND, COMMAND[:-1]),
            DETAIL.replace(COMMAND, COMMAND.replace('orch-lead@starter', 'other@starter')),
            DETAIL.replace('UserPromptSubmit hooks', 'Stop hooks'),
            DETAIL.replace('Event UserPromptSubmit', 'Event Stop'),
            DETAIL.replace('Source Project config - ', 'Source User config - '),
            DETAIL.replace('t trust · esc back', 't trust all · esc back'),
            DETAIL + '\ntrust all',
            DETAIL.replace('  [!] 1 echo foreign', '› [!] 1 echo foreign'),
            DETAIL.replace('› [!]', '› [x]'),
            DETAIL.replace(COMMAND, COMMAND[:20] + '\n    ' + COMMAND[20:]),
        ]
        for screen in variants:
            with self.subTest(screen=screen):
                self.assertFalse(project_review._detail(screen, COMMAND))

    def test_sign_in_and_folder_trust_need_user_action(self):
        for prompt in ('Sign in with ChatGPT','Do you trust the contents of this directory?'):
            run = fake_run(prompt)
            with self.assertRaises(Notice):
                project_review.navigate(run, COMMAND, None)
            self.assertEqual(run.call_count, 1)

    def test_navigate_multiple_hooks(self):
        run = fake_run(START, MENU_OTHER, MENU_TARGET, OTHER_DETAIL, DETAIL)
        on_wait = Mock()
        self.assertEqual(project_review.navigate(run, COMMAND, on_wait), DETAIL)
        self.assertEqual([entry for entry in run.call_args_list if entry.args[0] == 'send-keys'],
                         [call('send-keys', '-t', 'review', key)
                          for key in ('Enter', 'Down', 'Enter', 'Down')])
        self.assertEqual(on_wait.call_count, 5)

    def test_only_t_after_recheck_and_same_screen_approves(self):
        self.setup_review(DETAIL, DETAIL, DETAIL.replace('Trust Needs review', 'Trust Trusted'))
        events = []
        self.confirm.side_effect = lambda screen: events.append(('confirm', screen)) or 't'
        self.recheck.side_effect = lambda: events.append(('recheck',))
        original = self.run.side_effect

        def run(*args):
            if args[0] == 'send-keys':
                events.append(('send', args))
            return original(*args)

        self.run.side_effect = run
        self.assertTrue(self.review())
        self.assertEqual(events, [('confirm', DETAIL), ('recheck',),
                                  ('send', ('send-keys', '-t', 'review', '-l', 't'))])
        self.inspect.assert_called_once_with(self.target.lead, self.target.seat)
        self.status.assert_called_once_with(self.target.binary, self.target.lead,
                                            self.target.profile, 0, 1, None)

    def test_cancel_does_not_approve(self):
        for key in ('', 'q', 'T', 'Enter', 'a'):
            with self.subTest(key=key):
                self.setup_review(DETAIL)
                self.confirm.return_value = key
                self.assertFalse(self.review())
                self.assertEqual(self.sent(), [])
                self.inspect.assert_not_called()
                self.status.assert_not_called()
        self.recheck.assert_not_called()

    def test_changed_hook_index_command_or_seat_rejected(self):
        for changed in (dict(self.hook, index=2), dict(self.hook, handler=0),
                        dict(self.hook, command=COMMAND.replace('orch-lead@starter', 'wrong@starter')),
                        dict(state='conflict', detail='seat mismatch')):
            with self.subTest(changed=changed):
                self.setup_review(DETAIL)
                self.inspect.return_value = changed
                with self.assertRaises(Notice):
                    self.review()
                self.assertEqual(self.sent(), [])
                self.status.assert_not_called()

    def test_changed_native_detail_rejected(self):
        self.setup_review(DETAIL, OTHER_DETAIL)
        with self.assertRaises(Notice):
            self.review()
        self.assertEqual(self.sent(), [])
        self.status.assert_not_called()

    def test_recheck_failure_rejected(self):
        self.setup_review(DETAIL)
        self.recheck.side_effect = Notice('different Lead seat')
        with self.assertRaises(Notice):
            self.review()
        self.assertEqual(self.sent(), [])
        self.inspect.assert_not_called()

    def test_trust_all_screen_does_not_receive_approval(self):
        broad = DETAIL.replace('t trust · esc back', 't trust all · esc back')
        self.setup_review(*([broad] * 20))
        with self.assertRaises(Notice):
            self.review()
        self.confirm.assert_not_called()
        self.assertNotIn(call('send-keys', '-t', 'review', '-l', 't'), self.sent())

    def test_unconfirmed_readback_is_failure(self):
        trusted = DETAIL.replace('Trust Needs review', 'Trust Trusted')
        self.setup_review(DETAIL, DETAIL, *([trusted] * 12))
        self.status.return_value = 'pending'
        with self.assertRaises(Notice):
            self.review()
        self.assertEqual(self.sent(), [call('send-keys', '-t', 'review', '-l', 't')])
        self.assertTrue(self.status.called)

    def test_browser_uses_private_tmux_socket_and_no_rig_terminal(self):
        result = SimpleNamespace(stdout='')
        with patch.object(project_review.project_inventory, '_env', return_value={
                'TMUX': 'live', 'TMUX_PANE': '%1', 'CODEX_CI': '1', 'CODEX_TOOL_CALL_ID': '1',
                'KEEP': 'value'}), patch.object(project_review.subprocess, 'run', return_value=result) as proc:
            with project_review.browser(self.target) as run:
                run('send-keys', '-t', 'review', '-l', 't')
            commands = [entry.args[0] for entry in proc.call_args_list]
            self.assertEqual(len(commands), 3)
            self.assertTrue(all(cmd[:2] == ['tmux', '-S'] for cmd in commands))
            self.assertTrue(all(cmd[2] == commands[0][2] for cmd in commands))
            self.assertTrue(commands[0][2].startswith('/tmp/or-'))
            self.assertEqual(commands[0][3:5], ['-f', '/dev/null'])
            self.assertEqual(commands[0][-4:], ['-p', 'lead', '-C', '/tmp/lead'])
            self.assertEqual(commands[1][5:], ['send-keys', '-t', 'review', '-l', 't'])
            self.assertEqual(commands[2][5:], ['kill-server'])
            self.assertTrue(all(entry.kwargs['env'] == {'KEEP': 'value'} for entry in proc.call_args_list))
