"""Regression tests for the ipykernel shutdown ordering workaround."""

import unittest
from unittest.mock import Mock, patch

from ipykernel.kernelapp import IPKernelApp

from gretl_kernel.app import GretlKernelApp


class AppShutdownTests(unittest.TestCase):
    def setUp(self):
        self.app = GretlKernelApp()

    def test_iopub_stop_callback_removed_after_initialization(self):
        iopub = Mock()
        marker = object()

        def initialize(*args, **kwargs):
            self.app.iopub_thread = iopub
            return marker

        with patch.object(IPKernelApp, "init_iopub", side_effect=initialize) as init, \
                patch("gretl_kernel.app.atexit.unregister") as unregister:
            self.assertIs(self.app.init_iopub("context"), marker)
            init.assert_called_once_with("context")
            unregister.assert_called_once_with(iopub.stop)

    def test_message_threads_joined_before_base_close(self):
        calls = Mock()
        self.app.control_thread = calls.control
        self.app.shell_channel_thread = calls.shell
        calls.control.is_alive.return_value = True
        calls.shell.is_alive.return_value = True

        with patch.object(IPKernelApp, "close", new=calls.close):
            self.app.close()

        from unittest.mock import call
        self.assertEqual(calls.mock_calls, [
            call.control.is_alive(),
            call.control.stop(),
            call.control.join(),
            call.shell.is_alive(),
            call.shell.stop(),
            call.shell.join(),
            call.close(),
        ])

    def test_no_shell_thread_on_older_ipykernel(self):
        control = Mock()
        control.is_alive.return_value = True
        self.app.control_thread = control
        self.app.shell_channel_thread = None
        with patch.object(IPKernelApp, "close") as close:
            self.app.close()
        control.stop.assert_called_once_with()
        control.join.assert_called_once_with()
        close.assert_called_once_with()

    def test_stopped_threads_are_not_stopped_again(self):
        control, shell = Mock(), Mock()
        control.is_alive.return_value = False
        shell.is_alive.return_value = False
        self.app.control_thread = control
        self.app.shell_channel_thread = shell
        with patch.object(IPKernelApp, "close") as close:
            self.app.close()
        control.stop.assert_not_called()
        control.join.assert_not_called()
        shell.stop.assert_not_called()
        shell.join.assert_not_called()
        close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
