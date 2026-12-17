import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import projects


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        for mock in (patch.object(projects.policy, 'CONFIG', base / 'dashboard'),
                     patch.dict(os.environ, XDG_CONFIG_HOME=str(base / 'xdg')),
                     patch.object(projects.shutil, 'which', return_value=None)):
            mock.start()
            self.addCleanup(mock.stop)
        catalog = projects.Catalog()
        self.local = catalog.local_path
        self.pj = catalog.pj_path

    def put(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def test_standalone(self):
        c = projects.Catalog()
        self.assertFalse(c.shared)
        self.assertFalse(self.local.exists())
        row = dict(path='/example', label='Example', group='Work', order=0)
        c.commit([row], 'blue', '/example')
        self.assertEqual((c.entries, c.color, c.selected), ([row], 'blue', '/example'))
        self.assertFalse(self.pj.exists())

    def test_share_merge_and_external_removal(self):
        self.put(self.local, dict(selected='/old', extra=['/old'], setting=2))
        row = dict(path='/pj', label='pj', future=True)
        self.put(self.pj, dict(version=1, roots=[row], other=True))
        recent = self.pj.with_name('recent.json')
        self.put(recent, ['/old'])
        pj_before = self.pj.read_bytes()
        c = projects.Catalog()
        self.assertEqual(c.recent, ['/old'])
        c.commit(c.entries, c.color, '/pj')
        self.assertEqual(self.pj.read_bytes(), pj_before)
        c.commit(c.entries, 'green', '/old')
        saved = json.loads(self.pj.read_text())
        self.assertEqual(saved['projects'][0], row)
        self.assertTrue(saved['other'])
        self.assertTrue(list(self.pj.parent.glob('config.json.backup-*')))
        self.assertEqual(json.loads(self.local.read_text())['setting'], 2)
        self.assertEqual(json.loads(recent.read_text()), ['/old'])
        saved['projects'].pop()
        self.put(self.pj, saved)
        self.assertEqual(projects.load(), (None, ['/pj']))

    def test_pj_installed_without_config(self):
        with patch.object(projects.shutil, 'which', return_value='/bin/pj'):
            c = projects.Catalog()
            self.assertTrue(c.shared)
            c.commit([dict(path='/test', label='Test')], 'yellow', None)
            self.assertTrue(self.pj.is_file())

    def test_conflict_and_corrupt(self):
        c = projects.Catalog()
        self.put(self.pj, dict(version=2, projects=[]))
        with self.assertRaises(projects.Notice):
            c.commit([], 'blue', None)
        self.put(self.pj, dict(version=2, projects=[dict(path='bad', label='Bad')]))
        with self.assertRaises(projects.Notice):
            projects.Catalog()
