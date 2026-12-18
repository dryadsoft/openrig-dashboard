import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import team_workspace as workspace


def git(cwd, *args):
    return subprocess.check_output(['git', '-C', str(cwd), *args],
                                   stderr=subprocess.PIPE).decode().strip()


def repository(path):
    path.mkdir()
    git(path, 'init')
    git(path, 'config', 'user.email', 'test@example.invalid')
    git(path, 'config', 'user.name', 'Test')
    (path / 'tracked').write_text('base\n')
    git(path, 'add', 'tracked')
    git(path, 'commit', '-m', 'baseline')
    return path


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.project = repository(self.home / 'project')
        self.root = self.home / 'tasks'

    def test_isolation_and_idempotent_reuse(self):
        original_head = git(self.project, 'rev-parse', 'HEAD')
        (self.project / 'tracked').write_text('local work')
        first = workspace.prepare(self.root, 'a', self.project)
        second = workspace.prepare(self.root, 'b', self.project)
        self.assertEqual((first / 'tracked').read_text(), 'base\n')
        (first / 'tracked').write_text('team a')
        self.assertEqual((self.project / 'tracked').read_text(), 'local work')
        self.assertEqual((second / 'tracked').read_text(), 'base\n')
        self.assertEqual(git(self.project, 'rev-parse', 'HEAD'), original_head)
        self.assertEqual(workspace.prepare(self.root, 'a', self.project), first)
        self.assertEqual(workspace.verify_owner(self.root, 'b'), second)

    def test_wrong_project_and_branch_rejected(self):
        first = workspace.prepare(self.root, 'a', self.project)
        other = repository(self.home / 'other')
        with self.assertRaises(workspace.WorkspaceError):
            workspace.prepare(self.root, 'a', other)
        git(first, 'checkout', '--detach')
        with self.assertRaises(workspace.WorkspaceError):
            workspace.verify_owner(self.root, 'a')

    def test_unowned_path_not_reused(self):
        self.root.mkdir()
        (self.root / 'a').mkdir()
        with self.assertRaises(workspace.WorkspaceError):
            workspace.prepare(self.root, 'a', self.project)
        with self.assertRaises(workspace.WorkspaceError):
            workspace.prepare(self.root, '../outside', self.project)

    def test_digest_includes_index_worktree_and_untracked_content(self):
        first = workspace.prepare(self.root, 'a', self.project)
        initial = workspace.digest(first)
        (first / 'new').write_text('one')
        created = workspace.digest(first)
        self.assertNotEqual(created, initial)
        (first / 'new').write_text('two')
        modified = workspace.digest(first)
        self.assertNotEqual(modified, created)
        git(first, 'add', 'new')
        staged = workspace.digest(first)
        self.assertNotEqual(staged, modified)
        (first / 'tracked').unlink()
        deleted = workspace.digest(first)
        self.assertNotEqual(deleted, staged)
        self.assertEqual(deleted, workspace.digest(first))

    def test_digest_includes_symlink_target_and_mode(self):
        first = workspace.prepare(self.root, 'a', self.project)
        before = workspace.digest(first)
        (first / 'tracked').chmod(0o755)
        executable = workspace.digest(first)
        self.assertNotEqual(before, executable)
        (first / 'link').symlink_to('tracked')
        link = workspace.digest(first)
        (first / 'link').unlink()
        (first / 'link').symlink_to('missing')
        self.assertNotEqual(link, workspace.digest(first))

    def test_submodule_baseline_and_dirty_content_isolation(self):
        remote = repository(self.home / 'submodule')
        git(self.project, '-c', 'protocol.file.allow=always', 'submodule',
            'add', str(remote), 'module')
        git(self.project, 'commit', '-am', 'add module')
        base = git(self.project / 'module', 'rev-parse', 'HEAD')
        (self.project / 'module' / 'tracked').write_text('local module work')
        first = workspace.prepare(self.root, 'a', self.project)
        second = workspace.prepare(self.root, 'b', self.project)
        self.assertEqual(git(first / 'module', 'rev-parse', 'HEAD'), base)
        self.assertNotEqual(git(first / 'module', 'rev-parse', '--git-common-dir'),
                            git(self.project / 'module', 'rev-parse', '--git-common-dir'))
        original_digest = workspace.digest(first)
        (first / 'module' / 'new').write_text('team a')
        self.assertNotEqual(workspace.digest(first), original_digest)
        self.assertFalse((second / 'module' / 'new').exists())
        self.assertEqual((self.project / 'module' / 'tracked').read_text(), 'local module work')
        self.assertEqual((second / 'module' / 'tracked').read_text(), 'base\n')


if __name__ == '__main__':
    unittest.main()
