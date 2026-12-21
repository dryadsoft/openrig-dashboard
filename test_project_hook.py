import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import project_hook


class ProjectHookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.lead = self.home / 'lead with spaces'
        self.lead.mkdir()
        self.seat = 'orch-lead@starter'
        self.folder = self.lead / '.codex/dashboard'
        self.settings = self.lead / '.codex/hooks.json'

    def put(self, data):
        self.settings.parent.mkdir(exist_ok=True)
        self.settings.write_bytes(data)

    def copies(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in project_hook.FILES:
            shutil.copyfile(Path(project_hook.__file__).with_name(name), self.folder / name)

    def test_install_with_foreign_hooks_and_backup(self):
        original = b'{"extra": true, "hooks": {"UserPromptSubmit":[{"matcher":"","hooks":[{"type":"command","command":"echo foreign"}]}], "Stop":[]}}'
        self.put(original)
        self.assertEqual(project_hook.inspect(self.lead, self.seat)['state'], 'missing')
        result = project_hook.install(self.lead, self.seat)
        self.assertEqual(result['state'], 'ready', result)
        self.assertEqual((result['index'], result['handler'], result['named']), (1, 0, True))
        self.assertEqual(Path(result['backup']).read_bytes(), original)
        new = json.loads(self.settings.read_bytes())
        old = json.loads(original)
        self.assertEqual(new['hooks']['UserPromptSubmit'][0], old['hooks']['UserPromptSubmit'][0])
        self.assertEqual(new['hooks']['Stop'], [])
        self.assertTrue(new['extra'])
        self.assertEqual(new['hooks']['UserPromptSubmit'][1]['hooks'][0]['statusMessage'], project_hook.STATUS)
        for name in project_hook.FILES:
            self.assertEqual((self.folder / name).read_bytes(), Path(project_hook.__file__).with_name(name).read_bytes())
        raw = self.settings.read_bytes()
        self.assertEqual(project_hook.install(self.lead, self.seat), project_hook.inspect(self.lead, self.seat))
        self.assertEqual(self.settings.read_bytes(), raw)

    def test_legacy_trusted_hook_preserved_byte_exact(self):
        self.copies()
        original = ('{ "hooks": {"UserPromptSubmit":[{"hooks":[{"type":"command",'
                    '"command": "/usr/bin/python3 -IB \\"$HOME/lead with spaces/.codex/dashboard/lead_project.py\\" --hook orch-lead@starter",'
                    '"timeout": 5}]}]}}\n').encode()
        self.put(original)
        with patch.dict(os.environ, HOME=str(self.home)):
            result = project_hook.install(self.lead, self.seat)
        self.assertEqual(result['state'], 'ready', result)
        self.assertFalse(result['named'])
        self.assertEqual(result['index'], 0)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertFalse(list(self.settings.parent.glob('*.bak')))

    def test_conflict_partial_and_duplicate_hook(self):
        self.copies()
        self.assertEqual(project_hook.inspect(self.lead, self.seat)['state'], 'conflict')
        handler = {'type': 'command', 'command': project_hook._command(self.folder / 'lead_project.py', self.seat)}
        self.put(json.dumps({'hooks': {'UserPromptSubmit': [{'hooks': [handler, handler]}]}}).encode())
        self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'conflict')

    def test_wrong_seat_malformed_and_symlink_conflicts(self):
        self.assertEqual(project_hook.install(self.lead, 'bad;@seat')['state'], 'conflict')
        for raw in (b'{broken', b'{"hooks":{},"hooks":{}}'):
            self.put(raw)
            self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'conflict')
            self.assertEqual(self.settings.read_bytes(), raw)
        self.settings.unlink()
        outside = self.home / 'outside'
        outside.write_text('{}')
        self.settings.symlink_to(outside)
        self.assertEqual(project_hook.inspect(self.lead, self.seat)['state'], 'conflict')
        self.assertEqual(outside.read_text(), '{}')

    def test_rollback_on_write_failure(self):
        original = b'{}'
        self.put(original)
        write = project_hook._write

        def fail_settings(path, data, expected):
            if path == self.settings:
                raise OSError('injected error')
            return write(path, data, expected)

        with patch.object(project_hook, '_write', side_effect=fail_settings):
            result = project_hook.install(self.lead, self.seat)
        self.assertEqual(result['state'], 'conflict')
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertFalse(self.folder.exists())
        self.assertEqual(project_hook.inspect(self.lead, self.seat)['state'], 'missing')

    def test_clean_install(self):
        result = project_hook.install(self.lead, self.seat)
        self.assertEqual(result['state'], 'ready', result)
        self.assertNotIn('backup', result)

    def test_symlinked_directory_is_conflict(self):
        outside = self.home / 'outside'
        outside.mkdir()
        self.settings.parent.symlink_to(outside)
        self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'conflict')
        self.assertEqual(list(outside.iterdir()), [])

    def test_changed_file_or_wrong_seat_is_conflict(self):
        self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'ready')
        original = self.settings.read_bytes()
        self.assertEqual(project_hook.inspect(self.lead, 'other@starter')['state'], 'conflict')
        (self.folder / 'projects.py').write_text('unexpected')
        self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'conflict')
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual((self.folder / 'projects.py').read_text(), 'unexpected')

    def test_does_not_accept_shell_expression_with_same_apparent_path(self):
        self.copies()
        command = project_hook._command(self.folder / 'lead_project.py', self.seat)
        hook = {'type': 'command', 'command': command + '; echo extra'}
        original = json.dumps({'hooks': {'UserPromptSubmit': [{'hooks': [hook]}]}}).encode()
        self.put(original)
        self.assertEqual(project_hook.install(self.lead, self.seat)['state'], 'conflict')
        self.assertEqual(self.settings.read_bytes(), original)
