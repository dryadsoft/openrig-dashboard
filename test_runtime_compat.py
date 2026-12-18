import json
from datetime import datetime,timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runtime_compat as rc
import team_profiles
import versions
from team_rig import Rig


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for module,field,value in ((versions,'ROOT',self.root),(rc,'TEAMS',self.root/'teams'),
                                   (rc.localrig,'run',lambda *a,**k:'0.7.32')):
            p = patch.object(module,field,value)
            p.start()
            self.addCleanup(p.stop)
        self.v = '1.2.3'
        self.binary = self.root/'releases'/self.v/'bin/codex'
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b'candidate')
        self.identity = rc.fingerprint(self.v)
        self.proof = dict(quality='PASS',snapshot='snapshot',queues=7,restored=4,approvals=0,
                          profiles=dict(team_profiles.defaults(),master={'model':'test'}))

    def test_identity_and_history(self):
        with patch('runtime_trial.trial',return_value=self.proof) as trial:
            self.assertEqual(rc.qualify(self.v),'VERIFIED')
            self.assertEqual(rc.qualify(self.v),'VERIFIED')
            trial.assert_called_once()
        for key in ('binary','rig','policy','launcher','suite','target'):
            self.assertEqual(rc.lookup(dict(self.identity,**{key:'changed'})),'CHANGED')
        self.binary.write_bytes(b'new')
        with self.assertRaises(ValueError):
            rc.require_verified(self.v)
        self.assertEqual(len(list(rc.directory().glob('*.json'))),3)

    def test_failed_trial_not_retried_in_loop(self):
        with patch('runtime_trial.trial',return_value=dict(self.proof,restored=3)) as trial:
            with self.assertRaises(ValueError):
                rc.qualify(self.v)
            self.assertEqual(rc.qualify(self.v),'FAILED')
            trial.assert_called_once()
        self.assertFalse((self.root/'state.json').exists())

    def test_unattended_denies_unverified_before_import(self):
        rig = Rig(rc.TEAMS/'rigs',True)
        rig.prepare('team-master',self.root,{'master':team_profiles.defaults()['lead']},{'master':'x'})
        self.assertTrue(rc.managed())
        with patch.object(rc.fleet_codex,'require_pin',return_value=self.v),patch.object(rc.localrig,'rig') as cli:
            with self.assertRaisesRegex(ValueError,'재검증'):
                rig.start('team-master')
            cli.assert_not_called()

    def test_busy_switch_and_stale_expected(self):
        rc.record(self.identity,'VERIFIED',proof=self.proof)
        (rc.directory()/'enabled').touch()
        with patch.object(versions,'verify_staged'),patch.object(rc.localrig,'local_only'), \
                patch.object(rc.localrig,'rig',return_value=[dict(rigName='team-1234567890abcdef',sessionStatus='running')]):
            with self.assertRaisesRegex(ValueError,'동적 팀'):
                versions.switch(self.root,self.v)
            with self.assertRaisesRegex(ValueError,'변경'):
                versions.switch(self.root,self.v,expected='0.1.0')
        self.assertFalse((self.root/'state.json').exists())

    def test_quality_quarantine_is_version_specific(self):
        rc.record(self.identity,'VERIFIED',proof=self.proof)
        for i,v in enumerate(('1.2.2',self.v,self.v)):
            profiles = {r:dict(p,runtime_version=v) for r,p in team_profiles.defaults().items()}
            team_profiles.record_result(rc.TEAMS/'master',task_id=str(i),role='team',project='p',
                category='test',risk='low',checks=[],completed=datetime.now(timezone.utc).isoformat(),
                requested=profiles,observed=profiles,regression=True)
            self.assertEqual(rc.lookup(self.identity),'QUARANTINED' if i==2 else 'VERIFIED')

    def test_rollback_requires_verified_previous(self):
        rc.record(self.identity,'FAILED')
        previous = '1.2.2'
        path = self.root/'releases'/previous/'bin/codex'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'previous')
        with patch('management.info',return_value=(self.v,self.v,previous,True)), \
                patch.object(rc.localrig,'local_only'),patch.object(versions,'switch') as switch, \
                patch.object(rc,'launch_version'):
            with self.assertRaises(ValueError):
                rc.cycle(promote=True)
            switch.assert_not_called()
            rc.record(rc.fingerprint(previous),'VERIFIED',proof=self.proof)
            rc.cycle(promote=True)
            switch.assert_called_once_with(self.root,previous,expected=self.v)

    def test_profile_pin_rejected(self):
        with patch.object(rc.fleet_codex,'require_pin',return_value='1.2.4'):
            with self.assertRaisesRegex(ValueError,'변경'):
                rc.launch_version(self.v)

    def test_no_fabricated_model_version(self):
        logs = self.root/'sessions'
        logs.mkdir()
        rows = []
        for role,p in team_profiles.defaults().items():
            data = dict(model=p['model'],effort=p['effort'])
            (logs/(role+'.jsonl')).write_text(json.dumps(dict(type='turn_context',payload=data)))
            rows.append(dict(logicalId='dev.'+role,resumeToken=role))
        with patch.dict('os.environ',CODEX_HOME=str(self.root)),patch.object(rc.localrig,'rig',return_value=rows), \
                patch.object(rc.fleet_codex,'actual',return_value=self.v):
            observed = rc.observed_team('team-123',team_profiles.defaults())
            self.assertIsNone(observed['qa']['model_version'])
            self.assertEqual(observed['qa']['runtime_version'],self.v)

    def test_monitor_records_only_installed_changes(self):
        initial = dict(agy='1',claude='missing',codex='1.2.3')
        with patch.object(rc,'inventory',side_effect=[initial,initial,dict(initial,agy='2')]):
            for _ in range(3):
                rc.monitor_inventory()
        self.assertEqual(len(list((rc.directory()/'inventory').glob('[0-9]*.json'))),2)

    def test_activation_probe_failure_restores_previous(self):
        previous = '1.2.2'
        rc.record(self.identity,'VERIFIED',proof=self.proof)
        path = self.root/'releases'/previous/'bin/codex'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'previous')
        rc.record(rc.fingerprint(previous),'VERIFIED',proof=self.proof)
        with patch('management.info',return_value=(previous,self.v,None,True)), \
                patch.object(rc.localrig,'local_only'),patch.object(versions,'switch') as switch, \
                patch.object(rc,'launch_version',side_effect=[previous,ValueError('probe')]):
            with self.assertRaisesRegex(ValueError,'probe'):
                rc.cycle(promote=True)
            self.assertEqual([c.args[1] for c in switch.call_args_list],[self.v,previous])
            self.assertEqual(rc.lookup(self.identity),'FAILED')

    def test_active_team_protected_and_master_last(self):
        from test_management import seat
        fleet = rc.fleet_codex
        rows = [seat('orch-master@team-master'),seat('dev-build@team-1234567890abcdef'),seat()]
        with patch.object(fleet,'require_pin',return_value=self.v), \
                patch.object(fleet,'actual',return_value=self.v),patch.object(fleet,'rows',return_value=rows):
            result = fleet.migrate(None,lambda _:None,lambda:None)
        self.assertIn('동적 팀',result[0])
        self.assertIn('일치',result[1])
        self.assertIn('master',result[2])
        self.assertIn('보류',result[2])

    def test_cache_only_release_tested_without_promotion(self):
        with patch.object(versions,'CACHE',self.root):
            for version in ('1.2.9','1.2.10','invalid'):
                folder = self.root/(version+'-aarch64-apple-darwin')
                folder.mkdir()
                (folder/'codex-package.json').touch()
            with patch.object(versions,'TARGET','aarch64-apple-darwin'),patch.object(rc,'lines',return_value=[]), \
                    patch.object(rc,'monitor_inventory'),patch('builtins.print'), \
                    patch.object(rc,'cycle',return_value=('1.2.9','VERIFIED')) as cycle:
                self.assertEqual(rc.cached_candidate(),'1.2.10')
                rc.watch_once(True)
                self.assertEqual(cycle.call_args_list[0].kwargs,{'promote':True})
                self.assertEqual(cycle.call_args_list[1].args,('1.2.10',))
                self.assertFalse(cycle.call_args_list[1].kwargs)

    def test_unlaunched_member_does_not_break_migration(self):
        fleet = rc.fleet_codex
        row = dict(rigName='team-1234567890abcdef',logicalId='dev.qa',sessionStatus=None,
                   canonicalSessionName=None)
        with patch.object(fleet,'require_pin',return_value=self.v),patch.object(fleet,'rows',return_value=[row]):
            result = fleet.migrate(None,lambda _:None,lambda:None)
        self.assertIn('dev.qa@team-',result[0])
