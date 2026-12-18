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

    @patch.object(versions, "TARGET", "aarch64-apple-darwin")
    def test_mac_prefers_matching_cache_and_falls_back_to_brew(self):
        cache = self.root / "cache"
        brew = self.root / "cask"
        with patch.object(versions, "CACHE", cache), patch.object(versions, "CASK", brew):
            for directory in (brew / "0.178.0", cache / f"0.178.0-{versions.TARGET}"):
                directory.mkdir(parents=True)
                (directory / "codex-package.json").write_text("{}")
                self.assertEqual(versions.source_for("0.178.0"), ("0.178.0", directory))

    @patch.object(versions, "TARGET", "aarch64-apple-darwin")
    def test_mac_helper_timeout_preserves_selection(self):
        package = self.root / "releases/0.178.0"
        metadata = dict(version="0.178.0", layoutVersion=1, target=versions.TARGET,
                        variant="codex", entrypoint="bin/codex", pathDir="codex-path",
                        resourcesDir="codex-resources", execServer="bin/codex-exec-server")
        (package / "codex-package.json").write_text(json.dumps(metadata))
        names = ["bin/codex", "bin/codex-code-mode-host", "codex-path/rg", metadata["execServer"]]
        for name in names:
            path = package / name
            path.parent.mkdir(exist_ok=True)
            path.touch(mode=0o755)
        state = self.root / "state.json"
        original = '{"active":"0.177.4","previous":null}'
        state.write_text(original)
        for blocked in names:
            def run(args, **kwargs):
                if args[0] == "/usr/bin/codesign":
                    return subprocess.CompletedProcess(args, 0)
                if args[0] == str(package / blocked):
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                return subprocess.CompletedProcess(args, 0, "codex-cli 0.178.0")
            with self.subTest(blocked=blocked), patch.object(subprocess, "run", side_effect=run):
                with self.assertRaisesRegex(ValueError, Path(blocked).name):
                    versions.switch(self.root, "0.178.0")
                self.assertEqual(state.read_text(), original)

    @patch.object(versions, "TARGET", versions.LINUX)
    def test_linux_checks_helpers_after_integrity_check_without_exec_server(self):
        package = self.root / "releases/0.178.0"
        metadata = dict(version="0.178.0", layoutVersion=1, target=versions.LINUX,
                        variant="codex", entrypoint="bin/codex", pathDir="codex-path",
                        resourcesDir="codex-resources")
        (package / "codex-package.json").write_text(json.dumps(metadata))
        for name in ["bin/codex", "bin/codex-code-mode-host", "codex-path/rg"]:
            path = package / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("#!/bin/sh\necho codex-cli 0.178.0\n")
            path.chmod(0o755)
        receipts = self.root / "receipts"
        receipts.mkdir()
        receipt = receipts / "0.178.0.json"
        receipt.write_text(json.dumps(versions.inventory(package)))
        versions.verify_staged(self.root, "0.178.0")
        (package / "bin/codex-code-mode-host").write_text("#!/bin/sh\nexit 1\n")
        receipt.write_text(json.dumps(versions.inventory(package)))
        with self.assertRaisesRegex(ValueError, "codex-code-mode-host"):
            versions.switch(self.root, "0.178.0")
        self.assertIsNone(versions.status(self.root)["active"])

    def test_unstaged_and_invalid_versions_fail(self):
        for target in ("0.179.0", "../0.177.4", None):
            with self.subTest(target=target), self.assertRaises(ValueError):
                versions.switch(self.root, target)
        self.assertFalse((self.root / "state.json").exists())


if __name__ == "__main__":
    unittest.main()

class ResumeLauncherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.wrapper = root / 'bin/codex'
        self.wrapper.parent.mkdir()
        versions.atomic_write(self.wrapper, versions.WRAPPER, 0o755)
        (root/'state.json').write_text('{"active":"0.178.0","previous":"0.177.4"}')
        for version in ('0.177.4','0.178.0'):
            binary = root/'releases'/version/'bin/codex'
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh\necho '+version+'\nprintf "%s\\n" "$@"\n')
            binary.chmod(0o755)
        self.active = binary
        self.args = ['-s','danger-full-access','resume','11111111-1111-4111-8111-111111111111',
                     '--add-dir','/one two','-C','/work','--add-dir','/work/.git','-c','foo=bar']

    def launch(self, args, session='test@kernel'):
        return subprocess.check_output([str(self.wrapper)]+args, text=True, stderr=subprocess.PIPE,
                                       env={'OPENRIG_SESSION_NAME':session}).splitlines()

    def test_only_redundant_roots_removed(self):
        self.assertEqual(self.launch(self.args), ['0.178.0']+self.args[:4]+['-C','/work','-c','foo=bar'])
        self.assertEqual(self.launch(self.args,''), ['0.178.0']+self.args)
        for index,value in [(1,'workspace-write'),(2,'fork'),(3,'invalid'),(5,'relative')]:
            args = self.args.copy()
            args[index] = value
            self.assertEqual(self.launch(args), ['0.178.0']+args)

    def test_workspace_keeps_exact_paths_and_approval(self):
        key = 'sandbox_workspace_write.writable_roots='
        args = ['-s','workspace-write','-a','on-request','-c',key+'[]']+self.args[2:]
        actual = self.launch(args)
        self.assertEqual(actual, ['0.178.0']+args[:5]+[key+'["/one two", "/work/.git"]']+
                         args[6:8]+['-C','/work','-c','foo=bar'])
        args[5] = key+'["/custom"]'
        self.assertEqual(self.launch(args),['0.178.0']+args)
        args[5] = key+'[]'
        args[1] = 'read-only'
        self.assertEqual(self.launch(args),['0.178.0']+args)

    @patch.object(versions,'verify_staged')
    def test_candidate_launcher_round_trip_preserves_permission_scope(self,verify):
        root = self.wrapper.parents[1]
        candidate = root/'releases/0.179.0/bin/codex'
        candidate.parent.mkdir(parents=True)
        candidate.write_text(self.active.read_text().replace('0.178.0','0.179.0'))
        candidate.chmod(0o755)
        before = self.wrapper.read_bytes()
        versions.switch(root,'0.179.0')
        key = 'sandbox_workspace_write.writable_roots='
        args = ['-s','workspace-write','-a','never','-c',key+'[]']+self.args[2:]
        self.assertEqual(self.launch(args),['0.179.0']+args[:5]+[key+'["/one two", "/work/.git"]']+
                         args[6:8]+['-C','/work','-c','foo=bar'])
        self.assertEqual(self.launch(args,''),['0.179.0']+args)
        args[5]=key+'["/custom"]'
        self.assertEqual(self.launch(args),['0.179.0']+args)
        versions.switch(root)
        self.assertEqual(before,self.wrapper.read_bytes())
        self.assertEqual(versions.status(root)['active'],'0.178.0')

    @patch.object(versions,'verify_staged')
    def test_custom_launcher_blocks_candidate(self,verify):
        root = self.wrapper.parents[1]
        (root/'releases/0.179.0').mkdir()
        self.wrapper.write_text('custom')
        with self.assertRaisesRegex(ValueError,'사용자 지정'):
            versions.switch(root,'0.179.0')
        self.assertEqual(self.wrapper.read_text(),'custom')
        self.assertEqual(versions.status(root)['active'],'0.178.0')

    def test_exec_failure_only(self):
        self.active.write_text('#!/bin/sh\nexit 17\n')
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.launch(self.args)
        self.assertEqual(error.exception.returncode,17)
        self.active.unlink()
        self.assertEqual(self.launch(self.args), ['0.177.4']+self.args)

    def test_custom_launcher_preserved(self):
        self.wrapper.write_text('custom')
        with self.assertRaises(ValueError):
            versions.refresh_launcher(self.wrapper.parents[1])
        self.assertEqual(self.wrapper.read_text(),'custom')
