import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import fleet_codex as fleet
import management
import seat_updates as updates
import versions
from test_management import seat


def live(name, pid=12, **changes):
    row = dict(seat(name,pid),rigId='rig',sessionStartedAt='start',agentActivity={'state':'unknown'})
    row.update(changes)
    return row


class Updates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def mock(name, **kwargs):
            obj = patch(name, **kwargs)
            self.addCleanup(obj.stop)
            return obj.start()

        mock('versions.ROOT',new=root/'versions')
        mock('seat_updates.TEAMS',new=root)
        (root/'enabled').touch()
        owner = root/'rigs/team-master/owner.json'
        owner.parent.mkdir(parents=True)
        owner.write_text('{}')
        (root/'master').mkdir()
        self.db = sqlite3.connect(root/'master/tasks.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE tasks(data TEXT)')
        self.status = mock('versions.status',return_value={'active':'2'})
        self.verify = mock('versions.verify_staged')
        mock('runtime_compat.launch_version')
        mock('fleet_codex.require_pin',return_value='2')
        mock('fleet_codex.actual',side_effect=lambda r:'1' if r['identityVerdict']['evidence']['observedPid']==12 else '2')
        mock('localrig.local_only')
        mock('localrig.rig',return_value=dict(total=0,origin='launched',nativeInput=dict(unresolved=[]),
                                              typingGuard=dict(heldCount=0,pending=False)))
        self.tile = mock('recovery.idle_tile',return_value=())
        self.run = mock('fleet_codex.output',return_value='{"ok":true}')
        self.operator = 'operator-agent@kernel'
        self.master = 'orch-master@team-master'
        self.busy = live(self.operator,terminalActive=True)
        self.rows = mock('fleet_codex.rows',return_value=[self.busy])

    def apply(self):
        return fleet.migrate(self.run,Mock(),Mock(),expected='2')

    def test_independent_master_then_idle_operator(self):
        master = live(self.master)
        first = [master,self.busy]
        self.rows.side_effect = [first,first,[live(self.master,13),self.busy]]
        self.assertIn('유휴 시 재시도',self.apply()[0])
        self.assertIn(self.master,self.run.call_args.args)
        self.assertEqual(list(updates.load()['pending']),[self.operator])
        self.rows.side_effect = None
        updates.retry()
        self.assertEqual(self.run.call_count,2)
        idle = [live(self.operator)]
        self.rows.side_effect = [idle,idle,[live(self.operator,13)]]
        updates.retry()
        updates.retry()
        self.assertEqual(self.run.call_count,4)
        self.verify.assert_called_once()
        self.assertIn('--keep-conversation',self.run.call_args.args)
        self.assertFalse(updates.load()['pending'])
        self.assertNotIn('token',(updates.directory()/'state.json').read_text())
        self.assertIn('대화·버전 확인',updates.lines()[1])

    def test_changed_process_or_conversation(self):
        for row in (live(self.operator,14), live(self.operator,resumeToken='new'),
                    live(self.operator,sessionStartedAt='later'),live(self.operator,rigId='new')):
            self.rows.return_value = [self.busy]
            self.apply()
            self.rows.return_value = [row]
            updates.retry()
            self.assertFalse(updates.load()['pending'])
        self.run.assert_not_called()

    def test_cancel_expire_change_target(self):
        updates.retry()
        self.rows.assert_not_called()
        self.apply()
        updates.cancel_pending()
        updates.retry()
        self.assertFalse(updates.load()['pending'])
        self.apply()
        with patch('seat_updates.time.time',return_value=10**11):
            updates.retry()
        self.assertFalse(updates.load()['pending'])
        self.apply()
        self.status.return_value = {'active':'3'}
        updates.retry()
        self.assertFalse(updates.load()['pending'])
        self.run.assert_not_called()

    def test_connected_or_busy_again(self):
        self.apply()
        idle = [live(self.operator)]
        self.rows.return_value = idle
        self.tile.side_effect = updates.localrig.Notice('attached')
        updates.retry()
        self.run.assert_not_called()
        self.tile.side_effect = None
        self.rows.side_effect = [idle,[self.busy]]
        updates.retry()
        self.assertIn('--plan',self.run.call_args.args)
        self.assertIn(self.operator,updates.load()['pending'])

    def test_incomplete_master_task(self):
        self.db.execute('INSERT INTO tasks VALUES(?)',(json.dumps({'state':'evaluation'}),))
        self.db.commit()
        self.rows.return_value = [live(self.master)]
        self.assertIn('미완료 작업',self.apply()[0])
        self.run.assert_not_called()
        self.assertIn(self.master,updates.load()['pending'])

    def test_uncertain_restart_never_repeats(self):
        self.apply()
        self.rows.return_value = [live(self.operator,13,resumeToken='different')]
        self.rows.side_effect = iter([ [live(self.operator)] ]*2+[self.rows.return_value]*16)
        with patch('fleet_codex.time.sleep'):
            updates.retry()
            updates.retry()
        self.assertEqual(self.run.call_count,2)
        self.assertFalse(updates.load()['pending'])
        self.assertIn('결과 확인 필요',updates.lines()[1])

    def test_menu_and_disabled_service(self):
        self.apply()
        keys = dict(management.menu(('2.0.0','2.0.0',None,True),management.Report([],[]),'','codex_seats'))
        self.assertIn('update_history',keys)
        self.assertIn('cancel_updates',keys)
        (updates.TEAMS/'enabled').unlink()
        self.apply()
        self.assertFalse(updates.load()['pending'])

    def test_manager_retries_one_per_cycle(self):
        from team_manager import Manager
        self.rows.return_value = [self.busy, live(self.master,terminalActive=True)]
        self.apply()
        idle = [live(self.operator),live(self.master)]
        self.rows.side_effect = [idle,idle,[live(self.operator,13),live(self.master)]]
        manager = Manager(Mock(root=updates.TEAMS),rig=Mock(unattended=False))
        with patch.object(manager,'tick'):
            manager.service(once=True)
        self.assertEqual(self.run.call_count,2)
        self.assertEqual(list(updates.load()['pending']),[self.master])

    def test_rejected_runtime_or_plan(self):
        self.apply()
        with patch('runtime_compat.launch_version',side_effect=ValueError('blocked')):
            updates.retry()
        self.assertFalse(updates.load()['pending'])
        self.run.assert_not_called()
        self.rows.return_value = [live(self.operator)]
        self.run.side_effect = RuntimeError('settings_drift private token')
        self.apply()
        self.assertFalse(updates.load()['pending'])
        self.assertIn('settings_drift',updates.lines()[1])
        self.assertNotIn('private',updates.lines()[1])
