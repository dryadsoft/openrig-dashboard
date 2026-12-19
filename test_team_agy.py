import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import localrig
import team_agy as agy
import team_work
import team_rig
import team_profiles
import team_workspace as workspace
import test_team_workspace as fixture


class Managed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home/'rigs'
        self.key = '0123456789abcdef'
        self.name = 'team-'+self.key
        self.profile = dict(runtime='agy-managed',runtime_version='1.6.0',
                            model='gemini-4-neon-medium',effort='medium')
        change = patch.object(agy,'ROOT',self.root)
        change.start()
        self.addCleanup(change.stop)

    def test_bounded_profiles(self):
        agy.validate(self.profile)
        for change in [dict(runtime='agy-plain'),dict(runtime_version='1.6.1'),
                       dict(effort='high'),dict(permissions='automatic'),dict(model_version='unknown')]:
            with self.assertRaises((ValueError,localrig.Notice)):
                agy.validate(dict(self.profile,**change))
        with self.assertRaises(ValueError):
            team_profiles.configure(self.home,'project','demo','master','manual',self.profile)

    def test_mixed_layout_and_pins(self):
        profiles = team_profiles.defaults()
        profiles['lead'] = self.profile
        profiles['review']['runtime_version']='0.179.0'
        rig = team_rig.Rig(self.root,True)
        rules = dict.fromkeys(profiles,'role')
        with patch.object(agy,'check_preset'),patch.object(agy,'binary'):
            spec = rig.prepare(self.name,self.home,profiles,rules)
            state = rig._state(self.name)
            self.assertEqual(state['requested_version'],'0.179.0')
            self.assertEqual(state['agy'],{'lead':self.profile})
            seats = {m['role']:m for pod in json.loads(spec.read_text())['pods'] for m in pod['members']}
            self.assertEqual(seats['lead']['runtime'],agy.NAME)
            self.assertNotIn('codex_permissions',seats['lead'])
            self.assertNotEqual(seats['lead']['cwd'],seats['build']['cwd'])
            self.assertEqual(seats['review']['codex_permissions']['sandbox'],'read-only')
            profiles['lead']=dict(self.profile,model='other-medium')
            with self.assertRaises(localrig.Notice):
                rig.prepare(self.name,self.home,profiles,rules)

    def test_no_unmanaged_automation(self):
        with self.assertRaises(localrig.Notice):
            team_rig.Rig(self.root,False).prepare(self.name,self.home,{'lead':self.profile},{'lead':'rule'})

    def test_ticket_cannot_be_changed(self):
        path = agy.folder(self.name,'lead')
        path.mkdir(parents=True)
        seat = 'orch-lead@'+self.name
        key = 'qitem-'+self.key+'-1-job'
        agy.ticket(seat,key,dict(phase='job',request='one'))
        with self.assertRaises(localrig.Notice):
            agy.ticket(seat,key,dict(phase='job',request='two'))
        with self.assertRaises(localrig.Notice):
            agy.ticket(seat,key,dict(phase='build'))

    def test_tool_use_and_conversation_drift(self):
        token = 'a'*36
        init = dict(event='init',conversation_id=token,init=dict(model=self.profile['model'],
                    permission_mode='request-review',cwd=str(self.home)))
        end = dict(event='result',result=dict(conversation_id=token,response='{"ready":true}',status='SUCCESS'))
        with patch.object(agy,'binary',return_value='/agy'),patch('subprocess.run') as run:
            run.return_value.stdout = '\n'.join(map(json.dumps,[init,end]))
            with self.assertRaises(localrig.Notice):
                agy.invoke(self.profile,self.home,'hello','b'*36)
            self.assertEqual(agy.invoke(self.profile,self.home,'hello',token),(token,dict(ready=True)))
            self.assertNotIn('OPENRIG_SESSION_NAME',run.call_args.kwargs['env'])
            self.assertIn('--sandbox',run.call_args.args[0])
            tool = dict(event='step_update',step_update=dict(step_type='run_command',conversation_id=token))
            run.return_value.stdout = '\n'.join(map(json.dumps,[init,tool,end]))
            with self.assertRaises(ValueError):
                agy.invoke(self.profile,self.home,'hello',token)

    def test_verification_round_must_match_ticket(self):
        seat = 'dev-qa@'+self.name
        key = 'qitem-'+self.key+'-3-v1-qa'
        path = agy.folder(self.name,'qa')
        path.mkdir(parents=True)
        body = dict(phase='qa',attempt=3,task=self.key,qa_retry=dict(round=1))
        agy.ticket(seat,key,body)
        item = path/(key+'.ticket')
        row = dict(body=json.dumps(body),state='in-progress',qitemId=key,sourceSession='dashboard@external',
                   destinationSession=seat,tags=['team-local-v1'])
        with patch.object(localrig,'local_only'),patch.object(localrig,'rig',return_value=row):
            with self.assertRaisesRegex(localrig.Notice,'이전 인수'):
                agy.process(item,seat,'qa',self.profile,path,'token',{})
            row['body'] = json.dumps(dict(body,qa_retry=dict(round=2)))
            with self.assertRaisesRegex(localrig.Notice,'본문 또는 대상'):
                agy.process(item,seat,'qa',self.profile,path,'token',{})

    def test_in_progress_never_repeats_work(self):
        key = 'qitem-'+self.key+'-1-job'
        path = agy.folder(self.name,'lead')
        path.mkdir(parents=True)
        body = dict(phase='job',attempt=1,task=self.key)
        seat = 'orch-lead@'+self.name
        agy.ticket(seat,key,body)
        row = dict(body=json.dumps(body),state='in-progress',qitemId=key,sourceSession='dashboard@external',
                   destinationSession=seat,tags=['team-local-v1'])
        with patch.object(localrig,'local_only'),patch.object(localrig,'rig',return_value=row),patch.object(
                agy,'assess') as assess:
            with self.assertRaises(localrig.Notice):
                agy.process(path/(key+'.ticket'),seat,'lead',self.profile,path,'token',{})
            assess.assert_not_called()

    def test_build_review_qa_on_real_worktree(self):
        repo = fixture.repository(self.home/'repo')
        (repo/'demo.json').write_text('{"value":"red"}\n')
        fixture.git(repo,'add','demo.json')
        fixture.git(repo,'commit','-m','sample')
        cwd = workspace.prepare(self.home/'jobs',self.key,repo)
        def assess(role,**extra):
            body = dict(task=self.key,phase=role,request='Edit demo.json',**extra)
            return agy.assess(role,body,self.profile,self.home,'token',dict(cwd=str(cwd)))
        with patch.object(agy,'invoke',return_value=('token',dict(before='red',after='blue',summary='change'))):
            assess('build')
        self.assertIn('blue',(cwd/'demo.json').read_text())
        self.assertIn('red',(repo/'demo.json').read_text())
        digest = workspace.digest(cwd)
        with patch.object(agy,'invoke',return_value=('token',dict(status='PASS'))) as invoke:
            assess('review',digest=digest)
            self.assertIn('blue',invoke.call_args.args[2])
            assess('qa',digest=digest,checks=['json-parse','git diff --check','qa','review'])
            with self.assertRaises(localrig.Notice):
                assess('qa',digest=digest,checks=['device'])
            with self.assertRaises(localrig.Notice):
                assess('review',digest='changed')

    def test_paths(self):
        (self.home/'a.txt').write_text('hello')
        (self.home/'link.txt').symlink_to(self.home/'a.txt')
        self.assertTrue(team_work.safe_file(self.home,'a.txt'))
        for name in ['../a.txt','link.txt','.git/config','token.json','/a.txt']:
            self.assertFalse(team_work.safe_file(self.home,name))
