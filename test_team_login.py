import json
from pathlib import Path
import plistlib
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

import team_login as boot
import team_service


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.boot = int(time.time())-10
        self.row = dict(nodeId='n', rigName='team-master', rigId='r', logicalId='orch.master',
                        canonicalSessionName='orch-master@team-master', sessionStatus='detached',
                        lifecycleState='recoverable', sessionStartedAt='2025-01-01T00:00:00Z',
                        runtime='codex', resumeType='codex_id', resumeToken='abc',
                        restorePolicy='resume_if_possible', intentionallyStopped=False,
                        needsAttention=False)

    def test_only_previous_boot(self):
        self.assertTrue(boot.eligible(self.row,self.boot))
        for change in [dict(intentionallyStopped=True),dict(sessionStatus='running'),
                       dict(heldReason='input'),dict(resumeToken=None),dict(needsAttention=True),
                       dict(sessionStartedAt='2099-12-12T12:00:00Z'),dict(sessionStartedAt=None)]:
            self.assertFalse(boot.eligible(dict(self.row,**change),self.boot))

    def test_unknown_result_never_relaunches(self):
        with patch.object(boot.localrig,'rig') as cli, self.assertRaises(ValueError):
            boot.resume(Mock(),'team-master','master',self.row,self.boot,{'n':'abc'},Mock())
        cli.assert_not_called()

    def test_changed_snapshot_target_blocks_launch(self):
        with patch.object(boot.localrig,'rig',return_value=dict(ok=True,planOnly=True,
                targetNodes=[],snapshotSelection=dict(snapshotId='s'))) as cli, self.assertRaises(ValueError):
            boot.resume(Mock(),'team-master','master',self.row,self.boot,{},Mock())
        cli.assert_called_once_with('launch','r','orch.master','--plan')

    def test_scope(self):
        store,rig=Mock(),Mock()
        rig.status.return_value='ready'
        store.rows.return_value=[dict(state=state,id=str(i),name='team-'+str(i))
                                 for i,state in enumerate(('archived','cancelled','running','interrupted','waiting'))]
        with patch.object(boot,'restore_group') as group:
            boot.restore_tasks(store,rig,self.boot,{},Mock())
        self.assertEqual([c.args[1] for c in group.call_args_list],['team-master','team-2'])

    def test_retry_then_no_repeat(self):
        (self.root/'enabled').touch()
        status=dict(daemon=dict(healthy=True,bearerChecks=dict(operator='configured',terminal='configured')),
                    kernel=dict(state='ready'))
        with patch.object(boot.sys,'platform','darwin'), patch.object(boot.tm,'ROOT',self.root), \
                patch.dict(boot.os.environ,{'OPENRIG_SESSION_NAME':''}), \
                patch.object(boot.recovery,'boot_time',return_value=self.boot), \
                patch.object(boot.localrig,'local_only'), patch.object(boot.localrig,'rig',return_value=status), \
                patch.object(boot.tm,'Rig'), patch.object(boot.recovery,'roster',return_value={}), \
                patch.object(boot.mac_recovery,'start_if_needed',side_effect=[RuntimeError(),None]) as start, \
                patch.object(boot,'restore_tasks') as tasks:
            with self.assertRaises(RuntimeError):
                boot.run()
            boot.run()
            boot.run()
        self.assertEqual(start.call_count,2)
        tasks.assert_called_once()
        self.assertEqual(json.loads((self.root/'login-recovery.json').read_text())['attempts'],2)

    def test_linux_prestart_uses_existing_daemon(self):
        (self.root/'enabled').touch()
        status=dict(daemon=dict(healthy=True,bearerChecks=dict(operator='configured',terminal='configured')),
                    kernel=dict(state='ready'))
        with patch.object(boot.sys,'platform','linux'), patch.object(boot.tm,'ROOT',self.root), \
                patch.dict(boot.os.environ,{'OPENRIG_SESSION_NAME':''}), \
                patch.object(boot.recovery,'boot_time',return_value=self.boot), \
                patch.object(boot.localrig,'local_only'), patch.object(boot.localrig,'rig',return_value=status), \
                patch.object(boot.tm,'Rig'), patch.object(boot.mac_recovery,'start_if_needed') as start, \
                patch.object(boot,'restore_tasks') as tasks:
            boot.run()
            boot.run()
        tasks.assert_called_once()
        start.assert_not_called()
        unit=team_service.render('linux',self.root,'/python','/bin',login=True)
        self.assertIn('ExecStartPre=/usr/bin/python3 -IB %h/.config/openrig-dashboard/login_entry.py',unit)
        self.assertIn('After=openrig-daemon.service rig-leads.service',unit)

    def test_login_agent(self):
        args = ('darwin',self.root,'/python','/bin')
        job=plistlib.loads(team_service.render(*args,login=True).encode())
        self.assertTrue(job['RunAtLoad'])
        self.assertEqual(job['KeepAlive'],{'SuccessfulExit':False})
        self.assertEqual(job['ThrottleInterval'],30)
        with self.assertRaises(ValueError):
            team_service.render(*args,login=True,runtime=True)
