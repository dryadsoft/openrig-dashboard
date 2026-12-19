import localrig
import unittest
from unittest.mock import patch

import agy_delivery as delivery
import team_agy
import team_policy
import test_team_contract as contract_fixture
import test_team_delivery as fixture
import test_team_batch as batch_fixture


class GitReview(unittest.TestCase):
    restart = fixture.Delivery.restart
    setup_task = fixture.Delivery.setup_task
    current = fixture.Delivery.current
    answer = fixture.Delivery.answer
    git = fixture.Delivery.git

    def setUp(self):
        fixture.Delivery.setUp(self)
        self.git('restore','--staged','item')
        self.git('restore','item')
        (self.project/'unrelated').unlink()
        (self.project/'test_demo.py').write_text('import unittest\nclass T(unittest.TestCase):\n    def test_one(self): self.assertEqual(1,1)\n')
        self.git('add','test_demo.py')

    def test_scoped_review_and_drift(self):
        self.setup_task('커밋 푸시 진행해')
        body = team_policy.plan_body(self.current())
        context,_ = delivery.inspect(self.store.root/'rigs',body,{})
        self.assertIn('test_demo.py',context['repositories']['.']['diff'])
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
        (self.project/'test_demo.py').write_text('unexpected')
        self.git('add','test_demo.py')
        with self.assertRaises((ValueError,localrig.Notice)):
            delivery.confirm(self.store.root/'rigs',body)

    def test_push_includes_each_commit(self):
        self.git('commit','-qm','one')
        (self.project/'hello.md').write_text('hello')
        self.git('add','hello.md')
        self.git('commit','-qm','two')
        self.setup_task('푸시')
        body = team_policy.plan_body(self.current())
        context,_ = delivery.inspect(self.store.root/'rigs',body,{})
        self.assertEqual(len(context['repositories']['.']['commits']),2)
        self.assertEqual(self.git('rev-parse','@{u}'),self.old)

    def test_group_review_uses_actual_proof(self):
        self.setup_task(batch_fixture.REQUEST)
        body = team_policy.plan_body(self.current())
        with patch.object(team_agy,'ROOT',self.store.root/'rigs'),patch.object(
                team_agy,'invoke',return_value=('id',dict(checks={'tests':dict(status='PASS',proof='fake')}))):
            result=team_agy.assess('master',body,{},self.root,'id',{})
        self.assertIn('1 tests',result['checks']['tests']['proof'])
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)


class ContractReview(unittest.TestCase):
    restart = fixture.Delivery.restart
    setup_task = fixture.Delivery.setup_task
    current = fixture.Delivery.current
    answer = fixture.Delivery.answer
    git = fixture.Delivery.git
    setUp = contract_fixture.Completion.setUp

    def test_verified_run_and_stale_evidence(self):
        self.git('restore','item')
        (self.project/'unrelated').unlink()
        self.setUpEvidence()
        self.setup_task(batch_fixture.REQUEST)
        body=team_policy.plan_body(self.current())
        ctx,_=delivery.inspect(self.store.root/'rigs',body,{})
        self.assertIn(self.run,ctx['documents']['brief'])
        self.assertEqual(ctx['verified_run']['run'],self.run)
        self.assertFalse(self.out.exists())
        (self.folder/'closure.json').write_text('{}')
        with self.assertRaises((ValueError,localrig.Notice)):
            delivery.confirm(self.store.root/'rigs',body)

    write=contract_fixture.Completion.write

    def setUpEvidence(self):
        import hashlib,json
        import team_delivery
        spec = team_delivery.snapshot(str(self.project),'all-commit-push')
        states = [[f,hashlib.sha256(b'file:0\0'+(self.project/f).read_bytes()).hexdigest()]
                  for f in spec['repos'][-1]['files']]
        path = self.folder/'verification.json'
        path.write_text(json.dumps(dict(json.loads(path.read_text()),verified_file_states=states)))

    def test_managed_contract_build_and_verdict(self):
        import team_profiles
        import team_contract
        self.git('restore','item')
        (self.project/'unrelated').unlink()
        self.setUpEvidence()
        profile = dict(runtime='agy-managed',runtime_version='1.6.0',
                       model='gemini-4-neon-medium',effort='medium')
        team_profiles.configure(self.store.home,'project',str(self.project),'build','manual',profile)
        self.setup_task(batch_fixture.REQUEST)
        self.answer('plan',repair='done-contract',digest=self.current()['delivery']['digest'],proof='verified')
        self.manager.tick()
        task = self.current()
        self.assertEqual(task['state'],'running',task['error'])
        with patch.object(team_agy,'ROOT',self.store.root/'rigs'),patch.object(team_agy,'invoke') as ask:
            ask.return_value = ('id',{k:'verified '+k for k in team_contract.FIELDS})
            self.answer('build',**team_agy.assess('build',team_policy.work(task,'build'),{},
                        self.root,'id',dict(cwd=task['cwd'])))
            task = self.current()
            self.assertFalse(self.out.exists())
            self.manager.tick()
            ask.return_value = ('id',dict(verdict='approve',digest=task['frozen'],reason='evidence verified'))
            self.answer('verdict',**team_agy.assess('master',team_policy.work(task,'verdict'),{},
                        self.root,'id',{}))
        self.manager.tick()
        self.manager.tick()
        self.assertIn(self.run,self.out.read_text())
        self.assertEqual(self.current()['state'],'inbox')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)
