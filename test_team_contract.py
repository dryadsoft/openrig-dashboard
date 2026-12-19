import hashlib
import json
import unittest
from unittest.mock import patch

import team_contract as contract
import team_delivery as delivery
import team_manager as tm
import test_team_batch as fixture


class Completion(unittest.TestCase):
    restart = fixture.Batch.restart
    setup_task = fixture.Batch.setup_task
    current = fixture.Batch.current
    answer = fixture.Batch.answer
    git = fixture.Batch.git
    proposal = fixture.Batch.proposal

    def setUp(self):
        fixture.Batch.setUp(self)
        self.run = 'RUN-20261218-ABCD1234'
        self.folder = self.project/'.production-loop/runs'/self.run
        self.folder.mkdir(parents=True)
        (self.project/'.git/info/exclude').write_text('.production-loop/\n')
        (self.project/'AGENTS.md').write_text('done-contract before push. Production Loop docs:verify scope:audit')
        self.docs = self.project/contract.RUNS
        self.docs.mkdir(parents=True)
        self.history = self.project/contract.HISTORY
        self.original = '## Execution records\n\n- [Handoff](00_governance/multi-agent/runs/handoff-20261218-example.md) - `draft`\n'
        self.history.write_text(self.original)
        self.out = self.docs/'done-contract-20261218-example.md'
        for kind in ('task-brief','handoff'):
            name = kind+'-20261218-example'
            (self.docs/(name+'.md')).write_text('id: '+name+'\n'+self.run)
        self.spec = delivery.snapshot(str(self.project),'all-commit-push')
        states = [[f,hashlib.sha256(b'file:0\0'+(self.project/f).read_bytes()).hexdigest()]
                  for f in self.spec['repos'][-1]['files']]
        self.write('run',execution_status='success',verification_status='passed',closure_status='closed',
                   git_commit_after=self.old,fingerprint_version=3,worktree_fingerprint_after='verified')
        self.write('closure',status='closed',outcome='verified',checks=[dict(status='passed')])
        self.write('verification',status='passed',checks_status='passed',recording_status='clear',
                   results=[dict(status='passed')],verified_file_states=states,
                   fingerprint_version=3,worktree_fingerprint='verified')

    def write(self,name,**data):
        (self.folder/(name+'.json')).write_text(json.dumps(dict(run_id=self.run,**data)))

    def draft(self,approved=None):
        self.setup_task(fixture.REQUEST,approved=approved)
        self.assertEqual(self.current()['contract']['count'],1)
        self.answer('plan',repair='done-contract',digest=self.spec['digest'],proof='missing doc only')
        self.manager.tick()
        self.assertEqual(self.current()['state'],'running',self.current()['error'])
        self.start.assert_called_once_with(self.current()['name'],solo=True)
        self.assertNotEqual(self.store.cwd(self.current()),self.project)
        self.answer('build',**{k:'verified '+k for k in contract.FIELDS})
        self.manager.tick()
        self.assertEqual(self.current()['state'],'evaluation')
        self.assertFalse(self.out.exists())

    def approve(self):
        self.answer('verdict',verdict='approve',digest=self.current()['frozen'],reason='verified evidence')
        self.manager.tick()
        self.assertEqual(self.current()['state'],'contract_publish')

    def test_reapproval_preserves_repaired_document_checks(self):
        self.draft()
        self.approve()
        self.manager.tick()
        task = self.store.save(self.current(),'wait',error='retry')
        scope = delivery.inspect_scope(str(self.project),'all-commit-push')
        delivery.retry(self.store,task,approved=scope)
        self.manager.tick()
        self.assertEqual(self.current()['state'],'planning',self.current()['error'])
        with self.assertRaisesRegex(AssertionError,'재검증 누락'):
            self.answer('plan',**self.proposal())
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_preapproved_repair_and_push(self):
        self.draft(approved=delivery.inspect_scope(str(self.project),'all-commit-push'))
        self.approve()
        self.manager.tick()
        self.manager.tick()
        self.assertEqual(self.current()['state'],'planning',self.current()['error'])
        review = self.proposal()
        review['checks']['done-contract'] = dict(status='PASS',proof='reviewed completed draft')
        self.answer('plan',**review)
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.git('rev-parse','@{u}'),self.current()['frozen'])

    def test_repair_review_and_approval(self):
        self.draft()
        self.approve()
        self.manager.tick()
        task = self.current()
        self.assertEqual(task['state'],'inbox',task['error'])
        self.assertEqual(task['attempt'],2)
        self.assertIn(self.run,self.out.read_text())
        self.assertIn('local-only',self.out.read_text())
        self.assertIn(self.out.name,self.history.read_text())
        self.assertEqual(len(self.history.read_text().splitlines()),len(self.original.splitlines())+1)
        self.assertNotEqual(task['delivery']['digest'],self.spec['digest'])
        self.manager.tick()
        key = tm.queue_id(task,'plan')
        body = json.loads(self.jobs[key]['body'])
        self.assertIn('done-contract',body['response']['checks'])
        review = self.proposal()
        review['checks']['done-contract'] = dict(status='PASS',proof='reviewed completed draft')
        self.answer('plan',**review)
        self.assertEqual(self.current()['state'],'git_review')
        self.assertIn(self.out.name,delivery.preview(self.current()))
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
        self.assertEqual(self.git('diff','--cached','--name-only'),'')

    def test_rejection(self):
        self.draft()
        with self.assertRaisesRegex(AssertionError,'승인 보류'):
            self.answer('verdict',verdict='reject',digest=self.current()['frozen'],reason='not proven')
        self.assertFalse(self.out.exists())
        self.assertEqual(self.current()['state'],'interrupted')

    def test_restart_after_creation_does_not_overwrite(self):
        self.draft()
        self.approve()
        contract.publish(self.current())
        stamp = self.out.stat().st_mtime_ns
        self.manager.tick()
        self.assertEqual(self.current()['state'],'inbox',self.current()['error'])
        self.assertEqual(stamp,self.out.stat().st_mtime_ns)

    def test_collision_preserves_existing_file(self):
        self.draft()
        self.approve()
        self.out.write_text('human edit')
        self.manager.tick()
        self.assertEqual(self.out.read_text(),'human edit')
        self.assertEqual(self.current()['state'],'contract_hold')
        self.assertTrue(self.current()['error'])

    def test_evidence_or_worktree_drift(self):
        self.draft()
        self.approve()
        (self.project/'item').write_text('later edit')
        self.manager.tick()
        self.assertFalse(self.out.exists())
        self.assertTrue(self.current()['error'])

    def test_history_edit_does_not_get_overwritten(self):
        self.draft()
        self.approve()
        self.history.write_text(self.original+'manual edit')
        self.manager.tick()
        self.assertFalse(self.out.exists())
        self.assertEqual(self.history.read_text(),self.original+'manual edit')

    def test_no_approval_without_fresh_document_check(self):
        self.draft()
        self.approve()
        self.manager.tick()
        self.manager.tick()
        with self.assertRaisesRegex(AssertionError,'재검증 누락'):
            self.answer('plan',**self.proposal())
        self.assertEqual(self.current()['state'],'planning')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_failed_run(self):
        self.write('closure',status='closed',outcome='failed')
        with self.assertRaises(ValueError):
            contract.candidate(str(self.project),self.spec)

    def test_stale_verified_files(self):
        (self.project/'item').write_text('changed')
        with self.assertRaisesRegex(ValueError,'불일치'):
            contract.candidate(str(self.project),self.spec)

    def test_legacy_plan_and_retry(self):
        with patch.object(contract,'candidate',return_value=None):
            self.setup_task(fixture.REQUEST)
        prior = self.store.save(self.current(),'wait',error='done-contract missing')
        self.assertNotIn('contract',tm.team_policy.plan_body(prior))
        retried = delivery.retry(self.store,prior)
        self.assertEqual(retried['contract']['run'],self.run)
        self.assertEqual(retried['attempt'],2)

    def test_single_agent_or_existing_document(self):
        self.assertIsNone(contract.candidate(str(self.project),dict(self.spec,action='all-commit')))
        self.out.write_text('existing')
        self.assertIsNone(contract.candidate(str(self.project),self.spec))
