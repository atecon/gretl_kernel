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

* Python 3.9+
* **gretl 2026e or later**, with a working `gretlcli` on `PATH`.
  Override the location with the `GRETLCLI_EXECUTABLE` environment variable.
  Check the installed version with `gretlcli --version`. Distribution packages
  may be older than the required version.
  Development builds such as `2026e-git` must include the upstream fix that
  suppresses the dataset replacement confirmation when executing scripts via
  `run` (the `!runit` condition in `maybe_abort_open()`). The release string
  alone cannot distinguish development builds before and after that fix.
* `gnuplot` on `PATH` if you want inline plots.

## Install

`gretl_kernel` is not yet published on PyPI. Once it is, installation will
simply be:

```bash
python -m pip install gretl_kernel
python -m gretl_kernel.install        # register the kernelspec
```

Until then, install from a local clone of this repository:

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

Then pick **gretl (hansl)** from Jupyter's kernel list.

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
* **`%shell` / `!`** — a persistent bash shell, separate from the `gretlcli`
  session (e.g. `%shell ls *.gdt`).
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
* Interrupting a long-running estimation relies on `SIGINT` reaching
  `gretlcli`; behaviour on Windows is untested.

## Changelog

### Unreleased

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

## License

BSD 3-Clause.
