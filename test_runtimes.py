import unittest
from unittest.mock import patch

import dashboard
import localrig
import recovery
import runtime_agy as agy
import runtime_registry as registry


def sample(runtime='agy-plain'):
    return dict(runtime=runtime, resumeType='community:'+runtime, restorePolicy='resume_if_possible',
                resumeToken='example-thread', canonicalSessionName='reviewer@demo', rigName='demo',
                logicalId='reviewer', rigId='rig', nodeId='review', nodeKind='agent', cwd='/work',
                sessionStatus='running', startupStatus='ready', lifecycleState='running',
                resumeTokenPresent=True, intentionallyStopped=False, terminalActive=False,
                hasAssignedWork=False, needsAttention=False, assignedWorkCount=0, pendingWorkCount=0,
                blockedWorkCount=0, inProgressWorkCount=0, activityState={'seq':7})


class RuntimeTests(unittest.TestCase):
    def test_capabilities(self):
        self.assertTrue(registry.adapter({'runtime':'codex'}).supports('update'))
        for name in ['antigravity','agy-plain']:
            row = sample(name)
            self.assertEqual(registry.label(row),'AGY')
            self.assertTrue(registry.adapter(row).supports('batch'))
            self.assertFalse(registry.adapter(row).supports('update'))
        for name in ['claude','unknown','terminal']:
            self.assertEqual(registry.adapter(sample(name)).capabilities, {'inspect'})

    def test_wrong_binding_never_calls_bridge(self):
        with patch.object(localrig, 'run') as run, self.assertRaises(localrig.Notice):
            agy.proof(dict(sample(),resumeType='codex_id'), 'saved', 'bridge')
        run.assert_not_called()

    def test_linux_bridge_requires_exact_proof(self):
        row = sample('antigravity')
        with patch.object(agy.platform, 'system', return_value='Linux'), patch.object(
                localrig, 'run', side_effect=['live','saved','no']) as run:
            self.assertEqual(agy.proof(row,'live','bridge'), 'live')
            self.assertEqual(agy.proof(row,'saved','bridge'), 'saved')
            self.assertNotIn(row['resumeToken'], str(run.call_args_list))
            with self.assertRaises(localrig.Notice):
                agy.proof(row,'prepare','bridge')

    def test_manual_wake_binds_conversation(self):
        row = sample()
        stopped = dict(row,sessionStatus='exited',intentionallyStopped=True)
        plan = dict(ok=True,planOnly=True,snapshotSelection={'snapshotId':'test'},targetNodes=[row],nonTargetEffects=dict(mode='unchanged',affected=[]))
        with patch.object(localrig,'local_only'), patch.object(localrig,'rig',return_value=plan), \
             patch.object(localrig,'run',return_value='') as run, patch.object(agy,'proof') as proof:
            self.assertIn('기존 대화', agy.wake(stopped,iter([stopped,row]).__next__,None))
            self.assertEqual([c.args[1] for c in proof.call_args_list],['saved','live'])
            changed = dict(stopped,resumeToken='different')
            with self.assertRaises(localrig.Notice):
                agy.wake(stopped,lambda:changed,None)
            self.assertEqual(run.call_count,2)
            run.return_value = row['canonicalSessionName']
            with self.assertRaises(localrig.Notice):
                agy.wake(stopped,lambda:stopped,None)
            run.return_value = ''
            with self.assertRaises(localrig.Notice):
                agy.wake(stopped,iter([stopped,changed]).__next__,None)

    def test_batch_mixed_runtime(self):
        rows = {('demo','lead'):dict(sample(),role='lead'),
                ('demo','reviewer'):sample(),
                ('demo','future'):dict(sample('claude'),canonicalSessionName='future@demo'),
                ('demo','busy'):dict(sample(),assignedWorkCount=1),
                ('demo','build'):dict(sample('codex'), canonicalSessionName='build@demo')}
        with patch.object(dashboard,'batch_fleet',return_value=(rows,list(rows),{('demo','lead')})), \
             patch.object(recovery,'roster',return_value=rows),patch.object(localrig,'free',return_value=True), \
             patch.object(recovery,'idle_tile',return_value=()),patch.object(recovery,'idle_bridge',return_value='bridge'), \
             patch.object(recovery,'session_plan',return_value='stop'), patch.object(localrig,'plan',return_value=True):
            ready,skipped = dashboard.batch_candidates()
        self.assertEqual([k[1] for k,_,_ in ready], ['reviewer','build'])
        self.assertEqual(len(skipped),2)

    def test_session_plan_requires_host_guard_and_no_work(self):
        row = sample()
        status = dict(origin='launched',nativeInput={'unresolved':[]},typingGuard={'pending':False,'heldCount':0},total=0)
        with patch.object(localrig,'local_only'), patch.object(localrig,'queue',return_value=[]), \
             patch.object(localrig,'rig',return_value=status),patch.object(recovery,'idle_bridge',return_value=None), \
             patch.object(recovery,'roster',return_value={('demo','reviewer'):row}), patch.object(agy,'proof') as guard:
            self.assertEqual(recovery.session_plan(row,tile=()),'stop')
            guard.assert_called_once_with(row,'prepare',None)
            with self.assertRaises(localrig.Notice):
                recovery.session_plan(row,tile=('attached',))
            row['assignedWorkCount']=1
            with self.assertRaises(localrig.Notice):
                recovery.session_plan(row,tile=())
            guard.assert_called_once()

    def test_runtime_report_is_separate_from_codex_version_coverage(self):
        import management as mg
        row = sample()
        with patch.object(mg.fleet, 'all_rows', return_value=[row]), \
             patch.object(mg.fleet, 'actual', side_effect=AssertionError('AGY version as Codex')), \
             patch.object(localrig, 'run', return_value='active'):
            report = mg.seats(None,'0.1.0')
        self.assertIn('AGY 실행 1/1',report.lines[0])
        self.assertEqual((report.unknown,report.pending),(0,0))
        data = ('0.1.0','0.1.0',None,True)
        self.assertIn('agy_versions',dict(mg.menu(data,report,'0','updates')))
        self.assertIn('agy_repair',dict(mg.menu(data,report,'0','more')))
        self.assertNotIn('agy_versions',dict(mg.menu(data,mg.Report([],[]),'0','updates')))

    def test_agy_recovery_never_restarts_live_or_sleeping(self):
        from unittest.mock import Mock
        confirm = Mock(return_value=False)
        rows = {1:sample(),2:dict(sample(),sessionStatus='exited',intentionallyStopped=True),
                3:dict(sample(),sessionStatus='lost')}
        with patch.object(localrig,'local_only'),patch.object(recovery,'roster',return_value=rows), \
             patch.object(localrig,'rig',return_value=dict(origin='launched')), \
             patch.object(localrig,'plan',return_value=True),patch.object(agy,'check_repair'), \
             patch.object(agy,'proof'),patch.object(recovery,'idle_bridge'),patch.object(agy,'wake') as wake:
            rows[('demo','lost')] = rows.pop(3)
            result = recovery.agy_repair(Mock(),confirm)
        self.assertIn('대화 ID 일치',result[0])
        self.assertIn('중지 유지',result[1])
        self.assertIn('취소',result[2])
        confirm.assert_called_once()
        wake.assert_not_called()

    def test_maintenance_never_launches_with_work(self):
        for change in [dict(pendingWorkCount=1),dict(needsAttention=True),dict(intentionallyStopped=True),
                       dict(heldReason='protected'),dict(terminalActive=True)]:
            row = dict(sample(),sessionStatus='lost',**change)
            with patch.object(localrig,'local_only'), patch.object(localrig,'run') as run:
                with self.assertRaises(localrig.Notice):
                    agy.wake(row,lambda:row,None,repair=True)
                run.assert_not_called()

    def test_reboot_check_verifies_live_agy_only(self):
        from unittest.mock import Mock
        rows = {1:sample(),2:dict(sample(),sessionStatus='exited',intentionallyStopped=True)}
        with patch.object(localrig,'local_only'),patch.object(recovery,'roster',return_value=rows), \
             patch.object(localrig,'rig',return_value=dict(origin='launched')), \
             patch.object(agy,'proof') as proof,patch.object(recovery,'idle_bridge',return_value=None):
            self.assertIn('1/1',recovery.continuity_report(Mock())[0])
            proof.assert_called_once_with(rows[1],'live',None)

    def test_agy_idle_display_does_not_change_raw_state(self):
        row = dict(sample(),activity='working')
        screen = '────\n>\n────\n? for shortcuts   auto'
        with patch.object(localrig,'run',return_value=screen):
            recovery.display_states([row])
            self.assertEqual(row['_display'][0],'대기')
            self.assertEqual(row['activity'],'working')
            recovery.display_states([row],[dict(sourceSession='lead',destinationSession=row['canonicalSessionName'])])
            self.assertEqual(row['_display'][0],'작업 중')
        self.assertFalse(agy.empty_prompt('Run this command?\n'+screen))
