"""ensure_stdio: the fix for the Windows post-install crash.

A console-less launch (a windowed .exe on Windows, a .app from the dock on macOS, an
AppImage .desktop with Terminal=false on Linux) runs with ``sys.stdout`` /
``sys.stderr`` == None. uvicorn's logging config calls ``sys.stdout.isatty()`` the
instant its Config is built, raising ``AttributeError: 'NoneType' object has no
attribute 'isatty'`` and killing the app before the window or browser can open. These
tests encode that exact crash and the fix: a real stream, a per-user log file, or the
OS null device.
"""

from __future__ import annotations

import os
import sys

from ownvoicereader import cli


# --------------------------------------------------------------------------- #
# the no-op: a real terminal / dev launch is untouched
# --------------------------------------------------------------------------- #
def test_ensure_stdio_noop_with_real_streams(monkeypatch):
    import io
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr(cli, "_stdio_log_path", None)
    monkeypatch.delenv("OWNVOICEREADER_LOG", raising=False)
    ret = cli.ensure_stdio()
    assert ret is None                       # no log path was created
    assert sys.stdout is out and sys.stderr is err  # the real streams were kept
    assert "OWNVOICEREADER_LOG" not in os.environ


# --------------------------------------------------------------------------- #
# the regression: a windowed build must not crash on isatty()
# --------------------------------------------------------------------------- #
def test_ensure_stdio_replaces_none_stdout(monkeypatch, tmp_path):
    # The exact Windows post-install crash: sys.stdout == None, and uvicorn's logging
    # config calls sys.stdout.isatty() -> AttributeError.
    log = tmp_path / "OwnVoiceReader.log"
    monkeypatch.setattr(cli, "_windowed_log_path", lambda: str(log))
    monkeypatch.setattr(cli, "_stdio_log_path", None)
    monkeypatch.setattr("sys.stdout", None)
    monkeypatch.setattr("sys.stderr", None)
    monkeypatch.delenv("OWNVOICEREADER_LOG", raising=False)

    ret = cli.ensure_stdio()
    assert ret == str(log)
    assert sys.stdout is not None and sys.stderr is not None
    # the call that used to raise AttributeError now works:
    sys.stdout.isatty()                       # must not raise
    # it is the per-user log file, recorded for the rest of the process:
    assert "OWNVOICEREADER_LOG" in os.environ and os.environ["OWNVOICEREADER_LOG"] == str(log)
    sys.stdout.write("hello\n"); sys.stdout.flush()
    assert log.read_text().startswith("hello")


# --------------------------------------------------------------------------- #
# no writable log location -> the OS null device (never crashes)
# --------------------------------------------------------------------------- #
def test_ensure_stdio_falls_back_to_null_device(monkeypatch):
    monkeypatch.setattr(cli, "_windowed_log_path", lambda: None)
    monkeypatch.setattr(cli, "_stdio_log_path", None)
    monkeypatch.setattr("sys.stdout", None)
    monkeypatch.setattr("sys.stderr", None)
    monkeypatch.delenv("OWNVOICEREADER_LOG", raising=False)

    ret = cli.ensure_stdio()

    assert ret is None
    assert sys.stdout is not None and sys.stderr is not None
    # a real stream: writing does not raise, isatty() does not raise
    sys.stdout.write("x"); sys.stdout.flush()
    sys.stdout.isatty()
    assert "OWNVOICEREADER_LOG" not in os.environ


# --------------------------------------------------------------------------- #
# per-platform log location
# --------------------------------------------------------------------------- #
def test_windowed_log_path_windows(monkeypatch, tmp_path):
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    p = cli._windowed_log_path()
    assert p is not None
    assert p.endswith(os.path.join("local", "OwnVoiceReader", "logs", "OwnVoiceReader.log"))
    assert os.path.isfile(p)


def test_windowed_log_path_linux(monkeypatch, tmp_path):
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    p = cli._windowed_log_path()
    assert p is not None
    assert p.endswith(os.path.join("state", "OwnVoiceReader", "logs", "OwnVoiceReader.log"))
    assert os.path.isfile(p)


def test_windowed_log_path_macos(monkeypatch, tmp_path):
    import os.path as osp
    monkeypatch.setattr("sys.platform", "darwin")
    # the macOS branch uses expanduser("~/Library/Logs"); redirect it to tmp
    monkeypatch.setattr("os.path.expanduser",
                        lambda p: osp.join(str(tmp_path), p.lstrip("~").lstrip("/")))
    p = cli._windowed_log_path()
    assert p is not None
    assert p.endswith(osp.join("Library", "Logs", "OwnVoiceReader", "logs", "OwnVoiceReader.log"))
    assert os.path.isfile(p)


# --------------------------------------------------------------------------- #
# the detached menu launch: a .deb/.AppImage entry with Terminal=false hands the
# child a /dev/null stdout/stderr (NOT None), so a naive `is None` check no-ops and
# every diagnostic (banner, the window-failure fallback message) vanishes — the "no
# fallback I can see" report. ensure_stdio must detect the null device and redirect.
# --------------------------------------------------------------------------- #
def test_ensure_stdio_redirects_null_device(monkeypatch, tmp_path):
    log = tmp_path / "OwnVoiceReader.log"
    monkeypatch.setattr(cli, "_windowed_log_path", lambda: str(log))
    monkeypatch.setattr(cli, "_stdio_log_path", None)
    devnull = open(os.devnull, "w")  # noqa: SIM115
    monkeypatch.setattr("sys.stdout", devnull)
    monkeypatch.setattr("sys.stderr", devnull)
    monkeypatch.delenv("OWNVOICEREADER_LOG", raising=False)

    ret = cli.ensure_stdio()
    assert ret == str(log)
    # the /dev/null streams were replaced by the writable log file:
    assert sys.stdout is not devnull and sys.stderr is not devnull
    assert os.environ["OWNVOICEREADER_LOG"] == str(log)
    # diagnostics now land in the log instead of vanishing to /dev/null:
    sys.stdout.write("diagnostic\n")
    sys.stdout.flush()
    assert log.read_text().startswith("diagnostic")
    devnull.close()


def test_is_null_device_matches_only_the_null_device(tmp_path):
    # /dev/null itself is detected:
    assert cli._is_null_device(open(os.devnull, "w")) is True  # noqa: SIM115
    # a real, writable file is NOT the null device (a different inode):
    with open(tmp_path / "real.log", "w") as real:
        assert cli._is_null_device(real) is False
    # a stream with no fileno (e.g. a captured StringIO in a test) is not the null
    # device, and must never raise:
    import io
    assert cli._is_null_device(io.StringIO()) is False
