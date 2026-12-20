import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import fleet_codex as fleet
import management
import seat_updates as updates
import versions
from test_management import seat


class Updates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(versions, 'ROOT', Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        self.row = dict(seat(), rigId='rig', sessionStartedAt='start')
        self.run = Mock(return_value='{"ok":true}')

    def apply(self, rows):
        with patch.object(fleet, 'rows', side_effect=rows), \
                patch.object(fleet, 'require_pin', return_value='2'), \
                patch.object(fleet, 'actual', return_value='1'):
            return fleet.migrate(self.run, Mock(), Mock(), expected='2')

    def test_old_retry_is_inert_and_old_receipts_are_readable(self):
        path = updates.directory()/'state.json'
        path.parent.mkdir()
        old = {'events': [dict(at=1,seat='previous',target='1',reason='보류')],
               'pending': {'previous': {'target':'1','reason':'보류','expires':10**12}}}
        path.write_text(json.dumps(old))
        self.assertIn('previous', updates.lines()[0])
        self.assertEqual(json.loads(path.read_text()), old)
        menu = dict(management.menu(('2.0.0','2.0.0',None,True),
                                    management.Report([],[]), '', 'codex_seats'))
        self.assertEqual(set(menu), {'update_history', 'back'})
        self.assertIn('보류', self.apply([[dict(self.row, terminalActive=True)]])[0])
        self.run.assert_not_called()
        state = updates.load()
        self.assertEqual(set(state), {'events'})
        self.assertEqual(state['events'][0], old['events'][0])
        self.assertIn('작업 또는 입력·승인 대기', updates.lines()[0])

    def test_identity_change_holds_after_plan(self):
        for changes in (dict(resumeToken='different'), dict(rigId='new'), dict(sessionStartedAt='later')):
            self.run.reset_mock()
            result = self.apply([[self.row], [dict(self.row, **changes)]])
            self.assertIn('변경 감지', result[0])
            self.assertEqual(self.run.call_count, 1)
            self.assertIn('--plan', self.run.call_args.args)

    def test_failed_plan_records_only_category(self):
        self.run.side_effect = RuntimeError('settings_drift private token')
        self.apply([[self.row]])
        self.assertIn('settings_drift', updates.lines()[0])
        self.assertNotIn('private', updates.lines()[0])
