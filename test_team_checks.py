from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import team_checks
from localrig import Notice
from test_team_workspace import repository


class Checks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = repository(Path(temp.name).resolve()/'demo')
        if not (sys.platform=='darwin' or Path('/usr/bin/bwrap').is_file()):
            self.skipTest('requires local sandbox')

    def test_boundaries_and_real_test(self):
        private = self.root.parent/'private'
        private.write_text('not in worktree')
        (self.root/'test_demo.py').write_text(f"""import unittest, socket
class Case(unittest.TestCase):
    def test_one(self):
        with self.assertRaises(OSError):
            open({str(private)!r}).close()
        with self.assertRaises(OSError):
            open({str(private)!r},'w').close()
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', 9),timeout=1)
""")
        self.assertIn('1 tests',team_checks.run(self.root,'unittest'))
        self.assertEqual(private.read_text(),'not in worktree')

    def test_zero_and_failed_tests_are_not_proof(self):
        with self.assertRaises(Notice):
            team_checks.run(self.root,'unittest')
        (self.root/'test_fail.py').write_text('raise AssertionError("failed")')
        with self.assertRaises(Notice):
            team_checks.run(self.root,'unittest')

    @unittest.skipUnless(shutil.which('node') and shutil.which('npm'),'requires Node and npm')
    def test_npm_build_and_tests(self):
        (self.root/'package.json').write_text('{"scripts":{"test":"node --test","build":"node --check app.test.js"}}')
        (self.root/'app.test.js').write_text("require('node:test')('one',()=>{})")
        for name in ('node --test','npm test','build'):
            self.assertIn('exit 0',team_checks.run(self.root,name))

    def test_refuse_other_commands(self):
        with self.assertRaises(Notice):
            team_checks.run(self.root,'echo unexpected')
