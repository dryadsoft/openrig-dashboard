import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import localrig
import projects
import team_manager as tm
import team_pj as pj


class ProjectChat(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for change in (patch.object(localrig,'CONFIG',self.root/'dashboard'),
                       patch.dict(os.environ,XDG_CONFIG_HOME=str(self.root)),
                       patch.object(tm,'ROOT',self.root/'teams')):
            change.start()
            self.addCleanup(change.stop)
        self.db = tm.Ledger(tm.ROOT)
        self.addCleanup(self.db.db.close)
        self.a = self.root/'App One'
        self.b = self.root/'Other'
        self.a.mkdir()
        self.b.mkdir()
        self.config = self.root/'my-tui/config.json'
        self.config.parent.mkdir()
        self.rows = [dict(path=str(self.b),label='서버',group='10',order=1),
                     dict(path=str(self.a),label='앱',group='2',order=1)]
        self.write()

    def write(self):
        self.config.write_text(json.dumps(dict(version=2,projects=self.rows)))

    def say(self,text,session='one',turn='t1'):
        return pj.handle(self.db,session,turn,text)

    def test_help_without_catalog_and_during_selection(self):
        import team_runtime
        with patch.object(projects,'Catalog',side_effect=AssertionError):
            self.assertTrue(pj.candidate('$pj help','codex'))
            answer = pj.handle(self.db,'one','t1','$pj help',verified=True)
            for arg in ('help','current','clear','skills','request','followup','status',
                        'progress','history','pending','review','retry'):
                self.assertIn('$pj '+arg,answer)
            for client in ('agy','claude','dashboard'):
                answer = team_runtime.dispatch(self.db,client,'one','t2','/pj help')
                self.assertIn('/pj request',answer)
                self.assertIn('/commit-push',answer)
                self.assertNotIn('$pj',answer)
                self.assertNotIn('/pj pending',answer)
        self.say('$pj 앱')
        self.say('$pj')
        self.say('$pj help')
        self.assertIn(str(self.b),self.say('2'))
        self.say('$pj help')
        self.assertIn(str(self.b),self.say('$pj current'))
        self.assertFalse(self.db.rows())

    def test_selection_only_by_shown_number(self):
        initial = self.config.read_bytes()
        self.assertIsNone(self.say('1'))
        menu = self.say('$pj')
        self.assertIn('$pj help',menu)
        self.assertIn('1. 앱',menu)
        self.assertNotIn(str(self.a),menu)
        self.assertIsNone(self.say('1','other'))
        self.assertIn('번호를 확인',self.say('0'))
        self.assertIn(str(self.a),self.say('1'))
        self.assertIsNone(self.say('2'))
        self.assertIn(str(self.a),self.say('$pj current'))
        self.assertEqual(self.config.read_bytes(),initial)
        self.assertIsNone(projects.load()[0])

    def test_english_commands_preserve_korean_content(self):
        self.assertIn('cancel',self.say('$pj'))
        self.assertIsNone(self.say('취소'))
        self.say('cancel')
        self.say('$pj 앱')
        skill = self.a/'.agents/skills/demo/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.touch()
        self.assertIn('$demo',self.say('$pj skills'))
        self.say('$pj request 한글 요청 그대로')
        self.assertEqual(self.db.rows()[0]['request'],'한글 요청 그대로')
        self.say('$pj 요청 실행 금지',turn='t2')
        self.assertEqual(len(self.db.rows()),1)

    def test_mobile_pages_use_stable_visible_numbers(self):
        self.rows.extend(dict(path=str(self.root/str(i)),label=str(i),group='1') for i in range(8))
        self.write()
        self.assertIsNone(self.say('next'))
        self.assertIn('1/2',self.say('$pj'))
        self.assertIn('번호를 확인',self.say('9'))
        self.assertIn('9. 앱',self.say('next'))
        self.assertIn('1/2',self.say('prev'))
        self.say('next')
        self.assertIn(str(self.a),self.say('9'))
        self.assertIsNone(self.say('prev'))

    def test_selection_expires_and_changes(self):
        with patch.object(pj.time,'time',return_value=1):
            self.say('$pj')
        self.assertIn('만료',self.say('1'))
        self.rows[1]['group']='20'
        self.write()
        self.assertIn('변경',self.say('1'))
        self.say('cancel')
        self.assertIsNone(self.say('2'))

    def test_duplicate_labels_and_paths(self):
        self.rows[0]['label']='앱'
        self.write()
        self.assertIn('중복',self.say('$pj 앱'))
        self.assertIn(str(self.b),self.say('$pj 10/앱'))
        self.assertIn(str(self.a),self.say('$pj '+str(self.a)))
        self.assertIn('등록 프로젝트 없음',self.say('$pj '+str(self.root)))
        self.assertIn('선택 중',self.say('$pj request 수정'))
        self.assertEqual(self.db.rows(),[])

    def test_switch_idempotency_and_followup(self):
        self.say('$pj 앱')
        result = self.say('$pj request 오류 수정')
        self.assertEqual(result,self.say('$pj request 오류 수정'))
        task, = self.db.rows()
        self.assertEqual(task['state'],'inbox')
        self.assertIn(task['id'],self.say('$pj status'))
        follow = '$pj followup '+task['id']+' 회귀 테스트'
        self.say(follow,turn='t2')
        self.assertEqual(self.db.rows()[-1]['parent'],task['id'])
        self.say('$pj 서버')
        with self.assertRaisesRegex(ValueError,'불일치'):
            self.say(follow,turn='t3')
        self.assertEqual(self.db.get(task['id'])['project'],str(self.a))
        self.say('$pj clear')
        self.assertIn('먼저 선택',self.say('$pj request 변경'))
        self.assertEqual(len(self.db.rows()),2)

    def test_git_never_grants_approval(self):
        self.say('$pj 앱')
        for i,text in enumerate(('$commit','$push','$commit-push','$pj request 변경된 파일 모두 커밋 푸시')):
            self.assertIn('승인 필요',self.say(text,turn=str(i)))
            task = self.db.rows()[-1]
            self.assertEqual(task['state'],'git_proposed')
            self.assertNotIn('git_consent',task)
        self.assertIsNone(self.say('승인'))

    def test_missing_path_and_retarget(self):
        self.say('$pj 앱')
        self.a.rmdir()
        with self.assertRaises(localrig.Notice):
            self.say('$pj request 작업')
        self.a.symlink_to(self.b)
        with self.assertRaises(localrig.Notice):
            self.say('$commit-push')
        self.assertEqual(self.db.rows(),[])

    def test_hook_scoped_to_master(self):
        event = dict(hook_event_name='UserPromptSubmit',cwd=str(self.db.home),
                     session_id='s',turn_id='t',prompt='$pj')
        (tm.ROOT/'enabled').touch()
        with patch.object(Path,'cwd',return_value=self.db.home),patch.object(tm,'identity') as identity, \
             patch.object(tm,'Rig') as rig,patch.dict(os.environ,OPENRIG_SESSION_NAME='other'):
            self.assertIsNone(pj.hook(event))
            os.environ['OPENRIG_SESSION_NAME']=tm.MASTER_SEAT
            self.assertIsNone(pj.hook(dict(event,prompt='## Queue handoff: $pj')))
            self.assertIsNone(pj.hook(dict(event,agent_id='child')))
            identity.assert_not_called()
            rig.return_value.unattended=True
            self.assertIn('번호 입력',pj.hook(event))
            identity.assert_called_once_with(tm.MASTER_SEAT)
            identity.side_effect=ValueError('unverified')
            with self.assertRaises(ValueError):
                pj.hook(dict(event,prompt='1'))

    def test_natural_switch_preserves_active_work(self):
        self.assertIsNone(self.say('로그인 오류 수정해줘'))
        self.say('$pj')
        self.say('1')
        first = self.say('로그인 오류 수정해줘')
        self.assertEqual(first,self.say('로그인 오류 수정해줘'))
        task, = self.db.rows()
        self.db.save(task,'fixture',state='running')
        self.say('$pj')
        self.assertIn('선택 중',self.say('메인 화면 개선해줘',turn='wait'))
        self.say('2')
        second = self.say('메인 화면 개선해줘',turn='t2')
        a,b = self.db.rows()
        self.assertEqual((a['state'],a['project'],b['project']),('running',str(self.a),str(self.b)))
        self.assertIn(a['id'],first)
        self.assertIn(b['id'],second)
        status = self.say('현재 진행 상황 알려줘')
        self.assertIn(b['id'],status)
        self.assertNotIn(a['id'],status)
        self.assertIsNone(self.say('앱 수정해줘','another'))
        self.say('$pj clear')
        self.assertIsNone(self.say('앱 수정해줘'))
        self.assertEqual(len(self.db.rows()),2)

    def test_natural_followup_is_scoped(self):
        self.say('$pj 앱')
        self.say('로그인 수정해줘')
        self.say('$pj 서버')
        self.assertIn('followup',self.say('이어서 테스트 추가해줘',turn='t2'))
        self.say('$pj 앱')
        answer = self.say('이어서 테스트 추가해줘',turn='t2')
        self.assertEqual(answer,self.say('이어서 테스트 추가해줘',turn='t2'))
        a,b = self.db.rows()
        self.assertEqual(b['parent'],a['id'])
        self.assertEqual(tm.team_policy.plan_body(b)['prior_request'],dict(id=a['id'],request=a['request']))
        self.assertIn('followup',self.say('이어서 문서 작성해줘',turn='t3'))

    def test_natural_ignores_non_tasks(self):
        self.say('$pj 앱')
        for text in ['어떻게 수정해','수정해줘?','그대로 둬','승인','거절','진행해','cancel','좋아',
                     '코드 수정하지 마','이거 설명해줘','예시 로그인 수정해줘','what is this?',
                     '## From: dashboard@external\n로그인 수정해줘','## Queue handoff: 오류 수정해줘',
                     'OpenRig: 수정해줘','[team] 오류 수정해줘','검증 결과: 내용을 확인해줘',
                     'qitem-abcdef-1-plan 수정해줘','$unknown 오류 수정해줘','/help']:
            with self.subTest(text=text):
                self.assertIsNone(self.say(text))
        self.assertEqual(self.db.rows(),[])

    def test_natural_git_and_skill_require_existing_gates(self):
        self.say('$pj 앱')
        self.assertIn('승인 필요',self.say('커밋하고 푸시해줘'))
        task, = self.db.rows()
        self.assertEqual(task['state'],'git_proposed')
        self.assertFalse(task.get('git_consent'))
        skill = self.a/'.agents/skills/design/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('design')
        self.say('$design 설정 화면 개선해줘',turn='2')
        self.assertEqual(self.db.rows()[-1]['request'],'[skill design] 설정 화면 개선해줘')

    def test_master_hook_natural_request(self):
        event = dict(hook_event_name='UserPromptSubmit',cwd=str(self.db.home),
                     session_id='s',turn_id='t',prompt='로그인 오류 수정해줘')
        (tm.ROOT/'enabled').touch()
        with patch.object(Path,'cwd',return_value=self.db.home),patch.object(tm,'identity'), \
             patch.object(tm,'Rig') as rig,patch.dict(os.environ,OPENRIG_SESSION_NAME=tm.MASTER_SEAT):
            rig.return_value.unattended=True
            pj.hook(dict(event,prompt='$pj 앱'))
            for field in ('agent_id','role','sourceSession','qitemId'):
                self.assertIsNone(pj.hook(dict(event,**{field:'system'})))
            self.assertIn('접수',pj.hook(event))
            self.assertEqual(len(self.db.rows()),1)
