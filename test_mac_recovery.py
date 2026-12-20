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

    def test_short_viewer_retries_failure_once_and_detaches_cleanly(self):
        import shlex
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            probe = Path(directory)/"rig test"
            probe.write_text('#!/bin/sh\necho "$@"\nexit "${RESULT:-0}"\n')
            probe.chmod(0o700)
            with patch.object(mac.localrig,"RIG",str(probe)):
                cmd = mac.viewer_command("orch-master@team-master","codex","w2E:p1")
            self.assertLess(len(cmd.encode()),900)
            for code,count in ((0,1),(1,2)):
                run = subprocess.run(shlex.split(cmd),capture_output=True,text=True,
                                     env={"PATH":"/bin:/usr/bin","RESULT":str(code)},timeout=6)
                self.assertEqual(run.returncode,code)
                self.assertEqual(run.stdout.splitlines(),["terminal attach orch-master@team-master"]*count)

    def test_invalid_target_never_opens_workspace(self):
        with patch.object(mac.localrig,"local_only"), patch.object(mac,"herdr_result") as api:
            for seat in ("worker@test;true","worker@test@remote","-worker@test","worker@test\n"):
                with self.assertRaises(ValueError):
                    mac.open_viewer(seat,"codex")
            with patch.object(mac.localrig,"RIG","x"*900),self.assertRaises(ValueError):
                mac.open_viewer("worker@test","codex")
            api.assert_not_called()

    def test_new_viewer_only_runs_in_unchanged_background_pane(self):
        pane = dict(pane_id="w2:p1",tab_id="w2:t1",terminal_id="a",focused=False)
        with patch.object(mac.localrig,"local_only"),patch.object(mac,"herdr_result") as api, \
                patch.object(mac,"output",return_value="") as run:
            for change in (dict(focused=True),dict(terminal_id="b"),dict(agent="codex")):
                api.side_effect = [{"root_pane":pane},{},{"pane":dict(pane,**change)}]
                with self.assertRaises(RuntimeError):
                    mac.open_viewer("worker@test","codex")
            run.assert_not_called()
            api.side_effect = [{"root_pane":pane},{},{"pane":pane}]
            self.assertEqual(mac.open_viewer("worker@test","codex"),"w2:p1")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[3:6],("pane","run","w2:p1"))

    def test_master_first_and_actual_pane_required(self):
        seats = ["dev-build@team-one","orch-master@team-master"]
        roster = [dict(rigName=s.split("@")[1],canonicalSessionName=s,runtime="agy-plain",
                       sessionStatus="running") for s in seats]
        with patch.object(mac,"rows",return_value=roster), patch.object(mac,"output",
                return_value='{"tmux":{"socketPath":"/mock/socket"}}'), \
                patch.object(mac,"seat_panels") as panels,patch.object(mac,"open_viewer",
                side_effect=["w2:p1","w3:p1"]) as opened,redirect_stdout(io.StringIO()):
            panels.side_effect = [({},set()),({seats[0]:["w3:p1"],seats[1]:["other"]},set(seats))]
            with self.assertRaisesRegex(RuntimeError,"orch-master"):
                mac.show_missing()
            self.assertEqual([c.args[0] for c in opened.call_args_list],seats[::-1])
