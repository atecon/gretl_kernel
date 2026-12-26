"""Unit tests for the minimum supported gretl release (no running gretlcli)."""

import subprocess
import unittest
from unittest.mock import Mock, patch

from gretl_kernel.kernel import GretlKernel, _check_gretl_version


class GretlVersionTests(unittest.TestCase):
    def test_supported_versions(self):
        for version in ("2026e", "2026e-git", "2026f", "2027a", "2027a-git", "2030b"):
            with self.subTest(version=version):
                _check_gretl_version(version)

    def test_unsupported_versions(self):
        for version in ("2023c", "2025z", "2026a", "2026d", "2026d-git",
                        "1.10.2", "unknown", "", "2026", "2026e-custom"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(RuntimeError, r"requires gretl 2026e or later"):
                    _check_gretl_version(version)

    def test_version_gate_precedes_repl_spawn(self):
        kernel = Mock()
        kernel._detect_version.return_value = "2026d"
        with patch("gretl_kernel.kernel.pexpect.spawnu", create=True) as spawn:
            with self.assertRaisesRegex(RuntimeError, r"Detected version: 2026d"):
                GretlKernel.makeWrapper(kernel)
            spawn.assert_not_called()
        kernel._detect_version.assert_called_once_with()

    @patch("gretl_kernel.kernel._WINDOWS", False)
    def test_supported_version_reaches_repl_spawn(self):
        kernel = Mock()
        kernel.executable = "/usr/local/bin/gretlcli"
        kernel._detect_version.return_value = "2026e-git"
        # Stop just before starting an actual process, after version validation.
        with patch("gretl_kernel.kernel.pexpect.spawnu",
                   side_effect=RuntimeError("test stop"), create=True) as spawn:
            with self.assertRaisesRegex(RuntimeError, "test stop"):
                GretlKernel.makeWrapper(kernel)
            spawn.assert_called_once()
        self.assertEqual(kernel._language_version, "2026e-git")

    def test_new_session_rechecks_version(self):
        kernel = Mock()
        kernel._language_version = "2026e"
        kernel._detect_version.return_value = "2026d"
        with patch("gretl_kernel.kernel.pexpect.spawnu", create=True) as spawn:
            with self.assertRaises(RuntimeError):
                GretlKernel.makeWrapper(kernel)
            spawn.assert_not_called()
        self.assertEqual(kernel._language_version, "2026d")

    def test_version_output_and_locale(self):
        kernel = Mock()
        kernel.executable = "/opt/gretl/bin/gretlcli"
        with patch("gretl_kernel.kernel.subprocess.check_output",
                   return_value=b"gretl version 2026e-git\nCopyright ...\n") as probe:
            self.assertEqual(GretlKernel._detect_version(kernel), "2026e-git")
        self.assertEqual(probe.call_args.args[0], [kernel.executable, "--version"])
        self.assertEqual(probe.call_args.kwargs["env"]["LC_ALL"], "C")
        self.assertEqual(probe.call_args.kwargs["env"]["LANGUAGE"], "C")
        self.assertEqual(probe.call_args.kwargs["timeout"], 10)

    def test_missing_version_line(self):
        kernel = Mock()
        with patch("gretl_kernel.kernel.subprocess.check_output", return_value=b"invalid"):
            self.assertEqual(GretlKernel._detect_version(kernel), "unknown")

    def test_failed_version_probe(self):
        kernel = Mock()
        for error in (OSError("cannot execute"), subprocess.TimeoutExpired("gretlcli", 10),
                      subprocess.CalledProcessError(1, "gretlcli")):
            with self.subTest(error=type(error).__name__):
                with patch("gretl_kernel.kernel.subprocess.check_output", side_effect=error):
                    self.assertEqual(GretlKernel._detect_version(kernel), "unknown")


if __name__ == "__main__":
    unittest.main()
