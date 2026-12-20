import io
import json
import tempfile
import unittest
from contextlib import ExitStack, closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import linux_idle as idle
import linux_host as host


class LinuxIdleTests(unittest.TestCase):
    def test_skip_archived_owners_but_not_reused_names(self):
        lead = dict(rigName="research", rigId="other", canonicalSessionName="lead@research")
        old = dict(rigName="retired", rigId="old", canonicalSessionName="lead@retired")
        build = dict(rigName="retired", rigId="old", canonicalSessionName=None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "HOME", Path(tmp)), \
                patch.object(host, "rig", return_value=[lead, old, build]):
            path = Path(tmp)/".local/state/openrig-dashboard/teams/rigs/retired/owner.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(rigId="old")))
            self.assertEqual(host.fleet(), {"lead@research":lead})
            build["rigId"] = "new"
            with self.assertRaisesRegex(ValueError, "incomplete"):
                host.fleet()
            build["canonicalSessionName"] = "build@retired"
            self.assertIn("build@retired", host.fleet())

    def test_queue_handoff_blocks_team_sleep(self):
        group = {"reviewer@demo": {}}
        item = {"returnRoute": "reviewer@demo", "state": "in-progress"}
        self.assertFalse(idle.clear(group, [item], 5000))

    def test_detached_lead_must_still_match_before_launch(self):
        node=dict(canonicalSessionName='lead@demo',sessionStatus='detached',runtime='codex',
                  leader=True,intentionallyStopped=False,needsAttention=False,rigName='demo',
                  uid='node',rigId='rig',logicalId='lead')
        with patch.object(idle,'run') as launch, patch.object(idle,'plan'), \
             patch.object(idle,'generation',return_value=('id','start','digest',None)), \
             patch.object(idle,'preboot_lead',side_effect=[True,False]), \
             patch.object(idle,'fleet'), patch.object(idle,'topology',return_value={'demo':{'lead@demo':node}}):
            self.assertEqual(idle.wake(dict(node,leader=False),True),'protected')
            with self.assertRaisesRegex(ValueError,'state changed'):
                idle.wake(node,True)
            launch.assert_not_called()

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


class LinuxAgyBridgeTests(unittest.TestCase):
    def setUp(self):
        import sqlite3

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=Path.home())))
        self.name = "operations-audit@demo"
        self.digest = idle.sha(b"saved-id")
        self.node = dict(canonicalSessionName=self.name, runtime="antigravity",
                         resumeType="community:antigravity", resumeTokenPresent=True,
                         sessionStatus="running", intentionallyStopped=False, rigName="demo",
                         rigId="rig1", logicalId="operations.audit", uid="n1", leader=False,
                         startupStatus="ready", needsAttention=False, hasAssignedWork=False,
                         assignedWorkCount=0, pendingWorkCount=0, lifecycleState="running",
                         activity="idle", agentActivity={"state":"unknown"}, identityVerdict=None)
        lead = dict(self.node, leader=True, runtime="codex", identityVerdict={"verdict":"verified"})
        self.group = {self.name: self.node, "lead@demo": lead}
        self.status = dict(origin="launched", restore_outcome="resumed", nativeInput={"unresolved":[]},
                           typingGuard={"pending":False, "heldCount":0},
                           activityState={"activity":"idle-at-prompt", "needsInput":{"count":0}})
        self.conn = lambda: sqlite3.connect(self.home / "rig.sqlite")
        with closing(self.conn()) as c, c:
            c.executescript("""
                create table sessions(id,created_at,resume_token,origin,intentionally_stopped,
                    resume_last_probe_status,node_id);
                create table nodes(id,account_home,restore_policy);
                create table events(node_id,type,seq,payload);
                insert into nodes values('n1',null,'resume_if_possible');
                insert into sessions values('s1','2026','saved-id','launched',0,null,'n1');
            """)
        self.native = self.home / ".gemini/antigravity-cli/conversations/saved-id.db"
        self.native.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.native)) as c, c:
            c.executescript("create table trajectory_meta(cascade_id);"
                            "insert into trajectory_meta values('saved-id');")
        self.proc = self.home / "proc/21"
        (self.proc / "task/21").mkdir(parents=True)
        (self.proc / "task/21/children").write_text("")
        (self.proc / "comm").write_text("agy")
        (self.proc / "environ").write_bytes(("OPENRIG_SESSION_NAME="+self.name).encode()+b"\0")
        (self.proc / "stat").write_text("21 (agy) "+" ".join(["0"]*20))
        executable = self.home / ".local/bin/agy"
        executable.parent.mkdir(parents=True)
        executable.touch(mode=0o700)
        (self.proc / "exe").symlink_to(executable)
        (self.proc / "cmdline").write_bytes(b"agy\0--conversation\0saved-id\0")
        self.screen = "---\n> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)\n---\n? for shortcuts"
        self.clients = ""
        self.queue = []
        self.launches = []
        for key, value in dict(HOME=self.home, STATE=self.home, PROC=self.home/"proc",
                               db=self.conn, fleet=lambda:self.group, topology=lambda g:{"demo":g},
                               rig=self.rig, run=self.run_command, rows=lambda:self.queue).items():
            stack.enter_context(patch.object(idle, key, value))

    def rig(self, *args):
        if args[:2] == ("seat","status"):
            return self.status
        if args[:2] == ("seat","held-messages"):
            return {"total":0}
        self.assertEqual(args, ("launch","rig1","operations.audit","--plan"))
        return dict(ok=True, planOnly=True, snapshotSelection={"snapshotId":"snap1"},
                    nonTargetEffects={"mode":"unchanged","affected":[]},
                    targetNodes=[dict(logicalId="operations.audit", nodeId="n1")])

    def run_command(self, *args, timeout=None):
        if args[:2] == ("tmux","list-panes"):
            return "100 100 0 0 21 %1"
        if args[:2] == ("tmux","list-clients"):
            return self.clients
        if args[:2] == ("tmux","capture-pane"):
            return self.screen
        self.assertEqual(args, (idle.RIG,"launch","rig1","operations.audit"))
        self.launches.append(args)
        self.node.update(sessionStatus="running", intentionallyStopped=False)
        with closing(self.conn()) as c, c:
            c.execute("update sessions set intentionally_stopped=0")
        return ""

    def bridge(self, action, *args):
        return idle.dashboard(action, self.name, "rig1", "n1", self.digest, *args)

    def stop_seat(self, reason):
        self.node.update(sessionStatus="exited", intentionallyStopped=True)
        with closing(self.conn()) as c, c:
            c.execute("update sessions set intentionally_stopped=1")
            c.execute("insert into events values('n1','session.stopped',1,?)",
                      (json.dumps(dict(sessionId="s1",reason=reason)),))

    def test_batch_sleep_register_and_queue_wake_same_conversation(self):
        ticket = self.bridge("prepare")
        self.stop_seat("OpenRig Dashboard batch sleep "+ticket)
        self.queue.append(dict(destinationSession=self.name,state="pending"))
        self.assertEqual(self.bridge("saved"), "saved")
        self.assertEqual(self.bridge("register", ticket), "registered")
        self.assertTrue(idle.wake(self.node, True, True).startswith("resumed verified"))
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.bridge("live"), "live")

    def test_prepare_protects_queue_input_and_unrecognized_runtime(self):
        self.queue.append(dict(state="blocked",returnRoute=self.name))
        with self.assertRaisesRegex(ValueError, "linked queue"):
            self.bridge("prepare")
        self.queue.clear()
        self.clients = self.name
        with self.assertRaisesRegex(ValueError, "not idle"):
            self.bridge("prepare")
        self.clients = ""
        self.status["typingGuard"]["pending"] = True
        with self.assertRaisesRegex(ValueError, "not idle"):
            self.bridge("prepare")
        self.status["typingGuard"]["pending"] = False
        self.screen = self.screen.replace("> Auto mode:", "> unsent draft")
        with self.assertRaisesRegex(ValueError, "not idle"):
            self.bridge("prepare")
        self.node["resumeType"] = "community:unknown"
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.bridge("prepare")

    def test_process_and_native_conversation_must_match(self):
        args = self.proc/"cmdline"
        for cmd in (b"agy\0", b"agy\0--conversation\0other\0",
                    b"agy\0--conversation=saved-id\0-r\0other\0"):
            args.write_bytes(cmd)
            with self.assertRaisesRegex(ValueError, "live conversation"):
                self.bridge("live")
        args.write_bytes(b"agy\0--conversation=saved-id\0")
        (self.proc/"environ").write_bytes(b"OPENRIG_SESSION_NAME=elsewhere\0")
        with self.assertRaisesRegex(ValueError, "live conversation"):
            self.bridge("live")
        self.stop_seat("operator stop")
        import sqlite3
        with closing(sqlite3.connect(self.native)) as c, c:
            c.execute("update trajectory_meta set cascade_id='other'")
        with self.assertRaisesRegex(ValueError, "native conversation"):
            self.bridge("saved")
        self.native.rename(self.native.with_suffix(".db-wal"))
        with self.assertRaises(ValueError):
            self.bridge("saved")
        self.native.symlink_to(self.native.with_suffix(".db-wal"))
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.bridge("saved")

    def test_updater_child_can_verify_live_but_never_authorize_stop(self):
        import shutil
        helper = self.proc.parent/'22'
        shutil.copytree(self.proc,helper,symlinks=True)
        (self.proc/'task/21/children').write_text('22')
        (helper/'cmdline').write_bytes(
            b'agy\0--bg-updater\0--app_data_dir=antigravity-cli\0--gemini_dir=.gemini\0')
        self.assertEqual(self.bridge('live'),'live')
        with self.assertRaisesRegex(ValueError, 'background process'):
            self.bridge('prepare')
        (helper/'cmdline').write_bytes(b'agy\0--conversation=another\0')
        with self.assertRaisesRegex(ValueError,'live conversation'):
            self.bridge('live')

    def test_rotated_executable_must_match_native_launch_and_owner(self):
        binary = self.home/'.local/bin/agy'
        old = binary.with_name('agy.1234567890123456789.old')
        binary.rename(old)
        binary.touch(mode=0o700)
        (self.proc/'exe').unlink()
        (self.proc/'exe').symlink_to(old)
        with self.assertRaisesRegex(ValueError, 'live conversation'):
            self.bridge('live')
        (self.proc/'cmdline').write_bytes(str(binary).encode()+b'\0--conversation\0saved-id\0')
        self.assertEqual(self.bridge('live'),'live')
        old.chmod(0o777)
        with self.assertRaisesRegex(ValueError, 'live conversation'):
            self.bridge('live')

    def test_motion_requires_exact_empty_prompt(self):
        self.node.update(activity='working',agentActivity={'state':'running'})
        self.status['activityState'].update(activity='working',decidedBy='window-sampling')
        self.screen = '────\n>\n────\n? for shortcuts  auto'
        self.assertEqual(len(self.bridge('prepare')),64)
        self.screen = self.screen.replace('>','> draft')
        with self.assertRaisesRegex(ValueError,'not idle'):
            self.bridge('prepare')

    def test_history_and_quiet_windows_age_together(self):
        self.group["lead@demo"]["canonicalSessionName"] = "lead@demo"
        item = dict(state="done", sourceSession=self.name, tsUpdated="1970-01-01T00:33:20+00:00")
        original_pane = idle.pane

        def pane(n, *args, **kwargs):
            if n["leader"]:
                return (100, ("10","1"), "%0")
            return original_pane(n, *args, **kwargs)

        with patch.object(idle, "pane", pane), patch.object(idle, "TRACK_QUIET", True):
            for elapsed in range(0, 901, 60):
                now = 2000 + elapsed
                with patch.object(idle.time, "time", return_value=now):
                    proof = idle.idle_proof(self.group, [item], now)
                    self.assertEqual(bool(proof), elapsed == 900)
            pending = dict(state="pending", sourceSession=self.name, destinationSession="min@external")
            self.assertFalse(idle.clear(self.group, [pending], now))

    def test_input_interrupts_sampling_and_live_check_is_read_only(self):
        path = self.home / "quiet-agy-n1.json"
        with patch.object(idle, "TRACK_QUIET", True), patch.object(idle.time, "time", return_value=2000):
            self.assertTrue(idle.verified(self.node))
            self.assertFalse(path.exists())
            idle.pane(self.node)
            self.assertEqual(json.loads(path.read_text())["start"], 2000)
            self.clients = self.name
            idle.pane(self.node)
            self.assertFalse(path.exists())
            self.clients = ""
            with patch.object(idle.time, "time", return_value=2060):
                self.assertEqual(idle.pane(self.node)[0], 2060)
