import curses as c
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import dashboard
import project_browser as browser


class ProjectBrowserTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.work = self.directory('workspace')
        self.app = self.directory('workspace/app')
        self.web = self.directory('workspace/web')

    def directory(self, name):
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def browse(self, keys, paths=(), *, value=None, scan=False, size=(14, 35)):
        win = Mock()
        win.getmaxyx.return_value = size
        win.get_wch.side_effect = keys
        ui = Mock()
        ui.ask.return_value = value
        ui.clip.side_effect = dashboard.clip
        with patch.object(Path, 'cwd', return_value=self.work):
            result = browser.browse(win, list(map(str, paths)), None, ui=ui, scan=scan)
        self.assertEqual(win.timeout.call_args.args, (250,))
        return result, [call.args[3] for call in ui.put.call_args_list]

    def test_multiple_folders_are_staged_and_function_key_saves_without_focus(self):
        result, _ = self.browse([c.KEY_DOWN, ' ', c.KEY_DOWN, ' ', c.KEY_F2])
        self.assertEqual(result, ([str(self.app), str(self.web)], None))

    def test_filter_bulk_operation_does_not_clear_outside_results(self):
        outside = self.directory('elsewhere/service')
        result, _ = self.browse(
            [*'workspace', '\n', *'/app', '\x04', '\x13'],
            [self.app, self.web, outside],
        )
        self.assertEqual(result, ([str(self.web), str(outside)], None))

    def test_filtered_selection_includes_rows_below_viewport(self):
        apps = [self.directory(f'workspace/service_{n:02}') for n in range(20)]
        result, _ = self.browse([*'service_', '\x01', '\x13'], size=(9, 25))
        self.assertEqual(result, (list(map(str, apps)), None))

    def test_reselecting_registered_path_keeps_its_order(self):
        result, _ = self.browse([c.KEY_DOWN, ' ', ' ', '\x13'], [self.app, self.web])
        self.assertEqual(result, ([str(self.app), str(self.web)], None))

    def test_enter_on_current_folder_saves_staged_paths_and_focus(self):
        result, _ = self.browse([c.KEY_DOWN, ' ', '\n', '\n'])
        self.assertEqual(result, ([str(self.app)], str(self.app)))

    def test_direct_path_is_canonical_and_preserves_staged_additions(self):
        alias = self.work / 'web-link'
        alias.symlink_to(self.web, target_is_directory=True)
        result, _ = self.browse(['a', ' ', '\x0c'], value=str(alias))
        self.assertEqual(result, ([str(self.app), str(self.web)], str(self.web)))

    def test_invalid_direct_path_keeps_edits_available_to_save(self):
        result, rendered = self.browse(['a', ' ', '\x0c', '\x13'], value='relative')
        self.assertEqual(result, ([str(self.app)], None))
        self.assertTrue(any('폴더를 확인하세요' in line for line in rendered))

    def test_cancel_discards_staged_changes(self):
        result, _ = self.browse([c.KEY_DOWN, ' ', '\x1b'])
        self.assertIsNone(result)

    def test_plugin_working_directory_falls_back_to_home(self):
        plugin = Path(browser.__file__).resolve().parent
        with patch.object(Path, 'cwd', return_value=plugin), \
                patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(browser._start_folder([], None), self.root)

    def test_selected_panel_can_remove_an_unavailable_project(self):
        stale = self.work / 'missing'
        result, rendered = self.browse(['\t', ' ', '\x13'], [stale])
        self.assertEqual(result, ([], None))
        self.assertIn('선택한 프로젝트 없음', rendered)

    def test_scan_waits_for_explicit_action_and_preserves_outside_registrations(self):
        outside = self.directory('elsewhere/service')
        (self.app / '.git').touch()
        (self.web / 'package.json').touch()
        with patch.object(browser, 'scan_projects', wraps=browser.scan_projects) as scan:
            result, _ = self.browse(
                ['\x0c', '\x06', '\x04', *'/web', '\x01', '\x13'],
                [self.app, outside], value=str(self.work), scan=True,
            )
        scan.assert_called_once_with(str(self.work))
        self.assertEqual(result, ([str(outside), str(self.web)], None))

    def test_scan_scope_can_be_cancelled_before_it_reads_projects(self):
        with patch.object(browser, 'scan_projects') as scan:
            result, _ = self.browse(['\x1b'], scan=True)
        scan.assert_not_called()
        self.assertIsNone(result)

    def test_scan_matches_root_submodules_and_ecosystems_ignoring_links_and_builds(self):
        (self.work / 'go.mod').touch()
        (self.app / '.git').touch()
        (self.app / 'package.json').touch()
        (self.web / 'pyproject.toml').touch()
        (self.directory('workspace/app/sub') / 'Cargo.toml').touch()
        for name in ['.hidden', 'node_modules', 'Pods', 'build']:
            (self.directory(f'workspace/{name}') / '.git').touch()
        outside = self.directory('elsewhere')
        (outside / '.git').touch()
        (self.work / 'linked').symlink_to(outside, target_is_directory=True)
        (self.work / 'cycle').symlink_to(self.work, target_is_directory=True)
        (self.directory('workspace/linked-marker') / '.git').symlink_to(outside / '.git')
        result, skipped, limited = browser.scan_projects(str(self.work))
        self.assertEqual(result, {
            str(self.app): 'Git', str(self.app / 'sub'): 'Rust',
            str(self.web): 'Python', str(self.work): 'Go',
        })
        self.assertEqual(skipped, 0)
        self.assertFalse(limited)

    def test_scan_reports_directory_and_entry_limits(self):
        with patch.object(browser, 'SCAN_MAX_DIRS', 1):
            found, _, limited = browser.scan_projects(str(self.work))
        self.assertEqual(found, {})
        self.assertTrue(limited)
        with patch.object(browser, 'SCAN_MAX_ENTRIES', 1):
            _, _, limited = browser.scan_projects(str(self.work))
        self.assertTrue(limited)


if __name__ == '__main__':
    unittest.main()
