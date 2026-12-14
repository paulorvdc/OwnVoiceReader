"""server/window.py — the desktop window host (M6 Phase 1).

The headline M6 deliverable: open the running viewer in its **own native window** —
a Discord-like "the window *is* the app" experience, not a browser tab — via
**pywebview**'s Qt backend (QtWebEngine; native and self-contained, which is what a
packaged binary wants). The *current* vanilla-JS UI loads unchanged at
``http://127.0.0.1:<port>/``.

Thread model — the constraint that shapes everything
----------------------------------------------------
Webview backends require the **main thread**, so uvicorn runs in a **background
thread** and the window owns the main thread. Shutdown is driven by the window's
*close event*, not by ``atexit``: when a window close kills the process some
platforms never run ``atexit``, so the temp-dir cleanup is hooked to the close.

The window is the primary path; the browser is a last resort
------------------------------------------------------------
The native window is what runs. If — and only if — no native window can be opened
(pywebview missing, no backend, no display) we fall back to opening the URL in the
user's browser *and keep the server alive*, so the app is never left un-started.
That fallback is a **loud last resort** (a prominent stderr line), never the easy
path: it is what a packaged binary does so an end user is never stuck, not a
shortcut the developer leans on. It is also what makes the host testable on a
headless CI box (no window) while still opening a real window on a desktop.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable

import uvicorn

from .app import _open_when_ready

log = logging.getLogger("ownvoicereader.window")

# Window geometry. The *ideal* size is 1440x900 — open at it on a large screen,
# but fit to the screen when it's smaller (so the window never exceeds the
# display; see fit_to_screen). min_size is just the resize floor, kept small so it
# never fights a small-screen fit.
DEFAULT_TITLE = "OwnVoiceReader"
IDEAL_WIDTH = 1440
IDEAL_HEIGHT = 900
DEFAULT_MIN_SIZE = (640, 400)

# QtWebEngine (Chromium) refuses to start under a restrictive sandbox unless told
# otherwise — the case in most packaged/container/AppImage contexts, and a real
# reliability need (not a dev convenience). Set via setdefault so a user's own
# choice still wins. The platform (xcb vs wayland vs …) is left to Qt: a window
# opens on either here, so we do not force it.
_QTWEBENGINE_DEFAULT_FLAGS = "--no-sandbox --disable-gpu"


class WindowUnavailable(Exception):
    """No native window backend / display is available; the caller falls back to a browser."""


def _apply_webview_env() -> None:
    """Set the Qt/Chromium env a packaged window needs, without clobbering a user's."""
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", _QTWEBENGINE_DEFAULT_FLAGS)


def fit_to_screen(target_w: int, target_h: int, screen_w: int, screen_h: int):
    """Fit a desired window size to a screen, on each axis: the ideal on a large
    screen, the screen size when it's smaller — so the window never exceeds the
    display. Pure + testable.

    ``(1440, 900)`` on a 2560x1440 screen -> ``(1440, 900)``; on a 1366x768 screen
    -> ``(1366, 768)``.
    """
    return min(target_w, screen_w), min(target_h, screen_h)


def _screen_size() -> tuple[int, int]:
    """Best-effort primary screen size in px ``(w, h)``; degrades to the ideal.

    pywebview's ``screens`` is populated as soon as the Qt backend loads (verified
    before the window is created), so we read it here. On any failure — no backend,
    headless, or before init — we return the ideal size, so the window still opens
    at a sane default. Never raises.
    """
    try:
        import webview
        screens = getattr(webview, "screens", None)
        if screens:
            # The largest screen: a big primary should win over a small secondary.
            sc = max(screens, key=lambda s: int(s.width) * int(s.height))
            w, h = int(sc.width), int(sc.height)
            if w > 0 and h > 0:
                return w, h
    except Exception:  # noqa: BLE001, S110
        pass
    return IDEAL_WIDTH, IDEAL_HEIGHT


def serve_in_thread(app, host: str, port: int):
    """Start uvicorn in a background thread, so the main thread is free for the window.

    Returns ``(server, thread)``. Stop it with ``server.should_exit = True`` then
    ``thread.join()`` — unlike the blocking ``uvicorn.run`` the browser path uses,
    this is *stoppable*, which the window's close handler needs.
    """
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    # uvicorn installs SIGINT/SIGTERM handlers, which are illegal off the main
    # thread; the window's close drives shutdown instead.
    server.install_signal_handlers = lambda: None

    def _run() -> None:
        # Server.serve() is a coroutine; run it in this thread's own event loop so
        # the background thread actually serves (a bare target=server.serve would
        # just create the coroutine and never await it).
        asyncio.run(server.serve())

    thread = threading.Thread(target=_run, name="uvicorn-window", daemon=True)
    thread.start()
    return server, thread


def wait_until_ready(url: str, timeout: float = 15.0) -> bool:
    """Poll /healthz until the server answers 200 (or the deadline).

    Mirrors the browser path's ``_open_when_ready`` loop, so window-open timing is
    identical. Returns True when ready, False on timeout.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "healthz", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    return False


def _once(fn: Callable[[], None]) -> Callable[[], None]:
    """Run ``fn`` at most once, no matter how many callers invoke the wrapper.

    The window's ``closing`` event *and* a post-``start()`` guard can both fire, so
    the temp-dir cleanup must run exactly once.
    """
    done = threading.Event()
    def _wrapped() -> None:
        if done.is_set():
            return
        done.set()
        try:
            fn()
        except Exception as exc:  # pragma: no cover - cleanup must never abort  # noqa: BLE001
            log.warning("window cleanup failed: %s", exc)
    return _wrapped


def stop_server(server, thread, on_close: Callable[[], None] | None = None) -> None:
    """Stop the server thread and (optionally) run ``on_close`` (the temp-dir cleanup).

    ``should_exit`` / ``join`` are harmless to repeat; the once-guard lives at the
    call site (:func:`_once`), so this is safe to call more than once.
    """
    server.should_exit = True
    if thread.is_alive():
        thread.join(timeout=5.0)
    if on_close:
        on_close()


def open_native_window(url: str, *, on_close: Callable[[], None] | None = None,
                       title: str = DEFAULT_TITLE, width: int = IDEAL_WIDTH,
                       height: int = IDEAL_HEIGHT,
                       min_size=tuple(DEFAULT_MIN_SIZE)) -> None:
    """Open the running viewer in its own native window, blocking the main thread.

    The window opens at the *ideal* size (1440x900) on a large screen, or at the
    screen size when it's smaller (see :func:`fit_to_screen`) — so it never exceeds
    the display. Raises :class:`WindowUnavailable` if pywebview or its backend/
    display is unavailable (the caller then falls back to the browser). ``on_close``
    is invoked once when the window closes — hooked on the ``closing`` event *and*
    after ``start()`` returns, so cleanup runs even if the close kills the loop.
    """
    _apply_webview_env()
    try:
        import webview
    except Exception as exc:  # pragma: no cover - pywebview is the desktop extra
        raise WindowUnavailable(f"pywebview is not available: {exc}") from exc

    # Open at the ideal size on a large screen, fit to the screen when it's smaller.
    screen_w, screen_h = _screen_size()
    width, height = fit_to_screen(width, height, screen_w, screen_h)
    log.info("window %dx%d (screen %dx%d)", width, height, screen_w, screen_h)

    once_close = _once(on_close) if on_close else None
    try:
        window = webview.create_window(
            title, url, width=width, height=height, min_size=tuple(min_size),
        )
        if once_close is not None:
            window.events.closing += once_close
        webview.start()  # blocks on the main thread until the window is closed
    except Exception as exc:
        raise WindowUnavailable(f"the native window could not open: {exc}") from exc
    # Some platforms return from start() without firing `closing`; run once more.
    if once_close is not None:
        once_close()
    # v0.4.6: leave through ``os._exit``, not a normal return. Once the Qwen add-on's
    # torch has been imported it registers C++ static destructors, and on macOS a
    # normal ``exit()`` runs them *after* the interpreter is torn down — a segfault on
    # every quit (pytorch/pytorch#23540, #101185; the crash is ``type_dealloc`` inside
    # libtorch_python's destructor via ``__cxa_finalize``). ``os._exit`` skips those
    # destructors. Everything the app must persist has already run by this line (the
    # ``once_close`` cleanup above + the server stop), so we flush the windowed log
    # (best-effort — a flush problem must never become an app problem) and hard-exit.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.flush()
        except Exception:  # noqa: BLE001, S110
            pass
    os._exit(0)


def launch_window(app, host: str, port: int, *, url: str | None = None,
                  open_browser: bool = True,
                  on_close: Callable[[], None] | None = None,
                  title: str = DEFAULT_TITLE, width: int = IDEAL_WIDTH,
                  height: int = IDEAL_HEIGHT,
                  min_size=tuple(DEFAULT_MIN_SIZE)) -> int:
    """Open the viewer in its own native window; fall back to the browser as a last resort.

    Starts uvicorn in a background thread, waits for /healthz, then opens the window
    on the main thread. On close — or, as a last resort, on any window failure or a
    server that never comes up — the server is stopped and ``on_close`` (the
    temp-dir cleanup) runs exactly once. The browser fallback is loud (a stderr line)
    because it is a last resort, not the normal path. Returns the bound port.
    """
    url = url or f"http://{host}:{port}/"
    server, thread = serve_in_thread(app, host, port)
    stop = _once(lambda: stop_server(server, thread, on_close))

    opened_window = False
    try:
        if not wait_until_ready(url, timeout=15.0):
            raise WindowUnavailable("server did not become ready in time")
        open_native_window(url, on_close=stop, title=title, width=width,
                           height=height, min_size=min_size)
        opened_window = True
    except WindowUnavailable as exc:
        # Last resort: the native window could not open. Open the browser so the app
        # is never left un-started, and say so loudly.
        _fall_back_to_browser(server, thread, url, open_browser, reason=exc)
    finally:
        # A normal window close already ran `stop` via the close handler; only stop
        # here if we got this far without a window (a fallback, or a not-ready server).
        if not opened_window:
            stop()
    return port


def _fall_back_to_browser(server, thread, url: str, open_browser: bool, *,
                          reason: Exception) -> None:
    """Loud last resort: the native window could not open.

    We do NOT leave the server running invisibly — the old ``thread.join()`` meant a
    menu launch the user can neither see nor stop (the "kept the server open" hang).
    Instead we (1) open the UI in the browser and (2) hand the running server to a
    *visible* terminal, so the user can watch it and stop it with Ctrl-C. When no
    terminal emulator exists (a truly headless box, where there is nothing to show it
    in) we keep the in-process server and open the browser — the only option there.
    """
    log.warning("native window unavailable (%s); falling back to the browser", reason)
    # On a console-less launch (windowed .exe / .app / AppImage) our own stderr is a
    # log file, not a console — say so, and point the user at it.
    log_path = os.environ.get("OWNVOICEREADER_LOG")
    log_line = f"\nA log was written to: {log_path}\n" if log_path else ""
    print(
        "\n[OwnVoiceReader] Could not open a native window "
        f"({reason}).\n"
        "Opening the reader in your browser and handing the server to a terminal, "
        "so you can watch it and stop it with Ctrl-C."
        f"{log_line}",
        file=sys.stderr,
    )

    # Preferred: a visible terminal that runs the server. We re-run THIS app in
    # browser mode (no window, same host/port) inside a terminal emulator; the
    # terminal then owns the server. We stop the in-process server first so the
    # re-run can bind the same port, then let this process exit — the terminal keeps
    # serving and the user Ctrl-C's it when done.
    if _hand_server_to_terminal(url, open_browser):
        stop_server(server, thread)
        return

    # No terminal emulator (headless): the in-process server is the only place to run
    # it. Open the browser and keep it alive until the user stops it (Ctrl-C).
    if open_browser:
        _open_when_ready(url)
    _block_foreground(server, thread)


def _browser_mode_command(url: str, open_browser: bool) -> list:
    """The argv to re-run *this* app in browser mode (no native window) on the same
    host/port, for a terminal. ``sys.argv[0]`` is the frozen exe (or the interpreter /
    entry in dev); the window/transport flags are stripped and re-added explicitly so
    the re-run is deterministic — a free port chosen at runtime is pinned via --port,
    and --no-window stops the re-run from looping back onto the window that just failed.
    """
    from urllib.parse import urlparse
    u = urlparse(url)
    host = u.hostname or "127.0.0.1"
    port = u.port or 6767

    # Drop the flags we re-add (and the value after --host / --port), keep the rest
    # (the PDF path, --playback, --llm, …).
    skip_flags = {"--window", "--no-window", "--no-browser"}
    valued_flags = {"--host", "--port"}
    out: list = []
    skip_next_value = False
    for a in sys.argv[1:]:
        if skip_next_value:
            skip_next_value = False
            continue
        if a in skip_flags:
            continue
        if a in valued_flags:
            skip_next_value = True
            continue
        out.append(a)

    cmd = [sys.argv[0], *out, "--no-window", "--host", host, "--port", str(port)]
    if not open_browser:
        cmd.append("--no-browser")
    return cmd


def _terminal_emulator_argv(server_cmd: list, platform: str) -> list | None:
    """The argv to spawn a terminal emulator that runs ``server_cmd``, per platform.
    Returns None when no terminal emulator is on PATH (a truly headless box — there is
    nothing to show the server in, so the caller keeps the in-process server).
    """
    joined = " ".join(shlex.quote(str(a)) for a in server_cmd)
    if platform == "darwin":
        if shutil.which("osascript"):
            return ["osascript", "-e",
                    f'tell application "Terminal" to do script {shlex.quote(joined)}']
        return None
    if platform == "win32":
        # `cmd /c start "" <cmd>` opens a new console window running the server.
        return ["cmd", "/c", "start", ""] + server_cmd
    # Linux: the first terminal emulator on PATH wins; each has its own flag to run a
    # command (some take `--`, some `-e`).
    for name, flag in (
        ("gnome-terminal", ["--"]),
        ("tilix", ["--"]),
        ("mate-terminal", ["--"]),
        ("xterm", ["-e"]),
        ("konsole", ["-e"]),
        ("xfce4-terminal", ["-e"]),
        ("kitty", ["-e"]),
        ("alacritty", ["-e"]),
        ("termite", ["-e"]),
        ("lxterminal", ["-e"]),
    ):
        if shutil.which(name):
            return [name, *flag, *server_cmd]
    return None


def _hand_server_to_terminal(url: str, open_browser: bool) -> bool:
    """Hand the running server to a *visible* terminal by re-running this app in
    browser mode inside a platform terminal emulator (same host/port). Returns True
    when a terminal was spawned (the caller stops the in-process server, freeing the
    port, and exits — the terminal keeps serving). Returns False when no terminal
    emulator is available (headless), so the caller keeps the in-process server.
    """
    server_cmd = _browser_mode_command(url, open_browser)
    argv = _terminal_emulator_argv(server_cmd, sys.platform)
    if not argv:
        log.info("no terminal emulator on PATH; keeping the in-process server")
        return False
    try:
        # start_new_session detaches it so the terminal survives this process exiting.
        kwargs = {"start_new_session": True} if sys.platform != "win32" else {}
        subprocess.Popen(argv, **kwargs)
        log.info("handed the server to a terminal (%s)", argv[0])
        return True
    except Exception as exc:  # pragma: no cover - a spawn failure is logged, not fatal  # noqa: BLE001
        log.warning("could not spawn a terminal for the server: %s", exc)
        return False


def _block_foreground(server, thread) -> None:
    """Keep the main thread alive until the user stops the server (Ctrl-C).

    The threaded uvicorn serves the browser; this just waits so the process doesn't
    exit first. On SIGINT we ask the server to exit, then join. Off the main thread
    (e.g. a test) the signal install is skipped and we simply join.
    """
    import signal
    def _sigint(signum, frame):
        server.should_exit = True
    try:
        signal.signal(signal.SIGINT, _sigint)
    except (ValueError, OSError):  # not the main thread, or unsupported
        pass
    thread.join()
