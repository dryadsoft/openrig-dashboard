import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import team_manager as tm


class Sandbox:
    def __init__(self):
        self.teams = {tm.MASTER:'ready'}
        self.jobs = {}
        self.started = []

    def prepare(self, name, cwd, profiles, instructions):
        self.teams[name]='absent'

    def start(self, name):
        self.teams[name]='ready'
        self.started.append(name)

    def address(self, name, role):
        return role+'@'+name

    def status(self, name):
        return self.teams[name]

    def stop(self, name):
        self.teams[name]='stopped'
        return 'snapshot'

    def enqueue(self, destination, key, body, tag):
        self.jobs.setdefault(key,dict(destinationSession=destination,body=tm.encode(body),
                                      sourceSession='dashboard@external',claimedAt='now'))


class ManagerTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.project=self.root/'project'
        self.project.mkdir()
        (self.project/'item').write_text('initial')
        for args in (['init','-q'],['add','item'],['-c','user.name=test','-c','user.email=test@example.org',
                                               'commit','-qm','base']):
            subprocess.run(['git',*args],cwd=self.project,check=True)
        self.rig=Sandbox()
        self.jobs=self.rig.jobs
        for key,value in [('projects.load',lambda:(None,[str(self.project)])),
                          ('localrig.queue',lambda:[]),('localrig.fleet',lambda:{}),
                          ('enqueue',self.rig.enqueue),('receipt',self.jobs.__getitem__)]:
            mock=patch('team_manager.'+key,value)
            mock.start()
            self.addCleanup(mock.stop)
        self.restart()

    def restart(self):
        self.store=tm.Ledger(self.root/'state')
        self.addCleanup(self.store.db.close)
        self.manager=tm.Manager(self.store,self.rig)

    def register(self, event, resource=()):
        task=self.store.request(str(self.project),event,'request')
        self.manager.tick()
        self.store.plan(task['id'],'ui','normal','working app',['device'],resource)
        return task['id']

    def result(self,key,failed=False):
        t=self.store.get(key)
        digest=tm.team_workspace.digest(Path(t['cwd']))
        job=tm.queue_id(t,'job')
        qid=tm.queue_id(t,'result')
        body=dict(job=job, digest=digest, id=key, attempt=t['attempt'], generation=t['generation'],
                  checks={'device':dict(status='BLOCKED' if failed else 'PASS',proof='test')},
                  summary='completed')
        for name in ('review','qa'):
            proof=dict(job=job,digest=digest,status='PASS',proof='test')
            q=tm.queue_id(t,name)
            self.jobs[q]=dict(sourceSession=t['members'][name],destinationSession=t['lead'],
                              body=tm.encode(proof))
            body['checks'][name]=dict(queue=q,status='PASS',proof='test')
        self.jobs[qid]=dict(sourceSession=t['lead'],destinationSession=tm.MASTER_SEAT,body=tm.encode(body))
        return qid,digest

    def test_two_worktrees_reverse_delivery_rework_and_restart(self):
        a,b=self.register('a'),self.register('b')
        self.manager.tick()
        for key in (a,b):
            (Path(self.store.get(key)['cwd'])/'item').write_text(key)
        self.assertEqual((self.project/'item').read_text(),'initial')
        qid,digest=self.result(b)
        self.store.receive(qid)
        self.restart()
        self.store.receive(qid)
        self.store.decide(b,digest,'approve','verified')
        with self.assertRaises(ValueError):
            self.store.decide(b,digest,'approve','duplicate')
        self.store.reported(b,'message id')
        self.manager.tick()
        self.assertEqual(self.store.get(b)['state'],'archived')
        self.assertEqual(self.store.get(a)['state'],'running')
        old,digest=self.result(a,True)
        self.store.receive(old)
        with self.assertRaisesRegex(ValueError,'device'):
            self.store.decide(a,digest,'approve','blocked')
        self.store.decide(a,digest,'reject','retry device')
        self.manager.tick()
        with self.assertRaises(ValueError):
            self.store.receive(old)
        qid,digest=self.result(a)
        self.store.receive(qid)
        self.store.decide(a,digest,'approve','verified')
        self.assertEqual(len(self.rig.started),2)
        self.assertEqual(self.store.get(a)['attempt'],2)
        self.assertEqual(sum(e['action']=='receive' for e in self.store.history(b)),1)

    def test_wrong_team_stale_content_and_fake_pass(self):
        key=self.register('a')
        self.manager.tick()
        qid,digest=self.result(key)
        self.jobs[qid]['sourceSession']='foreign'
        with self.assertRaises(ValueError):
            self.store.receive(qid)
        self.result(key)
        t=self.store.receive(qid)
        self.jobs[tm.queue_id(t,'review')]['body']='{"status":"NOT PASS"}'
        with self.assertRaises(ValueError):
            self.store.decide(key,digest,'approve','wrong')
        (Path(t['cwd'])/'item').write_text('new')
        with self.assertRaisesRegex(ValueError,'변경'):
            self.store.decide(key,digest,'approve','wrong')

    def test_duplicate_event_and_resource_reservation(self):
        a=self.register('a',['device'])
        self.assertEqual(a,self.store.request(str(self.project),'a','request')['id'])
        with self.assertRaises(ValueError):
            self.store.request(str(self.project),'a','different')
        b=self.register('b',['device'])
        self.manager.tick()
        self.assertEqual('waiting',self.store.get(b)['state'])
        self.store.cancel(b)
        self.assertEqual('cancelled',self.store.get(b)['state'])
        self.assertEqual(1,len(self.rig.started))

    def test_optimistic_lock_preserves_cancellation(self):
        key=self.register('test')
        old=self.store.get(key)
        self.store.cancel(key)
        with self.assertRaises(ValueError):
            self.store.save(old,'stale',state='preparing')

    def test_service_survives_lost_enqueue_response(self):
        key=self.register('a')
        def lose(*args):
            self.rig.enqueue(*args)
            raise TimeoutError()
        with patch('team_manager.enqueue',lose):
            self.manager.tick()
        self.assertEqual(self.store.get(key)['state'],'dispatch')
        self.restart()
        self.manager.tick()
        self.assertEqual(self.store.get(key)['state'],'running')
        self.assertEqual(2,len(self.jobs))
        self.assertEqual(1,len(self.rig.started))

    def test_recommendation_requires_current_operator_decision(self):
        t=self.store.request(str(self.project),'proposal','UI')
        self.manager.tick()
        proposal=self.store.plan(t['id'],'ui','normal','test',recommend='screen evidence')
        self.manager.tick()
        self.assertFalse(self.rig.started)
        self.store.accept(proposal)
        self.manager.tick()
        self.assertEqual(self.rig.started,[t['name']])
        with self.assertRaises(ValueError):
            self.store.accept(proposal)

    def test_unattended_routing_and_failed_gate(self):
        self.rig.unattended=True
        self.rig.address=lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.rig.start_member=lambda name,role: None
        self.manager.verify_role=lambda name,role: None
        task=self.store.request(str(self.project),'auto','test')
        key=task['id']
        def current():
            return self.store.get(key)
        def answer(phase,**data):
            k=tm.queue_id(current(),phase)
            row=self.jobs[k]
            row.update(qitemId=k,tags=[tm.team_policy.TAG],state='done',
                       closingTransition=dict(actorSession=row['destinationSession']),
                       closureReason='no-follow-on',resolution=tm.encode(data))
        self.manager.tick()
        answer('plan',category='logic',risk='normal',criteria='test',checks=['unit'],resources=[])
        self.manager.tick()
        self.manager.tick()
        answer('job',instructions='one file')
        self.manager.tick()
        self.manager.tick()
        answer('build',summary='changed')
        self.manager.tick()
        self.manager.tick()
        frozen=current()['frozen']
        answer('review',status='PASS',proof='review',digest=frozen)
        answer('qa',status='PASS',proof='qa',digest=frozen,checks={'unit':dict(status='BLOCKED',proof='missing')})
        self.manager.tick()
        self.manager.tick()
        answer('summary',summary='blocked')
        self.manager.tick()
        self.manager.tick()
        answer('verdict',verdict='approve',digest=frozen,reason='stale')
        self.manager.tick()
        self.assertEqual(current()['state'],'evaluation')
        self.assertIn('unit',current()['error'])
        self.assertEqual(len(self.jobs),7)

    def test_lesson_requires_dual_review_archive_and_survives_restart(self):
        self.rig.unattended=True
        self.rig.version='0.178.0'
        self.rig.address=lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.rig.start_member=lambda name,role: None
        self.manager.verify_role=lambda name,role: None
        task=self.store.request(str(self.project),'learning','twice')
        key=task['id']
        def answer(phase,**data):
            t=self.store.get(key)
            k=tm.queue_id(t,phase)
            row=self.jobs[k]
            row.update(qitemId=k,tags=[tm.team_policy.TAG],state='done',
                       closingTransition=dict(actorSession=row['destinationSession']),
                       closureReason='no-follow-on',resolution=tm.encode(data))
        tick=self.manager.tick
        tick()
        answer('plan',category='logic',risk='normal',criteria='test',checks=['unit'],resources=[],
               lesson=dict(topic='scope',advice='Check the exact file'))
        tick()
        tick()
        answer('job',instructions='one file')
        tick()
        tick()
        answer('build',summary='changed',lesson=dict(topic='negative',advice='Test negative input'))
        tick()
        tick()
        frozen=self.store.get(key)['frozen']
        answer('review',status='PASS',proof='review',digest=frozen,
               lesson=dict(topic='review',advice='Inspect the diff'))
        answer('qa',status='PASS',proof='qa',digest=frozen,checks={'unit':dict(status='PASS',proof='unit')})
        tick()
        tick()
        self.assertEqual(set(json.loads(self.jobs[tm.queue_id(task,'summary')]['body'])['candidates']),
                         {'plan','build','review'})
        answer('summary',summary='pass',recommend_lessons=['plan','build'])
        tick()
        tick()
        answer('verdict',verdict='approve',digest=frozen,reason='pass',
               approve_lessons=dict(build='unit',plan='review',review='unit',fake='unit'))
        tick()
        tick()
        self.assertFalse(tm.team_lessons.inventory(self.store.db))
        tick()
        self.assertEqual(self.store.get(key)['state'],'archived')
        self.restart()
        self.manager.verify_role=lambda name,role: None
        self.assertEqual(sorted(x['status'] for x in tm.team_lessons.inventory(self.store.db)),
                         ['active','active','candidate'])
        self.assertTrue((self.store.root/'learned/tasks'/key/'1/build/LEARNED.md').is_file())
        new=self.store.request(str(self.project),'again','twice')
        self.manager.tick()
        self.assertIn('Check the exact file',self.jobs[tm.queue_id(new,'plan')]['body'])
        key=new['id']
        answer('plan',category='logic',risk='normal',criteria='test',checks=['unit'],resources=[])
        self.manager.tick()
        self.manager.tick()
        answer('job',instructions='new')
        self.manager.tick()
        self.manager.tick()
        body=self.jobs[tm.queue_id(new,'build')]['body']
        self.assertIn('Test negative input',body)
        self.assertNotIn('Inspect the diff',body)
        self.assertNotIn('Check the exact file',body)
