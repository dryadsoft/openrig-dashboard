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


class ClaimRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Mock(root=Path(tmp.name))
        self.task = dict(id='abc',version=4,state='running',unattended=True)
        self.store.get.return_value = self.task
        self.rig = Mock(spec=boot.tm.Rig,unattended=True)
        self.rig._state.return_value = dict(launched=['build'])
        self.path = self.store.root/'login-recovery.json'
        now = time.time()
        self.data = dict(boot=int(now)-60,finished=now-2,done=True,launches={'n':'token'})
        self.path.write_text(json.dumps(self.data))
        self.seat = 'dev-build@team-abc'
        self.row = dict(nodeId='n',agentActivity=dict(state='unknown'),resumeToken='token',restoreOutcome='resumed',runtime='codex',
                        canonicalSessionName=self.seat,sessionStatus='running',startupStatus='ready',
                        sessionStartedAt=boot.datetime.fromtimestamp(now-10).astimezone().isoformat(),
                        intentionallyStopped=False,terminalActive=False,needsAttention=False,
                        inProgressWorkCount=1,pendingWorkCount=0,blockedWorkCount=0,
                        identityVerdict=dict(verdict='verified'))
        self.rig._inventory.return_value = ({},{'build':self.row})
        self.item = dict(qitemId='qitem-abc-3-v2-build',destinationSession=self.seat,state='in-progress',
                         claimedAt='2025-01-01T00:00:00Z',tsUpdated='2025-01-01T00:00:00Z')
        self.status = dict(typingGuard=dict(nodeId='n',pending=False,heldCount=0,effective=False),
                           nativeInput=dict(unresolved=[]),activityState=dict(activity='idle-at-prompt',
                           needsInput=dict(count=0)))
        self.screen = '■ Conversation interrupted - use /feedback if something went wrong\n\n────\n› Ask Codex to do anything\n────\n  Context 20%'
        self.send = Mock()
        def run(*args,**kwargs):
            if args[1]=='list-panes':
                return '0 0 0'
            if args[1]=='capture-pane':
                return self.screen
            return self.send(*args,**kwargs)
        for context in (patch.dict(boot.os.environ,{'OPENRIG_SESSION_NAME':''}),
                        patch.object(boot.recovery,'boot_time',return_value=self.data['boot']),
                        patch.object(boot.recovery,'live_codex_identity',return_value=True),
                        patch.object(boot.localrig,'rig',side_effect=lambda _,cmd,seat:
                                     self.status if cmd=='status' else {'total':0}),
                        patch.object(boot.localrig,'run',side_effect=run)):
            context.start()
            self.addCleanup(context.stop)

    def pending_fixture(self):
        self.send.return_value = 'Verified: yes'
        self.task.update(route='team',attempt=3,phase='build',name='team-abc',members={'build':self.seat})
        key = boot.tm.queue_id(self.task,'build')
        self.task['sent'] = [key]
        self.item.update(qitemId=key,state='pending',claimedAt=None,pickup={'state':'unclaimed'})
        self.row.update(inProgressWorkCount=0,pendingWorkCount=1)
        self.rig.address.return_value = self.seat
        self.store.cwd.return_value = self.store.root
        def save(task,action,**changes):
            self.assertEqual(json.loads(json.dumps(task)),self.task)
            self.task = dict(task,**changes)
            self.store.get.return_value = self.task
            return json.loads(json.dumps(self.task))
        self.store.save.side_effect = save
        self.screen = self.screen.replace('■ Conversation interrupted','Blocked by hook')
        return key

    def pending(self,**changes):
        with patch.object(boot.tm,'receipt',return_value=self.item):
            return boot.recover_pending(self.store,self.rig,self.task,'build',dict(self.item,**changes))

    def test_pending_lock_then_one_retry_and_clear(self):
        key = self.pending_fixture()
        lock = self.store.root/'.production-loop'/'attribution.json.lock'
        lock.parent.mkdir()
        lock.touch()
        self.assertEqual(self.pending()['pickup_alerts'][key]['status'],'locked')
        self.send.assert_not_called()
        lock.unlink()
        self.assertEqual(self.pending()['pickup_alerts'][key]['status'],'retry')
        self.pending()
        with patch.object(boot.time,'time',return_value=time.time()+130):
            self.assertEqual(self.pending()['pickup_alerts'][key]['status'],'failed')
        self.send.assert_called_once()
        self.assertIn(key,self.send.call_args.args[3])
        self.assertEqual(self.pending(state='in-progress')['pickup_alerts'],{})

    def test_pending_does_not_replay_uncertain_send(self):
        key = self.pending_fixture()
        self.send.side_effect = TimeoutError()
        self.assertEqual(self.pending()['pickup_alerts'][key]['status'],'uncertain')
        self.pending()
        self.send.assert_called_once()

    def test_pending_manager_validates_payload_before_recovery(self):
        key = self.pending_fixture()
        manager = boot.tm.Manager(self.store,self.rig)
        self.rig.address.return_value = self.seat
        self.item.update(sourceSession='dashboard@external',tags=[boot.tm.team_policy.TAG],body='{}')
        with patch.object(boot.tm,'receipt',return_value=self.item), \
                patch.object(boot.tm.team_policy,'work',return_value={'task':'abc'}):
            with self.assertRaises(ValueError):
                manager.exchange(self.task,'build','build')
            self.send.assert_not_called()
            self.item['body'] = json.dumps({'task':'abc'})
            self.send.return_value = 'Typed, unconfirmed'
            task,result = manager.exchange(self.task,'build','build')
            self.assertIsNone(result)
            self.assertEqual(task['pickup_alerts'][key]['status'],'uncertain')
            manager.exchange(task,'build','build')
            self.send.assert_called_once()

    def test_pending_preserves_active_work_and_rechecks_receipt(self):
        self.pending_fixture()
        self.pending(lastNudgeAttempt=boot.datetime.now().astimezone().isoformat())
        self.pending(blockedOn='approval')
        self.pending(pickup={'state':'claimed'})
        self.pending(body='changed')
        self.row['terminalActive'] = True
        self.pending()
        self.row['terminalActive'] = False
        self.status['typingGuard']['pending'] = True
        self.pending()
        self.status['typingGuard']['pending'] = False
        self.screen += ' esc to interrupt'
        self.pending()
        self.send.assert_not_called()

    def check_claim(self,**changes):
        with patch.object(boot.tm,'receipt',return_value=self.item):
            boot.resume_claim(self.store,self.rig,self.task,'team-abc','build',dict(self.item,**changes))

    def test_resume_same_item_once(self):
        self.check_claim()
        self.check_claim()
        self.send.assert_called_once()
        args = self.send.call_args.args
        self.assertEqual(args[1:3],('send',self.seat))
        self.assertIn(self.item['qitemId'],args[3])
        self.assertIn('--wait-for-idle',args)
        self.assertTrue(json.loads(self.path.read_text())['nudges'][self.item['qitemId']]['confirmed'])

    def test_timeout_never_replays(self):
        self.send.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.check_claim()
        self.check_claim()
        self.send.assert_called_once()

    def test_protect_busy_stopped_changed_and_sweep(self):
        for changes in (dict(intentionallyStopped=True),dict(terminalActive=True),dict(pendingWorkCount=1),
                        dict(resumeToken='other'),dict(runtime='agy-managed'),dict(needsAttention=True),
                        dict(inProgressWorkCount=2),dict(restoreOutcome='fresh')):
            with patch.dict(self.row,changes):
                self.check_claim()
        with patch.dict(self.status['activityState'],activity='working'):
            self.check_claim()
        with patch.dict(self.status['typingGuard'],heldCount=1):
            self.check_claim()
        with patch.dict(self.task,state='cancel_requested'):
            self.check_claim()
        for changes in (dict(state='done'),dict(blockedOn='human'),dict(body='changed'),
                        dict(claimedAt=self.row['sessionStartedAt'])):
            self.check_claim(**changes)
        self.send.assert_not_called()

    def test_no_draft_or_old_interrupt(self):
        original = self.screen
        for screen in (original.replace('Ask Codex to do anything','draft'),original.replace('■',''),
                       original+'\n• Working (esc to interrupt)',original+'\n• Done\n────\n› Ask Codex to do anything\n────'):
            self.screen = screen
            self.check_claim()
        self.send.assert_not_called()

    def test_only_same_login_window(self):
        for changes in (dict(done=False),dict(boot=1),dict(finished=time.time()-181),dict(launches={})):
            self.path.write_text(json.dumps(dict(self.data,**changes)))
            self.check_claim()
        self.send.assert_not_called()

    def test_manager_verifies_original_queue_before_resume(self):
        from team_manager import Manager, team_policy
        self.rig.address.return_value = self.seat
        manager = Manager(self.store,self.rig)
        key = self.item['qitemId']
        self.task.update(name='team-abc',attempt=3,verification_round=2,sent=[key],route='team')
        self.item.update(sourceSession='dashboard@external',tags=[team_policy.TAG],body='{}')
        with patch.object(boot.tm,'receipt',return_value=self.item), \
                patch.object(team_policy,'work',return_value={}), patch.object(boot.tm,'enqueue') as enqueue:
            with patch.dict(self.item,body='{"changed":true}'),self.assertRaises(ValueError):
                manager.exchange(self.task,'build','build')
            self.send.assert_not_called()
            self.assertEqual(manager.exchange(self.task,'build','build'),(self.task,None))
            self.send.assert_called_once()
            enqueue.assert_not_called()
