"""Transport selection and script encoding, without starting gretlcli."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from gretl_kernel.kernel import GretlKernel, NATIVE_PROMPT, PROMPT_MARKER


class WindowsTransportTests(unittest.TestCase):
    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.REPLWrapper")
    @patch("gretl_kernel.kernel.PopenSpawn")
    def test_windows_spawn_and_split_marker(self, spawn, wrapper):
        kernel = Mock()
        kernel.executable = r"C:\Program Files\gretl\gretlcli.exe"
        kernel._detect_version.return_value = "2026e-git"
        self.assertIs(GretlKernel.makeWrapper(kernel), wrapper.return_value)
        child = spawn.return_value
        self.assertEqual(spawn.call_args.args[0], [kernel.executable, "-q"])
        self.assertEqual(spawn.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(spawn.call_args.kwargs["env"]["LC_ALL"], "C")
        self.assertFalse(child.echo)
        child.expect.assert_any_call(NATIVE_PROMPT, timeout=30)
        self.assertEqual(
            [c.args[0] for c in child.sendline.call_args_list],
            ["set echo off", "set messages off", "set force_decpoint on"],
        )
        self.assertEqual(wrapper.call_args.args, (child, PROMPT_MARKER, None))
        marker_cmd = wrapper.call_args.kwargs["prompt_emit_cmd"]
        self.assertNotIn(PROMPT_MARKER, marker_cmd)
        i = len(PROMPT_MARKER) // 2
        self.assertEqual(
            marker_cmd,
            f'printf "%s%s\\n", "{PROMPT_MARKER[:i]}", "{PROMPT_MARKER[i:]}"',
        )

    @patch("gretl_kernel.kernel._WINDOWS", True)
    @patch("gretl_kernel.kernel.PopenSpawn")
    def test_windows_version_gate(self, spawn):
        kernel = Mock()
        kernel._detect_version.return_value = "2026d"
        with self.assertRaises(RuntimeError):
            GretlKernel.makeWrapper(kernel)
        spawn.assert_not_called()

    @patch("gretl_kernel.kernel._WINDOWS", True)
    def test_pipe_prompt_cleanup(self):
        raw = "\n? VALUE=123\n? ? "
        self.assertEqual(GretlKernel._clean_output(None, raw, "sentinel"), "VALUE=123")

    def test_script_encoding(self):
        script = 'printf "Zażółć gęślą jaźń — α β γ\\n"\n'
        path = Path(GretlKernel._write_script(None, script))
        try:
            self.assertEqual(path.read_bytes(), script.encode("utf-8"))
        finally:
            path.unlink()


if __name__ == "__main__":
    unittest.main()
