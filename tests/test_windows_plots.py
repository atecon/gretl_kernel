"""Portable regression tests for Windows plot paths and renderer selection."""

import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock, patch

from gretl_kernel.kernel import GretlKernel


class WindowsPlotTests(unittest.TestCase):
    @patch("gretl_kernel.kernel._WINDOWS", False)
    @patch("gretl_kernel.kernel._MACOS", False)
    def test_posix_command_unchanged(self):
        self.assertEqual(GretlKernel._gnuplot_command(None), "gnuplot")

    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_windows_path_fallback(self, which):
        which.side_effect = [None, r"C:\Program Files\gretl\wgnuplot.exe"]
        self.assertEqual(
            GretlKernel._gnuplot_command(None),
            r"C:\Program Files\gretl\wgnuplot.exe",
        )
        self.assertEqual([c.args[0] for c in which.call_args_list],
                         ["gnuplot", "wgnuplot"])

    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.shutil.which")
    def test_bundled_renderer(self, which):
        kernel = Mock()
        kernel.executable = str(Path.cwd() / "Gretl with spaces" / "gretlcli.exe")
        expected = str(Path(kernel.executable).parent / "bin" / "wgnuplot.exe")
        which.side_effect = lambda name: expected if name == expected else None
        self.assertEqual(GretlKernel._gnuplot_command(kernel), expected)

    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.shutil.which", return_value=None)
    def test_renderer_missing(self, which):
        kernel = Mock()
        kernel.executable = str(Path.cwd() / "gretlcli.exe")
        with self.assertRaisesRegex(FileNotFoundError, "wgnuplot.exe"):
            GretlKernel._gnuplot_command(kernel)

    @patch("gretl_kernel.kernel.Path", PureWindowsPath)
    def test_automatic_plot_paths(self):
        result = GretlKernel._autoinject_plot_output(
            None, "gnuplot y x", r"C:\Temp\gretl plots"
        )
        self.assertIn('--output="C:/Temp/gretl plots/gretl_plot_', result)
        self.assertNotIn("\\", result)

    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.subprocess.run")
    def test_windows_script_rendering(self, run):
        kernel = Mock()
        kernel._plot_dims.return_value = (480, 300)
        kernel._plot_format.return_value = "svg"
        kernel._gnuplot_command.return_value = r"C:\Program Files\gretl\wgnuplot.exe"
        with tempfile.TemporaryDirectory(prefix="plot test ") as tmp:
            gp = Path(tmp) / "gretl_plot_test.gp"
            gp.write_text("plot sin(x)\n", encoding="utf-8")
            target = gp.with_suffix(".svg")

            def render(args, **kwargs):
                self.assertEqual(args, [kernel._gnuplot_command.return_value, str(gp)])
                script = gp.read_text(encoding="utf-8")
                self.assertIn("set term svg size 480,300", script)
                self.assertIn(f'set output "{target.as_posix()}"', script)
                self.assertTrue(script.endswith("\nunset output\nexit\n"))
                target.write_text("<svg/>", encoding="utf-8")
                return Mock(returncode=0)

            run.side_effect = render
            GretlKernel._render_dumped_scripts(kernel, tmp)
            self.assertTrue(target.is_file())
            self.assertFalse(gp.exists())
            kernel.Error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
