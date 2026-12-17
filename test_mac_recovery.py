import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

import mac_recovery as mac


class MacRecoveryTests(unittest.TestCase):
    def test_only_missing_daemon_starts_trusted_private_helper(self):
        with patch.object(mac, "rows", side_effect=[RuntimeError("daemon_not_running"), []]), \
                patch.object(mac.recovery, "trusted_executable", return_value=Path("/mock/start")), \
                patch.object(mac.localrig, "load_roles", return_value={}), \
                patch.object(mac.localrig, "run") as run, redirect_stdout(io.StringIO()):
            mac.start_if_needed()
            run.assert_called_once_with("/mock/start")

        with patch.object(mac, "rows", side_effect=RuntimeError("authentication_required")), \
                patch.object(mac.localrig, "run") as run, self.assertRaises(RuntimeError):
            mac.start_if_needed()
        run.assert_not_called()

    def test_busy_worker_is_preserved(self):
        seat = {"logicalId": "dev.a", "runtime": "codex", "sessionStatus": "running",
                "pendingWorkCount": 2, "inProgressWorkCount": 1}
        with patch.object(mac, "rows", return_value=[seat]), \
                patch.object(mac.subprocess, "run") as run:
            self.assertEqual(mac.recover_pending(), [])
            run.assert_not_called()

    def test_show_reuses_visible_agent(self):
        seat = {"rigName": "team", "canonicalSessionName": "helper@team",
                "runtime": "agy-plain", "sessionStatus": "running"}
        with patch.object(mac, "rows", return_value=[seat]), \
                patch.object(mac, "output", return_value='{"tmux":{"socketPath":"/mock/socket"}}') as run, \
                patch.object(mac, "seat_panels", return_value=({}, {"helper@team"})):
            self.assertIn("모두 Agents", mac.show_missing()[0])
            self.assertEqual(run.call_count, 1)

    def test_remote_selection_refuses_every_mode(self):
        with patch.object(mac.localrig, "local_only", side_effect=mac.localrig.Notice("remote")), \
                patch.object(mac, "rows") as roster, redirect_stderr(io.StringIO()):
            for args in ([], ["after"], ["show"]):
                self.assertEqual(mac.main(args), 1)
            roster.assert_not_called()

    def test_after_reconciles_workers_then_spaces(self):
        with patch.object(mac.localrig, "local_only"), \
                patch.object(mac, "recover_pending", return_value=[]) as workers, \
                patch.object(mac, "show_missing", return_value=[]) as show:
            self.assertEqual(mac.main(["after"]), 0)
            workers.assert_called_once_with()
            show.assert_called_once_with(separate=True)
