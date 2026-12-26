#!/usr/bin/env bash
# Test an installed gretl_kernel wheel on Linux or macOS.
# Usage: ./scripts/test_wheel.sh WHEEL SDIST
# Optional: PYTHON=python3.12 EXPECTED_SHA256=... KEEP_TEMP=1
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: $0 WHEEL SDIST" >&2
    exit 2
fi

base_python="${PYTHON:-python3}"
wheel="$("$base_python" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' "$1")"
sdist="$("$base_python" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' "$2")"
work="$(mktemp -d)"
cleanup() {
    if [[ "${KEEP_TEMP:-0}" == 1 ]]; then
        printf 'Test directory retained: %s\n' "$work"
    else
        rm -rf -- "$work"
    fi
}
trap cleanup EXIT

# Don't inherit a local source tree or Python home from the caller.
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1

# Extract the test suite only, not the importable package source.
"$base_python" - "$wheel" "$sdist" "$work" "${EXPECTED_SHA256:-}" <<'PY_EXTRACT'
import hashlib
import pathlib
import sys
import tarfile
import zipfile

wheel, sdist, dest = map(pathlib.Path, sys.argv[1:4])
expected = sys.argv[4].lower() if len(sys.argv) > 4 else ""
actual = hashlib.sha256(wheel.read_bytes()).hexdigest()
print("Wheel SHA-256:", actual, flush=True)
if expected and actual != expected:
    raise SystemExit("ERROR: unexpected wheel SHA-256")
print("sdist SHA-256:", hashlib.sha256(sdist.read_bytes()).hexdigest(), flush=True)

scripts = (
    "tests/e2e/e2e_test.py", "tests/e2e/e2e_transport.py",
    "tests/e2e/e2e_lifecycle.py", "tests/e2e/e2e_interrupt.py",
)
with zipfile.ZipFile(wheel) as z, tarfile.open(sdist, "r:gz") as t:
    metadata = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
    pkginfo = [m for m in t.getmembers()
               if m.isfile() and len(pathlib.PurePosixPath(m.name).parts) == 2
               and m.name.endswith("/PKG-INFO")]
    if len(metadata) != 1 or len(pkginfo) != 1:
        raise SystemExit("ERROR: invalid distribution metadata")
    if z.read(metadata[0]) != t.extractfile(pkginfo[0]).read():
        raise SystemExit("ERROR: wheel and source distribution metadata differ")
    root = pathlib.PurePosixPath(pkginfo[0].name).parts[0]
    for name in z.namelist():
        if name.startswith("gretl_kernel/") and name.endswith(".py"):
            if z.read(name) != t.extractfile(root + "/" + name).read():
                raise SystemExit("ERROR: source mismatch: " + name)
    names = list(scripts)
    names += sorted(
        str(pathlib.PurePosixPath(m.name).relative_to(root))
        for m in t.getmembers()
        if m.isfile()
        and len(pathlib.PurePosixPath(m.name).parts) == 3
        and pathlib.PurePosixPath(m.name).parts[:2] == (root, "tests")
        and pathlib.PurePosixPath(m.name).name.startswith("test_")
        and pathlib.PurePosixPath(m.name).suffix == ".py"
    )
    if len(names) == len(scripts):
        raise SystemExit("ERROR: no unit tests in source distribution")
    for name in names:
        member = t.getmember(root + "/" + name)
        if not member.isfile():
            raise SystemExit("ERROR: test is not a regular file: " + name)
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(t.extractfile(member).read())
print("Extracted test files:", len(names), flush=True)
PY_EXTRACT

"$base_python" -m venv "$work/venv"
test_python="$work/venv/bin/python"
export JUPYTER_PATH="$work/venv/share/jupyter"
cd "$work"
"$test_python" -m pip install "$wheel[test]"
"$test_python" -m pip check
"$test_python" -m gretl_kernel.install --sys-prefix
"$test_python" - <<'PY_VERIFY'
import os
import pathlib
import platform
import sys
from importlib.metadata import version
import gretl_kernel
from jupyter_client import KernelManager

print("Platform:", platform.platform(), platform.machine())
print("Python:", sys.executable, sys.version.split()[0])
print("Package:", gretl_kernel.__file__)
print("Version:", version("gretl_kernel"))
prefix = pathlib.Path(sys.prefix).resolve()
package = pathlib.Path(gretl_kernel.__file__).resolve()
if not package.is_relative_to(prefix):
    raise SystemExit("ERROR: package is outside the test environment")
ks = KernelManager(kernel_name="gretl").kernel_spec
print("Kernel:", ks.argv)
print("Interrupt mode:", ks.interrupt_mode)
if os.path.normcase(os.path.abspath(ks.argv[0])) != os.path.normcase(os.path.abspath(sys.executable)):
    raise SystemExit("ERROR: kernelspec points to another interpreter")
if ks.interrupt_mode != ("message" if os.name == "nt" else "signal"):
    raise SystemExit("ERROR: unexpected interrupt mode")
PY_VERIFY

"$test_python" -m unittest discover -s tests -v
for script in tests/e2e/e2e_transport.py tests/e2e/e2e_test.py tests/e2e/e2e_lifecycle.py tests/e2e/e2e_interrupt.py; do
    "$test_python" "$script"
done
printf '\nPASS: all release test suites completed successfully.\n'
