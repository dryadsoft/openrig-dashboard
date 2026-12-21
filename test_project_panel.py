from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dashboard as ui
import project_link as link
import project_panel as panel


class PanelTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.project = str(self.root / '프로젝트')
        self.key = ('demo','orch.lead')
        self.target = link.Target('orch-lead@demo',self.root,'seat','/usr/bin/codex',
                                  'rig','node','running','2020-01-01T12:00:00Z')
        self.win = ui.DashboardWindow(Mock())
        self.win.screen.getmaxyx.return_value=(25,100)
        stack.enter_context(patch.object(ui,'roster',{self.key:{}}))
        stack.enter_context(patch.object(ui,'leaders',{self.key}))
        self.draw = stack.enter_context(patch.object(ui,'put'))
        self.resolve = stack.enter_context(patch.object(link,'resolve',return_value=self.target))
        self.check = stack.enter_context(patch.object(link,'check_project'))
        self.probe = stack.enter_context(patch.object(link.project_inventory,'status',return_value='pending'))
        self.review = stack.enter_context(patch.object(panel.project_review,'review'))
        self.connection=link.Connection()

    def run_panel(self,*keys,automatic=True):
        self.win.screen.get_wch.side_effect=keys
        return panel.connect(self.win,ui,self.connection,self.key,self.project,automatic=automatic)

    def test_cancel_install_keeps_project_and_writes_nothing(self):
        self.assertIn('선택 유지',self.run_panel('\x1b'))
        self.assertFalse((self.root/'.codex').exists())
        self.review.assert_not_called()
        self.probe.assert_not_called()

    def test_first_selection_install_review_and_readback(self):
        def review(target,hook,confirm,recheck,on_wait):
            self.assertTrue(hook['named'])
            self.assertEqual(target,self.target)
            self.assertEqual(confirm('review'),'t')
            recheck()
            self.probe.return_value='trusted'
            return True
        self.review.side_effect=review
        result=self.run_panel('\n','t')
        self.assertIn('승인 완료',result)
        self.assertIn('재시작',result)
        self.assertTrue((self.root/'.codex/hooks.json').is_file())
        self.assertTrue(any('t 이 훅만 신뢰' in c.args[3] for c in self.draw.call_args_list))
        self.assertEqual(self.probe.call_count,2)
        self.check.assert_called_with(self.project)
        self.assertEqual(self.run_panel(), '◐ 재시작 대기 · L 연결 상태와 다음 단계')
        self.review.assert_called_once()

    def test_deferred_review_can_resume_without_a_second_install(self):
        self.review.return_value=False
        self.assertIn('승인 보류',self.run_panel('\n'))
        settings = self.root/'.codex/hooks.json'
        before = settings.stat().st_mtime_ns
        with patch.object(panel.project_hook,'install') as install:
            self.assertIn('승인 보류',self.run_panel('\n',automatic=False))
            install.assert_not_called()
        self.assertEqual(settings.stat().st_mtime_ns,before)

    def test_unrelated_or_changed_session_is_never_modified(self):
        self.resolve.side_effect=[self.target,replace(self.target,profile='other')]
        self.assertIn('바뀌었습니다',self.run_panel('\n'))
        self.assertFalse((self.root/'.codex').exists())
        self.review.assert_not_called()

    def test_confirmation_rejects_buffered_t_and_early_page(self):
        self.win.pending.extend(['t','\n'])
        self.win.screen.getmaxyx.return_value=(10,48)
        self.win.screen.get_wch.side_effect=['t','\n','\x1b']
        self.assertIsNone(panel._show(self.win,ui,'승인',['line']*12,'trust'))
        self.assertFalse(self.win.pending)
        self.assertEqual(self.win.screen.get_wch.call_count,3)

    def test_short_header_keeps_status_and_path_separate(self):
        self.win.screen.getmaxyx.return_value=(16,48)
        with patch.object(ui,'keys',[]):
            ui.draw(self.win,({},[],{}),0,False,0,'',self.project,'pending')
        parts=sorted((c.args[2],c.args[3]) for c in self.draw.call_args_list if c.args[1]==2)
        self.assertLessEqual(parts[0][0]+sum(map(ui.width,parts[0][1])),parts[1][0])
        self.assertIn('승인 필요',parts[1][1])
