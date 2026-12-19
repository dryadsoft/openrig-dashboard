import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch, Mock

import localrig
import team_chat
import team_manager as tm
import team_pj as pj
import test_team_batch as fixture


class Chat(unittest.TestCase):
    restart = fixture.Batch.restart
    git = fixture.Batch.git
    child = fixture.Batch.child
    proposal = fixture.Batch.proposal
    current = fixture.Batch.current
    answer = fixture.Batch.answer

    def setUp(self):
        fixture.Batch.setUp(self)
        self.rig.unattended = True
        self.rig.version = '1.0.0'
        self.rig.address = lambda name,role: tm.MASTER_SEAT if role=='master' else role+'@'+name
        self.manager.verify_role = Mock()
        for mock in (patch('team_pj.projects.Catalog'),
                     patch('team_pj.catalog_rows',return_value=[dict(path=str(self.project),label='demo')])):
            mock.start()
            self.addCleanup(mock.stop)
        self.turn = 0
        self.say('$pj demo')

    def say(self,text,session='a',turn=None):
        self.turn += 1
        with patch.dict(os.environ,OPENRIG_SESSION_NAME=tm.MASTER_SEAT):
            return pj.handle(self.store,session,turn or str(self.turn),text,verified=True)

    def test_help_keeps_task_but_requires_fresh_question(self):
        self.say('$commit-push')
        task, = self.store.rows()
        review = '$pj review '+task['id']
        self.assertIn(review,self.say('$pj help'))
        self.assertIn('열린 승인 질문이 없습니다',self.say('승인'))
        self.assertEqual(self.store.rows(),[task])
        self.assertIn('승인 필요',self.say(review))

    def test_full_push(self):
        self.child()
        body = self.say('$commit-push')
        self.assertIn('apps/child',body)
        self.assertIn('unrelated',body)
        self.key = self.store.rows()[0]['id']
        self.assertIn('승인 접수',self.say('승인'))
        self.assertEqual(self.git('rev-parse','HEAD'),self.git('rev-parse','@{u}'))
        self.manager.tick()
        self.assertEqual(self.current()['state'],'inbox',self.current()['error'])
        self.manager.tick()
        self.answer('plan',**self.proposal())
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.git('rev-parse','HEAD:apps/child'),self.git('-C','apps/child','rev-parse','@{u}'))
        self.assertEqual(self.git('rev-parse','@{u}'),self.current()['frozen'])
        self.assertIn(self.key,self.say('결과 알려줘'))
        notice, = [job for key,job in self.jobs.items() if '-final-' in key]
        self.assertEqual(notice['destinationSession'],tm.MASTER_SEAT)
        body = json.loads(notice['body'])
        self.assertEqual(body['phase'],'final')
        self.assertEqual(body['result'],self.say('결과 알려줘'))
        self.assertIn('원격 확인 · apps/child',body['result'])
        self.assertIn(self.current()['frozen'][:12],body['result'])
        self.assertNotIn('request',body)
        self.assertIsNone(pj.candidate(body['result'],'codex'))

    def test_explicit_all_git_skill_without_project_install(self):
        self.git('add','item')
        body = self.say('$commit-push 변경된파일 모두 포함해.')
        self.assertIn('승인 필요',body)
        self.assertIn('unrelated',body)
        task, = self.store.rows()
        self.assertEqual((task['state'],task['suggestion']),('git_proposed','all-commit-push'))
        self.assertFalse(task.get('git_consent'))
        self.assertIn('거절 완료',self.say('거절'))
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_staged_only_and_reject(self):
        self.git('add','item')
        body = self.say('$commit-push')
        self.assertIn('item',body)
        self.assertNotIn('unrelated',body)
        self.assertIn('거절 완료',self.say('거절'))
        self.manager.tick()
        self.assertEqual(self.store.rows()[0]['state'],'cancelled')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_changed_scope(self):
        self.say('$commit-push')
        (self.project/'item').write_text('changed')
        with self.assertRaisesRegex(localrig.Notice,'범위 변경'):
            self.say('승인')
        self.say('승인 대기 보여줘')
        self.say('승인')
        (self.project/'item').write_text('another')
        self.manager.tick()
        task = self.store.rows()[0]
        self.assertIn('범위 변경',task['error'])
        self.assertNotIn('chat_decision',task)
        self.assertFalse(self.jobs)

    def test_selection_and_replay(self):
        self.say('$commit-push')
        self.say('$commit-push')
        first,second = self.store.rows()
        self.assertIn(first['id'],self.say('승인 대기 보여줘'))
        self.assertIn('없습니다',self.say('승인'))
        self.say('$pj review '+first['id'])
        self.say('$pj demo')
        self.assertIn('없습니다',self.say('승인'))
        self.say('$pj review '+first['id'])
        self.assertIsNone(self.say('승인','other'))
        self.say('승인',turn='one')
        self.say('$pj review '+second['id'])
        with self.assertRaisesRegex(ValueError,'이미 처리'):
            self.say('승인',turn='one')
        self.assertNotIn('chat_decision',self.store.get(second['id']))

    def test_intake(self):
        t = self.store.request(str(self.project),'external','fix',client='agy',from_prompt=True)
        self.assertIn('무인 Master',self.say('승인 대기 보여줘'))
        self.say('승인')
        self.manager.tick()
        self.assertEqual(self.store.get(t['id'])['state'],'inbox')

    def test_skill_prompt_and_expiry(self):
        path = self.project/'.agents/skills/demo/SKILL.md'
        path.parent.mkdir(parents=True)
        path.write_text('Read the manual')
        with patch('team_chat.time.time',return_value=10):
            self.assertIn('승인할까요',self.say('$demo 설정 수정해줘'))
        with self.assertRaisesRegex(localrig.Notice,'만료'):
            self.say('승인')
        self.say('승인 대기 보여줘')
        self.say('승인')
        self.manager.tick()
        self.assertTrue(self.store.rows()[0]['ops_approved'])

    def test_notification_is_literal(self):
        with patch('team_chat.subprocess.check_output',return_value='tty1\n'), patch('team_chat.subprocess.run') as run:
            team_chat.display(tm.MASTER_SEAT,'$pj review example')
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:3],['tmux','display-message','-l'])
            self.assertIn('tty1',cmd)
            self.assertIn('$pj review example',cmd[-1])

    def test_master_hook_intervening_question(self):
        event = dict(hook_event_name='UserPromptSubmit',cwd=str(self.store.home),session_id='a')
        (self.store.root/'enabled').touch()
        with patch.object(tm,'ROOT',self.store.root), patch.object(tm,'identity'), patch.object(tm,'Rig') as rig, \
             patch('team_pj.Path.cwd',return_value=self.store.home), patch.dict(os.environ,OPENRIG_SESSION_NAME=tm.MASTER_SEAT):
            rig.return_value.unattended = True
            def submit(turn,text):
                return pj.hook(dict(event,turn_id=turn,prompt=text))
            self.assertIn('승인 필요',submit('a','$commit-push'))
            self.assertIsNone(submit('b','무슨 뜻이야?'))
            self.assertIn('없습니다',submit('c','승인'))
            self.assertIn('승인 필요',submit('d','승인 대기 보여줘'))
            self.assertIn('승인 접수',submit('e','승인'))

    def test_mid_task_recommendation(self):
        self.say('로그인 오류 수정해줘')
        self.manager.tick()
        task = self.store.rows()[0]
        self.store.plan(task['id'],'ui','normal','test',recommend='screen evidence')
        self.assertIn('screen evidence',self.say('승인 대기 보여줘'))
        self.say('승인')
        self.manager.tick()
        self.assertEqual(self.store.get(task['id'])['state'],'waiting')

    def notice_task(self):
        self.say('$commit-push')
        task, = self.store.rows()
        running = self.store.save(task,'git_authorized',state='git_running',
                                  delivery=dict(action='commit-push',branch='main',tree='tree',remote='hash'))
        return self.store.save(running,'stopped',state='archived',frozen=self.old,report='done')

    def retry_notice(self):
        self.store.db.execute('UPDATE git_notices SET due=0')
        self.store.db.commit()
        self.manager.tick()

    def test_result_recovery_after_restart_and_ack(self):
        task = self.notice_task()
        self.restart()
        self.manager.verify_role = Mock()
        self.manager.tick()
        qid, = self.jobs
        job = self.jobs[qid]
        job.update(qitemId=qid,state='pending',tags=[tm.team_policy.TAG])
        with patch.object(tm,'enqueue') as send:
            self.retry_notice()
            job.update(state='done',closingTransition=dict(actorSession=tm.MASTER_SEAT),
                       closureReason='no-follow-on',resolution=tm.encode(dict(received=task['id'])))
            self.retry_notice()
            self.manager.tick()
            send.assert_not_called()
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM git_notices').fetchone()[0],0)
        self.assertEqual(self.store.get(task['id']),task)

    def test_uncertain_create_recovers_without_duplicate(self):
        task = self.notice_task()
        def timeout(seat,key,body,tag):
            self.rig.enqueue(seat,key,body,tag)
            self.jobs[key].update(qitemId=key,state='in-progress',tags=[tag])
            raise TimeoutError()
        with patch.object(tm,'enqueue',side_effect=timeout) as send, patch('sys.stderr'):
            self.manager.tick()
            self.retry_notice()
            self.assertEqual(send.call_count,1)
        self.assertEqual(self.store.get(task['id']),task)

    def test_queue_outage_retries_notice_only(self):
        task = self.notice_task()
        with patch.object(tm,'enqueue',side_effect=TimeoutError()) as send, patch('sys.stderr'):
            self.manager.tick()
            key = send.call_args.args[1]
        with patch.object(tm,'receipt',side_effect=subprocess.CalledProcessError(1,'show')), \
             patch('team_delivery.execute') as execute:
            self.retry_notice()
            execute.assert_not_called()
        self.assertEqual(list(self.jobs),[key])
        self.assertEqual(self.store.get(task['id']),task)

    def test_partial_failure_never_reports_full_success(self):
        self.say('$commit-push')
        task, = self.store.rows()
        failed = self.store.save(task,'git_uncertain',state='git_check',error='private test detail',
                                 progress=['libs/a commit '+self.old,'libs/a push '+self.old],
                                 delivery=dict(action='all-commit-push',repos=[dict(path='libs/a',branch='main')]))
        self.manager.tick()
        notice, = self.jobs.values()
        result = json.loads(notice['body'])['result']
        self.assertIn('전체 완료 미확인',result)
        self.assertIn('원격 확인 · libs/a',result)
        self.assertNotIn('호스트 실행 완료',result)
        self.assertNotIn(failed['error'],result)

    def test_stale_hold_not_sent_after_retry(self):
        self.say('$commit-push')
        task, = self.store.rows()
        held = self.store.save(task,'git_hold',state='git_check',git_hold=True)
        self.store.save(held,'cancel',state='cancelled')
        self.manager.tick()
        self.assertFalse(self.jobs)

    def completed_analysis(self):
        self.say('앱 공지 모달 먼저 분석해줘')
        self.key = self.store.rows()[-1]['id']
        self.manager.tick()
        self.answer('plan',route='answer',answer='기존 공통 모달 재사용',proof='checked app')
        return self.key

    def test_plan_followup_from_analysis_to_team(self):
        parent = self.completed_analysis()
        prompt = '좋아. 상세계획세워서 진행해'
        notice = self.say(prompt,turn='follow')
        self.assertIn(parent,notice)
        self.assertIn('개발팀 자동 배정',notice)
        self.say(prompt,turn='follow')
        self.assertEqual(len(self.store.rows()),2)
        self.key = self.store.rows()[-1]['id']
        self.assertEqual(self.current()['parent'],parent)
        self.manager.tick()
        msg = json.loads(self.jobs[tm.queue_id(self.current(),'plan')]['body'])
        self.assertEqual(msg['prior_request']['analysis'],'기존 공통 모달 재사용')
        self.assertNotIn('git_consent',self.current())
        self.assertIn('automatically',msg['instruction'])
        self.rig.start_member = Mock()
        self.answer('plan',route='team',category='ui',risk='normal',recommend='UI team',
                    criteria='앱별 공지와 스토어 이동 버튼 구현',checks=['offline'],resources=[])
        self.assertEqual(self.current()['state'],'waiting')
        self.assertEqual(self.current()['route'],'team')
        self.manager.tick()
        self.answer('job',instructions='앱별 모달 구현')
        self.manager.tick()
        build = json.loads(self.jobs[tm.queue_id(self.current(),'build')]['body'])
        self.assertIn('스토어 이동 버튼',build['criteria'])
        self.assertEqual(build['prior_request']['id'],parent)
        self.assertEqual(set(build['checks']),{'offline','review','qa'})
        work = Path(self.current()['cwd'])/'item'
        original = (self.project/'item').read_bytes()
        work.write_text('implementation')
        self.answer('build',summary='모달 구현')
        self.manager.tick()
        for role in ('review','qa'):
            self.assertIn(tm.queue_id(self.current(),role),self.jobs)
        self.assertEqual((self.project/'item').read_bytes(),original)
        self.assertFalse(self.current().get('git_consent'))

    def test_legacy_followup_keeps_original_approval(self):
        self.completed_analysis()
        self.say('계획대로 진행해')
        task = self.store.rows()[-1]
        self.key = task['id']
        task.pop('auto_assign')
        with self.store.db:
            self.store.db.execute('UPDATE tasks SET data=? WHERE id=?',(tm.encode(task),self.key))
        self.manager.tick()
        msg = json.loads(self.jobs[tm.queue_id(task,'plan')]['body'])
        self.assertIn('user reviews criteria',msg['instruction'])
        self.answer('plan',route='team',category='ui',risk='normal',
                    criteria='앱별 공지와 스토어 이동 버튼 구현',checks=['offline'],resources=[])
        self.assertEqual(self.current()['state'],'recommendation')
        self.assertIn('스토어 이동 버튼',self.say('승인 대기 보여줘'))
        self.say('승인')
        self.manager.tick()
        self.assertEqual(self.current()['state'],'waiting')

    def test_followup_must_validate_checks_before_assignment(self):
        self.completed_analysis()
        self.say('좋아요. 상세 계획 수립 후 개발까지 진행해 주세요.')
        self.key = self.store.rows()[-1]['id']
        self.manager.tick()
        with self.assertRaisesRegex(AssertionError,'필수 검사 누락'):
            self.answer('plan',route='team',category='ui',risk='normal',
                        criteria='앱별 공지 구현',checks=[],resources=[])
        self.assertEqual(self.current()['state'],'planning')
        self.assertNotIn(tm.queue_id(self.current(),'job'),self.jobs)

    def test_explicit_development_variants_keep_parent(self):
        for text in ('상세 계획 세워서 개발해줘','계획대로 구현해 주세요','좋아, 계획 세우고 작업 진행해'):
            self.assertTrue(pj.PLAN_FOLLOWUP.fullmatch(text),text)

    def test_plan_followup_does_not_borrow_context(self):
        self.completed_analysis()
        self.say('$pj demo',session='other')
        self.assertIn('찾지 못했습니다',self.say('상세 계획을 세워서 진행해줘',session='other'))
        self.say('$commit-push')
        self.assertIn('찾지 못했습니다',self.say('계획대로 진행해'))
        self.assertEqual(len(self.store.rows()),2)
        for prompt in ('진행해','좋아','계획대로 진행해?', '상세 계획만 세워줘','구현하지 말고 계획 세워서 진행해'):
            self.assertIsNone(self.say(prompt),prompt)

    def test_followup_cannot_finish_as_an_answer(self):
        self.completed_analysis()
        self.say('좋아. 상세계획세워서 진행해')
        self.key = self.store.rows()[-1]['id']
        self.manager.tick()
        with self.assertRaisesRegex(AssertionError,'독립 팀'):
            self.answer('plan',route='answer',answer='계획만 완료',proof='nothing built')
        self.assertEqual(self.current()['state'],'planning')

    def test_related_server_runs_in_parallel_without_switching(self):
        server = self.root/'app-analytics-server'
        self.git('clone',str(self.project),str(server))
        pj.catalog_rows.return_value.append(dict(label=server.name,path=str(server)))
        self.manager.seats = 9
        self.rig.start_member = Mock()
        with patch('team_manager.projects.load',return_value=(None,[str(self.project),str(server)])):
            self.say('앱 공지 모달 구현해줘')
            self.key = source = self.store.rows()[0]['id']
            self.manager.tick()
            self.answer('plan',route='team',category='ui',risk='normal',
                        criteria='공지 조회 API와 스토어 이동 버튼',checks=['offline'],resources=[])
            self.manager.tick()
            original = self.current()
            qid = tm.queue_id(original,'job')
            self.jobs[qid].update(qitemId=qid,tags=[tm.team_policy.TAG],state='in-progress')
            self.assertEqual(original['state'],'running')
            prompt = 'Analytics 서버와 관리자 개발도 같이 진행해'
            self.assertIn(source,self.say(prompt))
            self.assertIn('기존 두 작업 유지',self.say('둘 다 개발 진행해'))
            self.assertIn('이미 연결',self.say(prompt))
            self.assertIn('이미 연결',self.say('Analytics 서버 및 관리자 화면 개발도 함께 진행해줘'))
            self.assertEqual(len(self.store.rows()),2)
            self.assertIn(str(self.project),self.say('$pj current'))
            self.assertIn(server.name,self.say('$pj status'))
            self.key = self.store.rows()[-1]['id']
            self.assertEqual(self.current()['project'],str(server))
            self.assertIsNone(self.current()['parent'])
            self.assertNotIn('git_consent',self.current())
            self.manager.tick()
            msg = json.loads(self.jobs[tm.queue_id(self.current(),'plan')]['body'])
            self.assertEqual(msg['related_project']['criteria'],original['criteria'])
            self.assertNotIn('cwd',msg['related_project'])
            self.answer('plan',route='team',category='logic',risk='normal',
                        criteria='공지 API와 관리자 구현',checks=['integration'],resources=[])
            self.manager.tick()
            self.answer('job',instructions='독립된 서버 구현')
            self.manager.tick()
            job = self.jobs[tm.queue_id(self.current(),'build')]
            self.assertEqual(job['destinationSession'],self.current()['members']['build'])
            self.assertNotEqual(self.current()['cwd'],original['cwd'])
            self.assertEqual(self.store.get(source),original)

    def test_related_project_must_be_unique_and_same_session(self):
        prompt = 'Analytics 서버와 관리자 개발도 같이 진행해'
        self.assertIn('특정할 수 없습니다',self.say(prompt))
        server = self.root/'app-analytics-server'
        server.mkdir()
        pj.catalog_rows.return_value.append(dict(label=server.name,path=str(server)))
        self.say('앱 공지 모달 구현해줘')
        self.store.save(self.store.rows()[0],'fixture',state='running',route='team',criteria='공지 API')
        self.say('$pj demo',session='other')
        self.assertIn('찾지 못했습니다',self.say(prompt,session='other'))
        pj.catalog_rows.return_value.append(dict(label='analytics-server',path=str(self.root/'other')))
        self.assertIn('특정할 수 없습니다',self.say(prompt))
        self.assertIsNone(self.say(prompt+'?'))
        self.assertIsNone(self.say('너가 직접 위내용으로 진행해'))
        self.assertEqual(len(self.store.rows()),1)

    def test_linked_pair_repeat_and_legacy_duplicate(self):
        server = self.root/'app-analytics-server'
        server.mkdir()
        pj.catalog_rows.return_value.append(dict(label=server.name,path=str(server)))
        with patch('team_manager.projects.load',return_value=(None,[str(self.project),str(server)])):
            self.say('공지 구현해줘')
            first = self.store.save(self.store.rows()[0],'fixture',state='running',route='team',criteria='api')
            self.say('Analytics 서버와 관리자 개발도 같이 진행해')
            second = self.store.save(self.store.rows()[-1],'fixture',state='closing',route='team',criteria='api')
            pair = [first['id'],second['id']]
            for text in ('둘다 개발진행해','두 프로젝트 모두 진행해'):
                answer = self.say(text)
                for key in pair:
                    self.assertIn(key,answer)
            self.assertEqual(len(self.store.rows()),2)
            event = first['event'].rsplit('-',1)[0]+'-old'
            task = self.store.request(str(self.project),event,'둘다 개발진행해',from_prompt=True)
            self.manager.advance(task)
            task = self.store.get(task['id'])
            key = tm.queue_id(task,'plan')
            row = self.jobs[key]
            row.update(qitemId=key,tags=[tm.team_policy.TAG],state='done',closureReason='no-follow-on',
                       closingTransition=dict(actorSession=tm.MASTER_SEAT),resolution=json.dumps(dict(blocked='중복 '+pair[0])))
            with self.assertRaises(tm.team_policy.BlockedResponse):
                self.manager.advance(task)
            row.update(resolution=json.dumps(dict(blocked='기존 작업과 중복 '+' '.join(pair))))
            row['sourceSession']='unknown'
            with self.assertRaisesRegex(ValueError,'불일치'):
                self.manager.advance(task)
            row['sourceSession']='dashboard@external'
            self.manager.advance(task)
            self.assertEqual(self.store.get(task['id'])['duplicate_of'],pair)
            self.assertNotIn(task['id'],self.say('$pj progress'))
            self.assertIn('이미 연결',self.say('Analytics 서버와 관리자 개발도 같이 진행해'))
            self.assertIsNone(tm.existing_pair(self.store,str(self.project),event,'둘다 개발진행해. 추가 기능 구현해'))
            self.assertIsNone(tm.existing_pair(self.store,str(self.project),'pj-'+'0'*64+'-1','둘다 진행해'))
            self.assertEqual(self.store.get(pair[0]),first)
            self.assertEqual(self.store.get(pair[1]),second)
