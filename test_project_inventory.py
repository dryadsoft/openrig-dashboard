import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project_inventory as inventory


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lead = Path(self.tmp.name).resolve()
        self.source = str(self.lead / ".codex/hooks.json")
        self.key = self.source + ":user_prompt_submit:0:1"
        self.hash = "sha256:" + "a" * 64
        self.row = {
            "key": self.key, "sourcePath": self.source,
            "eventName": "userPromptSubmit", "enabled": True,
            "currentHash": self.hash, "trustStatus": "trusted"
        }
        self.result = {"data": [{"cwd": str(self.lead), "errors": [],
                                 "hooks": [self.row]}]}
        patcher = patch.object(inventory, "_inventory", return_value=self.result)
        self.query = patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.lead)})
        env.start()
        self.addCleanup(env.stop)

    def status(self, profile="default"):
        return inventory.status("codex", self.lead, profile, 0, 1)

    def config(self, content):
        (self.lead / "seat.config.toml").write_text(content, encoding="utf-8")

    def test_default_exact_match_and_disabled(self):
        self.assertEqual(self.status(), "trusted")
        self.row["trustStatus"] = "untrusted"
        self.assertEqual(self.status(), "pending")
        self.row["trustStatus"] = "modified"
        self.assertEqual(self.status(), "pending")
        self.row["enabled"] = False
        self.assertEqual(self.status(), "disabled")

    def test_missing_wrong_source_duplicate_and_errors(self):
        self.row["key"] += "0"
        self.assertEqual(self.status(), "unavailable")
        self.row["key"] = self.key
        self.row["sourcePath"] = "other"
        self.assertEqual(self.status(), "unknown")
        self.row["sourcePath"] = self.source
        self.result["data"][0]["hooks"].append(dict(self.row))
        self.assertEqual(self.status(), "unknown")
        self.result["data"][0]["hooks"].pop()
        self.result["data"][0]["errors"] = ["load error"]
        self.assertEqual(self.status(), "unknown")

    def test_named_profile_hash_and_state(self):
        section = "[hooks.state." + json.dumps(self.key) + "]\n"
        self.row["trustStatus"] = "untrusted"
        self.config(section + f'trusted_hash = "{self.hash}"\n')
        self.assertEqual(self.status("seat"), "trusted")
        with patch.object(inventory, "tomllib", None):
            self.assertEqual(self.status("seat"), "trusted")
        self.config(section + f'trusted_hash = "{self.hash}"\nenabled = false\n')
        self.assertEqual(self.status("seat"), "disabled")
        self.config(section + 'trusted_hash = "sha256:' + "b" * 64 + '"\n')
        self.assertEqual(self.status("seat"), "pending")
        self.config("[features]\nhooks = false\n" + section)
        self.assertEqual(self.status("seat"), "disabled")

    def test_named_invalid_untrusted_or_missing_config(self):
        self.assertEqual(self.status("seat"), "unknown")
        self.assertEqual(self.status("../seat"), "unknown")
        self.config("[hooks.state]\n")
        self.assertEqual(self.status("seat"), "pending")
        self.config("not valid TOML")
        self.assertEqual(self.status("seat"), "unknown")

    def test_sanitized_environment(self):
        with patch.dict(os.environ, {
            "CODEX_HOME": "custom-home", "PATH": "custom-path",
            "CODEX_THREAD_ID": "abc", "CODEX_SESSION_ID": "id",
            "OPENRIG_SESSION_NAME": "seat"
        }, clear=True):
            self.assertEqual(inventory._env(), {"CODEX_HOME": "custom-home",
                                               "PATH": "custom-path"})

    def test_cancel_propagates(self):
        self.query.side_effect = inventory._Cancelled()
        self.query.side_effect.__cause__ = ValueError("cancel")
        with self.assertRaisesRegex(ValueError, "cancel"):
            self.status()

    def test_query_error(self):
        self.query.side_effect = OSError()
        self.assertEqual(self.status(), "unknown")


if __name__ == "__main__":
    unittest.main()
