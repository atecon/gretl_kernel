# Test an installed gretl_kernel wheel on native Windows (PowerShell 7).
# Usage: ./scripts/test_wheel.ps1 -Wheel WHEEL -Sdist SDIST
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Wheel,
    [Parameter(Mandatory = $true)][string]$Sdist,
    [string]$Python = "python",
    [string]$ExpectedSha256 = "",
    [switch]$KeepTemp
)

$ErrorActionPreference = "Stop"
# Handle native exit codes explicitly, including on PS7 versions with
# PSNativeCommandUseErrorActionPreference enabled.
$PSNativeCommandUseErrorActionPreference = $false

function Invoke-TestPython {
    param([string]$Exe, [string[]]$ArgList)
    & $Exe @ArgList
    if ($LASTEXITCODE -ne 0) {
        throw "Python failed (exit $LASTEXITCODE): $($ArgList -join ' ')"
    }
}

$Wheel = (Resolve-Path -LiteralPath $Wheel).Path
$Sdist = (Resolve-Path -LiteralPath $Sdist).Path
$Python = (Get-Command $Python -CommandType Application -ErrorAction Stop |
    Select-Object -First 1).Source
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("gretl-release-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$envNames = @("PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "JUPYTER_PATH")
$previous = @{}
foreach ($name in $envNames) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}
$pushed = $false
try {
    [Environment]::SetEnvironmentVariable("PYTHONPATH", $null, "Process")
    [Environment]::SetEnvironmentVariable("PYTHONHOME", $null, "Process")
    $env:PYTHONNOUSERSITE = "1"

    # Extract the test suite only, not the importable package source.
    $extract = @'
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
'@
    # The here-string is ASCII and Python reads it from standard input.
    $extract | & $Python - $Wheel $Sdist $work $ExpectedSha256
    if ($LASTEXITCODE -ne 0) { throw "Distribution validation failed" }

    Invoke-TestPython $Python @("-m", "venv", (Join-Path $work "venv"))
    $testPython = Join-Path $work "venv\Scripts\python.exe"
    $env:JUPYTER_PATH = Join-Path $work "venv\share\jupyter"
    Push-Location -LiteralPath $work
    $pushed = $true

    Invoke-TestPython $testPython @("-m", "pip", "install", "${Wheel}[test]")
    Invoke-TestPython $testPython @("-m", "pip", "check")
    Invoke-TestPython $testPython @("-m", "gretl_kernel.install", "--sys-prefix")

    $verify = @'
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
'@
    $verify | & $testPython -
    if ($LASTEXITCODE -ne 0) { throw "Installed kernel validation failed" }

    Invoke-TestPython $testPython @("-m", "unittest", "discover", "-s", "tests", "-v")
    foreach ($script in @("tests/e2e/e2e_transport.py", "tests/e2e/e2e_test.py", "tests/e2e/e2e_lifecycle.py", "tests/e2e/e2e_interrupt.py")) {
        Invoke-TestPython $testPython @($script)
    }
    Write-Host "`nPASS: all release test suites completed successfully."
}
finally {
    if ($pushed) { Pop-Location }
    foreach ($name in $envNames) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], "Process")
    }
    if ($KeepTemp) {
        Write-Host "Test directory retained: $work"
    }
    else {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction Continue
    }
}
