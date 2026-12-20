import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import localrig
from team_rig import Rig, write_json


class TeamRigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.rig = Rig(self.root)
        self.name = 'team-1111111111111111'
        self.profiles = {role: dict(runtime='codex', model='gpt-6.2-sol', effort='medium')
                         for role in ('lead', 'build')}
        self.guide = {role: 'Read LEARNED.md' for role in self.profiles}
        self.spec = self.rig.prepare(self.name, self.root, self.profiles, self.guide)

    def test_existing_codex_serialization(self):
        member = dict(id='lead',role='lead',runtime='codex',model='gpt-6.2-sol',effort='medium',
                      profile='default',cwd=str(self.root),agent_ref='local:agents/lead',
                      codex_permissions=dict(sandbox='read-only',approval='on-request'))
        self.assertIn(json.dumps(member),self.spec.read_text())

    def test_existing_team_definition_is_immutable(self):
        self.assertEqual(self.spec, self.rig.prepare(self.name, self.root, self.profiles, self.guide))
        self.profiles['build']['model'] = 'other'
        with self.assertRaises(localrig.Notice):
            self.rig.prepare(self.name, self.root, self.profiles, self.guide)
        members = json.loads(self.spec.read_text())['pods'][0]['members']
        self.assertEqual(members[0]['model'], 'gpt-6.2-sol')

    def test_solo_build_then_lead(self):
        state = self.rig._state(self.name)
        state.update(rigId='owned',launched=['build'])
        write_json(self.spec.parent / 'owner.json', state)
        seats = {'lead':dict(sessionStatus=None),
                 'build':dict(sessionStatus='running',startupStatus='ready',identityVerdict=dict(verdict='verified'))}
        with patch.object(self.rig,'_inventory',return_value=(dict(lifecycleState='running'),seats)):
            self.assertEqual(self.rig.status(self.name),'ready')
            state['launched'].append('lead')
            write_json(self.spec.parent / 'owner.json', state)
            self.assertEqual(self.rig.status(self.name),'starting')
            seats['lead'] = seats['build']
            self.assertEqual(self.rig.status(self.name),'ready')

    def test_partial_team_only_allows_intentionally_unused_seats(self):
        state = dict(launched=['build'], unattended=True)
        rig = dict(lifecycleState='degraded', status='partial', runningCount=1, attentionCount=0)
        build = dict(sessionStatus='running', lifecycleState='running', startupStatus='ready',
                     intentionallyStopped=False, identityVerdict=dict(evidence=dict(observedPid=12)))
        idle = dict(sessionStatus=None, lifecycleState='detached', canonicalSessionName=None,
                    startupStatus=None, intentionallyStopped=False)
        rows = dict(build=build, lead=idle, review=idle, qa=idle)
        with patch.object(self.rig, '_inventory', return_value=(rig,rows)), \
             patch('localrig.queue', return_value=[]) as queue, \
             patch('team_rig.recovery.session_plan', return_value='stop') as plan, \
             patch('team_rig.check_children') as children:
            self.assertEqual(self.rig._safe_stop(self.name,state),rows)
            children.assert_called_once_with(12)
            plan.return_value = 'keep'
            with self.assertRaises(localrig.Notice):
                self.rig._safe_stop(self.name,state)
            plan.return_value = 'stop'
            queue.return_value = [dict(destinationSession=self.rig.address(self.name,'build'))]
            with self.assertRaises(localrig.Notice):
                self.rig._safe_stop(self.name,state)
        for change in (dict(intentionallyStopped=True),dict(sessionStatus='exited'),
                       dict(canonicalSessionName='foreign'),dict(lifecycleState='failed')):
            self.assertFalse(Rig._intentional_partial(rig,dict(rows,qa=dict(idle,**change)),state))
        self.assertFalse(Rig._intentional_partial(rig,rows,dict(state,launched=['build','qa'])))
        self.assertFalse(Rig._intentional_partial(rig,rows,dict(state,unattended=False)))
        self.assertFalse(Rig._intentional_partial(dict(rig,attentionCount=1),rows,state))
        self.assertFalse(Rig._intentional_partial(rig,dict(rows,build=dict(build,startupStatus='failed')),state))

    def test_unsafe_names_and_runtime(self):
        with self.assertRaises(localrig.Notice):
            self.rig.address('../starter', 'lead')
        self.profiles['lead']['runtime'] = 'claude'
        with self.assertRaises(localrig.Notice):
            self.rig.prepare(self.name, self.root, self.profiles, self.guide)

    @patch('localrig.local_only')
    @patch('localrig.rig', return_value=[{'rigName': 'team-1111111111111111',
                                         'rigId': 'foreign', 'isArchived': False}])
    def test_other_generation_protected(self, cli, local):
        self.assertEqual('unsafe', self.rig.status(self.name))
        with self.assertRaises(localrig.Notice):
            self.rig.start(self.name)
        self.assertTrue(all(call.args[0] == 'ps' for call in cli.call_args_list))

    @patch('localrig.rig')
    def test_first_start_single_seat_and_uncertain_result_protected(self, cli):
        state = self.rig._state(self.name)
        state.update(rigId='owned', nodes=['a', 'b'])
        write_json(self.spec.parent / 'owner.json', state)
        row = dict(logicalId='dev.build', sessionStatus='exited', intentionallyStopped=False)
        with patch.object(self.rig, '_inventory', return_value=({'lifecycleState': 'running'}, {'build': row})):
            cli.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                self.rig.start_member(self.name, 'build')
            with self.assertRaises(localrig.Notice):
                self.rig.start_member(self.name, 'build')
            cli.assert_called_once_with('launch', 'owned', 'dev.build')

    @patch('localrig.rig')
    def test_incomplete_snapshot_prevents_down(self, cli):
        state = self.rig._state(self.name)
        state.update(rigId='owned', launched=['lead'])
        write_json(self.spec.parent / 'owner.json', state)
        rows = {'lead': dict(logicalId='orch.lead', sessionStatus='running')}
        sid = 'X' * 26
        with patch.object(self.rig, '_safe_stop', return_value=rows), patch(
                'localrig.run', side_effect=['Snapshot created: ' + sid, sid + ' manual incomplete ']):
            with self.assertRaises(localrig.Notice):
                self.rig.stop(self.name)
        cli.assert_not_called()

    @patch('localrig.rig')
    def test_manual_stop_is_preserved(self, cli):
        row = dict(sessionStatus='exited', intentionallyStopped=True)
        with patch.object(self.rig, '_inventory', return_value=({'lifecycleState': 'running'}, {'lead': row})):
            self.assertEqual(self.rig.status(self.name), 'stopped')
            with self.assertRaises(localrig.Notice):
                self.rig.start_member(self.name, 'lead')
        cli.assert_not_called()

    @patch('localrig.run')
    def test_task_descendant_below_runtime_helper_protects_seat(self, run):
        from team_rig import check_children
        run.return_value = '100 1 /bin/codex\n200 100 /bin/node_repl\n201 200 /usr/bin/git status'
        with self.assertRaises(localrig.Notice):
            check_children(100)

    @patch('localrig.local_only')
    @patch('localrig.rig')
    def test_changed_cwd_blocks_even_with_matching_rig_and_node_ids(self, cli, local):
        state = self.rig._state(self.name)
        state.update(rigId='owned', nodes=['a', 'b'])
        write_json(self.spec.parent / 'owner.json', state)
        seats = [dict(logicalId='dev.build', nodeId='a', rigId='owned', runtime='codex',
                      canonicalSessionName=self.rig.address(self.name, 'build'), cwd='/another'),
                 dict(logicalId='orch.lead', nodeId='b', rigId='owned', runtime='codex',
                      canonicalSessionName=self.rig.address(self.name, 'lead'), cwd=str(self.root))]
        cli.side_effect = [[dict(rigName=self.name, rigId='owned', isArchived=False)], seats]
        self.assertEqual(self.rig.status(self.name), 'unsafe')

    @patch('localrig.local_only')
    @patch('localrig.rig')
    def test_materialized_seats_have_no_session_until_first_launch(self, cli, local):
        state = self.rig._state(self.name)
        state.update(rigId='owned', nodes=['a', 'b'])
        write_json(self.spec.parent / 'owner.json', state)
        rig = dict(rigName=self.name, rigId='owned', isArchived=False, lifecycleState='stopped')
        seats = [dict(logicalId=logical, nodeId=node, rigId='owned', runtime='codex',
                      canonicalSessionName=None, sessionStatus=None, cwd=str(self.root))
                 for logical,node in [('dev.build','a'),('orch.lead','b')]]
        cli.side_effect = [[rig], seats]
        self.assertEqual(self.rig.status(self.name), 'materialized')
        state['launched']=['lead']
        write_json(self.spec.parent / 'owner.json', state)
        cli.side_effect = [[rig], seats]
        self.assertEqual(self.rig.status(self.name), 'unsafe')

    @patch('team_rig.time.sleep')
    @patch('localrig.local_only')
    @patch('team_rig.subprocess.run')
    def test_pending_restore_polls_same_attempt_without_relaunch(self, run, local, sleep):
        from subprocess import CompletedProcess
        run.side_effect = [
            CompletedProcess([], 1, '', 'Restore attempt 595 has no terminal completion event\n'),
            CompletedProcess([], 0, '{"currentIntendedSetVerdict":"fully_restored"}', '')]
        state = dict(restore_attempt='595',rigId='owned')
        self.assertEqual(self.rig._receipt(state)['currentIntendedSetVerdict'],'fully_restored')
        self.assertEqual(len(run.call_args_list), 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][1:], ['restore','status','595','--rig','owned','--json'])
        sleep.assert_called_once()

    @patch('localrig.local_only')
    @patch('team_rig.subprocess.run')
    def test_unrelated_restore_failure_does_not_poll(self, run, local):
        from subprocess import CompletedProcess
        run.return_value = CompletedProcess([],1,'','unknown attempt')
        with self.assertRaises(localrig.Notice):
            self.rig._receipt(dict(restore_attempt='499',rigId='owned'))
        self.assertEqual(run.call_count,1)

    def test_existing_attempt_is_checked_without_relaunch(self):
        state = self.rig._state(self.name)
        state.update(rigId='owned', snapshot='saved', restore_attempt='499', launched=['lead'])
        write_json(self.spec.parent / 'owner.json', state)
        rows = {'lead': dict(sessionStatus='running',startupStatus='ready',identityVerdict={'verdict':'verified'})}
        receipt = dict(rigId='owned', snapshotSelection={'snapshotId':'saved'},
                       currentIntendedSetVerdict='partially_restored')
        with patch.object(self.rig, '_inventory', return_value=({'lifecycleState':'running'}, rows)), \
             patch.object(self.rig, '_receipt', return_value=receipt), patch('localrig.run') as run:
            with self.assertRaises(localrig.Notice):
                self.rig.restore(self.name)
            receipt['currentIntendedSetVerdict']='fully_restored'
            self.rig.restore(self.name)
            run.assert_not_called()
            self.assertEqual(self.rig._state(self.name)['last_restore'],'499')

    def test_unattended_stop_requires_detached_codex(self):
        state = dict(launched=['lead'],unattended=True)
        row = dict(sessionStatus='running',runtime='codex',identityVerdict=dict(evidence=dict(observedPid=12)))
        with patch.object(self.rig,'_inventory',return_value=({'lifecycleState':'running'},{'lead':row})), \
             patch('localrig.queue',return_value=[]),patch('team_rig.check_children'), \
             patch('team_rig.recovery.session_plan',return_value='stop') as plan:
            self.rig._safe_stop(self.name,state)
            plan.assert_called_once_with(row,tile=())
            self.rig._safe_stop(self.name,dict(state,unattended=False))
            plan.assert_called_with(row,tile=None)

    def test_new_turn_during_snapshot_prevents_down(self):
        state = self.rig._state(self.name)
        state.update(rigId='owned',launched=['lead'],unattended=True)
        write_json(self.spec.parent/'owner.json',state)
        row = dict(logicalId='orch.lead',sessionStatus='running',runtime='codex',nodeId='node',
                   canonicalSessionName='orch-lead@'+self.name,rigId='owned',
                   agentActivity=dict(rawEvent='Stop',evidenceSource='runtime_hook',generation='gen',
                                      turnId='one',eventSeq=12,eventAt='now'))
        changed = dict(row,agentActivity=dict(row['agentActivity'],turnId='two'))
        sid = 'X'*26
        plan = dict(ok=True,planOnly=True,snapshotSelection=dict(snapshotId=sid),
                    targetNodes=[dict(nodeId='node')],nonTargetEffects=dict(mode='unchanged',affected=[]))
        with patch.object(self.rig,'_safe_stop',side_effect=[{'lead':row},{'lead':changed}]), \
             patch('localrig.run',side_effect=['Snapshot created: '+sid,sid+' manual complete ']), \
             patch('localrig.rig',return_value=plan) as cli:
            with self.assertRaisesRegex(localrig.Notice,'작업 변경'):
                self.rig.stop(self.name)
            self.assertEqual([call.args[0] for call in cli.call_args_list],['launch'])


class DeviceIdleTests(unittest.TestCase):
    def test_queue_activity_and_child_protection(self):
        rig=Rig(Path('/tmp'))
        row=dict(runtime='codex',sessionStatus='running',startupStatus='ready',needsAttention=False,
                 terminalActive=False,assignedWorkCount=0,inProgressWorkCount=0,pendingWorkCount=0,
                 blockedWorkCount=0,activityState=dict(activity='idle-at-prompt',needsInput=dict(count=0)),
                 identityVerdict=dict(verdict='verified',evidence=dict(observedPid=123)))
        rows=dict.fromkeys(('lead','build','review','qa'),row)
        name='team-1111111111111111'
        with patch.object(rig,'_state',return_value={}),patch.object(rig,'_inventory',
                return_value=({'lifecycleState':'running'},rows)),patch.object(localrig,'queue',
                return_value=[]) as queue,patch('team_rig.check_children') as children:
            self.assertTrue(rig.devices_idle(name))
            for change in (dict(activityState={}),dict(inProgressWorkCount=1),dict(terminalActive=True),
                           dict(needsAttention=True),dict(sessionStatus='lost')):
                with patch.dict(row,change):
                    self.assertFalse(rig.devices_idle(name))
            queue.return_value=[dict(sourceSession='dev-build@'+name)]
            self.assertFalse(rig.devices_idle(name))
            queue.return_value=[]
            children.side_effect=ValueError('busy')
            with self.assertRaises(ValueError):
                rig.devices_idle(name)
