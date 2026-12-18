import copy
import json
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import localrig
import team_switch


class TestSwitch(unittest.TestCase):
    def setUp(self):
        stamp = datetime.now(timezone.utc).isoformat()
        self.row = dict(rigName='manual', rigId='r1', canonicalSessionName='dev@manual',
                        logicalId='dev', runtime='codex', model='sol',
                        modelObservation=['sol', 'source', stamp],
                        identityVerdict={'verdict': 'verified'}, lifecycleState='running',
                        sessionStatus='running', startupStatus='ready', activity='idle',
                        needsAttention=False, resumeTokenPresent=True, hasAssignedWork=False,
                        assignedWorkCount=0, pendingWorkCount=0, agentActivity={'state': 'idle'},
                        intentionallyStopped=False, lastActivity='now')
        self.target = dict(self.row, runtime='claude-code', canonicalSessionName='other@manual',
                           model='sonnet', modelObservation=['sonnet', 'source', stamp])
        self.status = dict(current_occupant='dev@manual', origin='launched', runtime='codex',
                           rig_id='r1', logical_id='dev', nativeInput={'unresolved': []},
                           typingGuard=dict(nodeId='n1', pending=False, heldCount=0))
        self.plan = dict(ok=True, dryRun=True, changed=True, **{'from': 'codex'}, to='claude-code',
                         seat=dict(session='dev@manual', rigId='r1', nodeId='n1'),
                         settings=dict(model={'value': 'sonnet'}, effort={'value': 'high'}),
                         warnings=[], notRun=[])
        self.fields = ('dev@manual', 'claude-code', 'sonnet', 'high', 'approved test')
        self.patch('shutil.which', return_value='/mock/claude')
        self.patch('localrig.fleet', side_effect=lambda: {1: self.row, 2: self.target})
        self.patch('localrig.queue', return_value=[])
        self.patch('localrig.local_only')
        self.rig = self.patch('localrig.rig', side_effect=self.native)
        self.run = self.patch('localrig.run', return_value=json.dumps({'ok': True}))

    def patch(self, name, **kwargs):
        p = patch(name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def native(self, *args):
        if args[1] == 'status':
            return copy.deepcopy(self.status)
        if args[1] == 'held-messages':
            return {'total': 0}
        return copy.deepcopy(self.plan)

    def test_preview_and_apply_exact_plan(self):
        result = team_switch.preview(*self.fields)
        self.run.assert_not_called()
        self.assertTrue(any('--dry-run' in call.args for call in self.rig.call_args_list))
        self.assertEqual(team_switch.apply(*self.fields, result['approval']), {'ok': True})
        self.assertEqual(self.run.call_count, 1)
        self.assertNotIn('--dry-run', self.run.call_args.args)

    def test_changed_seat_blocks_apply(self):
        result = team_switch.preview(*self.fields)
        self.row['lastActivity'] = 'later'
        with self.assertRaises(localrig.Notice):
            team_switch.apply(*self.fields, result['approval'])
        self.run.assert_not_called()

    def test_changed_native_plan_blocks_apply(self):
        result = team_switch.preview(*self.fields)
        self.plan['costs'] = ['extra cost']
        with self.assertRaises(localrig.Notice):
            team_switch.apply(*self.fields, result['approval'])
        self.run.assert_not_called()

    def test_managed_rig_blocked(self):
        self.row['rigName'] = 'team-master'
        with self.assertRaises(localrig.Notice):
            team_switch.preview(*self.fields)
        self.rig.assert_not_called()

    def test_unknown_target_model_and_effort_blocked(self):
        self.target['modelObservation'] = None
        with self.assertRaises(localrig.Notice):
            team_switch.preview(*self.fields)
        with self.assertRaises(localrig.Notice):
            team_switch.preview('dev@manual', 'agy-plain', 'gemini', 'high', 'test')
        self.rig.assert_not_called()

    def test_missing_binary_blocks(self):
        with patch('shutil.which', return_value=None):
            with self.assertRaises(localrig.Notice):
                team_switch.preview(*self.fields)
        self.rig.assert_not_called()


if __name__ == '__main__':
    unittest.main()
