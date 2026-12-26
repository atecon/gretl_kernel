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
import inspect
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any

import pexpect
from pexpect.popen_spawn import PopenSpawn
from IPython.display import Image, SVG
from metakernel import ExceptionWrapper, ProcessMetaKernel
from metakernel.replwrap import REPLWrapper

from ._version import __version__

_WINDOWS = os.name == "nt"
_MACOS = sys.platform == "darwin"
_MACOS_BUNDLE_BIN = "/Applications/Gretl.app/Contents/Resources/bin"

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
# Recognize literal output options outside quoted strings and comments.
# This is deliberately not a full hansl parser; complex or dynamic output
# expressions are left alone.
_PLOT_LINE_TOKEN_RE = re.compile(
    r'(?P<option>(?<!\S)--(?:output|plot)=(?P<value>"(?:\\.|[^"\\])*"|[^\s"#]+)?)'
    r'|(?P<quoted>"(?:\\.|[^"\\])*")|(?P<comment>#.*$)'
)
_IMAGE_EXTENSIONS = (".svg", ".png", ".jpg", ".jpeg", ".gif")

# The filename is hex-encoded in the marker, not interpolated into hansl
# source. The directory is reported at execution time, not at cell parse time:
# set workdir may occur earlier in the cell or within a function.
_PLOT_FILE_MARKER = "GRETL_KERNEL_PLOT_FILE_7c9a31e5:"
_PLOT_FILE_RE = re.compile(
    re.escape(_PLOT_FILE_MARKER) + r"([0-9a-f]+):(.*)"
)

#: gnuplot's svg terminal always draws its canvas-background rect with
#: fill="none" (fully transparent), unlike pngcairo's opaque white default --
#: anchored on x="0" y="0" so it can only match that specific rect.
_SVG_BG_RECT_RE = re.compile(
    r'(<rect x="0" y="0" width="[\d.]+" height="[\d.]+" fill=")none("\s*/>)'
)

#: Default inline-plot format/size, used unless overridden via %plot.
_DEFAULT_PLOT_FORMAT = "svg"
_DEFAULT_PLOT_WIDTH = 480
_DEFAULT_PLOT_HEIGHT = 300


# The 2026e release includes the gretlcli fix which suppresses the
# interactive data-replacement prompt when executing scripts via run.
_MIN_GRETL_VERSION = (2026, "e")


def _check_gretl_version(version: str) -> None:
    """Reject old or unrecognized gretl releases before starting the REPL.

    A -git build is compared using its release identifier. Such a build
    must already include the upstream run/open fix (see README).
    """
    match = re.fullmatch(r"([0-9]{4})([a-z])(?:-git)?", version)
    release = (int(match.group(1)), match.group(2)) if match else None
    if release is None or release < _MIN_GRETL_VERSION:
        minimum = f"{_MIN_GRETL_VERSION[0]}{_MIN_GRETL_VERSION[1]}"
        raise RuntimeError(
            f"gretl_kernel requires gretl {minimum} or later. "
            f"Detected version: {version}. "
            "Please upgrade your gretl installation."
        )


class GretlKernel(ProcessMetaKernel):
    """Jupyter kernel for gretl / hansl."""

    app_name = "gretl_kernel"
    implementation = "gretl_kernel"
    implementation_version = __version__
    language = "hansl"
    help_links = HELP_LINKS

    _executable = None
    _language_version = None
    _plot_tmpdir = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # The Jupyter control channel can interrupt the shell thread while
        # it is waiting for gretlcli's output.
        self._windows_exec_lock = threading.Lock()
        self._windows_active_proc = None
        self._windows_interrupted = False
        super().__init__(*args, **kwargs)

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
            override = os.environ.get("GRETLCLI_EXECUTABLE")
            exe = override or "gretlcli"
            path = shutil.which(exe)
            if _MACOS and not override:
                bundled = f"{_MACOS_BUNDLE_BIN}/gretlcli"
                # The launcher sets GRETL_HOME and the bundled renderer's
                # environment. Prefer it to the raw application binary,
                # including when PATH exposes that binary via a symlink.
                if not path:
                    path = shutil.which(bundled + ".sh") or shutil.which(bundled)
                elif os.path.realpath(path) == os.path.realpath(bundled):
                    path = shutil.which(bundled + ".sh") or path
            if not path:
                raise RuntimeError(
                    f"Could not find {exe!r} on PATH. Install gretl (the "
                    "'gretl' package on Debian/Ubuntu provides gretlcli) or "
                    "set the GRETLCLI_EXECUTABLE environment variable."
                )
            self._executable = path
        return self._executable

    def _detect_version(self) -> str:
        executable = self.executable
        try:
            out = subprocess.check_output(
                [executable, "--version"],
                stderr=subprocess.STDOUT,
                env={**os.environ, "LC_ALL": "C", "LANGUAGE": "C"},
                timeout=10,
            ).decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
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
        # Check the actual executable on every new gretlcli session,
        # including after %restart. Do not rely on cached banner metadata.
        self._language_version = self._detect_version()
        _check_gretl_version(self._language_version)

        env = dict(os.environ)
        # Suppress readline's bracketed-paste escape sequences.
        env["TERM"] = "dumb"
        # Error classification relies on English gretl diagnostics.
        env["LC_ALL"] = "C"
        env["LANGUAGE"] = "C"

        if _WINDOWS:
            # Native Windows has no POSIX pty. A pipe-based child requires
            # gretlcli to bypass readline when stdin/stdout are redirected.
            child = PopenSpawn(
                [self.executable, "-q"],
                encoding="utf-8",
                codec_errors="ignore",
                env=env,
            )
            # REPLWrapper must not attempt terminal echo control on pipes.
            child.echo = False
            # Never include the complete marker in the command itself.
            # This prevents echoed input from being mistaken for output.
            i = len(PROMPT_MARKER) // 2
            prompt_emit_cmd = (
                f'printf "%s%s\\n", "{PROMPT_MARKER[:i]}", "{PROMPT_MARKER[i:]}"'
            )
        else:
            child = pexpect.spawnu(
                self.executable,
                args=["-q"],
                encoding="utf-8",
                codec_errors="ignore",
                echo=False,
                env=env,
            )
            prompt_emit_cmd = f'printf "{PROMPT_MARKER}\\n"'
        # Consume the banner and first native prompt.
        child.expect(NATIVE_PROMPT, timeout=30)

        # Silence per-line command echo and "Generated scalar ..." chatter.
        # Both are essential: the echo would otherwise inject spurious "? "
        # tokens into the stream for every line of every script we run.
        # Use a decimal point regardless of user preferences.
        for cmd_ in (
            "set echo off",
            "set messages off",
            "set force_decpoint on",
        ):
            child.sendline(cmd_)
            child.expect(NATIVE_PROMPT, timeout=15)

        wrapper = REPLWrapper(
            child,
            PROMPT_MARKER,
            None,
            prompt_emit_cmd=prompt_emit_cmd,
        )
        if not _WINDOWS:
            wrapper.child.delaybeforesend = None
        return wrapper

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    def _request_windows_interrupt(self) -> None:
        """Terminate only the gretlcli process executing the current cell."""
        with self._windows_exec_lock:
            proc = self._windows_active_proc
            if proc is None or proc.poll() is not None:
                return
            self._windows_interrupted = True
            try:
                proc.terminate()
            except OSError:
                # The process may have exited concurrently with the request.
                if proc.poll() is None:
                    self._windows_interrupted = False
                    raise

    async def interrupt_request(self, stream, ident, parent):
        """Handle message-mode interrupts on Windows via the control channel."""
        if not _WINDOWS:
            result = super().interrupt_request(stream, ident, parent)
            if inspect.isawaitable(result):
                await result
            return
        if not self.session:
            return
        content = {"status": "ok"}
        try:
            self._request_windows_interrupt()
        except OSError as exc:
            content = {
                "status": "error",
                "ename": type(exc).__name__,
                "evalue": str(exc),
                "traceback": traceback.format_exc().splitlines(),
            }
        self.session.send(stream, "interrupt_reply", content, parent, ident=ident)

    def _run_repl_command(self, command: str) -> str:
        if not _WINDOWS:
            return self.wrapper.run_command(command, timeout=None)

        with self._windows_exec_lock:
            self._windows_active_proc = self.wrapper.child.proc
            self._windows_interrupted = False
        try:
            return self.wrapper.run_command(command, timeout=None)
        finally:
            # When the control thread terminates gretlcli, PopenSpawn sees
            # EOF (or a broken pipe) rather than a Python KeyboardInterrupt.
            # Translate the requested interruption on the execution thread;
            # only that thread should reset the wrapper and private files.
            with self._windows_exec_lock:
                interrupted = self._windows_interrupted
                self._windows_active_proc = None
                self._windows_interrupted = False
            if interrupted:
                raise KeyboardInterrupt from None

    def _recover_interrupt(self) -> ExceptionWrapper:
        if not _WINDOWS:
            try:
                self.wrapper.interrupt()
            except (pexpect.EOF, pexpect.TIMEOUT, OSError):
                # Some gretlcli versions exit on SIGINT, or cannot recover
                # their prompt. Never leave a dead/desynchronized wrapper.
                pass
            else:
                return ExceptionWrapper("KeyboardInterrupt", "Execution interrupted", [])
        self.restart_kernel()
        return ExceptionWrapper(
            "KeyboardInterrupt",
            "Execution interrupted; gretl session reset (previous state lost)",
            [],
        )

    def do_execute_direct(self, code: str, silent: bool = False) -> Any:
        code = code.strip()
        if not code:
            return None

        if code in ("quit", "quit()", "exit", "exit()"):
            self.payload = [{"source": "ask_exit", "keepkernel": False}]
            return None

        if not self.wrapper:
            self.wrapper = self.makeWrapper()

        # Keep the private directory for this gretlcli session: plot commands
        # inside a function may run in a later cell. Only generated files
        # are cleared between cells; never change gretl's workdir.
        if self._plot_tmpdir is None:
            self._plot_tmpdir = tempfile.TemporaryDirectory(
                prefix="gretl_kernel_plots_"
            )
        plot_dir = self._plot_tmpdir.name
        sentinel = "GRETL_OK_" + uuid.uuid4().hex[:12]
        script_path = None

        try:
            script = self._build_script(code, sentinel, plot_dir)
            script_path = self._write_script(script)
            try:
                # Forward slashes are accepted by hansl on Windows; quoting
                # is necessary when a temporary directory contains spaces.
                raw = self._run_repl_command(
                    f'run "{Path(script_path).as_posix()}"'
                )
            except KeyboardInterrupt:
                return self._recover_interrupt()
            except pexpect.EOF:
                self.restart_kernel()
                return ExceptionWrapper(
                    "GretlExited", "gretlcli terminated unexpectedly; kernel restarted", []
                )

            succeeded = sentinel in raw
            raw, explicit_plots = self._collect_explicit_plots(raw)
            text = self._clean_output(raw, sentinel)

            if not silent:
                self._render_dumped_scripts(plot_dir)
                # The explicit paths are read only, never rendered over,
                # moved, or removed by the kernel.
                for image in self._extract_plots(plot_dir, explicit_plots):
                    self.Display(image)

            if not succeeded:
                ename, evalue = self._parse_error(text)
                return ExceptionWrapper(ename, evalue, text.splitlines() or [evalue])

            if not text:
                return None
            return TextOutput(text)
        finally:
            if script_path is not None:
                try:
                    os.unlink(script_path)
                except OSError:
                    pass
            # A restart following EOF may already have removed the directory.
            # Do not delete the directory itself while hansl functions may
            # still refer to automatic plot paths within it.
            for path in glob.glob(os.path.join(plot_dir, "gretl_plot_*")):
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def _build_script(self, code: str, sentinel: str, plot_dir: str) -> str:
        """Wrap the user's cell with plot redirection and a success sentinel."""
        lines = [
            self._autoinject_plot_output(code, plot_dir),
            f'printf "{sentinel}\\n"',
        ]
        return "\n".join(lines) + "\n"

    def _autoinject_plot_output(self, code: str, plot_dir: str) -> str:
        """Redirect automatic plots and mark explicitly named image outputs.

        gretlcli runs without ``-b``/``--batch`` (so state persists across
        cells), which means gretl's plotting commands take their
        "interactive" code path and spawn a real, external ``gnuplot
        -persist`` window whenever the command doesn't already name an
        output file. Rewriting such commands to add an explicit
        ``--output=``/``--plot=`` target makes gretl take its file-writing
        path instead, so the existing plot_dir/_extract_plots pipeline can
        pick up the result.

        The target always has a ".gp" extension: gretl has no generic way
        to control a plot's pixel dimensions, so we always dump the raw
        gnuplot script instead of a rendered image -- _render_dumped_scripts
        prepends our own sized terminal/output header (defaulting to
        480x300 svg) and drives gnuplot directly, for genuinely
        native-resolution output.
        """
        counter = 0
        # Unique per submitted script, including functions defined in
        # different cells that may later be called together.
        plot_id = uuid.uuid4().hex
        out_lines = []
        for line in code.splitlines():
            match = _PLOT_CMD_RE.match(line.lstrip())
            if not match:
                out_lines.append(line)
                continue

            tokens = list(_PLOT_LINE_TOKEN_RE.finditer(line))
            comment = next((t for t in tokens if t.lastgroup == "comment"), None)
            end = comment.start() if comment else len(line)
            # Do not insert commands in the middle of a continued line.
            if line[:end].rstrip().endswith("\\"):
                out_lines.append(line)
                continue

            options = [t for t in tokens if t.group("option") is not None]
            if not options:
                counter += 1
                opt = "output" if match.group(1) in _OUTPUT_OPT_CMDS else "plot"
                path = (Path(plot_dir) / f"gretl_plot_{plot_id}_{counter:03d}.gp").as_posix()
                line = f'{line[:end].rstrip()} --{opt}="{path}"'
                if comment:
                    line += " " + comment.group()
                out_lines.append(line)
                continue

            # Respect explicit options verbatim, including --plot=none
            # and non-image outputs such as scripts or PDF files.
            out_lines.append(line)
            if len(options) != 1:
                continue
            value = options[0].group("value") or ""
            if value.startswith('"') and value.endswith('"'):
                value = value[1:-1]
            # Avoid guessing the interpretation of string substitutions
            # or escaped filenames. They remain valid user-directed outputs.
            if ("@" in value or "\\" in value
                    or not value.lower().endswith(_IMAGE_EXTENSIONS)):
                continue
            encoded = value.encode("utf-8").hex()
            # This line executes only if control reached the plot command.
            # Obtain workdir here rather than before/after the whole cell.
            indent = line[:len(line) - len(line.lstrip())]
            out_lines.append(
                f'{indent}printf "\\n{_PLOT_FILE_MARKER}{encoded}:%s\\n", $workdir'
            )
        return "\n".join(out_lines)

    def _collect_explicit_plots(self, raw: str) -> tuple[str, list[str]]:
        """Remove internal markers and collect only the named image files."""
        lines = []
        paths = []
        for line in raw.splitlines(keepends=True):
            marker = _PLOT_FILE_RE.fullmatch(line.rstrip("\r\n"))
            if marker is None:
                lines.append(line)
                continue
            try:
                filename = bytes.fromhex(marker.group(1)).decode("utf-8")
            except (ValueError, UnicodeError):
                lines.append(line)
                continue
            workdir = marker.group(2)
            path = os.path.join(workdir, filename)
            # Only literal named images are eligible; do not scan workdir.
            if path.lower().endswith(_IMAGE_EXTENSIONS) and os.path.isfile(path):
                paths.append(os.path.realpath(path))
        # Multiple writes to the same file within one cell display the final
        # file once, rather than displaying identical copies of it.
        return "".join(lines), list(dict.fromkeys(paths))

    def _write_script(self, script: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".inp", prefix="gretl_cell_")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(script)
        return path

    def _clean_output(self, raw: str, sentinel: str) -> str:
        """Strip prompt markers, the sentinel, and prompt noise from output."""
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        raw = raw.replace(PROMPT_MARKER, "")
        out_lines = []
        for line in raw.split("\n"):
            if sentinel and sentinel in line:
                continue
            # gretl prints a bare prompt around script execution; and on error
            # it echoes the failing line prefixed with "? ".
            stripped = line.lstrip()
            if _PROMPT_NOISE.match(stripped) or (
                _WINDOWS and re.fullmatch(r"(?:\?\s*)+", stripped)
            ):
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

    def _extract_plots(
        self, plot_dir: str, explicit_plots: list[str] | None = None
    ) -> list[Any]:
        width, height = self._plot_dims()
        images: list[Any] = []
        paths = sorted(glob.glob(os.path.join(plot_dir, "*")))
        paths.extend(explicit_plots or [])
        for path in dict.fromkeys(paths):
            low = path.lower()
            try:
                if low.endswith(".svg"):
                    with open(path, encoding="utf-8") as fh:
                        text = fh.read()
                    text = _SVG_BG_RECT_RE.sub(r"\1white\2", text)
                    images.append(SVG(data=text))
                elif low.endswith((".png", ".jpg", ".jpeg", ".gif")):
                    images.append(Image(filename=path, width=width, height=height))
            except Exception as exc:  # noqa: BLE001
                self.Error(f"Could not display {os.path.basename(path)}: {exc}")
        return images

    def _plot_dims(self) -> tuple[int, int]:
        """Read the %plot magic's -w/-h (or -s) settings, defaulting to
        480x300 and ignoring bad input."""

        def coerce(key: str, default: int) -> int:
            value = self.plot_settings.get(key)
            if value is None:
                return default
            try:
                return int(value)
            except (TypeError, ValueError):
                return default

        return (
            coerce("width", _DEFAULT_PLOT_WIDTH),
            coerce("height", _DEFAULT_PLOT_HEIGHT),
        )

    def _plot_format(self) -> str:
        """Read the %plot magic's --format setting, defaulting to svg."""
        return "png" if self.plot_settings.get("format") == "png" else _DEFAULT_PLOT_FORMAT

    def _gnuplot_command(self) -> str:
        """Locate the renderer, including standard application-bundle paths."""
        if not _WINDOWS:
            if not _MACOS:
                return "gnuplot"
            executable = shutil.which("gnuplot") or shutil.which(
                f"{_MACOS_BUNDLE_BIN}/gnuplot"
            )
            if executable:
                return executable
            raise FileNotFoundError(
                f"Cannot find gnuplot on PATH or in {_MACOS_BUNDLE_BIN}"
            )
        for name in ("gnuplot", "wgnuplot"):
            executable = shutil.which(name)
            if executable:
                return executable
        # A Windows gretl installation may not put gnuplot itself on PATH.
        directory = Path(self.executable).parent
        for parent in (directory, directory / "bin"):
            for name in ("gnuplot.exe", "wgnuplot.exe"):
                executable = shutil.which(str(parent / name))
                if executable:
                    return executable
        raise FileNotFoundError("Cannot find gnuplot.exe or wgnuplot.exe")

    def _render_dumped_scripts(self, plot_dir: str) -> None:
        """Render any bare .gp scripts dumped by _autoinject_plot_output at
        the exact requested size, by driving gnuplot directly.

        gretl has no generic way to control a plot's pixel dimensions for
        ordinary commands (only gridplot/geomap can, internally). But
        --output=/--plot= to a ".gp" file makes gretl dump the raw,
        header-less gnuplot script instead of rendering an image --
        confirmed empirically: an unrecognized extension means
        gp_set_up_batch() in graphing.c never writes a `set term`/`set
        output` line, only line-style definitions and the plot commands.
        Prepending our own header with an explicit `size W,H` and running
        gnuplot ourselves gives genuinely native-resolution output --
        gnuplot lays out fonts/margins/ticks for the real target size,
        unlike post-hoc pixel resampling or SVG viewBox/transform tricks.
        """
        w, h = self._plot_dims()
        fmt = self._plot_format()
        term = "svg" if fmt == "svg" else "pngcairo"

        for gp_path in sorted(glob.glob(os.path.join(plot_dir, "*.gp"))):
            target = gp_path[: -len(".gp")] + f".{fmt}"
            try:
                with open(gp_path, encoding="utf-8") as fh:
                    body = fh.read()
                header = (
                    f"set term {term} size {w},{h} noenhanced\n"
                    f'set output "{Path(target).as_posix()}"\n'
                )
                with open(gp_path, "w", encoding="utf-8") as fh:
                    fh.write(header + body)
                    if _WINDOWS:
                        # Flush the output and exit the Windows GUI build
                        # of gnuplot without displaying an interactive plot.
                        fh.write("\nunset output\nexit\n")
                proc = subprocess.run(
                    [self._gnuplot_command(), gp_path],
                    capture_output=True, encoding="utf-8", errors="replace"
                )
                if proc.returncode != 0:
                    self.Error(
                        f"gnuplot failed to render {os.path.basename(target)}: "
                        f"{proc.stderr.strip()}"
                    )
                else:
                    os.unlink(gp_path)
            except OSError as exc:
                self.Error(f"Could not render {os.path.basename(gp_path)}: {exc}")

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
        with open(filename, encoding="utf-8") as f:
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
        if self._plot_tmpdir is not None:
            try:
                self._plot_tmpdir.cleanup()
            except OSError:
                pass
            finally:
                self._plot_tmpdir = None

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
