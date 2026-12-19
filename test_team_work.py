import unittest
import tempfile
from pathlib import Path

import team_work as work
import test_team_workspace as fixture
from localrig import Notice


class Changes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = fixture.repository(Path(temp.name).resolve()/'repo')
        for name in ('one.py','two.py'):
            (self.root/name).write_text('n = 1\n')
        fixture.git(self.root,'add','.')
        fixture.git(self.root,'commit','-qm','test')
        self.ctx = work.context(self.root,'Edit one.py and two.py',build=True)
        self.base = work.digest(self.root)
        self.edits = [dict(path=k,before='1',after='2') for k in ('one.py','two.py')]

    def apply(self,edits):
        work.apply(self.root,'test',self.ctx,dict(summary='refactor',edits=edits),self.base)

    def test_multiple_changes_and_deletion_review(self):
        self.apply(self.edits+[dict(path='nested/new.py',create='value = True\n')])
        self.assertEqual((self.root/'one.py').read_text(),'n = 2\n')
        self.assertEqual((self.root/'two.py').read_text(),'n = 2\n')
        (self.root/'two.py').unlink()
        names,diff = work.changes(self.root)
        self.assertEqual(set(names),{'one.py','two.py','nested/new.py'})
        self.assertIn('deleted file',diff)
        self.assertIn('value = True',diff)

    def test_rejection_does_not_leave_partial_edits(self):
        for name in ('../bad.py','.git/config','secret.py','AGENTS.md','one.py'):
            with self.assertRaises(Notice):
                self.apply(self.edits+[dict(path=name,create='test')])
            self.assertEqual(work.digest(self.root),self.base)
        with self.assertRaises(Exception):
            self.apply(self.edits+[dict(path='one.py',before='2',after='2 ')])
        self.assertEqual(work.digest(self.root),self.base)

    def test_stale_work_is_preserved(self):
        (self.root/'two.py').write_text('manual edit')
        with self.assertRaises(Notice):
            self.apply(self.edits)
        self.assertEqual((self.root/'two.py').read_text(),'manual edit')

    def test_large_text_review_and_secret_rejection(self):
        (self.root/'new.js').write_text('let x;\n'*6000)
        self.assertGreater(len(work.changes(self.root)[1]),32000)
        (self.root/'new.js').write_text('ghp_'+'x'*25)
        with self.assertRaises(Notice):
            work.changes(self.root)
