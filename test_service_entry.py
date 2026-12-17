import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import service_entry as entry
import service_setup as setup


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.registry = self.home/'.config/herdr/plugins.json'
        self.config = self.home/'.config/openrig-dashboard'
        self.config.mkdir(parents=True)
        self.root = self.checkout('first')

    def checkout(self, version):
        root = self.registry.parent/'plugins/github-installations'/version/'checkout'
        root.mkdir(parents=True)
        for filename in ['mac_recovery.py','mac_idle.py','linux_idle.py','linux_host.py','herdr-plugin.toml']:
            (root/filename).write_text('# '+version)
        (root/'service_entry.py').write_bytes(Path(entry.__file__).read_bytes())
        def git(*args):
            return subprocess.check_output(['/usr/bin/git','-C',str(root),*args],text=True).strip()
        git('init','-q')
        git('add','.')
        git('-c','core.hooksPath=/dev/null','-c','user.name=test','-c','user.email=test@example.invalid',
            '-c','commit.gpgsign=false','commit','-qm','fixture')
        commit = git('rev-parse','HEAD')
        (root/'.git/HEAD').write_text(commit+'\n')
        self.plugin = dict(plugin_id='local.openrig', enabled=True,plugin_root=str(root),
                           manifest_path=str(root/'herdr-plugin.toml'),
                           source=dict(kind='github',owner='dryadsoft',repo='openrig-dashboard',
                                       resolved_commit=commit,managed_path=str(root)))
        self.registry.write_text(json.dumps([self.plugin]))
        return root

    def test_new_checkout_is_picked_up_without_relinking(self):
        self.assertEqual(entry.active_root(self.home), self.root)
        new = self.checkout('second')
        self.assertEqual(entry.active_root(self.home), new)
        (new/'linux_idle.py').write_text('# local modification')
        with self.assertRaisesRegex(RuntimeError,'differs'):
            entry.active_root(self.home)

    def test_disabled_or_untrusted_source_is_not_run(self):
        for change in (dict(enabled=False),dict(source=dict(self.plugin['source'],owner='other'))):
            self.registry.write_text(json.dumps([dict(self.plugin,**change)]))
            with self.assertRaises(RuntimeError):
                entry.active_root(self.home)

    def test_migration_and_rollback_leave_state_untouched(self):
        for platform in ('linux','darwin'):
            lock, targets = setup.targets(self.home,platform)
            lock.parent.mkdir(parents=True)
            lock.touch()
            state = lock.parent/'seat.json'
            state.write_text('untouched')
            for path in targets:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('prior')
            with patch.object(setup,'__file__',str(self.root/'service_setup.py')):
                with patch('builtins.print') as log:
                    setup.migrate(self.home,platform,apply=True)
                    backup = log.call_args.args[1]
                for path in targets:
                    self.assertEqual(path.read_bytes(),Path(entry.__file__).read_bytes())
                setup.migrate(self.home,platform,rollback=backup)
                self.assertEqual([p.read_text() for p in targets],['prior','prior'])
                self.assertEqual(state.read_text(),'untouched')
