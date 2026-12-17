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

    def test_version_probe_disables_updater_and_compares_numbers(self):
        for current, expected in [("1.5.9", "업데이트 가능"), ("1.5.32", "동일"),
                                  ("1.5.33", "높습니다"), ("error", "미확인")]:
            with self.subTest(current=current), patch.object(agy.shutil, "which", return_value="/some/agy"), \
                    patch.object(agy, "release_version", return_value="1.5.32"), \
                    patch.object(subprocess, "check_output", return_value=current) as probe:
                self.assertIn(expected, "\n".join(agy.status_lines()))
                self.assertEqual(probe.call_args.args, (["/some/agy", "--version"],))
                self.assertEqual(probe.call_args.kwargs["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
                self.assertEqual(probe.call_count, 1)

    def test_missing_binary_offers_install_documentation(self):
        with patch.object(agy.shutil, "which", return_value=None), \
                patch.object(agy.Path, "is_file", return_value=False), \
                patch.object(agy, "release_version", return_value=None), \
                patch.object(subprocess, "check_output") as probe:
            lines = "\n".join(agy.status_lines())
        self.assertIn(agy.INSTALL_GUIDE, lines)
        self.assertNotIn("agy update", lines)
        probe.assert_not_called()
