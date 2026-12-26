#!/usr/bin/env bash
set -euo pipefail

srcdir="$(cd "$(dirname "$0")" && pwd)"
testdir="$(mktemp -d)"
trap 'rm -rf -- "$testdir"' EXIT

mkdir -p "$testdir/gretl with spaces"

ln -s "$(command -v gretlcli)" \
    "$testdir/gretl with spaces/gretlcli"

cp "$srcdir/e2e_test.py" "$srcdir/e2e_lifecycle.py" "$testdir/"

export PATH="$testdir/gretl with spaces:$PATH"

cd "$testdir"

command -v gretlcli
python -c 'import gretl_kernel; print(gretl_kernel.__file__)'

python e2e_test.py
python e2e_lifecycle.py
