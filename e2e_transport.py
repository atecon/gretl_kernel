"""Portable Jupyter transport smoke test (no gnuplot or /proc required)."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from jupyter_client import KernelManager

from e2e_test import run_cell, shutdown_kernel


def main():
    with TemporaryDirectory(prefix="gretl transport ") as tmp:
        workdir = Path(tmp)
        # Force the kernel's generated cell scripts into a path with spaces.
        env = dict(os.environ, TMPDIR=tmp, TEMP=tmp, TMP=tmp)
        km = KernelManager(kernel_name="gretl")
        km.start_kernel(cwd=tmp, env=env)
        kc = km.client()
        kc.start_channels()
        passed = 0

        def check(label, condition, result):
            nonlocal passed
            if not condition:
                raise AssertionError(f"{label}: {result!r}")
            passed += 1
            print(f"PASS: {label}")

        def execute(label, code, expected=None, error=None):
            result = run_cell(kc, code, timeout=30)
            if error is not None:
                check(label, result["status"] == "error" and
                      any(name == error for name, _ in result["errors"]), result)
            else:
                text = (result["stdout"] + "\n".join(result["results"])).strip()
                check(label, result["status"] == "ok" and not result["errors"]
                      and (expected is None or text == expected), result)

        try:
            kc.wait_for_ready(timeout=60)
            execute("temporary path with spaces",
                    'printf "%g\\n", 123', "123")
            execute("no spurious output", "scalar x = 123", "")
            execute("persistent state", 'printf "VALUE=%g\\n", x', "VALUE=123")
            execute("state modified in another cell", "x = x + 1", "")
            execute("decimal point", 'printf "%g\\n", x/8', "15.5")
            value = "Zażółć gęślą jaźń — α β γ"
            execute("UTF-8 cell script", f'printf "{value}\\n"', value)
            execute("syntax error", "this is @@@ not valid hansl", error="HanslSyntaxError")
            execute("state after error", 'printf "%g\\n", x', "124")
            execute("undefined symbol", "print nosuchvar", error="HanslNameError")
            execute("state after second error", 'printf "%g\\n", x', "124")
            execute("restart", "%restart")
            execute("old state removed", "print x", error="HanslNameError")
            execute("new session", 'printf "FRESH=%g\\n", 456', "FRESH=456")
            check("temporary cell scripts removed",
                  not list(workdir.glob("gretl_cell_*.inp")), list(workdir.iterdir()))
        finally:
            returncode = shutdown_kernel(km, kc)
        check("kernel exited cleanly", returncode == 0, returncode)
        print(f"\n=== {passed} passed, 0 failed ===")


if __name__ == "__main__":
    main()
