import io
import json
import os
import unittest
from unittest.mock import patch, Mock
from pathlib import Path

import pj_link
import team_runtime as rt
import team_panel
import team_profiles
import team_policy
import test_team_pj as fixture
import test_team_routes as routes


class Frontends(unittest.TestCase):
    setUp = fixture.ProjectChat.setUp
    write = fixture.ProjectChat.write

    def send(self,runtime,text,turn='1'):
        return rt.dispatch(self.db,runtime,'conversation',turn,text)

    def test_clients_separate_and_require_approval(self):
        for client in ['agy','claude','dashboard']:
            self.assertIsNone(self.send(client,'1'))
            self.assertIn('1. 앱',self.send(client,'/pj'))
            self.assertIn(str(self.a),self.send(client,'1'))
            self.assertIn('승인 필요',self.send(client,'/pj request private'))
            self.send(client,'/pj request private')
            if client!='dashboard':
                self.assertNotIn('private',self.send(client,'/pj status'))
        self.assertEqual(len(self.db.rows()),3)
        ui = Mock()
        with patch('localrig.local_only'):
            for task,reply,state in zip(self.db.rows(),[None,False,True],['intake','cancelled','inbox']):
                self.assertEqual(task['state'],'intake')
                ui.ask.return_value = reply
                team_panel.respond(ui,None,self.db,task)
                self.assertEqual(ui.ask.call_args.kwargs['mode'],'conversation')
                self.assertEqual(self.db.get(task['id'])['state'],state)

    def test_natural_client_intake(self):
        for client in ('agy','claude','dashboard'):
            self.assertIsNone(self.send(client,'Fix the login bug'))
            self.send(client,'/pj 앱')
            self.assertIn('승인 필요',self.send(client,'Fix the login bug'))
            self.assertIn('승인 필요',self.send(client,'Fix the login bug'))
            self.send(client,'/pj 서버')
            self.assertIn('승인 필요',self.send(client,'설정 화면 개선해줘','2'))
            self.assertIsNone(self.send(client,'작업 보고: 화면 개선해줘'))
        self.assertEqual([r['project'] for r in self.db.rows()],[str(self.a),str(self.b)]*3)
        self.assertTrue(all(r['state']=='intake' for r in self.db.rows()))

    def test_git_no_consent(self):
        self.send('agy','/pj 앱')
        self.send('agy','/commit-push')
        task = self.db.rows()[0]
        self.assertEqual(task['state'],'git_proposed')
        self.assertFalse(task.get('git_consent'))
        self.assertIsNone(self.send('agy','승인'))

    def test_dashboard_menu(self):
        ui = Mock()
        ui.conversation.side_effect = ['1','로그인 오류 수정해줘']
        with patch.object(rt,'ensure_local'):
            team_panel.project_chat(ui,type('Window',(),{})(),self.db)
        self.assertEqual(self.db.rows()[0]['state'],'intake')

    def test_agy_event(self):
        event = dict(hookEventName='PreInvocation',rootConversationId='s',conversationId='s',
                     invocationNum=0,initialNumSteps=0,cwd=str(self.root),lastUserInput='/pj')
        self.assertEqual(rt.parse('agy',event,self.root)[2],'/pj')
        for change in [dict(invocationNum=1),dict(invocationNum=False),dict(rootConversationId='x'),
                       dict(cwd='/other'),dict(agent_id='nested'),dict(lastUserInput=None)]:
            self.assertIsNone(rt.parse('agy',dict(event,**change),self.root))
        self.assertEqual(rt.output('agy','ok')['terminationBehavior'],'terminate')

    def test_agy_natural_hook(self):
        cwd = rt.workspace('agy')
        def run(text):
            event = dict(hookEventName='PreInvocation',rootConversationId='s',conversationId='s',
                         invocationNum=0,initialNumSteps=1,cwd=str(cwd),lastUserInput=text)
            with patch('sys.stdin',io.StringIO(json.dumps(event))),patch('sys.stdout',io.StringIO()) as out:
                rt.native_hook('agy')
                return out.getvalue()
        with patch.object(rt,'ensure_local'),patch.object(Path,'cwd',return_value=cwd),patch.dict(
                os.environ,OPENRIG_PJ_CLIENT='agy',OPENRIG_SESSION_NAME=''):
            run('/pj 앱')
            self.assertEqual(run('## Queue handoff: 로그인 오류 수정해줘'),'')
            self.assertEqual(json.loads(run('로그인 오류 수정해줘'))['terminationBehavior'],'terminate')
            self.assertEqual(self.db.rows()[0]['state'],'intake')

    def test_claude_hook(self):
        cwd = rt.workspace('claude')
        def run(text):
            event = dict(hook_event_name='UserPromptSubmit',session_id='s',cwd=str(cwd),prompt=text)
            with patch('sys.stdin',io.StringIO(json.dumps(event))),patch('sys.stdout',io.StringIO()) as out:
                rt.native_hook('claude')
                return out.getvalue()
        with patch.object(rt,'ensure_local'),patch.object(Path,'cwd',return_value=cwd),patch.dict(
                os.environ,OPENRIG_PJ_CLIENT='claude',OPENRIG_SESSION_NAME=''):
            self.assertEqual(run('hello'),'')
            for name in ['앱','서버']:
                self.assertEqual(json.loads(run('/pj '+name))['decision'],'block')
                for _ in range(2):
                    self.assertIn('접수',run('로그인 오류 수정해줘'))
            self.assertEqual(len(self.db.rows()),2)
            os.environ['OPENRIG_SESSION_NAME']='other'
            self.assertEqual(run('/pj'),'')

    def test_scoped_install_conflict_and_launch(self):
        with patch.object(pj_link,'official_skill',return_value=(pj_link.PLUGIN/pj_link.SKILL).read_bytes()), \
             patch.object(rt,'ensure_local'),patch('team_advisors.executable',return_value='/bin/test'), \
             patch('subprocess.call') as call:
            for client,model in [('agy','example-high'),('claude','example')]:
                rt.launch(client,model,'high')
                self.assertIn('plan',call.call_args.args[0])
                cwd = rt.prepare(client)
                adapter = rt.ADAPTERS[client]
                self.assertIn('/pj request',(cwd/adapter.skills/'pj/SKILL.md').read_text())
                settings = cwd/adapter.settings
                self.assertIn(adapter.event,settings.read_text())
                settings.write_text('{}')
                with self.assertRaises(ValueError):
                    rt.prepare(client)
                self.assertEqual(settings.read_text(),'{}')
            with self.assertRaises(ValueError):
                rt.launch('agy','example-low','high')


class Planning(unittest.TestCase):
    setUp = routes.Routing.setUp
    restart = routes.Routing.restart
    setup_task = routes.Routing.setup_task
    current = routes.Routing.current
    profile = dict(runtime='agy-plain',model='example-medium',effort='medium',runtime_version='1.6.0')

    def test_master_once(self):
        team_profiles.configure(self.store.home,'project',str(self.project),'master-plan','manual',self.profile)
        with patch('team_advisors.consult',return_value=dict(advice='untrusted')) as call:
            self.setup_task()
            self.manager.tick()
            call.assert_called_once()
            self.assertEqual(self.current()['state'],'planning',self.current().get('error'))
            self.assertIn('untrusted',str(team_policy.plan_body(self.current())))
            self.assertEqual(self.current()['master_advice'],dict(advice='untrusted'))

    def test_phase_isolation(self):
        t = dict(id='test',attempt=1,request='abc',advice={'qa-plan':'QA-only','review-plan':'Review-only'})
        for phase in ['job','build','review','qa','verdict']:
            body = team_policy.message(t,phase,'test',{})
            self.assertEqual('QA-only' in str(body),phase=='qa')
            self.assertEqual('Review-only' in str(body),phase=='review')

    def test_unsupported_mandatory_checks_keep_planning_open(self):
        for role in ('qa',):
            with self.subTest(role=role):
                profile = dict(self.profile,runtime='agy-managed')
                team_profiles.configure(self.store.home,'project',str(self.project),role,'manual',profile)
                if not hasattr(self,'key'):
                    self.setup_task('Implement a feature in test.py')
                with self.assertRaisesRegex(ValueError,'Codex'):
                    self.store.plan(self.key,'logic','normal','verify',checks=['integration'])
                self.assertEqual(self.current()['state'],'planning')
                team_profiles.configure(self.store.home,'project',str(self.project),role,'clear')

    def test_version_required(self):
        p = dict(self.profile)
        del p['runtime_version']
        with self.assertRaises(ValueError):
            team_profiles.configure(self.store.home,'project',str(self.project),'qa-plan','manual',p)
