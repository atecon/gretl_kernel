"""Regression tests for contextual Hansl help."""

import unittest
from unittest.mock import Mock, patch

from gretl_kernel.kernel import GretlKernel


class GretlHelpTests(unittest.TestCase):

    def test_help_without_sentinel(self):
        for windows in (False, True):
            with self.subTest(windows=windows):
                with patch("gretl_kernel.kernel._WINDOWS", windows):
                    result = GretlKernel._clean_output(
                        None, "\n? OLS help text\n? ", ""
                    )
                    self.assertEqual(result, "OLS help text")

    def test_nonempty_sentinel_removed(self):
        result = GretlKernel._clean_output(
            None, "VALUE=123\nTEST_SENTINEL\n? ",
            "TEST_SENTINEL"
        )
        self.assertEqual(result, "VALUE=123")

    def test_contextual_help(self):
        kernel = Mock()
        kernel.wrapper.run_command.return_value = "\nOLS help text\n? "
        kernel._clean_output.side_effect = (
            lambda raw, sentinel:
                GretlKernel._clean_output(None, raw, sentinel)
        )

        result = GretlKernel.get_kernel_help_on(
            kernel, {"help_obj": "ols"}
        )

        self.assertEqual(result, "OLS help text")
        kernel.wrapper.run_command.assert_called_once_with(
            "help ols", timeout=30
        )


if __name__ == "__main__":
    unittest.main()
