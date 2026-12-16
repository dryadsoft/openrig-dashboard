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
