import subprocess
import unittest
from unittest.mock import Mock

import team_manager as tm
import team_routes as routes
import test_team_manager as fixture


class Routing(unittest.TestCase):
    setUp = fixture.ManagerTests.setUp
    restart = fixture.ManagerTests.restart

    def setup_task(self, request='오타 수정', *, approved=None):
        self.rig.unattended = True
        self.rig.version = '1.0.0'
        self.rig.address = lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.rig.start_member = Mock()
        self.manager.verify_role = Mock()
        self.start = Mock(side_effect=lambda name,**kw:self.rig.teams.update({name:'ready'}))
        self.rig.start = self.start
        self.key = self.store.request(str(self.project),'event',request,approved=approved)['id']
        self.manager.tick()

    def current(self):
        return self.store.get(self.key)

    def answer(self, phase, **data):
        key = tm.queue_id(self.current(),phase)
        row = self.jobs[key]
        row.update(qitemId=key,tags=[tm.team_policy.TAG],state='done',
                   closingTransition=dict(actorSession=row['destinationSession']),
                   closureReason='no-follow-on',resolution=tm.encode(data))
        self.manager.tick()
        self.assertFalse(self.current()['error'],self.current()['error'])

    def plan(self,route,file,**extra):
        (self.project/file).write_text('old text\n')
        subprocess.run(['git','add',file],cwd=self.project,check=True)
        subprocess.run(['git','-c','user.name=test','-c','user.email=test@example.org','commit','-qm','file'],
                       cwd=self.project,check=True)
        self.setup_task()
        self.answer('plan',route=route,file=file,category='logic',risk='low',criteria='new text',
                    checks=['unit'],resources=[],**extra)
        self.manager.tick()
        self.manager.tick()

    def approve(self):
        task = self.current()
        self.answer('verdict',digest=task['frozen'],verdict='approve',reason='verified',
                    checks={k:dict(status='PASS',proof='observed '+k) for k in task['checks']})

    def test_answer_is_local_and_lesson_is_only_candidate(self):
        self.setup_task('상태가 어때?')
        self.answer('plan',route='answer',answer='정상',proof='observed',
                    lesson=dict(topic='status',advice='verify first'))
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.store.db.execute('SELECT status FROM lessons').fetchone()[0],'candidate')
        self.start.assert_not_called()

    def test_doc_is_isolated_and_checked(self):
        self.plan('doc','README.md',before='old',after='new')
        self.assertEqual(self.current()['state'],'doc_review')
        self.manager.tick()
        self.approve()
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual((self.project/'README.md').read_text(),'old text\n')
        self.assertEqual((self.store.cwd(self.current())/'README.md').read_text(),'new text\n')
        self.start.assert_not_called()

    def test_solo_starts_only_build(self):
        self.plan('solo','app.py')
        self.start.assert_called_once_with(self.current()['name'],solo=True)
        (self.store.cwd(self.current())/'app.py').write_text('changed')
        self.answer('build',summary='fixed')
        self.manager.tick()
        self.approve()
        self.manager.tick()
        self.manager.tick()
        self.assertEqual(self.current()['state'],'archived')
        self.rig.start_member.assert_not_called()

    def test_missing_checks_escalate(self):
        self.plan('solo','app.py')
        (self.store.cwd(self.current())/'app.py').write_text('changed')
        self.answer('build',summary='fixed')
        self.manager.tick()
        self.answer('verdict',digest=self.current()['frozen'],verdict='approve',reason='ok',checks={})
        self.assertEqual(self.current()['state'],'expanding')
        self.manager.tick()
        self.rig.start_member.assert_called_once_with(self.current()['name'],'lead')
        self.assertEqual(self.current()['route'],'team')
        self.assertEqual(self.current()['attempt'],2)

    def test_additional_file_escalates(self):
        self.plan('solo','app.py')
        (self.store.cwd(self.current())/'other').write_text('new')
        self.answer('build',summary='changed')
        self.assertEqual(self.current()['state'],'expanding')

    def test_risk_and_scope_override(self):
        for file in ('../app.py','/tmp/a.py','auth.py','x.sql','.private/a.py'):
            self.assertFalse(routes.scope(dict(route='solo',file=file,risk='low'),'edit')[0])
        for risk in ('normal','high'):
            self.assertFalse(routes.scope(dict(route='solo',file='a.py',risk=risk),'edit')[0])
        self.assertFalse(routes.scope(dict(route='solo',file='a.py',risk='low'),'결제 수정')[0])

    def test_legacy_payload(self):
        task = dict(id='1',attempt=1,request='q',project='p')
        self.assertNotIn('route',tm.team_policy.plan_body(task)['response'])

    def test_blocked_worker_escalates(self):
        self.plan('solo','app.py')
        self.answer('build',blocked='needs other modules')
        self.assertEqual(self.current()['state'],'expanding')

    def test_no_answer_only_for_edits(self):
        self.setup_task('오타 수정해줘')
        with self.assertRaisesRegex(AssertionError,'변경 요청'):
            self.answer('plan',route='answer',answer='done',proof='no')
        self.assertEqual(self.current()['state'],'planning')

    def test_frozen_doc_changed(self):
        self.plan('doc','README.md',before='old',after='new')
        self.manager.tick()
        (self.store.cwd(self.current())/'README.md').write_text('other change')
        self.approve()
        self.assertEqual(self.current()['state'],'waiting')
        self.assertEqual(self.current()['route'],'team')
