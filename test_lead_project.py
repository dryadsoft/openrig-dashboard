import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import dashboard
import lead_project
import projects


class LeadProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.config = self.home / '.config/openrig-dashboard'
        self.local = self.config / 'projects.json'
        self.pj = self.home / '.config/my-tui/config.json'
        self.lead = self.home / 'lead'
        self.folder = self.lead / '.codex/dashboard'
        self.folder.mkdir(parents=True)
        self.seat = 'orch-lead@example'
        for ctx in (patch.object(projects.policy, 'CONFIG', self.config),
                    patch.dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / '.config'),
                               OPENRIG_SESSION_NAME=self.seat)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.a = self.home / 'alpha'
        self.b = self.home / '한글 beta'
        self.a.mkdir()
        self.b.mkdir()
        self.pj.parent.mkdir(parents=True)
        self.pj.write_text(json.dumps({'version': 2, 'projects': [
            {'path': str(p), 'label': p.name} for p in (self.a, self.b)
        ]}))

    def pick(self, *keys):
        win = Mock()
        win.getmaxyx.return_value = (18, 84)
        win.get_wch.side_effect = keys
        with patch.object(dashboard, 'put'):
            return dashboard.pick_project(win, projects.load()[0])

    def test_same_conversation_uses_latest_picker_selection_then_clear(self):
        for name in ('lead_project.py', 'localrig.py', 'projects.py'):
            shutil.copyfile(Path(__file__).with_name(name), self.folder / name)
        script = [sys.executable, '-IB', str(self.folder / 'lead_project.py')]
        event = json.dumps(dict(hook_event_name='UserPromptSubmit', cwd=str(self.lead),
                                session_id='same-conversation', prompt='PRIVATE REQUEST'))
        original = self.pj.read_bytes()
        for keys, selected in [(('a', 'l', '\n'), self.a), (('b', '\n'), self.b), (('\x04',), None)]:
            self.assertEqual(self.pick(*keys), str(selected) if selected else None)
            before = self.local.read_bytes()
            expected = {'status': 'selected', 'path': str(selected)} if selected else {'status': 'unset'}
            readback = subprocess.check_output(script + ['--current'], cwd=self.lead, text=True)
            self.assertEqual(json.loads(readback), expected)
            result = subprocess.check_output(script + ['--hook', self.seat], cwd=self.lead,
                                             input=event, text=True)
            output = json.loads(result)['hookSpecificOutput']
            self.assertEqual(output['hookEventName'], 'UserPromptSubmit')
            context = output['additionalContext']
            self.assertTrue(context.endswith(json.dumps(expected, ensure_ascii=False)))
            self.assertNotIn('PRIVATE REQUEST', result)
            for other in (self.a, self.b):
                if other != selected:
                    self.assertNotIn(str(other), context)
            self.assertEqual(self.pj.read_bytes(), original)
            self.assertEqual(self.local.read_bytes(), before)

    def test_invalid_is_distinct_from_deliberate_clear(self):
        self.assertEqual(lead_project.current(), {'status': 'unset'})
        self.pick('a', 'l', '\n')
        self.a.rename(self.home / 'moved')
        self.assertEqual(lead_project.current(), {'status': 'invalid'})
        self.a.symlink_to(self.b)
        self.assertEqual(lead_project.current(), {'status': 'invalid'})
        self.pick('b', '\n')
        self.pj.write_text('{"version":2,"projects":[]}')
        self.assertEqual(lead_project.current(), {'status': 'invalid'})
        self.local.write_text('{')
        self.assertEqual(lead_project.current(), {'status': 'invalid'})
        self.assertIn('Do not guess', lead_project.prompt_context()['hookSpecificOutput']['additionalContext'])

    def test_only_configured_seat_directory_and_event_read_selection(self):
        for seat, cwd, event in [('dev-build@example', self.lead, 'UserPromptSubmit'),
                                 (self.seat, self.a, 'UserPromptSubmit'),
                                 (self.seat, self.lead, 'SessionStart')]:
            payload = json.dumps(dict(hook_event_name=event, cwd=str(cwd)))
            with patch.object(sys, 'stdin', io.StringIO(payload)), patch('builtins.print') as out, \
                    patch.object(lead_project, '__file__', str(self.folder / 'lead_project.py')), \
                    patch.object(lead_project, 'current') as current:
                lead_project.main(['--hook', seat])
                current.assert_not_called()
                out.assert_not_called()

    def test_local_catalog_without_pj(self):
        with patch.object(projects.shutil, 'which', return_value=None), \
                patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home / 'other')):
            projects.save(str(self.a), [str(self.a)])
            self.assertEqual(lead_project.current(), {'status': 'selected', 'path': str(self.a)})
