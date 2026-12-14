"""cli.py — the `ownvoicereader` console entry point (A11).

Usage
-----
    ownvoicereader                         # landing page + drag-drop
    ownvoicereader paper.pdf               # open that PDF in the viewer
    ownvoicereader paper.pdf --auto        # headless read start-to-finish
    ownvoicereader paper.pdf --no-browser  # serve without opening a browser
    ownvoicereader paper.pdf --window      # open in its own native window (desktop host)
    ownvoicereader --port 8000             # pin a specific port
    ownvoicereader --port 0                # a random free port (not the default)
    ownvoicereader --local-only            # forbid any cloud egress (default)

The server binds 127.0.0.1 on a fixed default port (6767) unless you pin
another with --port (0 = random). The viewer renders the PDF with PDF.js and
reads it aloud with a local voice; --auto reads start-to-finish headlessly.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from .config import Config


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ownvoicereader",
        description="your model, your voice, your machine — read a paper aloud, "
                    "with your LLM explaining figures/tables at the right moment.",
    )
    p.add_argument("pdf", nargs="?", help="path to a PDF (omit for the landing page)")
    p.add_argument("--host", default=None, help="bind host (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=None,
                   help="bind port (default 6767; use 0 for a random free port)")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser automatically")
    p.add_argument("--window", action="store_true",
                   help="open the viewer in its own native window (the desktop host; "
                        "the browser is a last resort if no window can open)")
    p.add_argument("--no-window", action="store_true",
                   help="force the browser even in the packaged binary (never try the "
                        "native window) — the window's last-resort fallback re-runs the "
                        "app this way, handing the server to a terminal instead of "
                        "looping back onto the window")
    p.add_argument("--local-only", action="store_true",
                   help="forbid any cloud egress (this is the default)")
    p.add_argument("--no-cloud", action="store_true", help="alias of --local-only")
    p.add_argument("--playback", choices=["browser", "system", "null"], default=None,
                   help="where audio plays: 'browser' (HTML5, default), "
                        "'system' (headless OS audio), or 'null' (silent)")
    p.add_argument("--auto", action="store_true",
                   help="headless start-to-finish read (full effect in M1; for M0 just serves)")
    p.add_argument("--director", action="store_true",
                   help="let the LLM place figure/table explanations (else: first textual reference)")
    p.add_argument("--llm", dest="llm_model", default=None,
                   help="vision/LLM model id on your local Ollama (e.g. 'lfm3-vl:2b', "
                        "'llama3.2-vision'); default 'lfm3-vl:2b'. Server via OLLAMA_HOST.")
    p.add_argument("--voice", default=None, help="TTS voice id")
    p.add_argument("--tts-engine", dest="tts_engine",
                   choices=["piper", "qwen3-tts"], default=None,
                   help="which TTS engine: 'piper' (light, default) or 'qwen3-tts' "
                        "(heavier, natural + style instructions; needs the [qwen] extra)")
    p.add_argument("-v", "--verbose", action="count", default=0, help="-v / -vv for more logging")
    return p


_stdio_log_path: str | None = None  # set by ensure_stdio when a file is used

# The windowed log is size-capped: it must never grow without bound on any
# platform. Once it passes this many bytes the file is trimmed **in place**
# (the append-mode fd keeps writing at the new EOF — no rename, so a live
# writer never loses its handle) and a marker line records the trim.
LOG_MAX_BYTES = 1_000_000  # ~1 MB


class _CappedLogStream:
    """A text stream with a hard size cap — the console-less launch's log.

    :func:`ensure_stdio` points ``sys.stdout`` / ``sys.stderr`` at this on a
    console-less launch (a windowed .exe, a dock-launched .app, a
    ``Terminal=false`` menu entry). Every write checks the file size; once it
    passes :data:`LOG_MAX_BYTES` the file is trimmed in place and a marker
    line says so — so neither one long session nor years of launches can grow
    the log past ~1 MB. Everything else delegates to the wrapped file; the
    cap check itself never raises (a logging problem must never become an app
    problem).
    """

    def __init__(self, path: str):
        # Kept open for the process lifetime (reassigned onto sys.stdout/stderr),
        # so a context manager would close it immediately — not applicable here.
        self._f = open(path, "a", encoding="utf-8", errors="replace",
                       buffering=1)  # noqa: SIM115
        self._trim_if_oversized()

    def _trim_if_oversized(self) -> None:
        try:
            if os.fstat(self._f.fileno()).st_size > LOG_MAX_BYTES:
                self._f.flush()
                self._f.truncate(0)
                self._f.write(f"[log] exceeded {LOG_MAX_BYTES} bytes — trimmed\n")
                self._f.flush()
        except Exception:  # noqa: BLE001 - trimming is best-effort, never fatal
            pass

    def write(self, data) -> int:
        n = self._f.write(data)
        self._trim_if_oversized()
        return n

    def flush(self) -> None:
        self._f.flush()

    def fileno(self) -> int:
        return self._f.fileno()

    def isatty(self) -> bool:
        return self._f.isatty()

    def __getattr__(self, name):
        # Delegate everything else (encoding, buffer, closed, …) to the file.
        if name == "_f":  # never recurse before __init__ has set it
            raise AttributeError(name)
        return getattr(self._f, name)


def _windowed_log_path() -> str | None:
    """Best-effort per-user log file for a console-less launch.

    A windowed .exe (Windows), a .app opened from the dock/Spotlight (macOS), or an
    AppImage whose .desktop has ``Terminal=false`` (Linux) has no console, so its
    output must go somewhere a user can find later. Returns a writable per-user path,
    or None when nothing writable can be found (the caller then uses the OS null
    device). Never raises.
    """
    try:
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
        elif sys.platform == "darwin":
            base = os.path.expanduser("~/Library/Logs")
        else:
            base = os.environ.get("XDG_STATE_HOME") or os.path.join(
                os.path.expanduser("~"), ".local", "state")
        d = os.path.join(base, "OwnVoiceReader", "logs")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "OwnVoiceReader.log")
        with open(path, "a", encoding="utf-8"):  # prove the location is writable
            pass
        return path
    except Exception:  # noqa: BLE001
        return None


def _is_null_device(stream) -> bool:
    """True when ``stream`` is the OS null device — a *detached* menu launch's stdout.

    A console-less launch has two shapes: ``sys.stdout``/``sys.stderr`` == None (a
    windowed .exe / a dock-launched .app), *or* the OS null device (a .deb/.AppImage
    menu entry with ``Terminal=false`` hands the child a /dev/null rather than None).
    In the second shape the streams are not None, so a naive ``is None`` check no-ops
    and *every* diagnostic — the banner, the window-failure message, the "handed to a
    terminal" line — is written to /dev/null and vanishes: the user sees nothing and
    cannot tell why the window failed (the "no fallback I can see" report). We detect
    the null device by comparing the open file's (device, inode) to /dev/null's, so a
    real terminal or a CI pipe (a different inode) is NOT matched — only the null device
    is. Never raises.
    """
    try:
        st = os.fstat(stream.fileno())
        nul = os.stat(os.devnull)
        return st.st_dev == nul.st_dev and st.st_ino == nul.st_ino
    except Exception:  # noqa: BLE001
        return False


def ensure_stdio() -> str | None:
    """Guarantee ``sys.stdout`` / ``sys.stderr`` are real, writable streams.

    A console-less launch — a frozen windowed build (PyInstaller ``--noconsole`` on
    Windows), a .app from the dock on macOS, or an AppImage/.deb menu entry with
    ``Terminal=false`` on Linux — has no console for uvicorn's logging config: its
    ``Config`` calls ``sys.stdout.isatty()`` the instant it is built, which on a None
    stream raises ``AttributeError: 'NoneType' object has no attribute 'isatty'`` and
    kills the app *before the window or browser can open* — the Windows post-install
    crash. On a Linux *menu* launch the streams are instead the null device (not None),
    so no crash happens — but then the diagnostics (incl. the window-failure fallback
    message) silently go to /dev/null and the user sees no fallback at all. We cover
    both shapes: point both streams at a per-user log file (so a window failure leaves a
    trail to read) or, failing that, the OS null device, and record the path in
    ``$OWNVOICEREADER_LOG`` for the rest of the process (incl. a re-run). A no-op when a
    real console stream exists (a tty or a CI pipe — the normal terminal / dev / ``--auto``
    launch).
    """
    global _stdio_log_path
    # A real terminal / dev / CI-pipe launch is untouched. A console-less launch —
    # stdout/stderr == None OR the OS null device — has no console, so give the
    # diagnostics a home.
    if sys.stdout is not None and sys.stderr is not None \
            and not _is_null_device(sys.stdout) and not _is_null_device(sys.stderr):
        return _stdio_log_path

    path = _windowed_log_path()
    if path is not None:
        # Size-capped (LOG_MAX_BYTES): the log trims itself in place once it
        # passes ~1 MB, on every platform — it can never grow unbounded.
        stream = _CappedLogStream(path)
        os.environ["OWNVOICEREADER_LOG"] = path
    else:
        stream = open(os.devnull, "w", encoding="utf-8", errors="replace")  # noqa: SIM115
    if sys.stdout is None or _is_null_device(sys.stdout):
        sys.stdout = stream
    if sys.stderr is None or _is_null_device(sys.stderr):
        sys.stderr = stream
    _stdio_log_path = path
    return path


def _configure_logging(verbose: int) -> None:
    level = logging.WARNING
    if verbose == 1:
        level = logging.INFO
    elif verbose >= 2:
        level = logging.DEBUG
    logging.basicConfig(
        level=level,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code."""
    # A console-less (windowed) launch has no stdout/stderr; uvicorn's logging config
    # chokes on None, so give them a real stream first (a no-op in a real terminal).
    ensure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    # defaults -> env (OWNVOICEREADER_*) -> CLI flags (final precedence)
    config = Config.from_env()
    if args.pdf:
        config.pdf_path = args.pdf
    config.override_from_args(args)

    # A13: local-only is the default unless the user explicitly opts out.
    # We only flip it off via a future --allow-cloud flag; for now local_only stays True.

    try:
        from .server.app import start
    except Exception as exc:  # pragma: no cover - missing optional dep  # noqa: BLE001
        print(f"OwnVoiceReader could not start its server: {exc}", file=sys.stderr)
        print("Install the server extras:  pip install 'ownvoicereader[server]'", file=sys.stderr)
        return 1

    try:
        start(config)
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"OwnVoiceReader failed to bind the server: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
