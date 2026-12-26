"""Regression tests for message-mode interrupts without a real gretlcli."""

import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pexpect

from gretl_kernel.kernel import GretlKernel


class WindowsInterruptTests(unittest.TestCase):
    def make_kernel(self):
        kernel = SimpleNamespace(
            _windows_exec_lock=threading.Lock(),
            _windows_interrupted=False,
            _windows_active_proc=None,
            wrapper=Mock(),
            session=Mock(),
        )
        kernel.wrapper.child.proc.poll.return_value = None
        kernel._request_windows_interrupt = (
            lambda: GretlKernel._request_windows_interrupt(kernel)
        )
        return kernel

    @patch("gretl_kernel.kernel._WINDOWS", True)
    def test_idle_message_does_not_kill_session(self):
        kernel = self.make_kernel()
        asyncio.run(GretlKernel.interrupt_request(kernel, "stream", [], {}))
        kernel.wrapper.child.proc.terminate.assert_not_called()
        kernel.session.send.assert_called_once_with(
            "stream", "interrupt_reply", {"status": "ok"}, {}, ident=[]
        )

    @patch("gretl_kernel.kernel._WINDOWS", True)
    def test_interrupt_translates_eof_and_clears_flag(self):
        kernel = self.make_kernel()

        def run(*args, **kwargs):
            kernel._request_windows_interrupt()
            raise pexpect.EOF("child stopped")

        kernel.wrapper.run_command.side_effect = run
        with self.assertRaises(KeyboardInterrupt):
            GretlKernel._run_repl_command(kernel, "run test.inp")
        kernel.wrapper.child.proc.terminate.assert_called_once_with()
        self.assertIsNone(kernel._windows_active_proc)
        self.assertFalse(kernel._windows_interrupted)

    @patch("gretl_kernel.kernel._WINDOWS", True)
    def test_unexpected_eof_is_not_interrupt(self):
        kernel = self.make_kernel()
        kernel.wrapper.run_command.side_effect = pexpect.EOF("unexpected")
        with self.assertRaises(pexpect.EOF):
            GretlKernel._run_repl_command(kernel, "run test.inp")
        self.assertIsNone(kernel._windows_active_proc)
        self.assertFalse(kernel._windows_interrupted)

    @patch("gretl_kernel.kernel._WINDOWS", True)
    def test_successful_command_clears_active_process(self):
        kernel = self.make_kernel()
        kernel.wrapper.run_command.return_value = "result"
        self.assertEqual(GretlKernel._run_repl_command(kernel, "run test.inp"), "result")
        self.assertIsNone(kernel._windows_active_proc)
        kernel._request_windows_interrupt()
        kernel.wrapper.child.proc.terminate.assert_not_called()

    @patch("gretl_kernel.kernel._WINDOWS", False)
    def test_posix_execution_unchanged(self):
        kernel = self.make_kernel()
        kernel.wrapper.run_command.return_value = "result"
        self.assertEqual(GretlKernel._run_repl_command(kernel, "run test.inp"), "result")
        kernel.wrapper.run_command.assert_called_once_with("run test.inp", timeout=None)
        kernel.wrapper.child.proc.terminate.assert_not_called()


    @patch("gretl_kernel.kernel._WINDOWS", False)
    @patch("gretl_kernel.kernel.ExceptionWrapper")
    def test_posix_interrupt_preserves_session_if_synchronized(self, error):
        kernel = Mock()
        GretlKernel._recover_interrupt(kernel)
        kernel.wrapper.interrupt.assert_called_once_with()
        kernel.restart_kernel.assert_not_called()
        error.assert_called_once_with("KeyboardInterrupt", "Execution interrupted", [])

    @patch("gretl_kernel.kernel._WINDOWS", False)
    @patch("gretl_kernel.kernel.ExceptionWrapper")
    def test_posix_interrupt_resets_on_failed_recovery(self, error):
        for exc in (pexpect.EOF("child exited"), pexpect.TIMEOUT("no prompt"),
                    OSError("closed descriptor")):
            with self.subTest(exc=type(exc).__name__):
                kernel = Mock()
                kernel.wrapper.interrupt.side_effect = exc
                error.reset_mock()
                GretlKernel._recover_interrupt(kernel)
                kernel.restart_kernel.assert_called_once_with()
                error.assert_called_once_with(
                    "KeyboardInterrupt",
                    "Execution interrupted; gretl session reset (previous state lost)",
                    [],
                )


if __name__ == "__main__":
    unittest.main()
