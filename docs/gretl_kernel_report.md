# Building a Jupyter Kernel for gretl (hansl) on MetaKernel + `gretlcli`

**Status: built and verified.** This report supersedes both earlier versions. The
kernel is implemented as a `metakernel.ProcessMetaKernel` subclass driving a single
persistent `gretlcli` process, and passes 15/15 end-to-end tests over the real
Jupyter wire protocol. `gretl4py` is not used at any stage, per project decision.

> **Evidence basis.** gretl 2023c (`gretlcli`), gnuplot 6.0, `metakernel` 1.0.0 and
> `pexpect` 4.9.0 were installed in the research sandbox, so the behavioural claims
> below were **measured, not inferred**. Every `[VERIFY LIVE]` item from the first
> version of this report has been replaced by a tested result. Where something
> remains untested (Windows, interrupt semantics), it is marked **[UNTESTED]**.

---

## TL;DR

- **Architecture**: one long-lived `gretlcli -q` process under `pexpect`, wrapped by
  MetaKernel's `REPLWrapper`, with each notebook cell written to a temporary `.inp`
  file and executed via a single `run <file>` command.
- **Four non-obvious `gretlcli` behaviours will break a naive implementation.** All
  four were reproduced and fixed; they are the substance of this report (§3).
- **Everything works**: cross-cell state, multi-line `loop`/`function` blocks, errors
  as red Jupyter tracebacks with meaningful `ename`s, real OLS on bundled datasets,
  and inline gnuplot PNGs via `display_data`.
- **MetaKernel is a good fit and is actively maintained** — `Calysto/metakernel`
  v1.0.5.dev0 (last commit 2026-08-10) and `Calysto/octave_kernel` v1.1.1.dev0
  (2026-08-12). `octave_kernel` is the right template, especially for plot capture.

---

## 1. Why MetaKernel, and what it actually gives you

MetaKernel is a three-layer stack; you only implement the innermost hook.

**`MetaKernel(Kernel)`** implements Jupyter's `do_execute` for you and handles the
message protocol: parsing `%magic` syntax, maintaining `_`/`__`/`_i` history
variables, and deciding whether a returned value becomes an `execute_result`, a
`display_data`, or an `error` IOPub message. Its dispatch (from source) is:

```python
if isinstance(retval, ExceptionWrapper):
    self.kernel_resp["status"] = "error"
    self.send_response(self.iopub_socket, "error", content)
elif _is_mime_bundle(retval):
    self.send_response(self.iopub_socket, "execute_result", content)
else:
    data = self._display_formatter.format(retval)
    self.send_response(self.iopub_socket, "execute_result", content)
```

So returning a string, a mime-bundle, or an `ExceptionWrapper(ename, evalue,
traceback)` is sufficient to get correct rendering. You also inherit `self.Print()`,
`self.Error()`, `self.Display()`, tab-completion and help hooks, and ~30 built-in
magics (`%%file`, `%shell`, `%help`, `%plot`, …).

**`ProcessMetaKernel(MetaKernel)`** adds external-REPL management. It requires
`makeWrapper() -> REPLWrapper` and provides a `do_execute_direct` that calls
`wrapper.run_command(code, stream_handler=self.Write, ...)`, plus interrupt/EOF
handling and `restart_kernel()`.

**`REPLWrapper`** is the pexpect engine. **Correction to a common description**: it
does *not* use a fresh per-cell UUID. It performs a **one-time prompt change** at
spawn — send one command that permanently sets the REPL's prompt to a unique
string, then every `run_command()` is just `sendline(code)` +
`expect(that_unique_regex)`. It also handles continuation prompts, `SIGINT`, and an
optional `stdin_handler`.

**How `octave_kernel` uses this** — the template we follow for plots. It runs the
code, then does a *separate* figure-collection pass:

```python
def do_execute_direct(self, code, silent=False):
    val = ProcessMetaKernel.do_execute_direct(self, code, silent=silent)
    if not silent:
        plot_dir = self.octave_engine.make_figures()
        if plot_dir:
            for image in self.octave_engine.extract_figures(plot_dir, True):
                self.Display(image)
    return val
```

`make_figures()` calls a companion `.m` script that exports every open figure
handle to a temp dir; `extract_figures()` globs that dir and wraps each file as
`IPython.display.Image`/`SVG`/`PDF`. **gretl is simpler**: hansl's `gnuplot`/`plot`
commands already take `--output=<path>`, so there is no "current figure" registry to
enumerate and no companion script is needed — just diff a per-cell temp directory.

---

## 2. `gretlcli` ground truth (measured)

Verified flag list from `gretlcli --help` (gretl 2023c):

```
 -b or --batch     Process a command script and exit.
 -r or --run       Run a script then hand control to command line.
 -m or --makepkg   Run a script and create a package from it.
 -i or --instpkg   Install a specified function package.
 -h or --help      Print this info and exit.
 -v or --version   Print version info and exit.
 -e or --english   Force use of English rather than translation.
 -q or --quiet     Print less verbose program information.
 -t or --tool      Operate silently.
Special batch-mode option:
 --scriptopt=<value>
```

- **Interactive prompt**: a bare `"? "`. **Continuation prompt** (inside
  `loop`/`function`): `"> "`.
- **Errors go to _stdout_, not stderr.** Confirmed by redirecting each stream
  separately: stderr was empty for both syntax and runtime errors. There is no
  machine-readable error channel.
- **A hansl error does not kill the session** — subsequent commands work against
  preserved state.
- **`catch` is per-command only**, and there is no `set halt_on_error` variable
  (`set: unknown variable 'halt_on_error'`), so global error-tolerance is not
  available.
- **Plots**: `gnuplot y x --output="f.png"` writes a real 640×480 PNG and prints
  `wrote /path/f.png`. Requires an external `gnuplot` binary on `PATH`.

---

## 3. The four gotchas (each reproduced, each fixed)

These are the substance of the design. A straightforward "wrap the REPL" attempt
fails on all four.

### 3.1 `"? "` is unsafe as a prompt regex → off-by-one desync

On a **syntax error**, gretlcli echoes the offending line *prefixed with* `"? "`:

```
RAW on syntax error: "? this is @@@ not valid hansl\r\nUnexpected symbol '@'\r\n? "
count of '? ': 2
```

Two prompt matches for one command. The wrapper consumes one too few, and **every
later cell displays the previous cell's output**. Reproduced directly:

```
1: 'Generated scalar a = 7\r\n'
2: '\r\n              a =  7.0000000\r\n'
3 (block): "Enter commands for loop...\r\n ... i =  2.0000000\r\n"
4: ''                                   <-- lost
5: '\r\n              a =  7.0000000\r\n'   <-- this is cell 4's output
6: '\r\n              a =  7.0000000\r\n'   <-- this is cell 5's output
```

Error *context* lines also begin with `"> "`, colliding with the continuation
prompt. **Fix**: don't match gretl's native prompts at all after startup. gretlcli
has no `PS1` equivalent, so drive startup manually against `"? "`, then hand the
live child to `REPLWrapper` with a unique marker emitted by `prompt_emit_cmd`:

```python
child = pexpect.spawnu(f"{exe} -q", echo=False, env={**os.environ, "TERM": "dumb"})
child.expect(r"\? ", timeout=30)
for c in ("set echo off", "set messages off"):
    child.sendline(c); child.expect(r"\? ", timeout=15)
wrapper = REPLWrapper(child, PROMPT_MARKER, None,
                      prompt_emit_cmd=f'printf "{PROMPT_MARKER}\\n"')
```

> **Note a subtle API trap**: passing `prompt_change_cmd=None` makes `REPLWrapper`
> *ignore* `new_prompt_regex` and keep the original `prompt_regex`. The marker must
> be passed as the `prompt_regex` positional argument, not as `new_prompt_regex`.

### 3.2 `set echo off` / `set messages off` are mandatory, not cosmetic

`run <script>` echoes every script line prefixed with `"? "`, so an N-line cell emits
N prompt-like tokens:

```
' /tmp/x.inp\r\n? scalar q = 5\r\nGenerated scalar q = 5\r\n? print q\r\n...\r\n? '
```

After `set echo off` + `set messages off`, the same script yields exactly one
trailing prompt and nothing but real output:

```
'\r\n              q =  5.0000000\r\n\r\n              i =  1.0000000\r\n...\r\n? '
```

Both are session-global and persist for the process's lifetime, so they are issued
once at startup.

### 3.3 One cell = one `run <tempfile>` (not line-by-line)

Feeding a multi-line block in line-by-line requires tracking the `"> "` continuation
prompt, which desyncs as in §3.1. Writing the whole cell to a temp `.inp` and issuing
a single `run <file>` removes continuation prompts from the picture entirely — and
fits Jupyter naturally, since cells are always submitted complete on Shift+Enter.
This also makes `do_is_complete` largely unnecessary.

### 3.4 Error detection needs an in-script sentinel

Because errors go to stdout (§2), the stream split can't be used. Solution: append a
unique sentinel `printf` as the script's **last** line. gretl aborts a script at the
first error, so **a missing sentinel means the cell failed**. Crucially, the
end-of-output marker is a *separate top-level command*, so it still arrives after an
abort — no hangs. Verified across the full matrix:

| cell | sentinel present | result |
|---|---|---|
| `scalar a = 7; print a` | yes | ok |
| `this is @@@ not valid hansl` | no | error |
| `print a` (after error) | yes | **state intact** |
| `print nosuchvar` | no | error |
| `loop i=1..2 … endloop` | yes | ok |
| `function … end function; print sq(6)` | yes | ok, prints 36 |
| `print a; print nosuchvar; print "unreached"` | no | error mid-cell |
| `print a` (after that) | yes | **state intact** |

Additionally, **`TERM=dumb`** is set to suppress readline bracketed-paste escapes
(`\x1b[?2004h`) that otherwise pollute output.

---

## 4. Implemented architecture

1. **Process model** — one `gretlcli -q` per kernel, spawned lazily in
   `makeWrapper()`; `TERM=dumb`; `set echo off` + `set messages off` at startup.
   State persists automatically for the kernel's lifetime.
2. **`do_execute_direct`** — build a script (`set workdir <plotdir>`, user code,
   sentinel `printf`), write to a temp `.inp`, `run` it, then classify:
   sentinel present → `TextOutput(cleaned)`; absent → `ExceptionWrapper`.
3. **Error mapping** — text-based `ename` classification (necessarily, per §2):
   `HanslSyntaxError` (unexpected symbol / parse error), `HanslNameError`
   (undefined), `HanslDataError` (data error), else `HanslError`. The evalue is
   gretl's own message.
4. **Output cleaning** — strip the marker, the sentinel, bare `?`/`>` prompt-noise
   lines, and the `"? "` prefix gretl adds when echoing a failing line.
5. **Plots** — per-cell temp dir set as `workdir`; after execution, glob it and
   `self.Display(Image/SVG)` anything new, then remove it. (octave_kernel pattern,
   minus the companion script.)
6. **Completion / help** — `get_completions` over a ~200-entry hansl command,
   type, function and `$accessor` list; `get_kernel_help_on` shells `help <cmd>`
   into the live session.
7. **Packaging** — `pyproject.toml` (hatchling) + `python -m gretl_kernel.install`
   writing a `kernel.json` with `display_name: "gretl (hansl)"`,
   `language: "hansl"`. Executable discovery honours `GRETLCLI_EXECUTABLE`.
8. **Syntax highlighting** — no hansl CodeMirror mode exists, so
   `codemirror_mode`/`pygments_lexer` are set to `octave` as the closest match
   (`#` comments, similar block keywords). A proper mode is future work.

---

## 5. Verification results

`e2e_test.py` drives the installed kernelspec through `jupyter_client` over real
ZeroMQ channels. **15 passed, 0 failed**:

basic execution and output · cross-cell state persistence · multi-line `loop`
(3 iterations) · `function` definition and call (`sq(6)=36`) · syntax error →
`status=error` with `ename=HanslSyntaxError` · session survives that error ·
undefined symbol → `HanslNameError` · session survives again · real OLS estimation ·
inline plot delivered as `display_data` image · no desync after all of the above.

Additionally confirmed with the `gretl-data` package installed:

```
open denmark          -> Read datafile /usr/share/gretl/data/misc/denmark.gdt
                         periodicity: 4, maxobs: 55 ...
ols LRM const LRY IBO -> full coefficient table, R-squared 0.925026,
                         F(2,52) 320.7868, Durbin-Watson 0.711403
```

and a `gnuplot y x --output=...` cell produced a valid 640×480 RGB PNG (scatter with
least-squares fit line), visually inspected.

---

## 6. Remaining work and open items

- **`ename` classification is heuristic.** It matches on message text because gretl
  exposes no structured error channel. Broaden the pattern list as more error
  categories are encountered (errors inside nested `foreign` blocks were not
  exercised).
- **Interrupt semantics [UNTESTED]** — `KeyboardInterrupt` handling is wired to
  `wrapper.interrupt()` but was not tested against a genuinely long-running
  estimation.
- **Windows and macOS [UNTESTED]** — only Linux was available. `octave_kernel`
  carries Windows-specific workarounds (`prompt_emit_cmd`, `repl.child.crlf`) that
  may be needed; note gretlcli on EOF asks "type a filename to store output", which
  is why shutdown uses `terminate()` rather than sending `quit`.
- **hansl CodeMirror mode** — worth building as a small JupyterLab extension.
- **`gnuplot` is an external dependency** — document it, and consider detecting its
  absence at startup with a clear message rather than failing at first plot.
- **Version coverage** — findings are against gretl 2023c. The `? `-echo-on-error
  behaviour underpinning §3.1 should be re-checked against newer releases, since a
  change there would affect (and could simplify) the prompt strategy.
- **Consider `do_is_complete`** — currently unnecessary (§3.3), but implementing it
  would improve the console/qtconsole experience for users typing blocks by hand.
