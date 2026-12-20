import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import dashboard
import localrig
import team_manager
import team_panel
import team_profiles


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = Mock()
        self.ledger.home = self.root / 'master'
        self.ledger.rows.return_value = []
        self.ui = Mock()
        self.win = Mock()
        self.win.getmaxyx.return_value = (24, 80)

    def run_panel(self, keys, project='/project'):
        self.win.get_wch.side_effect = keys
        with patch.object(team_manager, 'ROOT', self.root), \
             patch.object(team_manager, 'Ledger', return_value=self.ledger), \
             patch.object(localrig, 'local_only'):
            team_panel.panel(self.ui, self.win, project)

    def test_request_requires_confirmation_and_preserves_body(self):
        self.ui.read_line.return_value = '작업 원문'
        self.ui.ask.return_value = True
        self.ledger.request.return_value = {'id': 'new'}
        self.run_panel(['n', '\x1b'])
        args = self.ledger.request.call_args.args
        self.assertEqual(args[0], '/project')
        self.assertEqual(args[2], '작업 원문')
        self.assertTrue(args[1])
        self.assertFalse((self.root / 'enabled').exists())
        self.ledger.db.close.assert_called_once()

    def test_git_preview_requires_confirmation(self):
        task = dict(id='one',state='git_review',request='커밋',route='git')
        self.ledger.rows.return_value = [task]
        with patch('team_delivery.preview',return_value='preview'), patch('team_delivery.execute') as run:
            self.ui.ask.return_value=False
            self.run_panel(['y','x'])
            run.assert_not_called()
            self.ui.ask.return_value=True
            self.run_panel(['y','x'])
            run.assert_not_called()
            self.run_panel(['\n','x'])
            self.assertEqual(self.ui.ask.call_args.kwargs['mode'],'conversation')
            run.assert_called_once_with(self.ledger,task)

    def test_git_retry_only_after_scope_confirmation(self):
        task = dict(id='old',state='planning',project='/project',error='blocked',
                    request='변경된파일 모두 commit push 진행해')
        self.ledger.rows.return_value = [task]
        scope = dict(delivery=dict(head='123',branch='trunk'),contract=None,required=['review'])
        with patch('team_delivery.inspect_scope',return_value=scope), patch('team_delivery.retry') as retry, patch('team_delivery.execute') as run:
            self.ui.ask.return_value=False
            self.run_panel(['g','x'])
            retry.assert_not_called()
            self.ui.ask.return_value=True
            self.run_panel(['g','x'])
            retry.assert_called_once_with(self.ledger,task,approved=scope)
            run.assert_not_called()

    def test_dialog_needs_full_reply_on_last_page(self):
        with patch.object(dashboard,'put'):
            for keys,expected in [('Y\n\x1b',None),('거절\n',False),('승인\n',True),('approve\n',True)]:
                self.win.get_wch.side_effect = keys
                self.assertIs(dashboard.ask(self.win,'실행할까요?','대상',mode='conversation'),expected)
            self.win.get_wch.side_effect = [*'승인\n',dashboard.c.KEY_RIGHT,*'Y\n\x1b']
            self.assertIsNone(dashboard.conversation(self.win,'실행할까요?', '대상\n'*21))

    def test_pending_opens_without_key_and_does_not_repeat_after_escape(self):
        task = dict(id='one',state='git_review',request='커밋',route='git')
        self.ledger.rows.return_value = [task]
        self.ui.ask.return_value = None
        with patch('team_delivery.preview',return_value='preview'),patch('team_delivery.execute') as run:
            self.run_panel(['y','y','x'])
            self.ui.ask.assert_called_once()
            run.assert_not_called()

    def test_cancelled_confirmation_does_not_request(self):
        self.ui.read_line.return_value = '작업 원문'
        self.ui.ask.return_value = False
        self.run_panel(['n', '\x1b'])
        self.ledger.request.assert_not_called()

    def test_cancellation_targets_selected_task_only(self):
        self.ledger.rows.return_value = [
            dict(id='a', state='running', project='/project', request='first'),
            dict(id='b', state='waiting', project='/project', request='second')]
        self.ui.ask.return_value = True
        self.run_panel([team_panel.c.KEY_DOWN, 'c', '\x1b'])
        self.ledger.cancel.assert_called_once_with('b')

    def test_project_profile_manual_and_clear(self):
        self.ui.ask.return_value = True
        self.ui.read_line.side_effect = [
            'project', 'build', 'manual',
            '{"runtime":"codex","model":"gpt-6.2-sol","effort":"high"}',
            'project', 'build', 'clear']
        self.run_panel(['p', '\x1b'])
        choices = team_profiles.settings(self.ledger.home)
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0]['value']['effort'], 'high')
        self.run_panel(['p', '\x1b'])
        self.assertEqual(team_profiles.settings(self.ledger.home), [])

    def test_accepted_agy_profile_only_installs_after_conversation(self):
        with patch('team_agy.install') as install,patch('team_agy.binary'):
            for reply in [False,True]:
                self.ui.read_line.side_effect=['project','lead','manual','agy','gemini-4-neon-medium']
                self.ui.ask.return_value=reply
                self.run_panel(['p','\x1b'])
                self.assertEqual(install.call_count,int(reply))
                self.assertEqual(self.ui.ask.call_args.kwargs['mode'],'conversation')
            choice, = team_profiles.settings(self.ledger.home)
            self.assertEqual(choice['value']['runtime'],'agy-managed')
            self.assertEqual(choice['value']['effort'],'medium')

    def test_ineligible_recommendation_cannot_apply(self):
        task = dict(id='a', state='evaluation', project='/project', request='check',
                    category='logic', risk='low', checks=['review', 'qa'],
                    profiles=team_profiles.defaults())
        self.ledger.rows.return_value = [task]
        self.ui.ask.return_value = True
        self.ui.read_line.side_effect = [
            'build',
            '{"runtime":"codex","model":"gpt-6.2-sol","effort":"high"}']
        self.run_panel(['s', '\x1b'])
        self.assertEqual(team_profiles.settings(self.ledger.home), [])
        self.assertIn('insufficient comparison samples', self.ui.ask.call_args.args[2])


if __name__ == '__main__':
    unittest.main()


class EmptyProposalTests(unittest.TestCase):
    def test_empty_git_scope_does_not_hide_next_dialog(self):
        from unittest.mock import Mock,patch
        import team_delivery,team_panel
        ledger=Mock()
        ledger.rows.return_value=[dict(id='old',state='git_proposed'),dict(id='new',state='intake')]
        with patch.object(team_panel,'respond',side_effect=[team_delivery.EmptyScope('empty'),'next']):
            self.assertEqual(team_panel.pending_dialog(Mock(),Mock(),ledger),'next')
        with patch.object(team_panel,'respond',side_effect=ValueError('unsafe')):
            with self.assertRaisesRegex(ValueError,'unsafe'):
                team_panel.pending_dialog(Mock(),Mock(),ledger)
