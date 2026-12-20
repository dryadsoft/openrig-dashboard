import io
import subprocess
import unittest
from unittest.mock import patch

import agy_versions as agy


class AgyVersionTests(unittest.TestCase):
    def test_resolves_verified_host_platforms(self):
        for system, machine, libc, tag in [
                ("Darwin", "arm64", "", "darwin_arm64"),
                ("Linux", "x86_64", "glibc", "linux_amd64"),
                ("Linux", "aarch64", "musl", "linux_arm64_musl"),
                ("Darwin", "other", "", None)]:
            with self.subTest(tag=tag), patch.object(agy.platform, "system", return_value=system), \
                    patch.object(agy.platform, "machine", return_value=machine), \
                    patch.object(agy.platform, "libc_ver", return_value=(libc, "")):
                self.assertEqual(agy.platform_tag(), tag)

    def test_manifest_only_reads_expected_metadata(self):
        for payload, version in [(b'{"version":"1.5.32"}', "1.5.32"), (b"[]", None),
                                 (b'{"version":false}', None), (b'{}' + b' ' * 16384, None),
                                 (b'{"version":"unknown"}', None), (b"invalid", None)]:
            with self.subTest(version=version), patch.object(agy, "platform_tag", return_value="darwin_arm64"), \
                    patch.object(agy.urllib.request, "urlopen", return_value=io.BytesIO(payload)) as fetch:
                self.assertEqual(agy.release_version(), version)
                fetch.assert_called_once_with(agy.MANIFEST_BASE + "/darwin_arm64.json", timeout=4)

    def test_manifest_unavailable(self):
        with patch.object(agy, "platform_tag", return_value="linux_amd64"), \
                patch.object(agy.urllib.request, "urlopen", side_effect=TimeoutError):
            self.assertIsNone(agy.release_version())

    def test_status_compares_versions_without_running_binary(self):
        for current, expected in [("1.5.9", "업데이트 가능"), ("1.5.32", "동일"),
                                  ("1.5.33", "높습니다")]:
            with self.subTest(current=current), patch.object(agy.shutil, "which", return_value="/some/agy"), \
                    patch.object(agy, "release_version", return_value="1.5.32"), \
                    patch.object(agy, "active_binary", return_value="/some/agy"), \
                    patch.object(agy, "embedded_version", return_value=current), \
                    patch.object(subprocess, "check_output") as probe:
                self.assertIn(expected, "\n".join(agy.status_lines()))
                probe.assert_not_called()

    def test_missing_binary_offers_install_documentation(self):
        with patch.object(agy.shutil, "which", return_value=None), \
                patch.object(agy.Path, "is_file", return_value=False), \
                patch.object(agy, "release_version", return_value=None), \
                patch.object(subprocess, "check_output") as probe:
            lines = "\n".join(agy.status_lines())
        self.assertIn(agy.INSTALL_GUIDE, lines)
        self.assertNotIn("agy update", lines)
        probe.assert_not_called()


class TransactionTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.bin = self.home / ".local/bin/agy"
        self.bin.parent.mkdir(parents=True)
        self.payload = lambda v: b"\x7fELFexample\x00" + v.encode() + b"\n\x00"
        self.bin.write_bytes(self.payload("1.5.28"))
        self.bin.chmod(0o755)
        self.enter(patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.bin.parent)}))
        self.enter(patch.object(agy, "platform_tag", return_value="linux_amd64"))
        self.guard = self.enter(patch.object(agy, "quiescent"))
        self.enter(patch.object(agy, "official", side_effect=self.package))
        self.enter(patch.object(agy.urllib.request, "urlopen", side_effect=lambda url, timeout: io.BytesIO(self.archive(url))))
        self.probe = self.enter(patch.object(agy, "probe", side_effect=agy.embedded_version))

    def enter(self, manager):
        value = manager.start()
        self.addCleanup(manager.stop)
        return value

    def archive(self, version, member="antigravity"):
        import tarfile
        import gzip

        output = io.BytesIO()
        data = self.payload(version)
        with tarfile.open(fileobj=output, mode="w") as bundle:
            info = tarfile.TarInfo(member)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
        return gzip.compress(output.getvalue(), mtime=0)

    def package(self, tag, version=None):
        import hashlib

        version = version or "1.5.32"
        return agy.Package(version, version, "sha512", hashlib.sha512(self.archive(version)).hexdigest())

    def test_atomic_update_then_exact_previous_rollback(self):
        import stat

        up = agy.prepare("update")
        agy.apply(up)
        self.assertEqual(agy.embedded_version(self.bin), "1.5.32")
        self.assertEqual(stat.S_IMODE(self.bin.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((agy.store() / up.digest).stat().st_mode), 0o700)
        down = agy.prepare("rollback")
        self.assertEqual(down.previous_digest, up.digest)
        self.assertIn("AGY_CLI_DISABLE_AUTO_UPDATE", " ".join(down.lines))
        agy.apply(down)
        self.assertEqual(agy.digest_file(self.bin), up.digest)
        with self.assertRaises(agy.NoPrevious):
            agy.prepare("rollback")

    def test_active_binary_or_manifest_change_invalidates_confirmation(self):
        plan = agy.prepare("update")
        self.bin.write_bytes(self.payload("1.5.29"))
        with self.assertRaisesRegex(ValueError, "계획 변경"):
            agy.apply(plan)
        self.assertEqual(agy.embedded_version(self.bin), "1.5.29")

    def test_failed_installed_version_probe_restores_original(self):
        plan = agy.prepare("update")
        self.probe.side_effect = lambda p: "unknown" if p == self.bin else agy.embedded_version(p)
        with self.assertRaisesRegex(ValueError, "실행 검사"):
            agy.apply(plan)
        self.assertEqual(agy.digest_file(self.bin), plan.digest)

    def test_work_arriving_before_swap_preserves_binary(self):
        plan = agy.prepare("update")
        self.guard.side_effect = [None, ValueError("busy")]
        with self.assertRaisesRegex(ValueError, "busy"):
            agy.apply(plan)
        self.assertEqual(agy.digest_file(self.bin), plan.digest)
        self.assertFalse(list(agy.store().glob("previous-*")))

    def test_native_old_must_match_official_archive_byte_for_byte(self):
        self.bin.write_bytes(self.payload("1.5.32"))
        rotated = self.bin.with_name("agy.1234567890123456789.old")
        rotated.write_bytes(self.payload("1.5.28") + b"different")
        rotated.chmod(0o700)
        plan = agy.prepare("rollback")
        with self.assertRaisesRegex(ValueError, "공식 릴리스와 일치"):
            agy.apply(plan)
        self.assertEqual(agy.digest_file(self.bin), plan.digest)
        rotated.write_bytes(self.payload("1.5.28"))
        agy.apply(agy.prepare("rollback"))
        self.assertEqual(self.bin.read_bytes(), self.payload("1.5.28"))

    def test_explicit_rollback_refuses_equal_or_higher_version(self):
        for version in ("1.5.28", "1.5.29"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "낮은"):
                agy.prepare("rollback", version)
        with self.assertRaises(agy.NoPrevious):
            agy.prepare("rollback")
        self.assertEqual(agy.prepare("rollback", "1.5.27").source, "직접 지정한 공식 이전 버전")

    def test_unsafe_paths_and_reentrant_lock_fail_closed(self):
        elsewhere = self.home / "elsewhere"
        self.bin.rename(elsewhere)
        self.bin.symlink_to(elsewhere)
        with self.assertRaisesRegex(ValueError, "파일 소유권"):
            agy.prepare("update")
        self.bin.unlink()
        elsewhere.rename(self.bin)
        self.bin.chmod(0o777)
        with self.assertRaisesRegex(ValueError, "파일 소유권"):
            agy.prepare("update")
        path = agy.store() / "lock"
        with agy.exclusive(path), self.assertRaisesRegex(ValueError, "실행 중"), agy.exclusive(path):
            self.fail("overlapping exclusive lock")

    def test_rejects_bad_checksum_and_unsafe_archive(self):
        import hashlib

        pkg = agy.Package("1.5.32", "1.5.32", "sha256", "0" * 64)
        with self.assertRaisesRegex(ValueError, "체크섬"):
            agy.stage(pkg, self.home)
        (self.home / "package.tgz").unlink()
        bad = self.archive("1.5.32", "../agy")
        pkg = agy.Package("1.5.32", "1.5.32", "sha256", hashlib.sha256(bad).hexdigest())
        with patch.object(agy.urllib.request, "urlopen", return_value=io.BytesIO(bad)), \
                self.assertRaisesRegex(ValueError, "구조 오류"):
            agy.stage(pkg, self.home)


class ActivityTests(unittest.TestCase):
    def test_process_and_full_seat_evidence_block_replacement(self):
        import localrig
        import recovery
        import runtime_agy

        seat = dict(runtime="agy-plain", sessionStatus="exited", intentionallyStopped=True,
                    canonicalSessionName="worker@rig", needsAttention=False, terminalActive=False,
                    assignedWorkCount=0, pendingWorkCount=0, inProgressWorkCount=0,
                    blockedWorkCount=0, hasAssignedWork=False, resumeToken="saved-token")
        with patch.object(subprocess, "check_output", return_value="/bin/other\n") as processes, \
                patch.object(localrig, "local_only") as local, patch.object(localrig, "queue", return_value=[]), \
                patch.object(recovery, "roster", return_value={("rig","worker"): seat}) as roster, \
                patch.object(recovery, "idle_bridge", return_value=None), patch.object(runtime_agy, "proof") as proof:
            agy.quiescent()
            local.assert_called_once_with()
            roster.assert_called_once_with(None, all_local=True)
            proof.assert_called_once_with(seat, "saved", None)
            seat["terminalActive"] = None
            agy.quiescent()
            del seat["terminalActive"]
            with self.assertRaisesRegex(ValueError, "좌석"):
                agy.quiescent()
            seat["terminalActive"] = False
            seat["pendingWorkCount"] = 1
            with self.assertRaisesRegex(ValueError, "좌석"):
                agy.quiescent()
            processes.return_value = "/home/user/.local/bin/agy.1234567890123456789.old (deleted)"
            with self.assertRaisesRegex(ValueError, "프로세스"):
                agy.quiescent()
