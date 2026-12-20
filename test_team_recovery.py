import json
import unittest
from unittest.mock import patch

import localrig
import team_manager as tm
import team_pj
import team_progress
import team_recovery
import test_team_manager as fixtures


class RecoveryTests(unittest.TestCase):
    setUp = fixtures.ManagerTests.setUp
    restart = fixtures.ManagerTests.restart
    current = fixtures.VerificationRecovery.current
    finish = fixtures.VerificationRecovery.finish
    start_checks = fixtures.VerificationRecovery.start_checks
    checks = fixtures.VerificationRecovery.checks
    judge = fixtures.VerificationRecovery.judge

    def test_unchanged_failure_stops_but_different_evidence_can_retry(self):
        self.start_checks()
        self.checks(review='FAIL',qa='PASS')
        self.judge()
        signature = team_recovery.signature(self.current())
        self.assertNotEqual(signature,team_recovery.signature(dict(self.current(),frozen='new')))
        self.store.save(self.current(),'fixture',last_failure=signature)
        self.manager.tick()
        self.assertTrue(self.current()['repeated_failure'])
        self.assertEqual(self.current()['state'],'interrupted')

    def test_dependency_wait_until_ready_then_only_qa(self):
        with patch('team_checks.node_preflight',return_value=dict(state='missing')):
            self.start_checks()
            task = self.current()
            body = json.loads(self.jobs[tm.queue_id(task,'job')]['body'])
            self.assertEqual(body['node_dependency_state'],'missing')
            self.finish('review',status='PASS',proof='independent',digest=self.digest)
            self.finish('qa',status='BLOCKED',cause='environment',proof='missing dependencies',
                        digest=self.digest,checks=dict(unit=dict(status='BLOCKED',proof='missing')))
            self.manager.tick()
            self.judge()
            self.manager.tick()
            original = set(self.jobs)
            self.manager.tick()
            self.assertTrue(self.current()['dependency_wait'])
            self.assertEqual(original,set(self.jobs))
        with patch('team_checks.node_preflight',return_value=dict(state='local')):
            self.manager.tick()
            self.manager.tick()
        self.assertEqual(set(self.jobs)-original,{tm.queue_id(self.current(),'qa')})
        self.assertEqual(self.current()['attempt'],1)

    def test_repair_new_worktree_once_from_same_chat(self):
        parent = fixtures.ManagerTests.register(self,'candidate')
        self.manager.tick()
        source = self.store.get(parent)
        src = self.store.cwd(source)
        (src/'new').write_text('feature')
        frozen = tm.team_workspace.digest(src)
        self.store.save(source,'fixture',state='archived',frozen=frozen)
        self.start_checks()
        # A pre-upgrade verification job referenced the original via its managed path.
        self.checks(review='FAIL',qa='PASS')
        self.judge()
        task = self.current()
        task = self.store.save(task,'fixture',criteria=f'기능 변경 없이 {src} {frozen}',request='검증 진행해',
                               risk='high',resources=['ios-simulator'],verification_candidates={parent:frozen})
        self.jobs[tm.queue_id(task,'verdict')]['body'] = tm.encode(tm.team_policy.work(task,'verdict'))
        self.manager.tick()
        self.assertTrue(self.current().get('repair_required'),self.current()['error'])
        key = self.key
        def progress():
            return team_progress.report(self.store,[str(self.project)],tm.LABEL)
        self.assertIn('$pj repair '+key,progress())
        with patch('team_pj.projects.Catalog'),patch('team_pj.catalog_rows',return_value=[dict(path=str(self.project))]):
            def command(session,turn):
                return team_pj.handle(self.store,session,turn,'$pj repair '+key,verified=True)
            with self.assertRaises(localrig.Notice):
                command('other','1')
            reply = command('a','2')
            self.assertEqual(reply,command('a','3'))
        child, = [r for r in self.store.rows() if r.get('parent')==key]
        self.assertIn(child['id'],reply)
        self.assertIn('후속 수정 · '+child['id'],progress())
        self.assertNotIn('$pj repair '+key,progress())
        self.assertNotIn('결함 수정 승인 대기',progress())
        self.key = child['id']
        tick = self.manager.tick
        tick()
        self.finish('plan',route='team',category='logic',risk='low',criteria='local repair',checks=['regression'],resources=[])
        tick()
        self.manager.seats = 13
        self.rig.devices_idle = lambda name: False
        tick()
        self.assertEqual(self.current()['state'],'waiting')
        self.rig.devices_idle = lambda name: True
        tick()
        child = self.current()
        self.assertEqual(child.get('phase'),'job',child.get('error'))
        self.assertEqual(child['risk'],'high')
        self.assertEqual(child['resources'],['ios-simulator'])
        self.assertEqual(set(child['checks']),{'qa','review','unit','regression'})
        self.assertNotIn('verification_source',child)
        self.assertNotIn('git_consent',child)
        dst = self.store.cwd(child)
        self.assertEqual(tm.team_workspace.digest(dst),frozen)
        (dst/'new').write_text('repaired')
        self.assertEqual((src/'new').read_text(),'feature')
        with patch('team_pj.projects.Catalog'),patch('team_pj.catalog_rows',return_value=[dict(path=str(self.project))]):
            self.assertIn(child['id'],command('a','4'))
        self.store.save(self.store.get(parent),'fixture',frozen='0'*64)
        with self.assertRaisesRegex(ValueError,'기존 검증 후보'):
            team_recovery.check_parent(self.store,child)
        self.store.save(child,'fixture',state='waiting')
        tick()
        self.assertTrue(self.current().get('candidate_hold'))
        self.assertIn('수정 후보 확인 보류',self.current()['error'])
