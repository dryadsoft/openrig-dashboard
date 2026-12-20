"""Run against a disposable local plugin and a mock Herdr registry."""
from contextlib import ExitStack, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import install
import localrig
from release_files import FILES


class LocalInstallTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.cfg = home/'.config/openrig-dashboard'
        self.cfg.mkdir(parents=True)
        self.dest = home/'.local/share/openrig-dashboard'
        self.dest.mkdir(parents=True)
        self.conf = home/'config.toml'
        self.conf.write_text('command = "local.openrig.open"\n')
        self.old = self.dest/'herdr-plugin.toml'
        self.old.write_text('id = "local.openrig"\nversion = "2.0.0"\n')
        (self.dest/'team_manager.py').touch()
        (self.dest/'skills/pj').mkdir(parents=True)
        (self.dest/'skills/pj/SKILL.md').touch()
        (self.cfg/'paths').write_text('/old/path')
        self.history = home/'.local/state/openrig-dashboard/teams'
        self.history.mkdir(parents=True)
        (self.history/'ledger.db').write_bytes(b'untouched')
        stack.enter_context(patch.object(Path, 'home', return_value=home))
        stack.enter_context(patch.object(localrig, 'CONFIG', self.cfg))
        stack.enter_context(patch.object(localrig, 'fleet', return_value={}))
        stack.enter_context(patch.object(install.subprocess, 'run'))
        stack.enter_context(redirect_stdout(io.StringIO()))
        self.cli = stack.enter_context(patch.object(install, 'cli'))
        self.status = f'status: running\nsocket: {home}/server.sock\n'
        self.cli.return_value = self.status

    def test_upgrade_replaces_only_plugin_files_and_preserves_shortcut(self):
        original = self.conf.read_text()
        install.main()
        self.assertEqual({p.name for p in self.dest.iterdir()}, set(FILES))
        self.assertFalse(any(name.startswith(('team_', 'test_team_')) for name in FILES))
        self.assertFalse({'pj_link.py', 'login_entry.py', 'runtime_compat.py'} & set(FILES))
        self.assertFalse((self.dest/'skills').exists())
        backup, = self.cfg.glob('backup-*')
        self.assertTrue((backup/'plugin/skills/pj/SKILL.md').exists())
        self.assertEqual(self.conf.read_text(), original)
        self.assertEqual((self.history/'ledger.db').read_bytes(), b'untouched')

    def test_failed_validation_restores_old_directory_and_settings(self):
        self.conf.write_text('# original\n')
        self.cli.side_effect = [self.status, '', RuntimeError('invalid config'), '', '']
        with self.assertRaisesRegex(RuntimeError, 'invalid config'):
            install.main()
        self.assertIn('2.0.0', self.old.read_text())
        self.assertTrue((self.dest/'team_manager.py').exists())
        self.assertFalse((self.dest/'dashboard.py').exists())
        self.assertEqual(self.conf.read_text(), '# original\n')
        self.assertEqual((self.cfg/'paths').read_text(), '/old/path')
        self.assertEqual((self.history/'ledger.db').read_bytes(), b'untouched')

    def test_unrelated_directory_is_not_replaced(self):
        self.old.write_text('id = "different"')
        with self.assertRaises(SystemExit):
            install.main()
        self.assertEqual(self.old.read_text(), 'id = "different"')
        self.assertEqual(self.cli.call_count, 1)
