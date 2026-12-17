import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import linux_idle as idle


class LinuxIdleTests(unittest.TestCase):
    def test_queue_handoff_blocks_team_sleep(self):
        group = {"reviewer@demo": {}}
        item = {"returnRoute": "reviewer@demo", "state": "in-progress"}
        self.assertFalse(idle.clear(group, [item], 5000))

    def test_manual_lead_stop_is_preserved(self):
        node = dict(
            canonicalSessionName="lead@demo",
            sessionStatus="exited",
            leader=True,
            intentionallyStopped=True,
        )
        with patch.object(idle, "run") as launch:
            self.assertEqual(idle.wake(node, True), "manual stop")
            launch.assert_not_called()

    def test_status_requires_generation_and_ownership(self):
        node = dict(
            sessionStatus="exited",
            intentionallyStopped=True,
            leader=False,
            rigId="demo",
        )
        team = {
            "worker@demo": node,
            "lead@demo": dict(node, leader=True),
            "live@demo": dict(node, sessionStatus="running"),
        }
        output = io.StringIO()
        with (
            patch.object(idle, "rig", return_value=[]),
            patch.object(idle, "fleet"),
            patch.object(idle, "topology", return_value={"demo": team}),
            patch.object(idle, "generation", return_value="generation"),
            patch.object(idle, "managed", return_value=True) as managed,
            patch.object(idle.os, "umask"),
            redirect_stdout(output),
        ):
            self.assertEqual(idle.cli(["bridge", "status"]), 0)
        managed.assert_called_once_with(node, "generation")
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "worker@demo": {"rigId": "demo", "managed": True},
                "lead@demo": {"rigId": "demo", "managed": False},
            },
        )

    def test_redraw_sampling_resets_after_gap(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
            path = Path(tmp) / "quiet.json"
            self.assertEqual(idle.quiet_sample(path, "idle", 1000), 1000)
            self.assertEqual(idle.quiet_sample(path, "idle", 1150), 1000)
            self.assertEqual(idle.quiet_sample(path, "idle", 1301), 1301)

    def test_remote_selection_blocks_timer_and_bridge(self):
        with patch.object(idle, "rig", return_value=[dict(id="other",selected=True)]):
            for args in (["boot"], ["apply"], ["bridge","status"]):
                with self.assertRaisesRegex(ValueError, "remote"):
                    idle.cli(args)

    def test_cli_routes_all_timer_modes(self):
        for mode in ("inspect", "boot", "apply", "sync"):
            with (
                self.subTest(mode=mode),
                patch.object(idle, "main", return_value=0) as run,
            ):
                self.assertEqual(idle.cli([mode]), 0)
                run.assert_called_once_with(mode)
