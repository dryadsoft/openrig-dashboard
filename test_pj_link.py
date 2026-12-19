import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import pj_link as link
import projects
import team_manager as tm


class LinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home/'.local/state/openrig-dashboard/teams'
        self.master = self.root/'master'
        self.master.mkdir(parents=True)
        self.owner = self.root/'rigs/team-master/owner.json'
        self.owner.parent.mkdir(parents=True)
        self.owner.write_text(json.dumps(dict(unattended=True,roles=['master'],cwd=str(self.master))))
        (self.root/'enabled').touch()
        self.skill = self.master/'.agents'/link.SKILL
        self.hooks = self.master/'.codex/hooks.json'
        self.entry = self.master/link.ENTRY
        for mock in (patch.object(link,'ROOT',self.root),patch.dict(os.environ,OPENRIG_SESSION_NAME='')):
            mock.start()
            self.addCleanup(mock.stop)

    def sync(self, data=b'first', **kwargs):
        return link.synchronize(self.master,data,write=True,**kwargs)

    def test_preserve_other_hooks_and_idempotent_updates(self):
        self.hooks.parent.mkdir()
        other = dict(hooks=[dict(type='command',command='echo hello')])
        original = dict(hooks=dict(UserPromptSubmit=[other],Stop=[other]))
        self.hooks.write_text(json.dumps(original))
        self.sync()
        hooks = json.loads(self.hooks.read_text())['hooks']
        self.assertEqual(hooks['Stop'],[other])
        self.assertEqual(hooks['UserPromptSubmit'][0],other)
        self.assertEqual(len(hooks['UserPromptSubmit']),2)
        self.assertEqual(len(list(self.hooks.parent.glob('hooks.json.backup-*'))),1)
        stamp = self.hooks.stat().st_mtime_ns
        self.assertFalse(self.sync())
        self.sync(b'second')
        self.assertEqual(self.skill.read_bytes(),b'second')
        self.assertEqual(self.hooks.stat().st_mtime_ns,stamp)
        self.entry.unlink()
        self.sync(b'second')
        self.assertTrue(self.entry.is_file())

    def test_user_changes_block_replacement(self):
        self.sync()
        self.skill.write_text('personal')
        with self.assertRaisesRegex(ValueError,'사용자 파일'):
            self.sync(b'second',repair=True)
        self.assertEqual(self.skill.read_text(),'personal')
        self.skill.write_bytes(b'first')
        self.hooks.write_text(self.hooks.read_text().replace('hook"', 'hook extra"'))
        with self.assertRaisesRegex(ValueError,'중복'):
            self.sync(b'second',repair=True)
        self.assertEqual(self.skill.read_bytes(),b'first')

    def test_observed_command_bound_to_link_files(self):
        with patch.object(link,'official_skill',return_value=b'one'):
            link.inspect_link(write=True)
            self.assertIn(link.TRUST,link.inspect_link())
            link.mark_used(self.master)
            self.assertIn('최근 명령',link.inspect_link()[-1])
        with patch.object(link,'official_skill',return_value=b'two'):
            link.inspect_link(write=True)
            self.assertIn(link.TRUST,link.inspect_link())

    def test_removed_hook_needs_explicit_repair(self):
        self.sync()
        self.hooks.write_text('{}')
        with self.assertRaisesRegex(ValueError,'연결 복구'):
            self.sync()
        self.assertEqual(self.hooks.read_text(),'{}')
        self.sync(repair=True)
        self.assertIn('UserPromptSubmit',self.hooks.read_text())

    def test_symlink_and_malformed_file(self):
        self.hooks.parent.mkdir()
        self.hooks.write_text('not json')
        with self.assertRaises(projects.Notice):
            self.sync()
        self.assertFalse(self.skill.exists())
        self.hooks.unlink()
        self.hooks.symlink_to(self.home/'unknown')
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse((self.home/'unknown').exists())

    def test_rollback(self):
        write = projects._write
        def fail(path,data,expected):
            if path==self.hooks:
                raise OSError('blocked')
            write(path,data,expected)
        with patch.object(projects,'_write',side_effect=fail),self.assertRaises(OSError):
            self.sync()
        self.assertFalse(self.entry.exists())
        self.assertFalse(self.skill.exists())

    def test_bootstrap_service_and_status(self):
        ledger = tm.Ledger(self.root)
        self.addCleanup(ledger.db.close)
        rig = Mock(unattended=True)
        rig.status.return_value='ready'
        manager = tm.Manager(ledger,rig)
        (self.root/'enabled').unlink()
        with patch.object(tm,'ROOT',self.root),patch.object(link,'official_skill',return_value=b'one'):
            manager.bootstrap(preview=True)
            self.assertFalse(self.skill.exists())
            rig.start.side_effect = lambda name:self.assertTrue(self.skill.exists())
            manager.bootstrap(preview=False)
            self.assertIn('최신',link.inspect_link()[0])
            self.skill.unlink()
            self.assertIn('필요',link.inspect_link()[0])
            self.assertFalse(self.skill.exists())
            with patch.object(manager,'tick') as tick,patch('versions.lock'):
                manager.service(once=True)
                tick.assert_called_once()
            self.assertEqual(self.skill.read_bytes(),b'one')

    def test_non_master_and_disabled_are_untouched(self):
        with patch.object(link,'official_skill') as source:
            with patch.dict(os.environ,OPENRIG_SESSION_NAME=tm.MASTER_SEAT):
                link.auto_connect()
            (self.root/'enabled').unlink()
            link.auto_connect()
            self.owner.write_text('{}')
            link.auto_connect(creating=True)
            source.assert_not_called()
        self.assertFalse(self.skill.exists())

    def test_launcher_follows_verified_checkout(self):
        registry = self.home/'.config/herdr/plugins.json'
        def checkout(rev):
            root = registry.parent/'plugins/github-installations'/rev/'checkout'
            (root/'skills/pj').mkdir(parents=True)
            (root/link.SKILL).write_text(rev)
            for name in ['mac_idle.py','mac_recovery.py','linux_host.py','linux_idle.py','herdr-plugin.toml']:
                (root/name).touch()
            (root/'service_entry.py').write_bytes(Path(link.service_entry.__file__).read_bytes())
            (root/'team_pj.py').write_text('def run_hook(): print('+repr(rev)+')')
            def git(*args):
                return subprocess.check_output(['/usr/bin/git','-C',str(root),*args],text=True).strip()
            git('init','-q')
            git('add','.')
            git('-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false','-c','user.name=test',
                '-c','user.email=test@example.org','commit','-qm','fixture')
            oid = git('rev-parse','HEAD')
            (root/'.git/HEAD').write_text(oid+'\n')
            source = dict(kind='github',owner='dryadsoft',repo='openrig-dashboard',
                          managed_path=str(root),resolved_commit=oid)
            registry.write_text(json.dumps([dict(plugin_id='local.openrig',enabled=True,plugin_root=str(root),
                                                 manifest_path=str(root/'herdr-plugin.toml'),source=source)]))
            return root
        with patch.dict(os.environ,HOME=str(self.home)):
            for rev in ('one','two'):
                root = checkout(rev)
                with patch.object(link,'PLUGIN',root):
                    link.inspect_link(write=True)
                self.assertEqual(self.skill.read_text(),rev)
                cmd=json.loads(self.hooks.read_text())['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
                self.assertEqual(subprocess.check_output(['/bin/sh','-c',cmd],text=True).strip(),rev)
            (root/'team_pj.py').write_text('def run_hook(): print("tampered")')
            result=subprocess.run(['/bin/sh','-c',cmd],capture_output=True)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(result.stdout)
