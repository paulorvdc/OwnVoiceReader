"""Tests for the desktop window host (M6 Phase 1, ownvoicereader/server/window.py).

These run without a display or a native backend: the threaded uvicorn + /healthz poll
are real, while the *window open* is simulated by monkeypatching, so the host is
verifiable on a headless CI box. The window is the primary path; the browser fallback
is a last resort — both branches are covered here.
"""

from __future__ import annotations

import json
import sys
import urllib.request

import pytest

from ownvoicereader import cli
from ownvoicereader.config import Config
from ownvoicereader.server import window
from ownvoicereader.server.app import ServerState, _free_port, create_app


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #
def test_serve_in_thread_serves_healthz():
    """The background-threaded uvicorn actually serves, then stops cleanly."""
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    server, thread = window.serve_in_thread(app, "127.0.0.1", port)
    try:
        assert window.wait_until_ready(f"http://127.0.0.1:{port}/", timeout=10.0) is True
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3.0) as r:
            assert json.loads(r.read())["ok"] is True
    finally:
        window.stop_server(server, thread)
    assert not thread.is_alive()


def test_wait_until_ready_times_out_on_dead_port():
    # Port 1 is privileged/dead: the poll never answers 200, so it returns False.
    assert window.wait_until_ready("http://127.0.0.1:1/healthz", timeout=0.4) is False


def test_once_runs_the_callback_at_most_once():
    calls = []
    once = window._once(lambda: calls.append(1))
    once()
    once()
    once()
    assert calls == [1]


# --------------------------------------------------------------------------- #
# the window is the primary path; opening it runs on_close exactly once
# --------------------------------------------------------------------------- #
def test_launch_window_opens_then_cleans_up(monkeypatch):
    """When the window opens and is closed, on_close (the temp-dir cleanup) runs once."""
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    closed = []

    def _fake_open(url, *, on_close=None, **_kwargs):
        # Simulate a window that opens, is used, then closed: run its close handler.
        if on_close is not None:
            on_close()

    monkeypatch.setattr(window, "open_native_window", _fake_open)
    result = window.launch_window(app, "127.0.0.1", port, open_browser=False,
                                 on_close=lambda: closed.append(1))
    assert result == port
    assert closed == [1]  # cleanup ran exactly once, on close


# --------------------------------------------------------------------------- #
# last resort: when the window can't open, fall back to the browser (loud, once)
# --------------------------------------------------------------------------- #
def test_launch_window_falls_back_to_browser(monkeypatch):
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    closed = []
    fell_back = []

    def _no_window(url, *, on_close=None, **_kwargs):
        raise window.WindowUnavailable("no native backend in this test")

    # Replace the fallback with a no-op so the test does not block on Ctrl-C; the
    # real fallback keeps the server alive until the user stops it.
    monkeypatch.setattr(window, "_fall_back_to_browser",
                        lambda *a, **k: fell_back.append(True))
    monkeypatch.setattr(window, "open_native_window", _no_window)

    result = window.launch_window(app, "127.0.0.1", port, open_browser=False,
                                 on_close=lambda: closed.append(1))
    assert result == port
    assert fell_back == [True]     # the last-resort path ran
    assert closed == [1]           # and cleanup still ran exactly once


def test_open_native_window_unavailable(monkeypatch):
    """When no backend can open, open_native_window raises WindowUnavailable."""
    try:
        import webview
    except Exception:  # noqa: BLE001
        # pywebview not installed: the import inside open_native_window fails.
        with pytest.raises(window.WindowUnavailable):
            window.open_native_window("http://127.0.0.1:1/")
        return
    # pywebview present but no usable backend: force start() to fail.
    def _boom(*_a, **_k):
        raise RuntimeError("no backend in this test")

    monkeypatch.setattr(webview, "start", _boom)
    with pytest.raises(window.WindowUnavailable):
        window.open_native_window("http://127.0.0.1:1/", on_close=lambda: None)


# --------------------------------------------------------------------------- #
# window sizing: the ideal (1440x900) on a large screen, the screen size when
# it's smaller — so the window never exceeds the display
# --------------------------------------------------------------------------- #
def test_fit_to_screen_uses_ideal_on_a_large_screen():
    # A 2560x1440 screen is bigger than the ideal, so we open at the ideal.
    assert window.fit_to_screen(1440, 900, 2560, 1440) == (1440, 900)


def test_fit_to_screen_uses_screen_when_smaller():
    # A 1366x768 screen is smaller on both axes, so we fit to it exactly.
    assert window.fit_to_screen(1440, 900, 1366, 768) == (1366, 768)


def test_fit_to_screen_mixed_axes():
    # Width fits the screen, height keeps the ideal — independently, per axis.
    assert window.fit_to_screen(1440, 900, 1000, 1440) == (1000, 900)
    assert window.fit_to_screen(1440, 900, 2560, 600) == (1440, 600)


def test_screen_size_reads_the_largest_screen(monkeypatch):
    webview = pytest.importorskip("webview")

    class _Screen:
        def __init__(self, w, h):
            self.width, self.height = w, h

    # The largest screen wins over a smaller secondary.
    monkeypatch.setattr(webview, "screens",
                        [_Screen(1366, 768), _Screen(2560, 1440)])
    assert window._screen_size() == (2560, 1440)


def test_screen_size_falls_back_to_ideal(monkeypatch):
    webview = pytest.importorskip("webview")
    # No screens (headless / before init): degrade to the ideal, never raise.
    monkeypatch.setattr(webview, "screens", [])
    assert window._screen_size() == (window.IDEAL_WIDTH, window.IDEAL_HEIGHT)


# --------------------------------------------------------------------------- #
# the last resort, reworked: on a window failure the server is handed to a *visible*
# terminal (browser + a stoppable terminal) instead of an invisible thread.join() hang
# --------------------------------------------------------------------------- #
def test_browser_mode_command_strips_window_and_pins_port(monkeypatch):
    # The running app is in GUI mode (the entry forced --window); the fallback re-runs
    # it in browser mode on the same host/port, without looping back onto the window.
    monkeypatch.setattr(window.sys, "argv",
                        ["OwnVoiceReader", "--window", "paper.pdf", "--port", "6767"])
    cmd = window._browser_mode_command("http://127.0.0.1:6767/", open_browser=True)
    assert cmd[0] == "OwnVoiceReader"
    assert "--no-window" in cmd and "--window" not in cmd   # never re-force the window
    assert "paper.pdf" in cmd                                # the document is carried
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert cmd[cmd.index("--port") + 1] == "6767"            # the port is pinned
    assert "--no-browser" not in cmd                          # the terminal's server opens it


def test_browser_mode_command_adds_no_browser_when_disabled(monkeypatch):
    monkeypatch.setattr(window.sys, "argv", ["OwnVoiceReader", "paper.pdf"])
    cmd = window._browser_mode_command("http://127.0.0.1:8080/", open_browser=False)
    assert "--no-browser" in cmd
    assert cmd[cmd.index("--port") + 1] == "8080"


def test_terminal_emulator_argv_linux_picks_first(monkeypatch):
    # Only xterm is "installed": the fallback picks it with its -e flag.
    monkeypatch.setattr(window.shutil, "which",
                        lambda name: "/usr/bin/xterm" if name == "xterm" else None)
    assert window._terminal_emulator_argv(["prog", "arg"], platform="linux") == \
        ["xterm", "-e", "prog", "arg"]


def test_terminal_emulator_argv_none_when_no_terminal(monkeypatch):
    # No terminal emulator on PATH (a truly headless box): the caller keeps in-process.
    monkeypatch.setattr(window.shutil, "which", lambda name: None)
    assert window._terminal_emulator_argv(["prog"], platform="linux") is None
    assert window._terminal_emulator_argv(["prog"], platform="darwin") is None


def test_terminal_emulator_argv_mac_uses_osascript(monkeypatch):
    monkeypatch.setattr(window.shutil, "which",
                        lambda name: "/usr/bin/osascript" if name == "osascript" else None)
    argv = window._terminal_emulator_argv(["prog"], platform="darwin")
    assert argv[0] == "osascript" and "Terminal" in argv[-1]


def test_fall_back_hands_server_to_terminal(monkeypatch):
    """With a terminal available, the fallback stops the in-process server (the terminal
    now owns it) and does NOT hang — the user can see and Ctrl-C the terminal."""
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    server, thread = window.serve_in_thread(app, "127.0.0.1", port)
    handed = []
    monkeypatch.setattr(window, "_hand_server_to_terminal",
                        lambda url, open_browser: (handed.append(True), True)[1])
    window._fall_back_to_browser(server, thread, f"http://127.0.0.1:{port}/",
                                 open_browser=True, reason=RuntimeError("no window"))
    assert handed == [True]
    assert not thread.is_alive()        # the in-process server was stopped for the terminal
    window.stop_server(server, thread)  # ensure clean teardown


def test_fall_back_keeps_inprocess_when_no_terminal(monkeypatch):
    """No terminal (headless): the in-process server is kept and the browser is opened —
    the only option when there is nothing to show the server in."""
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    server, thread = window.serve_in_thread(app, "127.0.0.1", port)
    monkeypatch.setattr(window, "_hand_server_to_terminal", lambda url, open_browser: False)
    opened, blocked = [], []
    monkeypatch.setattr(window, "_open_when_ready", lambda url: opened.append(url))
    monkeypatch.setattr(window, "_block_foreground", lambda s, t: blocked.append(True))
    window._fall_back_to_browser(server, thread, f"http://127.0.0.1:{port}/",
                                 open_browser=True, reason=RuntimeError("no window"))
    assert opened == [f"http://127.0.0.1:{port}/"]   # the browser was opened
    assert blocked == [True]                           # the in-process server was kept
    window.stop_server(server, thread)


def test_fall_back_message_names_the_log_file(monkeypatch, capsys, tmp_path):
    """On a console-less launch (the stdout/stderr is a log file, not a console) the
    fallback names that log file so the user knows where to look."""
    log = tmp_path / "OwnVoiceReader.log"
    monkeypatch.setenv("OWNVOICEREADER_LOG", str(log))
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    server, thread = window.serve_in_thread(app, "127.0.0.1", port)
    monkeypatch.setattr(window, "_hand_server_to_terminal", lambda url, open_browser: False)
    monkeypatch.setattr(window, "_open_when_ready", lambda url: None)
    monkeypatch.setattr(window, "_block_foreground", lambda s, t: None)
    window._fall_back_to_browser(server, thread, f"http://127.0.0.1:{port}/",
                                 open_browser=False, reason=RuntimeError("no window"))
    assert str(log) in capsys.readouterr().err        # the log path was surfaced
    window.stop_server(server, thread)


# --------------------------------------------------------------------------- #
# regression for the v0.2.1 crash "Unable to configure formatter 'default'": a
# console-less launch (a windowed .exe / .app / a menu-launched .deb has stdout and
# stderr == None) crashed in serve_in_thread the instant uvicorn built its logging
# config — sys.stdout.isatty() raised AttributeError, killing the app BEFORE the window
# could open. ensure_stdio (called at the top of BOTH entry points) must cure it, so the
# window path builds and serves without crashing.
# --------------------------------------------------------------------------- #
def test_consoleless_window_path_does_not_crash_on_isatty(monkeypatch, tmp_path):
    import uvicorn
    monkeypatch.setattr(cli, "_windowed_log_path", lambda: str(tmp_path / "ov.log"))
    monkeypatch.setattr(cli, "_stdio_log_path", None)
    monkeypatch.delenv("OWNVOICEREADER_LOG", raising=False)
    # the console-less shape: no stdout/stderr at all.
    monkeypatch.setattr("sys.stdout", None)
    monkeypatch.setattr("sys.stderr", None)

    # Without the fix this is exactly the reported crash:
    try:
        uvicorn.Config(create_app(ServerState(config=Config())),
                       host="127.0.0.1", port=0, log_level="info")
        crashed = None
    except Exception as exc:  # noqa: BLE001
        crashed = exc
    assert isinstance(crashed, ValueError) and "formatter" in str(crashed).lower()

    # With the fix (what both entry points do first) the same path is clean:
    cli.ensure_stdio()
    assert sys.stdout is not None and sys.stderr is not None     # a real stream now
    app = create_app(ServerState(config=Config()))
    port = _free_port("127.0.0.1")
    server, thread = window.serve_in_thread(app, "127.0.0.1", port)   # window.py:110 site
    try:
        assert window.wait_until_ready(f"http://127.0.0.1:{port}/", timeout=10.0) is True
    finally:
        window.stop_server(server, thread)
