from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import localrig
import project_hook
import project_link as link


class LinkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lead = Path(temp.name).resolve()
        self.key = ('demo', 'orch.lead')
        self.row = dict(rigId='rig1', nodeId='node1', rigName='demo', logicalId='orch.lead',
                        runtime='codex', canonicalSessionName='orch-lead@demo', cwd=str(self.lead),
                        codexConfigProfile='seat-profile', sessionStartedAt='2020-01-01T12:00:00Z',
                        sessionStatus='running')
        self.rows = {self.key: self.row}
        for mock in (patch.object(localrig, 'local_only'), patch.object(localrig, 'load_roles', return_value={}),
                     patch.object(link.recovery, 'roster', return_value=self.rows),
                     patch.object(link.shutil, 'which', return_value='/usr/bin/codex')):
            mock.start()
            self.addCleanup(mock.stop)
        self.target = link.resolve(self.key, self.row)

    def test_target_is_selected_team_and_profile(self):
        self.assertEqual(self.target.profile, 'seat-profile')
        self.assertEqual(self.target.lead, self.lead)
        leaders = {self.key, ('studio','studio.lead')}
        self.assertEqual(link.lead_key(('demo','build'), leaders), self.key)
        leaders.add(('demo','director'))
        self.assertEqual(link.lead_key(self.key, leaders), self.key)
        for selected in [('demo','build'), ('other','qa')]:
            with self.assertRaises(localrig.Notice):
                link.lead_key(selected, leaders)

    def test_remote_rejected_before_reading_seats_or_hooks(self):
        with patch.object(localrig, 'local_only', side_effect=localrig.Notice('remote')), \
                patch.object(link.recovery, 'roster') as read, patch.object(project_hook, 'inspect') as inspect:
            with self.assertRaisesRegex(localrig.Notice,'remote'):
                link.Connection().inspect(self.key,self.row)
            read.assert_not_called()
            inspect.assert_not_called()

    def test_changed_target_unsupported_runtime_or_shared_folder(self):
        for change in (dict(rigId='new'),dict(canonicalSessionName='other@demo'),
                       dict(codexConfigProfile='../other'),dict(cwd=str(Path.home())),
                       dict(nodeKind='infrastructure'),dict(runtime='agy-plain')):
            self.rows[self.key] = dict(self.row, **change)
            with self.subTest(change=change), self.assertRaises(localrig.Notice):
                link.resolve(self.key, self.row)
        self.rows[self.key] = self.row
        self.rows['other','build'] = dict(self.row, logicalId='build', rigName='other')
        with self.assertRaisesRegex(localrig.Notice, '같은 폴더'):
            link.resolve(self.key, self.row)

    def test_missing_and_conflict_do_not_probe_codex(self):
        with patch.object(link.project_inventory,'status') as probe:
            connection = link.Connection()
            self.assertEqual(connection.inspect(self.key,self.row)[2], 'missing')
            (self.lead/'.codex').mkdir()
            (self.lead/'.codex/hooks.json').write_text('{')
            self.assertEqual(connection.inspect(self.key,self.row)[2], 'conflict')
            probe.assert_not_called()

    def test_trust_before_and_after_session_restart_and_refresh(self):
        hook = project_hook.install(self.lead,self.target.seat)
        conn = link.Connection()
        with patch.object(link.project_inventory,'status',return_value='trusted') as probe:
            self.assertEqual(conn.state(self.target,hook), 'restart')
            self.assertEqual(conn.state(self.target,hook), 'restart')
            self.assertEqual(probe.call_count,1)
            self.assertEqual(probe.call_args.args[2],'seat-profile')
            with patch.object(link.time,'monotonic',return_value=10**12):
                self.assertEqual(conn.state(self.target,hook),'restart')
                self.assertEqual(probe.call_count,2)
            active = replace(self.target,started='2090-01-01T00:00:00Z')
            self.assertEqual(conn.state(active,hook),'trusted')
            self.assertEqual(conn.state(replace(active,session='exited'),hook),'offline')
            probe.return_value='pending'
            self.assertEqual(conn.state(active,hook,force=True),'pending')
            probe.return_value='disabled'
            self.assertEqual(conn.state(active,hook,force=True),'disabled')

    def test_project_changed_while_confirming(self):
        with patch.object(link.lead_project,'current',return_value={'status':'selected','path':'/other'}):
            with self.assertRaises(localrig.Notice):
                link.check_project('/first')
