"""Regression tests for the default macOS Gretl.app executable paths."""

import unittest
from unittest.mock import Mock, call, patch

from gretl_kernel.kernel import GretlKernel

BUNDLE = "/Applications/Gretl.app/Contents/Resources/bin"


@patch("gretl_kernel.kernel._MACOS", True)
@patch("gretl_kernel.kernel._WINDOWS", False)
class MacOSPathTests(unittest.TestCase):
    @patch("gretl_kernel.kernel.shutil.which", return_value="/opt/bin/gnuplot")
    def test_gnuplot_path_precedence(self, which):
        self.assertEqual(GretlKernel._gnuplot_command(None), "/opt/bin/gnuplot")
        which.assert_called_once_with("gnuplot")

    @patch("gretl_kernel.kernel.shutil.which")
    def test_gnuplot_bundle_fallback(self, which):
        bundled = f"{BUNDLE}/gnuplot"
        which.side_effect = [None, bundled]
        self.assertEqual(GretlKernel._gnuplot_command(None), bundled)
        self.assertEqual(which.call_args_list, [call("gnuplot"), call(bundled)])

    @patch("gretl_kernel.kernel.shutil.which", return_value=None)
    def test_gnuplot_missing(self, which):
        with self.assertRaisesRegex(FileNotFoundError, "Gretl.app"):
            GretlKernel._gnuplot_command(None)

    @patch.dict("gretl_kernel.kernel.os.environ", {}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which", return_value="/opt/bin/gretlcli")
    def test_gretlcli_path_precedence(self, which):
        kernel = Mock(_executable=None)
        self.assertEqual(GretlKernel.executable.fget(kernel), "/opt/bin/gretlcli")
        which.assert_called_once_with("gretlcli")

    @patch.dict("gretl_kernel.kernel.os.environ", {}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_gretlcli_bundle_fallback_and_cache(self, which):
        bundled = f"{BUNDLE}/gretlcli.sh"
        which.side_effect = [None, bundled]
        kernel = Mock(_executable=None)
        self.assertEqual(GretlKernel.executable.fget(kernel), bundled)
        self.assertEqual(GretlKernel.executable.fget(kernel), bundled)
        self.assertEqual(which.call_args_list, [call("gretlcli"), call(bundled)])

    @patch.dict("gretl_kernel.kernel.os.environ", {}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_raw_bundle_fallback(self, which):
        bundled = f"{BUNDLE}/gretlcli"
        which.side_effect = [None, None, bundled]
        self.assertEqual(GretlKernel.executable.fget(Mock(_executable=None)), bundled)

    @patch.dict("gretl_kernel.kernel.os.environ", {}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which")
    @patch("gretl_kernel.kernel.os.path.realpath")
    def test_bundle_symlink_prefers_launcher(self, realpath, which):
        bundled = f"{BUNDLE}/gretlcli"
        realpath.return_value = bundled
        which.side_effect = ["/usr/local/bin/gretlcli", bundled + ".sh"]
        self.assertEqual(GretlKernel.executable.fget(Mock(_executable=None)), bundled + ".sh")

    @patch.dict("gretl_kernel.kernel.os.environ", {}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_raw_bundle_on_path_without_launcher(self, which):
        bundled = f"{BUNDLE}/gretlcli"
        which.side_effect = [bundled, None]
        self.assertEqual(GretlKernel.executable.fget(Mock(_executable=None)), bundled)

    @patch.dict("gretl_kernel.kernel.os.environ",
                {"GRETLCLI_EXECUTABLE": f"{BUNDLE}/gretlcli"}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_explicit_raw_bundle_override_preserved(self, which):
        bundled = f"{BUNDLE}/gretlcli"
        which.return_value = bundled
        self.assertEqual(GretlKernel.executable.fget(Mock(_executable=None)), bundled)
        which.assert_called_once_with(bundled)

    @patch.dict("gretl_kernel.kernel.os.environ",
                {"GRETLCLI_EXECUTABLE": "/custom/gretlcli"}, clear=True)
    @patch("gretl_kernel.kernel.shutil.which", return_value=None)
    def test_invalid_explicit_override_not_ignored(self, which):
        with self.assertRaisesRegex(RuntimeError, "/custom/gretlcli"):
            GretlKernel.executable.fget(Mock(_executable=None))
        which.assert_called_once_with("/custom/gretlcli")


if __name__ == "__main__":
    unittest.main()
