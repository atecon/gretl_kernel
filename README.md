# gretl_kernel

A Jupyter kernel for **hansl**, the scripting language of
[gretl](https://gretl.sourceforge.net/) (GNU Regression, Econometrics and
Time-series Library).

It works by driving a single persistent `gretlcli` process, so datasets,
series, matrices, functions and estimated models all persist across notebook
cells the way you would expect.

Built on [MetaKernel](https://github.com/Calysto/metakernel)'s
`ProcessMetaKernel`, the same foundation used by `octave_kernel` and
`gnuplot_kernel`.

## Requirements

* Python 3.11+ (MetaKernel 1.0.7 or later).
* A Jupyter frontend, such as JupyterLab or Jupyter Notebook, installed separately.
* **gretl 2026e or later**, with a working `gretlcli` on `PATH`.
  Override the location with the `GRETLCLI_EXECUTABLE` environment variable.
  On macOS, the kernel also supports the standard Gretl.app bundle
  at `/Applications/Gretl.app/Contents/Resources/bin/`, preferring the
  `gretlcli.sh` launcher when available.
  Check the installed version with `gretlcli --version`. Distribution packages
  may be older than the required version.
  Development builds such as `2026e-git` must include the upstream fix that
  suppresses the dataset replacement confirmation when executing scripts via
  `run` (the `!runit` condition in `maybe_abort_open()`). The release string
  alone cannot distinguish development builds before and after that fix.
* For native Windows, the gretl build must also support redirected stdin/stdout
  without readline's terminal editing and input echo. Older Windows builds may
  have the correct version string but lack this change, and are not supported.
  In particular, validate development builds before relying on them.
* For inline plots, install gnuplot with SVG and PNG (pngcairo) terminals.
  On POSIX, the kernel uses `gnuplot` on `PATH`; on macOS it also checks
  `/Applications/Gretl.app/Contents/Resources/bin/gnuplot` when needed.
  On Windows it accepts
  `gnuplot.exe` or `wgnuplot.exe` on `PATH` or beside the gretl executable
  (including its `bin` subdirectory). For explicitly named image files,
  gretl itself must also be configured with a valid gnuplot executable.

Cross-platform integration testing with gretl 2026e-git,
including the required upstream fixes, has covered:

- Linux (Debian, x86-64), Python 3.12.
- Native Windows (x86-64), Python 3.14.
- macOS Catalina (x86-64), Python 3.11.

Other configurations have not undergone the same integration test campaign.

## Install

For the 0.1.0rc1 pre-release, once published on PyPI:

```bash
python -m pip install --pre gretl_kernel==0.1.0rc1
python -m gretl_kernel.install        # register the kernelspec
```

For development versions, or before the first PyPI release, install from a
local clone of this repository:

```bash
git clone https://github.com/atecon/gretl_kernel.git
cd gretl_kernel
python -m pip install .
python -m gretl_kernel.install        # register the kernelspec
```

`python -m pip install .` copies the package into your environment. If
you're working on `gretl_kernel` itself and want code changes to take effect
immediately without reinstalling, use an editable install instead:

```bash
python -m pip install -e .
```

We use `python -m pip install ...` rather than a bare `pip install ...` on
purpose: it guarantees the install lands in the *same* Python environment as
the `python -m gretl_kernel.install` command that follows. Mixing a `pip`
from one environment (a virtualenv, pyenv, conda, etc.) with a `python` from
another is the most common cause of installs silently succeeding but the
kernel command failing afterward.

Then pick **gretl (hansl)** from Jupyter's kernel list. If the kernel is
installed in a virtual environment used to launch Jupyter, you can register
it just in that environment with:

```bash
python -m gretl_kernel.install --sys-prefix
```

For example, to install and launch JupyterLab in the same environment:

```bash
python -m pip install jupyterlab
python -m jupyterlab
```

### Native Windows (PowerShell)

Install gretl and gnuplot first, and verify that the executables are accessible.
If gretl is not on `PATH`, specify its actual location before launching Jupyter:

```powershell
$env:GRETLCLI_EXECUTABLE = "C:\Program Files\gretl\gretlcli.exe"
& $env:GRETLCLI_EXECUTABLE --version
Get-Command gnuplot.exe, wgnuplot.exe -ErrorAction SilentlyContinue
python -m gretl_kernel.install --sys-prefix
```

Adjust the example path to your installation. The environment variable applies
to the current PowerShell session and its child processes. If neither gnuplot
command is on `PATH`, the kernel also looks in the gretl installation locations
listed under Requirements. Check gretl's own gnuplot configuration (the Hansl
accessor `$gnuplot`) if explicitly named PNG or SVG files fail to render.

The Windows transport uses pipes instead of a POSIX pseudo-terminal. It
registers a message-mode interrupt handler, so reinstall the kernelspec when
upgrading from a kernel registered before Windows support was added.

### Troubleshooting: `ModuleNotFoundError: No module named 'gretl_kernel'`

If `python -m gretl_kernel.install` fails with this error even though the
`pip install` step reported success, it means the two commands ran under
different Python interpreters/environments — e.g. `pip install .` was run
inside an activated virtualenv, but `python -m gretl_kernel.install` was run
later in a shell without that virtualenv active (or with a different
`python` on `PATH`). Reinstall and invoke with the exact same interpreter:

```bash
python -m pip install .
python -m gretl_kernel.install
```

If you use a virtualenv, make sure it's activated in whichever shell you run
`python -m gretl_kernel.install` from. To check where a package actually
landed, run:

```bash
python -c "import gretl_kernel; print(gretl_kernel.__file__)"
```

using the same `python` you intend to run the install command with — if
this raises `ModuleNotFoundError` too, you've found the mismatched
interpreter.

## Features

* Persistent session — state carries across cells.
* Multi-line hansl blocks (`loop … endloop`, `function … end function`,
  `if … endif`) work without any extra ceremony, because each cell is submitted
  as a complete script.
* hansl errors render as proper Jupyter errors with a meaningful `ename`
  (`HanslSyntaxError`, `HanslNameError`, `HanslDataError`).
* Inline plots: `gnuplot`, `freq`, `boxplot` and other plot-producing commands
  render as PNG/SVG in the cell output — including bare commands with no
  `--output=`/`--plot=` of their own, which would otherwise pop up gretl's
  external gnuplot window.
* Plots default to SVG at 480×300 and are always rendered at their true
  requested resolution (gnuplot is driven directly with an explicit
  `size W,H`, not stretched after the fact). Configurable via MetaKernel's
  standard `%plot` magic, e.g. `%plot -w 800 -h 400` or
  `%plot --format=png -w 800 -h 400`.
* Tab completion over hansl commands, functions and `$accessors`.
* `help <command>` inspection via Shift-Tab.

## Magics

`gretl_kernel` inherits MetaKernel's built-in magics. Most work out of the box
with no gretl-specific glue — a few of the most useful for hansl work:

* **`%run script.inp`** — run a standalone hansl script through the same
  pipeline as a notebook cell (plot capture, error handling, everything).
* **`%shell` / `!`** — a persistent bash shell (where bash is available),
  separate from the `gretlcli` session (e.g. `%shell ls *.gdt`).
* **`%%time`** — report wall-clock time for a cell, handy around a slow
  estimation or loop.
* **`%macro` / `%%macro`** — record a reusable snippet of hansl code under a
  name and replay it later without retyping it.
* **`%plot`** — configure inline plot size/format; see Features above.
* **`%restart`** — drop the current `gretlcli` session and start a fresh one
  (all session state is lost, same as restarting the kernel).

Run `%lsmagic` in a cell to see the full list, including generic helpers like
`%html`, `%latex`, `%dot`, `%cd`, `%ls`, `%download`, and `%load`/`%edit`/`%include`.

## How it works (and why it's built this way)

Several details of `gretlcli`'s behaviour make the naive approach break. These
were determined empirically against gretl 2023c and drive the design:

1. **The prompt is a bare `"? "`, which is unsafe to match on.** On a syntax
   error `gretlcli` echoes the offending line *prefixed with* `"? "`, and error
   context lines are prefixed with `"> "`. Using either as a pexpect prompt
   regex desynchronises the REPL by one command — every subsequent cell then
   shows the *previous* cell's output. This kernel therefore installs a unique
   marker string as the prompt via MetaKernel's `prompt_emit_cmd` mechanism.

2. **`set echo off` and `set messages off` are mandatory, not cosmetic.**
   Without them, `run <script>` echoes every script line prefixed with `"? "`,
   so an N-line cell emits N prompt-like tokens and desyncs the wrapper.

3. **One cell = one `run <tempfile>` command.** Feeding a multi-line block in
   line-by-line means tracking `gretlcli`'s `"> "` continuation prompt, which
   also desyncs. Writing the cell to a temp `.inp` file and issuing a single
   `run` avoids continuation prompts entirely — and is a natural fit, since
   Jupyter always submits complete cells.

4. **Errors go to stdout, not stderr,** so error detection cannot rely on the
   stream split. Instead each generated script ends with a unique sentinel
   `printf`. gretl aborts a script at the first error, so a missing sentinel
   means the cell failed. The end-of-output marker is a *separate* top-level
   command, so it still arrives even when the script aborted — no hangs.

5. **`TERM=dumb`** is set to suppress readline's bracketed-paste escape
   sequences (`\x1b[?2004h`) from polluting output.

## Known limitations

* `ename` classification is text-based (see point 4 above); gretl offers no
  machine-readable error channel.
* No dedicated hansl CodeMirror mode exists, so `octave` is used as the closest
  approximation for syntax highlighting.
* Interrupting a running Hansl cell on Windows terminates its gretlcli
  process and resets the Hansl session. All unsaved in-memory state is lost,
  but user files are not removed by the kernel. On POSIX the kernel attempts
  to interrupt and resynchronize the existing session; if gretlcli exits
  or its prompt cannot be recovered, the kernel resets the session instead.
  In either reset case, the next cell starts a fresh session and the
  interruption error explicitly reports the loss of state.
* Interrupt handling is for a running Hansl command. Blocking external
  programs launched by a script or plotting renderer are not covered by
  the interruption integration test.

## Development and testing

With a working gretl and gnuplot installation, install test dependencies,
register the kernel, and run the test suites from the repository root:

```bash
python -m pip install ".[test]"
python -m gretl_kernel.install --sys-prefix
python -m unittest discover -s tests -v
python tests/e2e/e2e_transport.py
python tests/e2e/e2e_test.py
python tests/e2e/e2e_lifecycle.py
python tests/e2e/e2e_interrupt.py
```

The same commands can be used in PowerShell. These tests cover the
Jupyter wire protocol, persistent state, Unicode and locale handling, inline
plots, working directories and preservation of user files, process cleanup,
and interruption. The process checks use psutil.

For a release build, use a clean checkout (or exclude local development
artifacts) and run:

```bash
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

The wheel contains the Python kernel, not native gretl or gnuplot executables;
those must be installed separately as described above.

## Changelog

### 0.1.0rc1

* First release candidate for PyPI.
* Added automatic discovery of the macOS Gretl.app bundle.
* Restored contextual Hansl help.
* Fixed kernel shutdown ordering to work around an ipykernel/ZeroMQ
  race condition (ipython/ipykernel#1569).
* Added cross-platform wheel validation with explicit kernel exit-code
  checks.

* Added native Windows support using pipe-based communication with gretlcli,
  automatic detection of the Windows gnuplot executable and message-mode
  interrupts.
* Fixed locale-dependent diagnostics and decimal separators, UTF-8 script
  encoding, and executable or script paths containing spaces.
* Preserved the session working directory and explicitly named images across
  cells, while keeping automatic plots private to the kernel session.
* Added version validation, lifecycle cleanup and cross-platform regression
  tests; failed interrupt recovery now resets the session instead of leaving
  an unusable wrapper.
* Plots from plot-producing commands with no explicit `--output=`/`--plot=`
  (e.g. bare `gnuplot y x`, `freq x`) now render inline instead of opening an
  external gnuplot window.
* Plot size and format are now configurable via the `%plot` magic (`-w`,
  `-h`, `--format=png`/`--format=svg`). Plots default to SVG at 480×300 and
  are rendered at that exact native resolution via gnuplot directly.
* Fixed: SVG plots had a fully transparent background (gnuplot's `svg`
  terminal default), which showed as a dark canvas in dark-themed
  notebooks; SVG output now gets an opaque white background, matching PNG.
* Fixed: `%restart` was a silent no-op (the base `restart_kernel()` hook was
  never overridden), which also meant the crash-recovery path for an
  unexpectedly-terminated `gretlcli` process didn't actually start a fresh
  one. Both now correctly drop and lazily recreate the session.

## Authors

- Artur Tarassow
- Marcin Błażejowski

## License

BSD 3-Clause.
