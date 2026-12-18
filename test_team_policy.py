import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import localrig
import team_policy as policy
from team_rig import Rig


class PermissionTests(unittest.TestCase):
    def test_only_build_writes_and_no_prompt_or_bypass(self):
        with tempfile.TemporaryDirectory() as folder:
            rig=Rig(folder,True)
            for name,roles in (('team-master',['master']),
                               ('team-'+'1'*16,['lead','build','review','qa'])):
                profiles={role:dict(model='model',effort='medium',runtime='codex') for role in roles}
                path=rig.prepare(name,folder,profiles,dict.fromkeys(roles,'old'))
                for pod in json.loads(path.read_text())['pods']:
                    for member in pod['members']:
                        mode=member['codex_permissions']
                        self.assertEqual(mode['approval'],'never')
                        self.assertEqual(mode['sandbox'],'workspace-write' if member['id']=='build' else 'read-only')
                        self.assertFalse(mode.get('network_access'))
                        self.assertFalse(mode.get('writable_roots'))
                with self.assertRaises(localrig.Notice):
                    Rig(folder,False).prepare(name,folder,profiles,dict.fromkeys(roles,'old'))
            self.assertTrue(Rig(folder).unattended)

    def test_existing_policy_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            rig=Rig(folder)
            path=rig.prepare('team-master',folder,
                {'master':dict(model='model',effort='medium',runtime='codex')},{'master':'old'})
            original=path.read_bytes()
            self.assertEqual(json.loads(original)['pods'][0]['members'][0]['codex_permissions']['approval'],'on-request')
            with self.assertRaises(localrig.Notice):
                Rig(folder,True).prepare('team-master',folder,
                    {'master':dict(model='model',effort='medium',runtime='codex')},{'master':'old'})
            self.assertEqual(original,path.read_bytes())

    def test_reject_misrouted_and_forged_outcome(self):
        body=dict(task='1',attempt=1)
        args=('qitem-001','lead@team',body)
        base=dict(qitemId=args[0],destinationSession=args[1],sourceSession='dashboard@external',
                  tags=[policy.TAG],body=json.dumps(body),state='done',claimedAt='now',
                  closureReason='no-follow-on',closingTransition=dict(actorSession=args[1]),
                  resolution='{"instructions":"test"}')
        self.assertEqual(policy.response(base,*args),{'instructions':'test'})
        self.assertIsNone(policy.response(dict(base,state='pending'),*args))
        for key,value in [('qitemId','qitem-002'),('sourceSession','other'),('destinationSession','other'),
                          ('tags',[]),('closingTransition',dict(actorSession='other')),
                          ('resolution','{"blocked":"missing permissions"}'),
                          ('state','denied'),('body','{"task":"1","attempt":2}'),('claimedAt',None)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                policy.response(dict(base,**{key:value}),*args)

    def test_actual_process_permissions(self):
        row=dict(runtime='codex',startupStatus='ready',sessionStatus='running',
                 identityVerdict=dict(verdict='verified',evidence={}))
        for role in policy.ROLES:
            sandbox=policy.permissions(role)['sandbox']
            evidence=row['identityVerdict']['evidence']
            evidence['observedCommand']=f'/bin/codex --no-daemon -s {sandbox} -a never -c sandbox_workspace_write.network_access=false'
            policy.verify_launch(row,role)
            for cmd in ('/bin/codex -s danger-full-access -a never',
                        f'/bin/codex -s {sandbox} -a on-request',
                        evidence['observedCommand']+' --ask-for-approval=on-request',
                        evidence['observedCommand']+' -c sandbox_workspace_write.network_access=true'):
                evidence['observedCommand']=cmd
                with self.assertRaises(ValueError):
                    policy.verify_launch(row,role)

    def test_plan_cannot_override_launch_or_skip_checks(self):
        plan=dict(category='logic',risk='normal',criteria='tests',checks=['test'],resources=[])
        policy.validate_plan(plan)
        for update in (dict(checks=[]),dict(risk='other'),dict(runtime='any'),dict(command='any')):
            with self.assertRaises(ValueError):
                policy.validate_plan(dict(plan,**update))

    def test_evidence_bound_to_task_and_frozen_revision(self):
        task=dict(checks=['review','qa','test'],frozen='v2')
        data=dict(digest='v2',status='PASS',proof='evidence',
                  checks=dict(test=dict(status='BLOCKED',proof='no device')))
        self.assertEqual(policy.check_evidence(task,'qa',data)['test']['status'],'BLOCKED')
        for update in (dict(checks={}),dict(digest='v1'),dict(proof=''),dict(status='UNKNOWN')):
            with self.assertRaises(ValueError):
                policy.check_evidence(task,'qa',dict(data,**update))

    @patch('team_policy.localrig.local_only')
    @patch('team_policy.subprocess.check_output')
    def test_no_rules_installed_or_overridden(self, run, local):
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ',CODEX_HOME=folder):
            rules=Path(folder)/'rules'
            with self.assertRaises(ValueError):
                policy.preflight()
            self.assertFalse(rules.exists())
            rules.mkdir()
            rule=rules/'original.rules'
            rule.write_text('# existing')
            for decision in ('prompt','forbidden',None):
                run.return_value=json.dumps(dict(decision=decision))
                with self.assertRaises(ValueError):
                    policy.preflight()
            self.assertEqual(list(rules.iterdir()),[rule])
            self.assertEqual(rule.read_text(),'# existing')
