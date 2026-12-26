"""Install the gretl kernelspec so Jupyter can discover this kernel.

Usage::

    python -m gretl_kernel.install            # install for current user
    python -m gretl_kernel.install --sys-prefix
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from jupyter_client.kernelspec import KernelSpecManager

KERNEL_NAME = "gretl"

KERNEL_JSON = {
    "argv": [sys.executable, "-m", "gretl_kernel", "-f", "{connection_file}"],
    "display_name": "gretl (hansl)",
    "language": "hansl",
    "metadata": {"debugger": False},
}
if os.name == "nt":
    KERNEL_JSON["interrupt_mode"] = "message"


def _write_kernelspec(target_dir: str) -> None:
    with open(os.path.join(target_dir, "kernel.json"), "w") as fh:
        json.dump(KERNEL_JSON, fh, sort_keys=True, indent=2)
    # Copy logos if present in the package.
    here = os.path.dirname(__file__)
    images = os.path.join(here, "images")
    if os.path.isdir(images):
        import shutil

        for name in ("logo-32x32.png", "logo-64x64.png", "logo-svg.svg"):
            src = os.path.join(images, name)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(target_dir, name))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the gretl Jupyter kernel.")
    location = parser.add_mutually_exclusive_group()
    location.add_argument(
        "--user",
        action="store_true",
        help="Install to the per-user kernel registry (default).",
    )
    location.add_argument(
        "--sys-prefix",
        action="store_true",
        help="Install to sys.prefix (useful inside a virtualenv or conda env).",
    )
    location.add_argument(
        "--prefix",
        help="Install under this prefix.",
    )
    args = parser.parse_args(argv)

    if not (args.sys_prefix or args.prefix):
        args.user = True

    with tempfile.TemporaryDirectory() as td:
        os.chmod(td, 0o755)
        _write_kernelspec(td)
        dest = KernelSpecManager().install_kernel_spec(
            td,
            kernel_name=KERNEL_NAME,
            user=args.user,
            prefix=sys.prefix if args.sys_prefix else args.prefix,
        )
    print(f"Installed gretl kernelspec to {dest}")
    return 0
