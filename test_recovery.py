import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import recovery as r


def seat(team='team', logical='dev.lead', state='exited', manual=False):
    return dict(rigName=team, logicalId=logical, canonicalSessionName=logical+'@'+team,
                rigId=team+'-id', nodeId=logical+'-id', sessionStatus=state,
                intentionallyStopped=manual, needsAttention=False, heldReason=None,
                startupStatus='ready', restoreOutcome='resumed', identityVerdict={'verdict':'verified'},
                restorePolicy='resume_if_possible', resumeToken='original')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.local = self.enter_patch(patch.object(r.localrig, 'local_only'))
        self.api = self.enter_patch(patch.object(r.localrig, 'rig', return_value={'kernel': {'state':'ready'}}))
        self.enter_patch(patch.object(r.localrig, 'load_roles', return_value={}))
        self.os = self.enter_patch(patch.object(r.platform, 'system', return_value='Linux'))
        self.units = self.enter_patch(patch.object(r, 'unit_state', return_value={'LoadState':'loaded','ActiveState':'active'}))
        self.start = self.enter_patch(patch.object(r, 'start_unit'))
        self.rows = self.enter_patch(patch.object(r, 'roster'))

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_detached_lead_requires_previous_boot_and_clear_input(self):
        row=dict(seat(state='detached'),runtime='codex',resumeType='codex_id',
                 lifecycleState='recoverable',sessionStartedAt='2026-01-01T00:00:00Z',
                 assignedWorkCount=0,pendingWorkCount=0,inProgressWorkCount=0,
                 blockedWorkCount=0,hasAssignedWork=False)
        status=dict(origin='launched',nativeInput={'unresolved':[]},
                    typingGuard={'pending':False,'heldCount':0})
        self.api.side_effect=lambda *args: {'status':{'kernel':{'state':'ready'}},
            'seat':status if args[1:2]==('status',) else {'total':0}}[args[0]]
        with patch.object(r,'boot_time',return_value=1767225601) as boot, \
             patch.object(r.time,'time',return_value=1767225610), \
             patch.object(r.localrig,'run',return_value='queue-worker@kernel') as panes:
            self.assertTrue(r.eligible(row))
            for field,value in [('logicalId','dev.build'),('runtime','agy-plain'),('heldReason','hold'),
                                ('needsAttention',True),('intentionallyStopped',True),('resumeToken',None),
                                ('inProgressWorkCount',1),('sessionStartedAt',None),('terminalActive',True)]:
                self.assertFalse(r.eligible(dict(row,**{field:value})),field)
            boot.return_value=1767225600
            self.assertFalse(r.eligible(row))
            boot.return_value=1767225601
            panes.return_value=row['canonicalSessionName']
            self.assertFalse(r.eligible(row))
            panes.return_value='queue-worker@kernel'
            status['typingGuard']['pending']=True
            self.assertFalse(r.eligible(row))

    def test_only_missing_leads_use_boot_policy(self):
        rows = [seat(),seat(logical='dev.user'), seat('other',state='running'), seat('manual',manual=True)]
        before = {(x['rigName'],x['logicalId']):x for x in rows}
        key = ('team','dev.lead')
        after = {**before,key:dict(before[key],sessionStatus='running')}
        self.rows.side_effect = [before,after]
        lines = r.recover(Mock(), lambda: None)
        self.assertIn('dev.lead@team · 기존 세션 복구 확인', lines)
        self.assertIn('dev.lead@manual · 복구 보류', lines)
        self.assertFalse(any('dev.user' in line for line in lines))
        self.assertEqual(self.start.call_args.args[0], 'rig-leads.service')
        self.assertEqual(self.start.call_count, 1)

    def test_remote_selection_fails_before_actions(self):
        self.local.side_effect = r.localrig.Notice('원격')
        with self.assertRaises(r.localrig.Notice):
            r.recover(Mock(), lambda: None)
        self.start.assert_not_called()
        self.rows.assert_not_called()

    def test_unsafe_kernel_plan_rejected(self):
        row = seat('kernel','advisor.lead')
        key = ('kernel','advisor.lead')
        self.rows.return_value = {key:row}
        self.api.side_effect = [dict(ok=True,planOnly=True,snapshotSelection={'snapshotId':'s'},
                                     targetNodes=[row],nonTargetEffects={'mode':'unchanged','affected':['other']}),
                                {'kernel':{'state':'degraded'}}]
        lines = r.recover(Mock(), lambda: None)
        self.assertTrue(any('계획 확인 실패' in line for line in lines))
        self.start.assert_not_called()
        self.assertEqual(self.api.call_count,2)

    def test_checkpoint_kernel_resume_and_verify(self):
        row = dict(seat('kernel','operator.human'),nodeKind='infrastructure',runtime='terminal',
                   resumeToken=None,restorePolicy='checkpoint_only')
        key = ('kernel','operator.human')
        self.rows.side_effect = [{key:row},{key:row},{key:dict(row,sessionStatus='running')}]
        self.api.side_effect = [dict(ok=True,planOnly=True,snapshotSelection={'snapshotId':'s'},
                                     targetNodes=[row],nonTargetEffects={'mode':'unchanged','affected':[]}),
                                {'ok':True},{'kernel':{'state':'ready'}}]
        lines = r.recover(Mock(), lambda: None)
        self.assertIn('operator.human@kernel · 기존 세션 복구 확인', lines)
        self.assertEqual(self.api.call_args_list[1].args, ('launch','kernel-id','operator.human','--snapshot-id','s'))

    def test_adapter_rejects_group_writable_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r.localrig,'CONFIG',Path(tmp)):
            path = Path(tmp)/'recover'
            self.assertIsNone(r.adapter_path())
            path.touch(mode=0o700)
            self.assertEqual(r.adapter_path(),path)
            path.chmod(0o770)
            with self.assertRaises(r.localrig.Notice): r.adapter_path()
            path.unlink()
            path.symlink_to('other')
            with self.assertRaises(r.localrig.Notice): r.adapter_path()

    def test_cancel_before_any_actions(self):
        with self.assertRaises(KeyboardInterrupt):
            r.recover(Mock(), lambda: True)
        self.local.assert_not_called()

    def restart_fixture(self):
        row = dict(seat(state='running'), hasAssignedWork=False, pendingWorkCount=0,
                   assignedWorkCount=0, inProgressWorkCount=0, blockedWorkCount=0,
                   terminalActive=False, activityState={'activity':'idle-at-prompt',
                   'needsInput':{'count':0},'seq':1}, identityVerdict={'verdict':'verified',
                   'observedAt':r.datetime.now(r.timezone.utc).isoformat(),'evidence':{'observedPid':123}})
        self.rows.return_value = {('team','dev.lead'):row}
        self.enter_patch(patch.object(r.localrig,'queue',return_value=[]))
        self.units.return_value['KillMode'] = 'process'
        self.api.return_value = {'kernel':{'state':'ready'}, 'origin':'launched', 'nativeInput':{'unresolved':[]},
                                 'typingGuard':{'heldCount':0,'pending':False}}
        return row

    def test_restart_refuses_work_and_stale_identity(self):
        row = self.restart_fixture()
        with patch.object(r.localrig,'run') as run:
            row['assignedWorkCount'] = 1
            with self.assertRaises(r.localrig.Notice): r.restart(Mock(),lambda:None)
            self.assertTrue(self.rows.call_args.kwargs['all_local'])
            row['assignedWorkCount'] = 0
            row['identityVerdict']['observedAt'] = '2000-01-01T00:00:00Z'
            with self.assertRaises(r.localrig.Notice): r.restart(Mock(),lambda:None)
            run.assert_not_called()

    def test_restart_refuses_status_change_before_mutation(self):
        row = self.restart_fixture()
        self.rows.side_effect = [self.rows.return_value, {('team','dev.lead'):dict(row,nodeId='changed')}]
        with patch.object(r.localrig,'run') as run,self.assertRaises(r.localrig.Notice):
            r.restart(Mock(),lambda:None)
        run.assert_not_called()

    def test_restart_uses_service_and_skips_worker_reconciliation(self):
        self.restart_fixture()
        with patch.object(r.localrig,'run') as run, patch.object(r,'recover',return_value=['커널 준비 완료']) as recover:
            result = r.restart(Mock(),lambda:None)
            run.assert_called_once_with('systemctl','--user','restart','openrig-daemon.service',timeout=150)
            self.assertFalse(recover.call_args.kwargs['reconcile_workers'])
            self.assertIn('커널 준비 완료',result)

    def test_restart_darwin_requires_trusted_hook_before_stop(self):
        self.os.return_value = 'Darwin'
        self.restart_fixture()
        with patch.object(r,'trusted_executable',return_value=None),patch.object(r.localrig,'run') as run:
            with self.assertRaises(r.localrig.Notice): r.restart(Mock(),lambda:None)
            run.assert_not_called()

    def test_only_unattached_kernel_topology_is_exempt_from_foreground_check(self):
        row = dict(seat('kernel','operator.human','running'),nodeKind='infrastructure',
                   runtime='terminal',restorePolicy='checkpoint_only')
        for pane,screen,expected in [
            ('123 node 0 0','menu\n[kernel] topology',True),
            ('123 node 1 0','menu\n[kernel] topology',False),
            ('123 node 0 0','menu\n: draft',False),
            ('124 node 0 0','menu\n[kernel] topology',False)]:
            with patch.object(r.localrig,'run',side_effect=[pane,screen]):
                self.assertEqual(r.unattended_console(row,123,None),expected)

    def test_restart_preserves_pending_deliveries(self):
        row = self.restart_fixture()
        row.update(hasAssignedWork=True, assignedWorkCount=10, pendingWorkCount=10)
        queue = [dict(state='pending', qitemId=str(i), destinationSession='dev-lead@team')
                 for i in range(26)]
        with patch.object(r.localrig,'queue',return_value=queue), \
             patch.object(r.localrig,'run') as run, patch.object(r,'recover',return_value=[]):
            lines = []
            r.restart_stamp(None, lines)
            self.assertIn('26건 보존', lines[0])
            r.restart(Mock(), lambda:None)
            run.assert_called_once_with('systemctl','--user','restart','openrig-daemon.service',timeout=150)
            self.assertTrue(all(item['state']=='pending' for item in queue))

    def test_restart_rejects_non_pending_and_prompts_with_reason(self):
        self.restart_fixture()
        for item,reason in [
            (dict(state='in-progress'),'진행 중'),
            (dict(state='blocked',blockedOn='external:codex-hook-review'),'codex-hook-review'),
            (dict(state='pending',humanQuestions=['confirm']),'승인'),
            (dict(state='pending',claimedAt='now'),'담당'),
            (dict(state='unknown'),'미확인')]:
            item.update(destinationSession='advisor-lead@kernel', qitemId='q-1')
            with patch.object(r.localrig,'queue',return_value=[item]),patch.object(r.localrig,'run') as run:
                with self.assertRaisesRegex(r.localrig.Notice,'advisor-lead@kernel.*'+reason+'.*q-1'):
                    r.restart(Mock(),lambda:None)
                run.assert_not_called()

    def test_restart_blocks_claim_during_checks(self):
        self.restart_fixture()
        with patch.object(r.localrig,'queue',side_effect=[[{'state':'pending'}]]*3+[[{'state':'in-progress'}]]), \
             patch.object(r.localrig,'run') as run:
            with self.assertRaisesRegex(r.localrig.Notice,'진행 중'):
                r.restart(Mock(),lambda:None)
            run.assert_not_called()

    def test_pending_does_not_hide_input_or_work(self):
        row = self.restart_fixture()
        row.update(hasAssignedWork=True,assignedWorkCount=1,pendingWorkCount=1)
        with patch.object(r.localrig,'queue',return_value=[{'state':'pending'}]):
            for change in (dict(arbitratedNeedsInput=True),dict(needsAttention=True),
                           dict(terminalActive=True),dict(inProgressWorkCount=1),
                           dict(activityState={'activity':'working','needsInput':{'count':1}})):
                with patch.dict(row,change),self.assertRaisesRegex(r.localrig.Notice,'dev.lead@team'):
                    r.restart_stamp(None)
            self.api.return_value['nativeInput']['unresolved']=['request']
            with self.assertRaisesRegex(r.localrig.Notice,'미처리 입력'):
                r.restart_stamp(None)

    def test_fresh_identity_does_not_hide_different_conversation(self):
        row = self.restart_fixture()
        row.update(runtime='codex',resumeType='codex_id')
        row['identityVerdict']['evidence'] = dict(registeredPane='%5',observedPanePid=10,observedPid=123)
        with patch.object(r.localrig,'run',side_effect=['%5 10','codex resume other']):
            with self.assertRaisesRegex(r.localrig.Notice,'현재 대화 재확인 실패'):
                r.restart_stamp(None)
        for token,expected in [('original',True),('other',False)]:
            self.api.return_value = dict(ok=True,planOnly=True,conversationId=token,pane='%5',oldProcess={'pid':123})
            command = 'codex -c developer_instructions="your session can resume from an earlier moment"'
            with patch.object(r.localrig,'run',side_effect=['%5 10',command,'123 10']):
                self.assertEqual(r.live_codex_identity(row,None),expected)
                self.assertIn('--plan',self.api.call_args.args)

    def test_continuity_flags_claimed_even_when_ready(self):
        row = self.restart_fixture()
        row.update(runtime='codex',resumeType='codex_id')
        self.api.return_value['origin']='claimed'
        with patch.object(r,'live_codex_identity',return_value=True):
            result = r.continuity_report(Mock())
            self.assertIn('0/1',result[0])
            self.assertIn('외부 세션',result[-1])
            self.api.return_value['origin']='launched'
            self.assertIn('1/1',r.continuity_report(Mock())[0])

    def test_stale_identity_needs_live_matching_process_and_conversation(self):
        row = self.restart_fixture()
        row.update(runtime='codex',resumeType='codex_id')
        row['identityVerdict'].update(observedAt='2000-01-01T00:00:00Z',
                                      evidence=dict(registeredPane='%5',observedPanePid=10,observedPid=123))
        for pane,cmd,tree,expected in [
            ('%5 10','/bin/codex resume original','123 11\n11 10',True),
            ('%5 10','codex resume other','123 10',False),
            ('%5 10','codex resume original','123 15',False),
            ('%6 10','codex resume original','123 10',False)]:
            with patch.object(r.localrig,'run',side_effect=[pane,cmd,tree]):
                if expected:
                    self.assertTrue(r.restart_stamp(None))
                else:
                    with self.assertRaisesRegex(r.localrig.Notice,'재확인 실패'):
                        r.restart_stamp(None)

    def test_mac_home_only_binds_existing_native_default(self):
        row = self.restart_fixture()
        row['runtime']='codex'
        with tempfile.TemporaryDirectory() as tmp,patch.object(r.localrig,'HOME',Path(tmp)), \
             patch.dict(r.os.environ,{'CODEX_HOME':''}):
            home=Path(tmp)/'.codex'
            home.mkdir()
            runtime=dict(variable='CODEX_HOME',home=str(home),source='native_default')
            self.api.return_value['runtime_home']=runtime
            self.assertEqual(r.mac_start_command('hook',None),['/usr/bin/env','CODEX_HOME='+str(home),'hook'])
            runtime['home']=tmp
            with self.assertRaises(r.localrig.Notice):
                r.mac_start_command('hook',None)
            runtime['source']='member'
            self.assertEqual(r.mac_start_command('hook',None),['hook'])

    def session_fixture(self):
        row = self.restart_fixture()
        row.update(runtime='codex',resumeType='codex_id',agentActivity={'state':'idle'})
        self.api.return_value['total'] = 0
        self.enter_patch(patch.object(r,'live_codex_identity',return_value=True))
        return row

    def test_session_stop_requires_unattached_empty_prompt(self):
        row = self.session_fixture()
        for panes,screen in [('1 0 0','›'),('0 1 0','›'),('0 0 0','› draft'),
                             ('0 0 0','›\nesc to interrupt'),('0 0 0\n0 0 0','›')]:
            with patch.object(r.localrig,'run',side_effect=[row['canonicalSessionName'],panes,screen]):
                with self.assertRaises(r.localrig.Notice):
                    r.session_plan(row)
        with patch.object(r.localrig,'run',side_effect=[row['canonicalSessionName'],'0 0 0','› Ask Codex to do anything']):
            self.assertEqual(r.session_plan(row),'stop')

    def test_batch_redraw_keeps_stop_identity_but_not_new_turn(self):
        row = self.session_fixture()
        hook = dict(rawEvent='Stop',evidenceSource='runtime_hook',state='unknown',
                    generation='old',turnId='turn',eventSeq=12,eventAt='then')
        row.update(agentActivity=hook)
        selected = dict(row,activityState=dict(row['activityState'],seq=1101))
        row['activityState']['seq'] = 1103
        with patch.object(r.localrig,'run',side_effect=[row['canonicalSessionName'],'0 0 0','›']), \
             patch.object(r,'idle_tile',return_value=()):
            self.assertEqual(r.session_plan(selected,tile=()),'stop')
        with self.assertRaises(r.localrig.Notice):
            r.session_plan(selected)
        for change in (dict(turnId='new'),dict(generation='new'),dict(eventSeq=13),
                       dict(rawEvent=None),dict(reason='generation_mismatch')):
            with self.subTest(change=change), self.assertRaises(r.localrig.Notice):
                r.session_plan(dict(selected,agentActivity=dict(hook,**change)),tile=())

    def test_detached_stop_waits_for_same_hook_after_motion(self):
        row = self.session_fixture()
        hook = dict(rawEvent='Stop',evidenceSource='runtime_hook',state='unknown',
                    generation='old',turnId='turn',eventSeq=12,eventAt='then')
        row.update(agentActivity=hook)
        moving = dict(row,terminalActive=True,agentActivity=dict(reason='window_activity_motion',
                      evidenceSource='terminal_activity',state='running'))
        key = ('team','dev.lead')
        with patch.object(r.time,'sleep') as wait,patch.object(r,'idle_tile',return_value=()), \
             patch.object(r.localrig,'run',side_effect=[row['canonicalSessionName'],'0 0 0','›',row['canonicalSessionName']]):
            self.rows.side_effect = [{key:moving},{key:row}]
            self.assertEqual(r.session_plan(row,tile=()),'stop')
            wait.assert_called_once_with(1)
            for last in (dict(row,agentActivity=dict(hook,turnId='other')),dict(row,pendingWorkCount=1),
                         dict(row,terminalActive=True),dict(row,nodeId='new')):
                self.rows.side_effect = [{key:moving},{key:last}]
                with self.assertRaises(r.localrig.Notice):
                    r.session_plan(row,tile=())
            self.rows.side_effect = [{key:moving}]*4
            with self.assertRaises(r.localrig.Notice):
                r.session_plan(row,tile=())

    def test_sleep_label_requires_matching_registration(self):
        import json
        row = dict(seat('starter','dev.build',manual=True),canonicalSessionName='dev-build@starter',
                   runtime='codex',cwd='/work',resumeType='codex_id')
        name = row['canonicalSessionName']
        record = dict(phase='stopped',id=r.demand_identity(row),snapshot='id',item='prev',since='when')
        with tempfile.TemporaryDirectory() as tmp, patch.object(r,'demand_root',return_value=Path(tmp)), \
             patch.object(r,'idle_bridge',return_value=None):
            (Path(tmp)/'manager.py').touch()
            path = Path(tmp)/(name+'.json')
            self.assertEqual(r.sleep_labels([row])[name],'수동 중지')
            path.write_text(json.dumps(record))
            self.assertEqual(r.sleep_labels([row])[name],'휴면')
            self.assertEqual(r.sleep_labels([dict(row,resumeToken='changed')]),{})
            path.write_text('{')
            self.assertEqual(r.sleep_labels([row]),{})

    def test_host_sleep_status_is_batched_and_read_only(self):
        import json
        rows = [seat('team',k,manual=True) for k in ('dev.build','dev.qa','dev.review')]
        reply = {r['canonicalSessionName']:dict(rigId=r['rigId'],managed=i==0) for i,r in enumerate(rows[:2])}
        with tempfile.TemporaryDirectory() as tmp,patch.object(r,'demand_root',return_value=Path(tmp)), \
             patch.object(r,'idle_bridge',return_value='bridge'),patch.object(r.localrig,'run',return_value=json.dumps(reply)) as run:
            self.assertEqual(r.sleep_labels(rows),{'dev.build@team':'휴면','dev.qa@team':'수동 중지'})
            run.assert_called_once_with('bridge','status',timeout=5,on_wait=None)

    def test_host_sleep_receipt_requires_matching_ticket_and_stop(self):
        row = dict(self.session_fixture(),cwd='/work')
        ticket = 'b'*64
        with patch.object(r,'idle_bridge',return_value='bridge'),patch.object(r,'session_plan',return_value='stop'), \
             patch.object(r,'end_session') as end,patch.object(r.localrig,'run') as run:
            run.return_value = ''
            with self.assertRaises(r.localrig.Notice):
                r.bridge_worker(row,(),'bridge')
            end.assert_not_called()
            run.side_effect = [ticket,'registered']
            self.assertIn('등록 완료',r.bridge_worker(row,(),'bridge'))
            self.assertEqual(end.call_args.kwargs['reason'],'OpenRig Dashboard batch sleep '+ticket)
            self.assertEqual(run.call_args.args[-1],ticket)
            run.reset_mock()
            run.side_effect = [ticket]
            end.side_effect = r.localrig.Notice('changed')
            with self.assertRaises(r.localrig.Notice):
                r.bridge_worker(row,(),'bridge')
            run.assert_called_once()

    def test_batch_registers_only_verified_sleep(self):
        import json
        row = dict(seat('starter','dev.build','running'),canonicalSessionName='dev-build@starter',
                   runtime='codex',cwd='/work',resumeType='codex_id')
        old = dict(phase='armed',id=r.demand_identity(row),item='previous')
        sid = 'Z'*26
        plan = dict(ok=True,planOnly=True,snapshotSelection=dict(snapshotId=sid),
                    targetNodes=[row],nonTargetEffects=dict(mode='unchanged',affected=[]))
        self.api.return_value = plan
        with tempfile.TemporaryDirectory() as tmp,patch.object(r,'demand_root',return_value=Path(tmp)), \
             patch.object(r,'session_plan',return_value='stop'),patch.object(r,'end_session') as stop, \
             patch.object(r.localrig,'run',return_value='Snapshot created: '+sid):
            path = Path(tmp)/'dev-build@starter.json'
            path.write_text(json.dumps(old))
            with self.assertRaises(r.localrig.Notice):
                r.sleep_worker(dict(row,resumeToken='different'),())
            with patch.dict(plan['nonTargetEffects'],affected=['another']), self.assertRaises(r.localrig.Notice):
                r.sleep_worker(row,())
            stop.assert_not_called()
            self.rows.return_value = {('starter','dev.build'):row}
            with self.assertRaises(r.localrig.Notice):
                r.sleep_worker(row,())
            self.assertEqual(json.loads(path.read_text()),old)
            self.rows.return_value = {('starter','dev.build'):dict(row,sessionStatus='exited',intentionallyStopped=True)}
            r.sleep_worker(row,())
            saved = json.loads(path.read_text())
            self.assertEqual((saved['phase'],saved['snapshot'],saved['item']),('stopped',sid,'previous'))
            self.assertTrue(saved['since'].endswith('Z'))
            self.assertNotIn(row['resumeToken'],path.read_text())

    def test_batch_rechecks_tile_before_stopping(self):
        row = self.session_fixture()
        tile = ('1','2','3','4')
        for current in (tile, (), ('1','5','3','4')):
            with patch.object(r.localrig,'run',side_effect=[row['canonicalSessionName'],'1 0 0','›']), \
                 patch.object(r,'idle_tile',return_value=current):
                if current == tile:
                    self.assertEqual(r.session_plan(row,tile=tile),'stop')
                else:
                    with self.assertRaises(r.localrig.Notice):
                        r.end_session(row,'stop',tile=tile)
        self.assertFalse(any(call.args[1] == 'stop' for call in self.api.call_args_list))

    def test_connected_work_and_pending_input_protected(self):
        row = self.session_fixture()
        with patch.object(r.localrig,'queue',return_value=[dict(sourceSession=row['canonicalSessionName'])]):
            with self.assertRaises(r.localrig.Notice):
                r.session_plan(row)
        for change in [dict(origin='claimed'),dict(total=1),dict(nativeInput={'unresolved':['prompt']})]:
            with patch.dict(self.api.return_value,change), self.assertRaises(r.localrig.Notice):
                r.session_plan(row)

    def test_missing_tmux_only_cleans_dead_seat(self):
        row = self.session_fixture()
        with patch.object(r.localrig,'run',side_effect=r.subprocess.CalledProcessError(1,'tmux')):
            with self.assertRaises(r.localrig.Notice):
                r.session_plan(row)
            row['sessionStatus']='lost'
            self.assertEqual(r.session_plan(row),'clean')

    def test_session_replacement_and_action_change_cancel(self):
        row = self.session_fixture()
        with self.assertRaises(r.localrig.Notice):
            r.end_session(dict(row,resumeToken='other'),'stop')
        with patch.object(r.localrig,'run',return_value='other'),self.assertRaises(r.localrig.Notice):
            r.end_session(row,'stop')
        self.assertFalse(any(call.args[1] in ('stop','clean') for call in self.api.call_args_list))

    def test_native_cleanup_and_stop_readback(self):
        row = self.session_fixture()
        for action in ('clean','stop'):
            with patch.object(r,'session_plan',return_value=action):
                self.api.return_value = dict(ok=True)
                self.rows.return_value = {('team','dev.lead'):dict(row,sessionStatus='exited',intentionallyStopped=True)}
                self.assertIn(row['canonicalSessionName'],r.end_session(row,action))
                self.assertEqual(self.api.call_args.args[:3],('seat',action,row['canonicalSessionName']))
                self.rows.return_value = {('team','dev.lead'):row}
                with self.assertRaises(r.localrig.Notice):
                    r.end_session(row,action)
