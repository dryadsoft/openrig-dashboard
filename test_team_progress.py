import tempfile
import unittest
from unittest.mock import patch

import team_manager as tm
import team_progress as progress
import team_pj


class Progress(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = tm.Ledger(root.name)
        self.addCleanup(self.store.db.close)
        display = patch('team_chat.display')
        self.display = display.start()
        self.addCleanup(display.stop)
        self.tasks = [dict(id='abcdef1234567890',project='/demo/app-factory',state='running',
                           phase='build',updated=1000,chat_origin=True,attempt=1)]
        self.store.rows = lambda: self.tasks

    def tick(self,now):
        self.display.reset_mock()
        with patch('team_progress.time.time',return_value=now):
            progress.notify(self.store,tm.MASTER_SEAT,tm.LABEL)
        if self.display.called:
            self.display.assert_called_once()
            return self.display.call_args.args[1]

    def test_pickup_warning_and_dashboard_require_current_pending_item(self):
        task = self.tasks[0]
        key = tm.queue_id(task,'build')
        seat = 'dev-build@team-'+task['id']
        task['pickup_alerts'] = {key:dict(seat=seat,status='locked')}
        self.assertIn('Production Loop 잠금',self.tick(1000))
        task['pickup_alerts'][key]['status'] = 'retry'
        self.assertIn('재알림',self.tick(1020))
        self.assertIsNone(self.tick(1040))
        self.store.save(task,'fixture')
        job = dict(state='pending',qitemId=key,destinationSession=seat,sourceSession='dashboard@external')
        path = self.store.home/'tasks.sqlite'
        self.assertEqual(progress.pickup_display([job],path)[seat][0],'복구 중')
        self.assertFalse(progress.pickup_display([dict(job,state='done')],path))
        self.assertFalse(progress.pickup_display([dict(job,destinationSession='other')],path))
        task['attempt'] += 1
        self.assertNotIn('재알림',self.tick(1060))

    def test_interval_restart_stall_rework_and_idle(self):
        self.assertIn('구현',self.tick(1000))
        self.assertIsNone(self.tick(1299))
        self.assertIn('구현',self.tick(1300))
        self.tasks[0]['updated'] = 1590
        self.assertIn('정체 의심',self.tick(1600))
        self.assertIsNone(self.tick(1601))
        self.tasks[0].update(phase='checks',updated=1602)
        self.assertIn('리뷰·QA',self.tick(1602))
        self.tasks[0].update(attempt=2,phase='build',updated=1603)
        self.assertIn('2차 구현',self.tick(1603))
        self.tasks[0].update(state='archived')
        self.assertIn('완료',self.tick(1604))
        self.assertIsNone(self.tick(2000))
        self.assertIsNone(self.tick(2600))

    def test_error_approval_and_privacy(self):
        self.tasks.append(dict(self.tasks[0],id='hidden',project='/hidden',chat_origin=False))
        self.tasks[0].update(error='SECRET DATA')
        self.assertIn('오류',self.tick(1000))
        self.assertIsNone(self.tick(1001))
        self.tasks[0].update(error='필수 검사 목록 불일치')
        self.assertIn('오류',self.tick(1002))
        self.assertIn('목록 불일치',progress.report(self.store,['/demo/app-factory'],tm.LABEL))
        self.tasks[0].update(state='tool_review',error='')
        self.assertIn('승인 대기',self.tick(1003))
        saved = str(self.store.db.execute('SELECT * FROM progress_reports').fetchall())
        for term in ('SECRET DATA','hidden','/demo'):
            self.assertNotIn(term,saved)

    def test_history_scope_and_no_model_query(self):
        self.tasks.append(dict(self.tasks[0],id='second',project='/demo/app-analytics-server',phase='checks'))
        msg = self.tick(1000)
        self.assertIn('리뷰·QA',msg)
        self.assertIn('구현',msg)
        with patch('team_pj.projects.Catalog'), patch('team_pj.catalog_rows',
                return_value=[dict(path='/demo/app-factory',label='app-factory')]):
            for text in ('$pj progress','작업 어디까','작업 어디까지 했어?','$pj history'):
                self.assertTrue(team_pj.candidate(text,'codex'))
                answer = team_pj.handle(self.store,'test','1',text,verified=True)
                self.assertIn('app-factory',answer)
                self.assertNotIn('analytics',answer)
            self.assertIsNone(team_pj.handle(self.store,'test','1','작업 어디까'))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM tasks').fetchone()[0],0)

    def test_duplicate_app_alerts_do_not_hide_related_team(self):
        self.tasks[0]['error'] = 'failure'
        self.tasks.append(dict(self.tasks[0],id='second'))
        self.tasks.append(dict(self.tasks[0],id='third',project='/demo/app-analytics-server',error=''))
        for at in (1000,1300):
            message = self.tick(at)
            self.assertIn('analytics 구현',message)
            self.assertIn('app-factory 오류',message)
            self.assertIn('+1',message)

    def test_restart_no_repeat_and_history_limit(self):
        self.tick(1000)
        other = tm.Ledger(self.store.root)
        self.addCleanup(other.db.close)
        other.rows = self.store.rows
        self.store = other
        self.assertIsNone(self.tick(1005))
        for i in range(1,103):
            self.tick(1000+i*300)
        self.assertEqual(other.db.execute('SELECT count(*) FROM progress_reports').fetchone()[0],100)

    def test_completed_work_and_duplicate_are_not_running_builds(self):
        self.tick(1000)
        self.tasks[0].update(state='closing',error='세션 변경')
        self.assertIn('승인·정리 대기',self.tick(1001))
        self.assertIn('개발 승인 완료 · 팀 정리 보류',progress.report(self.store,['/demo/app-factory'],tm.LABEL))
        self.tasks[0].update(state='duplicate',error='')
        self.assertIn('중복 요청 정리',self.tick(1002))
        self.assertIsNone(self.tick(1400))
        self.assertEqual(progress.report(self.store,['/demo/app-factory'],tm.LABEL),'진행 중인 작업 없음')

    def test_activity_refresh_does_not_reset_phase_or_spam(self):
        def sample(at, tool=None, testing=False):
            self.display.reset_mock()
            with patch('team_progress.time.time',return_value=at), patch(
                    'team_activity.observe',return_value=(tool,testing)):
                progress.notify(self.store,tm.MASTER_SEAT,tm.LABEL,{})
                return progress.report(self.store,['/demo/app-factory'],tm.LABEL)
        sample(1000)
        self.assertIn('정체 의심',sample(1600))
        self.assertIn('마지막 활동 39초 전',sample(1960,1921))
        self.display.assert_called_once()
        self.assertIn('단계 경과 16분',sample(1965,1964))
        self.display.assert_not_called()
        self.assertIn('마지막 활동 2초 전',sample(1966))
        self.assertIn('10분간 활동 미확인',sample(2564))
        self.assertIn('검사 실행 중',sample(2565,testing=True))
        self.assertIn('검사 실행 중',sample(3565,testing=True))
        with patch('team_progress.time.time',return_value=4200):
            self.assertIn('정체 의심',progress.report(self.store,['/demo/app-factory'],tm.LABEL))
        self.tasks[0].update(attempt=2,updated=3566)
        self.assertIn('활동 기록 없음',sample(3566))
        self.tasks[0].update(error='private')
        self.assertIn('🔴 확인 필요',sample(3567,testing=True))

    def test_formal_wait_is_not_an_acknowledgement(self):
        t = self.tasks[0]
        t.update(verification_round=2,qa_retry={'round':2},sent=[])
        before = progress.snapshot(t,None,1001,tm.LABEL)
        self.assertIn('배정 대기',before['label'])
        t['sent'].append(tm.queue_id(t,'build'))
        after = progress.snapshot(t,before,1002,tm.LABEL)
        self.assertIn('큐 접수 확인',after['label'])
        self.assertNotEqual(before['key'],after['key'])


    def test_resource_owner(self):
        self.tasks[0].update(state='waiting',resources=['ios-simulator'],error='공유 자원 대기')
        self.tasks.append(dict(id='1234567890123456',state='interrupted',resources=['ios-simulator']))
        text=progress.report(self.store,['/demo/app-factory'],tm.LABEL)
        self.assertIn('ios-simulator · 점유 작업 1234567890123456',text)
