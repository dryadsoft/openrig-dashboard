import curses as c
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dashboard as d
import localrig
import projects


class Picker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for ctx in (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root)),
                    patch.object(localrig, 'CONFIG', self.root/'local'),
                    patch.object(projects.shutil, 'which', return_value=None)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.paths = []
        for name in ['한글 앱', 'beta', 'gamma']:
            folder = self.root/name
            folder.mkdir()
            self.paths.append(str(folder))
        projects.save(None, self.paths)

    def pick(self, *keys, width=42):
        win = Mock()
        win.getmaxyx.return_value = (14, width)
        win.get_wch.side_effect = keys
        with patch.object(d, 'put') as draw:
            result = d.pick_project(win, projects.load()[0])
        self.lines = [call.args[3] for call in draw.call_args_list]
        win.timeout.assert_called_with(250)
        return result

    def test_connection_prompt_only_follows_explicit_selection(self):
        win = Mock()
        win.getmaxyx.return_value = (16, 96)
        projects.save(self.paths[0], self.paths)
        with patch.object(d, 'put'):
            for key, result in [('\x1b', (self.paths[0], False)), ('\n', (self.paths[0], True)),
                                ('\x04', (None, False))]:
                win.get_wch.side_effect = [key]
                self.assertEqual(d.pick_project(win, self.paths[0], report=True), result)

    def test_search_and_select(self):
        chosen = self.pick('ㅎ', 'ㄱ', '\n')
        self.assertEqual(chosen, self.paths[0])
        self.assertEqual(projects.load()[0], chosen)
        self.assertTrue(any(s.endswith('한글 앱') for s in self.lines))

    def test_group_and_reorder(self):
        self.pick(' ', c.KEY_DOWN, ' ', '\x07', '\n', '팀', '\n', '\x1b')
        self.assertEqual([e.get('group') for e in projects.Catalog().entries], ['팀', '팀', None])
        self.pick('ㅎ', '\x0e', '새', '\n', '\x12', c.KEY_DOWN, '\n', '\x1b')
        rows = projects.Catalog().entries
        self.assertEqual([e.get('group') for e in rows], ['새', '새', None])
        self.assertEqual([e.get('order') for e in rows], [1, 0, None])

    def test_menu_color_and_cancel(self):
        self.pick('?', *([c.KEY_DOWN]*5), '\n', c.KEY_DOWN, '\n', '\x1b')
        self.assertEqual(projects.Catalog().color, 'cyan')
        self.pick(c.KEY_F2, c.KEY_DOWN, '\x1b', '\x1b')
        self.assertEqual(projects.Catalog().color, 'cyan')

    def test_shared_remove_requires_confirmation(self):
        pj = self.root/'my-tui'/'config.json'
        pj.parent.mkdir()
        pj.write_text(json.dumps(dict(version=2, projects=projects.Catalog().entries)))
        before = pj.read_bytes()
        self.pick(' ', c.KEY_DOWN, ' ', '\x18', 'n', '\x1b')
        self.assertEqual(pj.read_bytes(), before)
        self.pick(' ', c.KEY_DOWN, ' ', '\x18', 'y', '\x1b')
        self.assertEqual(projects.load(), (None, self.paths[2:]))
        self.assertTrue(all(Path(p).exists() for p in self.paths))

    def test_resize_keeps_cursor(self):
        self.assertEqual(self.pick(c.KEY_RIGHT, c.KEY_RESIZE, '\n', width=120), self.paths[1])

    def test_scan_and_confirm(self):
        with patch('project_browser.browse', return_value=(self.paths[1:], None)) as browse:
            self.pick('\x06', 'n', '\x1b')
            self.assertTrue(browse.call_args.kwargs['scan'])
        self.assertEqual(projects.load(), (None, self.paths))
