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


class VerificationRecovery(unittest.TestCase):
    setUp = ManagerTests.setUp
    restart = ManagerTests.restart

    def current(self):
        return self.store.get(self.key)

    def finish(self,role,**data):
        key = tm.queue_id(self.current(),role)
        row = self.jobs[key]
        row.update(qitemId=key,tags=[tm.team_policy.TAG],state='done',
                   closingTransition=dict(actorSession=row['destinationSession']),
                   closureReason='no-follow-on',resolution=tm.encode(data))

    def test_candidate_transfer_failure_does_not_start_or_loop(self):
        self.start_checks()
        task = self.current()
        saved = self.store.save(task,'fixture',state='preparing',route='team')
        pin = dict(id=task['id'],digest=task['frozen'])
        started = list(self.rig.started)
        with patch.object(self.store,'verification_source',return_value=pin), \
                patch.object(tm.team_workspace,'transfer_candidate',
                             side_effect=tm.team_workspace.WorkspaceError('changed')) as transfer:
            self.manager.advance(saved)
            self.manager.advance(self.current())
            transfer.assert_called_once()
        self.assertEqual(self.rig.started,started)
        self.assertTrue(self.current()['candidate_hold'])
        self.assertEqual(self.current()['state'],'waiting')
        self.assertIn('changed',self.current()['error'])

    def test_verification_only_pins_previous_candidate(self):
        key = ManagerTests.register(self,'previous')
        self.manager.tick()
        previous = self.store.get(key)
        src = self.store.cwd(previous)
        (src/'notice').write_text('candidate')
        frozen = tm.team_workspace.digest(src)
        self.store.save(previous,'hold',state='archived',frozen=frozen)
        self.rig.unattended = True
        self.rig.version = '1.0.0'
        self.rig.address = lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.rig.start_member = lambda name,role: None
        self.manager.verify_role = lambda name,role: None
        event = 'pj-'+tm.hashlib.sha256(b'a').hexdigest()+'-verify'
        self.key = self.store.request(str(self.project),event,'BookTower 검증 진행해',
                                      parent=key,from_prompt=True)['id']
        tick = self.manager.tick
        tick()
        self.assertEqual(self.current()['verification_candidates'],{key:frozen})
        self.finish('plan',route='team',category='logic',risk='normal',
                    criteria=f'verify-candidate:{key}:{frozen}',checks=['unit'],resources=[])
        tick()
        tick()
        task = self.current()
        self.assertEqual(task.get('phase'),'job',task.get('error'))
        dst = self.store.cwd(task)
        self.assertNotEqual(src,dst)
        self.assertEqual(tm.team_workspace.digest(dst),frozen)
        explicit = dict(task,request='BookTower 검증만 진행해',criteria='BookTower')
        self.assertEqual(self.store.verification_source(explicit),task['verification_source'])
        self.assertIsNone(self.store.verification_source(dict(explicit,parent=None)))
        self.assertIsNone(self.store.verification_source(dict(explicit,request='수정하고 검증 진행해')))
        legacy = dict(task,criteria=f'후보 {src} 해시 {frozen}')
        self.assertEqual(self.store.verification_source(legacy),task['verification_source'])
        for overrides in [dict(project='other'),dict(parent='other'),dict(request='개발 진행해'),
                          dict(verification_candidates={}),dict(criteria='verify-candidate:unknown')]:
            with self.assertRaises(ValueError):
                self.store.verification_source(dict(task,**overrides))
        self.finish('job',instructions='verify')
        tick()
        tick()
        body = json.loads(self.jobs[tm.queue_id(task,'build')]['body'])
        self.assertEqual(body['verification_source']['digest'],frozen)
        self.assertNotIn('Make the requested local change',body['instruction'])
        (dst/'notice').write_text('drift')
        self.finish('build',summary='done')
        tick()
        self.assertIn('후보 변경',self.current()['error'])
        self.assertEqual((src/'notice').read_text(),'candidate')

    def start_checks(self,attempt=1,gate='unit'):
        self.rig.unattended = True
        self.rig.version = '1.0.0'
        self.rig.address = lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.rig.start_member = lambda name,role: None
        self.manager.verify_role = lambda name,role: None
        event = 'pj-'+tm.hashlib.sha256(b'a').hexdigest()+'-turn'
        self.key = self.store.request(str(self.project),event,'개발 진행해',from_prompt=True)['id']
        tick = self.manager.tick
        tick()
        self.finish('plan',route='team',category='logic',risk='normal',criteria='test',checks=[gate],resources=[])
        tick()
        if attempt==3:
            self.store.save(self.current(),'reject',attempt=3,feedback='previous reason')
        tick()
        self.finish('job',instructions='one file')
        tick()
        tick()
        self.finish('build',summary='changed')
        tick()
        tick()
        self.digest = self.current()['frozen']

    def checks(self,review='PASS',qa='BLOCKED',malformed=False):
        item = dict(status=qa,proof='test')
        checks = dict(unit=item)
        if malformed:
            checks.update(qa=item,review=item)
        self.finish('review',status=review,proof='independent',digest=self.digest)
        self.finish('qa',digest=self.digest,checks=checks,**item)
        self.manager.tick()

    def judge(self,approve=False):
        tick = self.manager.tick
        tick()
        self.finish('summary',summary='results')
        tick()
        tick()
        self.finish('verdict',verdict='approve' if approve else 'reject',digest=self.digest,reason='findings')

    def test_third_rejection_reopens_only_qa_then_rechecks_approval(self):
        self.start_checks(3)
        self.checks()
        self.judge()
        task = self.store.save(self.current(),'reject',state='interrupted',feedback='findings',
                               error='3회 반려 · 자동 재시도 중단')
        original = set(self.jobs)
        self.manager.tick()
        self.assertEqual(self.current()['state'],'running',self.current()['error'])
        self.restart()
        self.manager.verify_role = lambda name,role: None
        tick = self.manager.tick
        tick()
        request = self.current()
        self.assertEqual(request['cwd'],task['cwd'])
        self.assertEqual(request['attempt'],3)
        self.assertEqual(set(self.jobs)-original,{tm.queue_id(request,'qa')})
        extra = json.loads(self.jobs[tm.queue_id(request,'qa')]['body'])['qa_retry']
        self.assertEqual(extra['review']['proof'],'independent')
        self.assertEqual(extra['before'],self.digest)
        self.finish('qa',status='PASS',digest=self.digest,proof='reran',checks=dict(unit=dict(status='PASS',proof='ok')))
        tick()
        self.assertEqual(self.current()['qa_after'],self.digest)
        self.judge(True)
        tick()
        self.assertEqual(self.current()['state'],'approved',self.current()['error'])
        self.assertEqual(len(self.jobs)-len(original),3)

    def test_invalid_checks_retry_then_fail_routes_to_build(self):
        self.start_checks()
        self.checks(review='FAIL',malformed=True)
        self.manager.tick()
        self.assertIn('-v1-qa',tm.queue_id(self.current(),'qa'))
        self.finish('qa',status='PASS',digest=self.digest,proof='new',checks=dict(unit=dict(status='PASS',proof='ok')))
        self.manager.tick()
        self.judge()
        self.manager.tick()
        self.assertEqual(self.current()['state'],'dispatch')
        self.assertEqual(self.current()['attempt'],2)
        self.assertIsNone(self.current()['qa_retry'])

    def test_wrong_digest_and_changed_files_never_retry(self):
        self.start_checks()
        self.digest = 'other'
        self.checks(malformed=True)
        self.assertIn('버전 불일치',self.current()['error'])
        self.digest = self.current()['frozen']
        (self.store.cwd(self.current())/'item').write_text('drift')
        self.checks(malformed=True)
        self.assertIn('대상 변경',self.current()['error'])
        self.assertFalse(self.current().get('qa_retry'))

    def test_blocked_retry_requires_same_chat_for_another_round(self):
        import team_pj
        self.start_checks()
        self.checks()
        self.judge()
        self.manager.tick()
        self.manager.tick()
        self.finish('qa',status='BLOCKED',digest=self.digest,proof='missing',
                    checks=dict(unit=dict(status='BLOCKED',proof='test')))
        self.manager.tick()
        self.judge()
        self.manager.tick()
        self.assertEqual(self.current()['state'],'interrupted')
        self.manager.tick()
        self.assertEqual(self.current()['state'],'interrupted')
        with patch('team_pj.projects.Catalog'),patch('team_pj.catalog_rows',return_value=[dict(path=str(self.project),label='app')]):
            def retry(session):
                return team_pj.handle(self.store,session,'again','$pj retry '+self.key,verified=True)
            with self.assertRaises(ValueError):
                retry('b')
            self.assertIn('재검증 접수',retry('a'))
            with self.assertRaises(ValueError):
                retry('a')
        self.manager.tick()
        self.manager.tick()
        self.assertIn('-v2-qa',tm.queue_id(self.current(),'qa'))
        self.assertEqual(self.current()['attempt'],1)

    def test_drift_after_retry_dispatch_blocks_summary(self):
        self.start_checks()
        self.checks(malformed=True)
        self.manager.tick()
        (self.store.cwd(self.current())/'item').write_text('changed during retry')
        self.finish('qa',status='PASS',digest=self.digest,proof='ok',checks=dict(unit=dict(status='PASS',proof='ok')))
        self.manager.tick()
        self.assertIn('검증 이후 변경',self.current()['error'])
        self.assertNotIn(tm.queue_id(self.current(),'summary'),self.jobs)

    def formal_retry(self):
        gate = 'Production Loop verification'
        self.start_checks(3,gate)
        tick = self.manager.tick
        for _ in range(2):
            block = dict(status='BLOCKED',proof='cache',cause='environment')
            self.finish('review',digest=self.digest,**block)
            tick()
            self.finish('qa',digest=self.digest,checks={gate:block},**block)
            tick()
            self.judge()
            tick()
            tick()
        task = self.current()
        self.assertEqual(task['phase'],'build',task.get('error'))
        self.assertEqual(task['attempt'],3)
        key = tm.queue_id(task,'build')
        self.assertTrue(key.endswith('-v2-build'))
        self.assertIn('Verification only',json.loads(self.jobs[key]['body'])['instruction'])
        self.assertNotIn(key,task['sent'])
        self.jobs[key].update(qitemId=key,tags=[tm.team_policy.TAG],state='pending')
        with patch('team_manager.enqueue',side_effect=AssertionError('duplicate')):
            tick()
        self.assertIn(key,self.current()['sent'])
        return task

    def test_formal_pass_requires_new_independent_evidence(self):
        self.formal_retry()
        self.finish('build',digest=self.digest,status='PASS',proof='log')
        self.manager.tick()
        self.manager.tick()
        t = self.current()
        self.assertEqual(t['build'],'changed')
        self.assertEqual(t['phase'],'checks')
        self.assertIn(tm.queue_id(t,'review'),self.jobs)
        self.assertNotIn(tm.queue_id(t,'qa'),self.jobs)

    def test_formal_block_does_not_loop(self):
        self.formal_retry()
        self.finish('build',digest=self.digest,status='BLOCKED',proof='cache')
        self.manager.tick()
        t = self.current()
        self.assertEqual(t['state'],'interrupted')
        self.manager.tick()
        self.assertEqual(self.current()['version'],t['version'])

    def test_environment_review_rechecks_same_code_before_qa(self):
        self.start_checks(3)
        self.finish('review',status='BLOCKED',proof='missing runtime',cause='environment',digest=self.digest)
        self.finish('qa',status='BLOCKED',proof='missing runtime',digest=self.digest,
                    checks=dict(unit=dict(status='BLOCKED',proof='runtime')))
        tick = self.manager.tick
        tick()
        self.judge()
        tick()
        tick()
        t = self.current()
        self.assertEqual(t['attempt'],3)
        self.assertIn('-v1-review',tm.queue_id(t,'review'))
        self.assertNotIn(tm.queue_id(t,'qa'),self.jobs)
        self.finish('review',status='PASS',proof='fresh review',digest=self.digest)
        tick()
        body = json.loads(self.jobs[tm.queue_id(t,'qa')]['body'])
        self.assertEqual(body['qa_retry']['review']['proof'],'fresh review')
        self.finish('qa',status='PASS',proof='reran',digest=self.digest,
                    checks=dict(unit=dict(status='PASS',proof='ok')))
        tick()
        self.judge(True)
        tick()
        self.assertEqual(self.current()['state'],'approved',self.current()['error'])

    def test_real_failure_overrides_environment_block(self):
        self.start_checks()
        self.finish('review',status='BLOCKED',proof='missing runtime',cause='environment',digest=self.digest)
        self.finish('qa',status='BLOCKED',proof='partial',digest=self.digest,
                    checks=dict(unit=dict(status='FAIL',cause='environment',proof='assertion')))
        self.manager.tick()
        self.judge()
        self.manager.tick()
        self.assertEqual(self.current()['attempt'],2)
        self.assertFalse(self.current().get('qa_retry'))

    def test_dependencies_only_if_manifest_matches(self):
        import team_checks
        (self.project/'package.json').write_text('{}')
        (self.project/'node_modules').mkdir()
        for args in (['add','package.json'],['-c','user.name=test','-c','user.email=test@example.org',
                                             'commit','-qm','manifest']):
            subprocess.run(['git',*args],cwd=self.project,check=True)
        self.start_checks()
        work = self.store.cwd(self.current())
        for phase in ('build','review','qa'):
            body = json.loads(self.jobs[tm.queue_id(self.current(),phase)]['body'])
            self.assertEqual(body['node_preflight']['read_only_dependencies'],str(self.project/'node_modules'))
            self.assertIn('NODE_PATH',body['instruction'])
        self.checks(malformed=True)
        self.assertFalse((work/'node_modules').exists())
        (self.project/'package.json').write_text('{"changed":true}')
        with self.assertRaises(tm.localrig.Notice):
            team_checks.dependencies(work)
        self.manager.tick()
        task = self.current()
        new = json.loads(self.jobs[tm.queue_id(task,'qa')]['body'])
        self.assertEqual(new['node_preflight'],dict(state='unverified'))
        self.assertNotIn('read_only_dependencies',new['qa_retry'])
        self.assertEqual(tm.team_policy.work(task,'review')['node_preflight']['state'],'shared')


class DeviceReservationTests(unittest.TestCase):
    def test_only_verified_idle_hold_releases_device_resources(self):
        from unittest.mock import Mock
        rig = Mock(unattended=True)
        rig.address.return_value='builder'
        store = Mock()
        manager = tm.Manager(store,rig)
        proof = dict(status='FAIL',digest='abc',proof='failed test')
        owner = dict(id='x',name='team-x',attempt=3,state='interrupted',phase='build',
                     resources=['ios-simulator','other'],route='team',unattended=True,
                     verification_round=2,frozen='abc',verification_report=proof,
                     sent=['qitem-x-3-v2-build'],members={'build':'builder'},error='FAIL')
        waiting = dict(resources=['ios-simulator'])
        with patch.object(tm,'receipt'),patch.object(tm.team_policy,'work'), \
                patch.object(tm.team_policy,'response',return_value=proof) as result, \
                patch.object(tm,'team_validation_busy',return_value=False) as busy:
            for change in (dict(state='running'),dict(phase='verdict'),dict(qa_resume=True),
                           dict(formal_staged=True),dict(validation='running'),dict(frozen='different'),
                           dict(sent=[]),dict(verification_report=None)):
                manager.release_devices(dict(owner,**change),waiting)
            rig.devices_idle.return_value=False
            manager.release_devices(owner,waiting)
            rig.devices_idle.return_value=True
            busy.return_value=True
            manager.release_devices(owner,waiting)
            busy.return_value=False
            result.return_value=dict(proof,digest='different')
            manager.release_devices(owner,waiting)
            store.save.assert_not_called()
            result.return_value=proof
            manager.release_devices(owner,waiting)
            store.save.assert_called_once_with(owner,'release_devices',error='FAIL',
                                                resources=['other'],released_devices=['ios-simulator'])
