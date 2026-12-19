import os
import subprocess
import unittest
from unittest.mock import patch

import team_delivery as delivery
import test_team_routes as routes


class Delivery(unittest.TestCase):
    restart = routes.Routing.restart
    setup_task = routes.Routing.setup_task
    current = routes.Routing.current
    answer = routes.Routing.answer

    def git(self,*args):
        return subprocess.check_output(['git',*args],cwd=self.project,text=True,stderr=subprocess.PIPE).strip()

    def setUp(self):
        routes.Routing.setUp(self)
        for obj in (patch('team_delivery.localrig.local_only'),patch.dict(os.environ)):
            obj.start()
            self.addCleanup(obj.stop)
        os.environ.pop('OPENRIG_SESSION_NAME',None)
        self.git('config','user.name','test')
        self.git('config','user.email','test@example.org')
        self.remote = self.root/'remote.git'
        self.git('init','--bare',str(self.remote))
        self.git('remote','add','origin',str(self.remote))
        self.git('push','-u','origin','HEAD')
        self.old = self.git('rev-parse','HEAD')
        (self.project/'item').write_text('updated\n')
        self.git('add','item')
        (self.project/'unrelated').write_text('keep')

    def review(self,request='커밋 푸시 진행해'):
        self.setup_task(request)
        self.answer('plan',digest=self.current()['delivery']['digest'],subject='Update item',proof='verified')
        task = self.current()
        self.assertEqual(task['state'],'git_review')
        self.assertIn('verified',delivery.preview(task))
        return task

    def test_dialog_approved_staged_push(self):
        scope = delivery.inspect_scope(str(self.project),'commit-push')
        self.setup_task('커밋 푸시',approved=scope)
        self.answer('plan',digest=scope['delivery']['digest'],subject='Update item',proof='diff inspected',
                    checks={k:dict(status='PASS',proof='observed '+k) for k in scope['required']})
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.git('rev-parse','@{u}'),self.current()['frozen'])
        self.assertEqual(self.git('status','--short'),'?? unrelated')

    def test_secret_in_intermediate_outgoing_commit(self):
        (self.project/'item').write_text('ghp_'+'a'*24)
        self.git('commit','-qam','first')
        (self.project/'item').write_text('clean')
        self.git('commit','-qam','second')
        with self.assertRaisesRegex(ValueError,'민감'):
            delivery.inspect_scope(str(self.project),'push')

    def test_staged_consent_invalidated_on_change(self):
        scope = delivery.inspect_scope(str(self.project),'commit')
        self.git('add','unrelated')
        with self.assertRaisesRegex(ValueError,'대상 변경'):
            self.store.request(str(self.project),'event','커밋',approved=scope)

    def test_review_then_approved_push_and_no_replay(self):
        task = self.review()
        self.manager.tick()
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
        done = delivery.execute(self.store,task)
        self.assertEqual(done['state'],'archived',done.get('error'))
        self.assertNotEqual(self.git('rev-parse','HEAD'),self.old)
        self.assertEqual(self.git('ls-remote','origin',task['delivery']['ref']).split()[0],done['frozen'])
        self.assertEqual(self.git('status','--short'),'?? unrelated')
        with self.assertRaises(ValueError):
            delivery.execute(self.store,task)

    def test_commit_only_and_push_only(self):
        task = self.review('커밋해줘')
        done = delivery.execute(self.store,task)
        self.assertEqual(done['state'],'archived')
        self.assertEqual(self.git('rev-parse','@{u}'),self.old)
        self.assertEqual(len(delivery.snapshot(str(self.project),'push')['commits']),1)

    def test_stale_or_cancelled(self):
        task = self.review()
        self.store.cancel(task['id'])
        with self.assertRaises(ValueError):
            delivery.execute(self.store,task)
        self.git('add','unrelated')
        with self.assertRaises(ValueError):
            delivery.preview(task)
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_remote_changed(self):
        task = self.review()
        self.git('remote','set-url','origin',str(self.root/'elsewhere'))
        with self.assertRaises(ValueError):
            delivery.execute(self.store,task)

    def test_no_implicit_approval(self):
        for request in ('커밋하지마','push?','푸시 방법 설명','commit && push','커밋 푸시 배포'):
            self.assertIsNone(delivery.intent(request))
        with patch.dict(os.environ,OPENRIG_SESSION_NAME='seat'):
            with self.assertRaises(ValueError):
                self.review()

    def test_push_only_keeps_index(self):
        self.git('commit','-qm','local')
        self.git('add','unrelated')
        task = self.review('푸시')
        done = delivery.execute(self.store,task)
        self.assertEqual(done['state'],'archived')
        self.assertEqual(self.git('diff','--cached','--name-only'),'unrelated')
        self.assertEqual(self.git('rev-parse','@{u}'),done['frozen'])

    def test_network_failure_no_automatic_retry(self):
        task = self.review()
        self.remote.rename(self.root/'offline')
        done = delivery.execute(self.store,task)
        self.assertEqual(done['state'],'git_check')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
        self.manager.tick()
        self.assertEqual(self.current()['state'],'git_check')

    def test_changed_index_without_cancellation(self):
        task = self.review()
        (self.project/'item').write_text('changed after review')
        self.git('add','item')
        with self.assertRaises(ValueError):
            delivery.execute(self.store,task)
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
