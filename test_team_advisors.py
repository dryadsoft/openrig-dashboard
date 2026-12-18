import json
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import team_advisors as a

class Advisors(unittest.TestCase):
    def setUp(self):
        self.p = dict(runtime='agy-plain',model='gemini-4-neon-high',effort='high',runtime_version='1.6.0')

    def test_scoped(self):
        with tempfile.TemporaryDirectory() as root:
            task=dict(project='/p',id='i')
            self.assertFalse(a.selected(root,task))
            a.team_profiles.configure(root,'project','/p','research','manual',self.p)
            self.assertEqual(a.selected(root,task)['research']['model'],self.p['model'])
            self.assertFalse(a.selected(root,dict(task,project='/q')))
        with self.assertRaises(ValueError):
            a.validate(dict(self.p,effort='low'))

    def test_unsafe_event(self):
        init=dict(event='init',conversation_id='a',init=dict(permission_mode='request-review',model='m'))
        end=dict(event='result',result={'conversation_id':'a'})
        self.assertEqual(a.agy_response([init,end],'m'),end['result'])
        for events in ([init,dict(event='tool'),end],[init,dict(end,result={'conversation_id':'b'})]):
            with self.assertRaises(ValueError):
                a.agy_response(events,'m')

    @patch.object(a,'executable',return_value='/cli')
    @patch.object(a.subprocess,'run')
    def test_pin_and_no_account(self,run,exe):
        run.side_effect=[SimpleNamespace(returncode=0,stdout=s) for s in ['1.6.1','2.1.352','{"loggedIn":false}']]
        with self.assertRaisesRegex(ValueError,'버전'):
            a.consult(self.p,'research','test')
        with self.assertRaisesRegex(ValueError,'로그인'):
            a.consult(dict(self.p,runtime='claude-code',runtime_version='2.1.352'),'architect','test')
        self.assertEqual(run.call_count,3)
