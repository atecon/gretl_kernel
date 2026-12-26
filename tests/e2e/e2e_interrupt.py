"""Integration test for interruption of gretlcli on Windows and POSIX."""

import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil
from jupyter_client import KernelManager

from e2e_test import run_cell, shutdown_kernel


def main():
    passed = 0

    def check(label, condition, detail=None):
        nonlocal passed
        if not condition:
            raise AssertionError(f"{label}: {detail!r}")
        passed += 1
        print(f"PASS: {label}", flush=True)

    def gretl_processes(pid):
        return [
            p for p in psutil.Process(pid).children(recursive=True)
            if p.name().lower() in ("gretlcli.exe", "gretlcli")
        ]

    with TemporaryDirectory(prefix="gretl_interrupt_") as tmp:
        root = Path(tmp)
        km = KernelManager(kernel_name="gretl")
        expected_mode = "message" if os.name == "nt" else "signal"
        check("kernelspec uses expected interrupt mode",
              km.kernel_spec.interrupt_mode == expected_mode, km.kernel_spec.interrupt_mode)
        km.start_kernel(cwd=tmp, env={**os.environ, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp})
        kc = km.client()
        kc.start_channels()
        observed = []
        completed = False
        try:
            kc.wait_for_ready(timeout=30)
            r = run_cell(kc, "scalar previous = 123")
            check("session initialized", r["status"] == "ok", r)
            old = gretl_processes(km.provisioner.pid)
            observed.extend(old)
            check("exactly one original gretlcli", len(old) == 1, old)
            msg_id = kc.execute(
                "nulldata 5\n"
                "series x = 1\n"
                "store started.gdt\n"
                "loop i=1..1000000000 --quiet\n"
                "  scalar counter = i\n"
                "endloop\n"
            )
            deadline = time.monotonic() + 15
            while not (root / "started.gdt").is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            check("long-running cell started", (root / "started.gdt").is_file())

            km.interrupt_kernel()
            while True:
                reply = kc.get_shell_msg(timeout=45)
                if reply["parent_header"].get("msg_id") == msg_id:
                    break
            content = reply["content"]
            check("execution interrupted", content["status"] == "error"
                  and content.get("ename") == "KeyboardInterrupt", content)
            reset = "state lost" in content.get("evalue", "")
            check("interruption outcome explicitly reported",
                  reset or (os.name != "nt" and content.get("evalue") == "Execution interrupted"),
                  content)
            check("original gretlcli has expected lifetime",
                  old[0].is_running() != reset, old)
            check("old cell scripts removed", not list(root.glob("gretl_cell_*.inp")))
            check("plot directory lifetime matches session",
                  len(list(root.glob("gretl_kernel_plots_*"))) == (0 if reset else 1))

            r = run_cell(kc, r'printf "NEW_OK\n"', timeout=30)
            check("new cell works", r["status"] == "ok" and "NEW_OK" in r["results"], r)
            new = gretl_processes(km.provisioner.pid)
            observed.extend(new)
            check("exactly one usable gretlcli",
                  len(new) == 1 and (new[0].pid != old[0].pid) == reset, new)
            r = run_cell(kc, "print previous")
            if reset:
                check("previous session cleared", r["status"] == "error"
                      and any(name == "HanslNameError" for name, _ in r["errors"]), r)
            else:
                check("previous session preserved", r["status"] == "ok"
                      and "123.000" in (r["stdout"] + " ".join(r["results"])), r)
            check("user dataset preserved", (root / "started.gdt").is_file())
            completed = True
        finally:
            # Remember any processes from this kernel for emergency cleanup.
            try:
                observed.extend(gretl_processes(km.provisioner.pid))
            except psutil.NoSuchProcess:
                pass
            returncode = shutdown_kernel(km, kc, completed=completed)
            if not completed:
                for p in observed:
                    if p.is_running():
                        try:
                            p.terminate()
                            p.wait(timeout=5)
                        except psutil.NoSuchProcess:
                            pass

        check("kernel exited cleanly", returncode == 0, returncode)
        check("all observed gretlcli processes gone", all(not p.is_running() for p in observed))
        check("private plot dirs removed", not list(root.glob("gretl_kernel_plots_*")))
        check("cell scripts removed", not list(root.glob("gretl_cell_*.inp")))
        check("user dataset still preserved", (root / "started.gdt").is_file())
    print(f"\n=== {passed} passed, 0 failed ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
