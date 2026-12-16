import base64
import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import versions


class VersionManagementTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for release in ("0.177.4", "0.178.0"):
            (self.root / "releases" / release).mkdir(parents=True)

    @patch.object(versions, "verify_staged")
    def test_switch_and_rollback(self, verify):
        versions.switch(self.root, "0.177.4")
        versions.switch(self.root, "0.178.0")
        versions.switch(self.root, "0.178.0")
        self.assertEqual("0.177.4", versions.status(self.root)["previous"])
        versions.switch(self.root)
        self.assertEqual("0.177.4", versions.status(self.root)["active"])
        self.assertEqual("0.178.0", versions.status(self.root)["previous"])
        self.assertEqual(4, verify.call_count)

    @patch.object(versions, "TARGET", "aarch64-apple-darwin")
    @patch.object(versions, "verify", side_effect=ValueError("signature invalid"))
    def test_failed_staging_is_never_published(self, verify):
        source = self.root / "source"
        source.mkdir()
        with patch.object(versions, "source_for", return_value=("0.179.0", source)):
            with self.assertRaisesRegex(ValueError, "signature invalid"):
                versions.stage(self.root, "0.179.0")
        self.assertFalse((self.root / "releases/0.179.0").exists())
        self.assertIsNone(versions.status(self.root)["active"])

    def test_standalone_wrapper_passes_literal_arguments(self):
        executable = self.root / "releases/0.177.4/bin/codex"
        executable.parent.mkdir()
        executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        executable.chmod(0o755)
        wrapper = self.root / "bin/codex"
        wrapper.parent.mkdir()
        versions.atomic_write(wrapper, versions.WRAPPER, 0o755)
        (self.root / "state.json").write_text('{"active":"0.177.4"}')
        result = subprocess.check_output([str(wrapper), "two words", "$HOME"], text=True)
        self.assertEqual(result.splitlines(), ["two words", "$HOME"])

    @patch.object(versions, "TARGET", versions.LINUX)
    def test_linux_archive_integrity_and_tamper_detection(self):
        tagged = "0.179.0-linux-x64"
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            member = tarfile.TarInfo(f"package/vendor/{versions.LINUX}/bin/codex")
            member.mode = 0o755
            member.size = 5
            tar.addfile(member, io.BytesIO(b"codex"))
        data = archive.getvalue()
        metadata = {"name": "@openai/codex", "version": tagged, "dist": {
            "tarball": f"{versions.REGISTRY}/codex/-/codex-{tagged}.tgz",
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
        }}
        def responses(payload):
            return [io.BytesIO(json.dumps(metadata).encode()), io.BytesIO(payload)]
        with patch.object(versions.urllib.request, "urlopen", side_effect=responses(b"bad")):
            with self.assertRaisesRegex(ValueError, "integrity mismatch"):
                versions.stage(self.root, "0.179.0")
        with patch.object(versions.urllib.request, "urlopen", side_effect=responses(data)), \
                patch.object(versions, "verify"):
            versions.stage(self.root, "0.179.0")
            versions.switch(self.root, "0.179.0")
        (self.root / "releases/0.179.0/bin/codex").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "integrity mismatch"):
            versions.switch(self.root, "0.179.0")

    def test_unstaged_and_invalid_versions_fail(self):
        for target in ("0.179.0", "../0.177.4", None):
            with self.subTest(target=target), self.assertRaises(ValueError):
                versions.switch(self.root, target)
        self.assertFalse((self.root / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
