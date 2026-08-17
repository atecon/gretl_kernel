"""A Jupyter kernel for gretl's hansl language, driving gretlcli via MetaKernel.

Architecture notes (all empirically verified against gretlcli 2023c):

* gretlcli's interactive prompt is a bare ``"? "``, which is UNSAFE to use as a
  pexpect prompt regex: on a syntax error gretlcli echoes the offending line
  prefixed with ``"? "``, and error context lines are prefixed with ``"> "``.
  Matching on those desynchronises the REPL by one command.  Instead we install
  a unique marker as the prompt via REPLWrapper's ``prompt_emit_cmd``.
* Each cell is written to a temp ``.inp`` file and executed with ``run <file>``,
  so the whole cell is one top-level command and there are no continuation
  prompts to track.
* Error detection uses a per-cell sentinel appended as the script's last line.
  gretl aborts a script at the first error, so a missing sentinel means the cell
  failed.  The end-of-output marker is a *separate* top-level command, so it
  still arrives even when the script aborted.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import tempfile
import uuid
from typing import Any

import pexpect
from IPython.display import Image, SVG
from metakernel import ExceptionWrapper, ProcessMetaKernel
from metakernel.replwrap import REPLWrapper

from ._version import __version__

#: Unique end-of-output marker.  Must not appear in ordinary gretl output.
PROMPT_MARKER = "GRETL_KERNEL_PROMPT_a7f3c91e"

#: gretlcli's native prompts, used only during startup before the marker is set.
NATIVE_PROMPT = r"\? "

HELP_LINKS = [
    {
        "text": "gretl",
        "url": "https://gretl.sourceforge.net/",
    },
    {
        "text": "hansl Function Reference",
        "url": "https://gretl.sourceforge.net/gretl-help/funcref.html",
    },
    {
        "text": "gretl Command Reference",
        "url": "https://gretl.sourceforge.net/gretl-help/cmdref.html",
    },
    {
        "text": "gretl User's Guide",
        "url": "https://gretl.sourceforge.net/#man",
    },
]

# Lines that are pure prompt noise and should never reach the notebook.
_PROMPT_NOISE = re.compile(r"^[?>]\s*$")

#: hansl commands that plot via gnuplot and accept ``--output=filename``.
_OUTPUT_OPT_CMDS = {
    "gnuplot", "boxplot", "gridplot", "hfplot", "kdplot", "panplot",
    "qqplot", "rmplot", "scatters",
}

#: hansl commands that plot via gnuplot and accept ``--plot=mode-or-filename``.
_PLOT_OPT_CMDS = {
    "freq", "corrgm", "xcorrgm", "pergm", "hurst", "leverage", "fcast",
}

_PLOT_CMD_RE = re.compile(
    r"^(" + "|".join(sorted(_OUTPUT_OPT_CMDS | _PLOT_OPT_CMDS)) + r")\b"
)
_HAS_OUTPUT_OR_PLOT_OPT_RE = re.compile(r"--(?:output|plot)=")

# Used to rewrite the root <svg> tag's width/height for the %plot magic's
# -w/-h resizing (gnuplot's svg terminal has no size option of its own).
_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>")
_SVG_DIM_RE = re.compile(r'(width|height)="([\d.]+)')


class GretlKernel(ProcessMetaKernel):
    """Jupyter kernel for gretl / hansl."""

    app_name = "gretl_kernel"
    implementation = "gretl_kernel"
    implementation_version = __version__
    language = "hansl"
    help_links = HELP_LINKS

    _executable = None
    _language_version = None

    @property
    def language_info(self) -> dict[str, Any]:  # type: ignore[override]
        return {
            "name": "hansl",
            "mimetype": "text/x-hansl",
            "file_extension": ".inp",
            # No hansl CodeMirror mode exists; octave is the closest match for
            # comments (#), assignment and block keywords.
            "codemirror_mode": "octave",
            "pygments_lexer": "octave",
            "version": self.language_version,
            "help_links": HELP_LINKS,
        }

    @property
    def language_version(self) -> str:
        if self._language_version is None:
            self._language_version = self._detect_version()
        return self._language_version

    @property
    def banner(self) -> str:  # type: ignore[override]
        return f"gretl kernel v{__version__} running gretl v{self.language_version}"

    # ------------------------------------------------------------------
    # Executable discovery
    # ------------------------------------------------------------------
    @property
    def executable(self) -> str:
        if self._executable is None:
            exe = os.environ.get("GRETLCLI_EXECUTABLE") or "gretlcli"
            path = shutil.which(exe)
            if not path:
                raise RuntimeError(
                    f"Could not find {exe!r} on PATH. Install gretl (the "
                    "'gretl' package on Debian/Ubuntu provides gretlcli) or "
                    "set the GRETLCLI_EXECUTABLE environment variable."
                )
            self._executable = path
        return self._executable

    def _detect_version(self) -> str:
        import subprocess

        try:
            out = subprocess.check_output(
                [self.executable, "--version"], stderr=subprocess.STDOUT
            ).decode("utf-8", "replace")
        except Exception:
            return "unknown"
        m = re.search(r"gretl version (\S+)", out)
        return m.group(1) if m else "unknown"

    # ------------------------------------------------------------------
    # REPL setup
    # ------------------------------------------------------------------
    def makeWrapper(self) -> REPLWrapper:
        """Start gretlcli and wrap it with a collision-proof prompt marker.

        gretlcli has no PS1-equivalent, so we cannot ask it to change its own
        prompt.  Instead we drive startup manually against its native ``"? "``
        prompt, turn off echo/messages, and only then hand the live child to
        REPLWrapper configured to emit and match a unique marker.
        """
        env = dict(os.environ)
        # Suppress readline's bracketed-paste escape sequences.
        env["TERM"] = "dumb"

        cmd = f"{self.executable} -q"
        child = pexpect.spawnu(
            cmd,
            encoding="utf-8",
            codec_errors="ignore",
            echo=False,
            env=env,
        )
        # Consume the banner and first native prompt.
        child.expect(NATIVE_PROMPT, timeout=30)

        # Silence per-line command echo and "Generated scalar ..." chatter.
        # Both are essential: the echo would otherwise inject spurious "? "
        # tokens into the stream for every line of every script we run.
        for cmd_ in ("set echo off", "set messages off"):
            child.sendline(cmd_)
            child.expect(NATIVE_PROMPT, timeout=15)

        wrapper = REPLWrapper(
            child,
            PROMPT_MARKER,
            None,
            prompt_emit_cmd=f'printf "{PROMPT_MARKER}\\n"',
        )
        wrapper.child.delaybeforesend = None
        return wrapper

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    def do_execute_direct(self, code: str, silent: bool = False) -> Any:
        code = code.strip()
        if not code:
            return None

        if code in ("quit", "quit()", "exit", "exit()"):
            self.payload = [{"source": "ask_exit", "keepkernel": False}]
            return None

        if not self.wrapper:
            self.wrapper = self.makeWrapper()

        plot_dir = tempfile.mkdtemp(prefix="gretl_kernel_plots_")
        sentinel = "GRETL_OK_" + uuid.uuid4().hex[:12]

        script = self._build_script(code, sentinel, plot_dir)
        script_path = self._write_script(script)

        try:
            raw = self.wrapper.run_command(f"run {script_path}", timeout=None)
        except KeyboardInterrupt:
            self.wrapper.interrupt()
            shutil.rmtree(plot_dir, ignore_errors=True)
            return ExceptionWrapper("KeyboardInterrupt", "Execution interrupted", [])
        except pexpect.EOF:
            shutil.rmtree(plot_dir, ignore_errors=True)
            self.restart_kernel()
            return ExceptionWrapper(
                "GretlExited", "gretlcli terminated unexpectedly; kernel restarted", []
            )
        finally:
            try:
                os.unlink(script_path)
            except OSError:
                pass

        succeeded = sentinel in raw
        text = self._clean_output(raw, sentinel)

        # Display any plots the cell produced, mirroring octave_kernel's
        # run-then-collect-figures pattern.
        if not silent:
            for image in self._extract_plots(plot_dir):
                self.Display(image)
        shutil.rmtree(plot_dir, ignore_errors=True)

        if not succeeded:
            ename, evalue = self._parse_error(text)
            return ExceptionWrapper(ename, evalue, text.splitlines() or [evalue])

        if not text:
            return None
        return TextOutput(text)

    def _build_script(self, code: str, sentinel: str, plot_dir: str) -> str:
        """Wrap the user's cell with plot redirection and a success sentinel."""
        lines = [
            # Send any plot that does not specify its own --output into the
            # per-cell plot directory so we can pick it up afterwards.
            f'set workdir "{plot_dir}"',
            self._autoinject_plot_output(code, plot_dir),
            f'printf "{sentinel}\\n"',
        ]
        return "\n".join(lines) + "\n"

    def _autoinject_plot_output(self, code: str, plot_dir: str) -> str:
        """Force plot commands lacking an output target to write to a file.

        gretlcli runs without ``-b``/``--batch`` (so state persists across
        cells), which means gretl's plotting commands take their
        "interactive" code path and spawn a real, external ``gnuplot
        -persist`` window whenever the command doesn't already name an
        output file. Rewriting such commands to add an explicit
        ``--output=``/``--plot=`` target makes gretl take its file-writing
        path instead, so the existing plot_dir/_extract_plots pipeline can
        pick up the result.
        """
        ext = "svg" if self.plot_settings.get("format") == "svg" else "png"
        counter = 0
        out_lines = []
        for line in code.splitlines():
            stripped = line.lstrip()
            match = _PLOT_CMD_RE.match(stripped)
            if match and not _HAS_OUTPUT_OR_PLOT_OPT_RE.search(stripped):
                counter += 1
                opt = "output" if match.group(1) in _OUTPUT_OPT_CMDS else "plot"
                path = os.path.join(plot_dir, f"gretl_plot_{counter:03d}.{ext}")
                line = f'{line} --{opt}="{path}"'
            out_lines.append(line)
        return "\n".join(out_lines)

    def _write_script(self, script: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".inp", prefix="gretl_cell_")
        with os.fdopen(fd, "w") as fh:
            fh.write(script)
        return path

    def _clean_output(self, raw: str, sentinel: str) -> str:
        """Strip prompt markers, the sentinel, and prompt noise from output."""
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        raw = raw.replace(PROMPT_MARKER, "")
        out_lines = []
        for line in raw.split("\n"):
            if sentinel in line:
                continue
            # gretl prints a bare prompt around script execution; and on error
            # it echoes the failing line prefixed with "? ".
            stripped = line.lstrip()
            if _PROMPT_NOISE.match(stripped):
                continue
            if stripped.startswith("? "):
                line = stripped[2:]
            out_lines.append(line.rstrip())
        while out_lines and not out_lines[0].strip():
            out_lines.pop(0)
        while out_lines and not out_lines[-1].strip():
            out_lines.pop()
        return "\n".join(out_lines)

    def _parse_error(self, text: str) -> tuple[str, str]:
        """Derive an (ename, evalue) pair from gretl's textual error output.

        gretl writes errors to *stdout*, not stderr, so this is necessarily
        text-based.  We look for the last non-empty, non-context line.
        """
        candidates = [
            ln.strip()
            for ln in text.splitlines()
            if ln.strip() and not ln.strip().startswith(">")
        ]
        evalue = candidates[-1] if candidates else "hansl execution failed"
        lowered = evalue.lower()
        if "unexpected symbol" in lowered or "parse error" in lowered:
            ename = "HanslSyntaxError"
        elif "undefined" in lowered:
            ename = "HanslNameError"
        elif "data error" in lowered:
            ename = "HanslDataError"
        else:
            ename = "HanslError"
        return ename, evalue

    def _extract_plots(self, plot_dir: str) -> list[Any]:
        width, height = self._plot_dims()
        images: list[Any] = []
        for path in sorted(glob.glob(os.path.join(plot_dir, "*"))):
            low = path.lower()
            try:
                if low.endswith(".svg"):
                    if width is None and height is None:
                        images.append(SVG(filename=path))
                    else:
                        with open(path, encoding="utf-8") as fh:
                            text = fh.read()
                        images.append(SVG(data=self._resize_svg(text, width, height)))
                elif low.endswith((".png", ".jpg", ".jpeg", ".gif")):
                    kwargs: dict[str, int] = {}
                    if width is not None:
                        kwargs["width"] = width
                    if height is not None:
                        kwargs["height"] = height
                    images.append(Image(filename=path, **kwargs))
            except Exception as exc:  # noqa: BLE001
                self.Error(f"Could not display {os.path.basename(path)}: {exc}")
        return images

    def _plot_dims(self) -> tuple[int | None, int | None]:
        """Read the %plot magic's -w/-h (or -s) settings, ignoring bad input."""

        def coerce(key: str) -> int | None:
            value = self.plot_settings.get(key)
            if value is None:
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        return coerce("width"), coerce("height")

    def _resize_svg(self, text: str, width: int | None, height: int | None) -> str:
        """Rewrite the root <svg> tag's width/height, preserving aspect ratio
        when only one dimension is given (mirroring how a plain <img width=…>
        lets the browser scale height automatically for the PNG case)."""
        match = _SVG_TAG_RE.search(text)
        if not match:
            return text
        tag = match.group(0)
        dims = dict(_SVG_DIM_RE.findall(tag))
        orig_w = float(dims["width"]) if "width" in dims else None
        orig_h = float(dims["height"]) if "height" in dims else None
        if width is None and height is not None and orig_w and orig_h:
            width = round(height * orig_w / orig_h)
        elif height is None and width is not None and orig_w and orig_h:
            height = round(width * orig_h / orig_w)

        new_tag = re.sub(r'\s+width="[^"]*"', "", tag)
        new_tag = re.sub(r'\s+height="[^"]*"', "", new_tag)
        attrs = ""
        if width is not None:
            attrs += f' width="{width}"'
        if height is not None:
            attrs += f' height="{height}"'
        new_tag = new_tag.replace("<svg", f"<svg{attrs}", 1)
        return text[: match.start()] + new_tag + text[match.end() :]

    # ------------------------------------------------------------------
    # Completion and help
    # ------------------------------------------------------------------
    def get_completions(self, info: dict[str, Any]) -> list[str]:
        token = info.get("obj", "") or info.get("code", "")
        token = token.strip()
        if not token:
            return []
        return [c for c in HANSL_KEYWORDS if c.startswith(token)]

    def get_kernel_help_on(
        self, info: dict[str, Any], level: int = 0, none_on_fail: bool = False
    ) -> str | None:
        obj = info.get("help_obj", "")
        if not obj:
            return None if none_on_fail else ""
        if not self.wrapper:
            self.wrapper = self.makeWrapper()
        try:
            out = self.wrapper.run_command(f"help {obj}", timeout=30)
        except Exception:
            return None if none_on_fail else ""
        return self._clean_output(out, "")

    def do_execute_file(self, filename: str) -> Any:
        """Run a file's contents like a normal cell, publishing its result.

        MetaKernel's %run magic calls this for side effects only and
        discards the return value (metakernel/magics/run_magic.py), so
        without this override any hansl output that comes back as a
        TextOutput/ExceptionWrapper return value (e.g. `ols`, `summary`)
        is silently swallowed -- only Display()-based side effects like
        inline plots survive %run.
        """
        with open(filename) as f:
            code = f.read()
        retval = self.do_execute_direct(code)
        if isinstance(retval, ExceptionWrapper):
            content = {
                "traceback": retval.traceback,
                "evalue": retval.evalue,
                "ename": retval.ename,
            }
            if hasattr(self, "kernel_resp"):
                self.kernel_resp["status"] = "error"
                self.kernel_resp.update(content)
            self.send_response(self.iopub_socket, "error", content)
        elif retval is not None:
            self.Display(retval)
        return retval

    def _terminate_wrapper(self) -> None:
        if self.wrapper is not None:
            try:
                # gretlcli asks "type a filename to store output" on EOF, so
                # terminate rather than sending an exit command.
                self.wrapper.terminate()
            except Exception:  # noqa: S110
                pass
            self.wrapper = None

    def restart_kernel(self) -> None:
        """Drop the current gretlcli process; the next cell lazily starts a
        fresh one via do_execute_direct's ``if not self.wrapper`` check.

        The base MetaKernel implementation is a no-op, which left both the
        %restart magic and the pexpect.EOF crash-recovery branch below
        silently reusing a dead process.
        """
        self._terminate_wrapper()

    def do_shutdown(self, restart: bool) -> Any:
        self._terminate_wrapper()
        return super().do_shutdown(restart)


class TextOutput:
    """Plain-text result whose repr is the text itself (no added quotes)."""

    def __init__(self, output: str) -> None:
        self.output = output

    def __repr__(self) -> str:
        return self.output


#: A minimal hansl keyword/command list used for tab completion.
HANSL_KEYWORDS = [
    # commands
    "add", "adf", "anova", "append", "ar", "ar1", "arbond", "arch", "arima",
    "arma", "biprobit", "boxplot", "break", "catch", "chow", "clear",
    "coeffsum", "coint", "coint2", "corr", "corrgm", "cusum", "data",
    "dataset", "delete", "diff", "difftest", "discrete", "dpanel", "dummify",
    "duration", "elif", "else", "end", "endif", "endloop", "eqnprint",
    "equation", "estimate", "eval", "fcast", "flush", "foreign", "fractint",
    "freq", "function", "garch", "genr", "gmm", "gnuplot", "graphpg",
    "hausman", "heckit", "help", "hfplot", "hsk", "hurst", "if", "include",
    "info", "install", "intreg", "join", "kdplot", "kpss", "labels", "lad",
    "lags", "ldiff", "leverage", "levinlin", "logistic", "logit", "logs",
    "loop", "mahal", "makepkg", "markers", "meantest", "midasreg", "mle",
    "modeltab", "modprint", "modtest", "mpols", "negbin", "nls", "normtest",
    "nulldata", "ols", "omit", "open", "orthdev", "outfile", "panel", "panplot",
    "panspec", "pca", "pergm", "poisson", "print", "printf", "probit", "pvalue",
    "qlrtest", "qqplot", "quantreg", "quit", "rename", "reset", "restrict",
    "rmplot", "run", "runs", "scatters", "sdiff", "set", "setinfo", "setobs",
    "setopt", "shell", "smpl", "spearman", "sprintf", "square", "store",
    "summary", "system", "tabprint", "textplot", "tobit", "tsls", "var",
    "varlist", "vartest", "vecm", "vif", "wls", "xcorrgm", "xtab",
    # types
    "scalar", "series", "matrix", "list", "string", "bundle", "array",
    "strings", "matrices", "bundles", "const", "void",
    # common functions
    "abs", "cols", "cum", "diff", "exp", "int", "inv", "log", "max", "mean",
    "median", "min", "mnormal", "muniform", "normal", "nobs", "ones", "pdf",
    "rows", "sd", "seq", "sqrt", "sum", "sumall", "transp", "uniform", "var",
    "zeros",
    # accessors
    "$coeff", "$error", "$ess", "$fcast", "$h", "$lnl", "$nobs", "$rsq",
    "$sigma", "$stderr", "$T", "$trsq", "$uhat", "$vcv", "$yhat",
]


if __name__ == "__main__":
    from ipykernel.kernelapp import IPKernelApp

    IPKernelApp.launch_instance(kernel_class=GretlKernel)
