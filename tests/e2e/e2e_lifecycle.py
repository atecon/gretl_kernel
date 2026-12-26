"""Portable lifecycle regression tests using a real Jupyter kernel and psutil."""

import os
from pathlib import Path
import tempfile
import time

import psutil
from jupyter_client.manager import KernelManager

from e2e_test import run_cell, shutdown_kernel


def children(pid):
    """Return direct gretlcli children, identified by executable name."""
    try:
        processes = psutil.Process(pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return set()
    result = set()
    for child in processes:
        try:
            if child.name().lower() in ("gretlcli", "gretlcli.exe"):
                result.add(child.pid)
        except psutil.NoSuchProcess:
            pass
    return result


def gone(pid):
    return not psutil.pid_exists(pid)


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return bool(predicate())


def main():
    passed = failed = 0

    def check(label, ok, detail=''):
        nonlocal passed, failed
        if ok:
            passed += 1
            print(f'  PASS  {label}', flush=True)
        else:
            failed += 1
            print(f'  FAIL  {label}: {detail}', flush=True)

    with tempfile.TemporaryDirectory(prefix='gretl_lifecycle_') as root:
        work = Path(root) / 'work'
        scratch = Path(root) / 'tmp'
        work.mkdir()
        scratch.mkdir()
        km = KernelManager(kernel_name='gretl')
        kc = None
        def plot_dirs():
            return set(scratch.glob('gretl_kernel_plots_*'))

        def scripts():
            return list(scratch.glob('gretl_cell_*.inp'))

        try:
            km.start_kernel(
                cwd=str(work),
                env={**os.environ, 'TMPDIR': str(scratch),
                     'TEMP': str(scratch), 'TMP': str(scratch)},
            )
            kernel_pid = km.provisioner.pid
            kc = km.client()
            kc.start_channels()
            kc.wait_for_ready(timeout=90)
            seen = set()
            for i in range(3):
                print(f'--- restart cycle {i + 1} ---', flush=True)
                r = run_cell(kc, 'nulldata 10\nseries lifecycle_x = 123\n'
                             'scalar lifecycle_s = 456\n'
                             'function scalar lifecycle_f ()\nreturn 789\nend function\n'
                             f'store lifecycle_{i}.gdt')
                check('session initialized', r['status'] == 'ok', r)
                pids = children(kernel_pid)
                dirs = plot_dirs()
                seen.update(pids)
                check('exactly one gretlcli', len(pids) == 1, pids)
                check('exactly one private plot directory', len(dirs) == 1, dirs)
                check('cell scripts removed', not scripts(), scripts())
                r = run_cell(kc, '%restart')
                check('restart status', r['status'] == 'ok', r)
                check('old process gone', wait_for(lambda: all(gone(p) for p in pids)), pids)
                check('old plot directory removed', wait_for(lambda: all(not d.exists() for d in dirs)), dirs)
                for name, code in [('scalar', 'print lifecycle_s'),
                                   ('series', 'print lifecycle_x'),
                                   ('function', 'scalar probe = lifecycle_f()')]:
                    r = run_cell(kc, code)
                    check(f'{name} absent after restart', r['status'] == 'error', r)
                r = run_cell(kc, 'scalar fresh = 321\nprint fresh')
                text = r['stdout'] + ' '.join(r['results'])
                check('fresh session usable', r['status'] == 'ok' and '321.000' in text, r)
                new_pids = children(kernel_pid)
                seen.update(new_pids)
                check('one new process', len(new_pids) == 1 and not (new_pids & pids), new_pids)
                check('one new plot directory', len(plot_dirs()) == 1 and not (plot_dirs() & dirs), plot_dirs())
                check('user dataset preserved', (work / f'lifecycle_{i}.gdt').is_file())
            print('--- graceful shutdown ---', flush=True)
            returncode = shutdown_kernel(km, kc)
            kc = None
            check('kernel exited cleanly', returncode == 0, returncode)
            check('kernel process gone', wait_for(lambda: gone(kernel_pid)), kernel_pid)
            check('all observed gretlcli processes gone', wait_for(lambda: all(gone(p) for p in seen)), seen)
            check('private plot directories removed', not plot_dirs(), plot_dirs())
            check('cell scripts removed', not scripts(), scripts())
            check('user dataset preserved', (work / f'lifecycle_{i}.gdt').is_file())
        finally:
            if kc is not None:
                kc.stop_channels()
            if km.has_kernel:
                km.shutdown_kernel(now=True)
    print(f'\n=== {passed} passed, {failed} failed ===')
    return int(failed != 0)


if __name__ == '__main__':
    raise SystemExit(main())
