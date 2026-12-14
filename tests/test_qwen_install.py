"""Tests for v0.4.0 — the in-app Qwen3-TTS add-on installer.

Hermetic coverage of the installer + its server/viewer surface (no network,
no torch, no qwen-tts, no real user dir):

  * machine detection: the CUDA-13 gates (driver ≥ 580, compute cap ≥ 7.5 —
    CUDA 13 dropped Maxwell/Pascal/Volta), the target matrix per OS/arch, and
    the unsupported-machine hint;
  * the install lifecycle against a fake lockfile whose wheels are real (tiny)
  * zips served over ``file://`` URLs — the download, sha256 verification,
    extraction, marker, ``sys.path`` hook and progress events all run for real;
  * idempotence (an install is reported, never re-downloaded), the checksum
    mismatch / disk-space / unsupported / already-running guards, the partial
    -install repair, and the uninstall;
  * the engine's availability check sees the add-on through the ``sys.path``
    hook;
  * the server surface: ``_qwen_options`` carries the install summary and the
    WS ``install_qwen`` / ``uninstall_qwen`` commands reply with ``qwen_install``
    frames (progress + a fresh ``voice`` payload that re-gates the viewer — the
    install option never shows again once Qwen is installed).
"""

from __future__ import annotations

import hashlib
import json
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from ownvoicereader.voice import qwen_install as qi


# --------------------------------------------------------------------------- #
# fakes — real (tiny) wheels + a lockfile, served over file:// URLs
# --------------------------------------------------------------------------- #
def _make_wheel(tmp: Path, name: str, version: str, module: str) -> dict:
    """A minimal but *real* wheel (a zip) carrying one importable module."""
    dist = name.replace("-", "_")
    filename = f"{dist}-{version}-py3-none-any.whl"
    path = tmp / filename
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{module}/__init__.py", f'VERSION = "{version}"\n')
        zf.writestr(f"{dist}-{version}.dist-info/METADATA",
                    f"Metadata-Version: 2.1\nName: {name}\n"
                    f"Version: {version}\n")
    data = path.read_bytes()
    return {"name": name, "version": version, "filename": filename,
            "url": path.as_uri(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data)}


@pytest.fixture
def addon_env(tmp_path, monkeypatch):
    """A temp add-on dir + a fake lockfile target (two real, tiny wheels).

    ``select_target`` / ``lockfile_dir`` are patched so the install runs
    against the fake target — the download, checksum, extraction and marker
    paths are the real ones.
    """
    addon = tmp_path / "addon"
    monkeypatch.setenv(qi.QWEN_DIR_ENV, str(addon))
    qi.reset_profile_cache()
    qi.reset_lockfile_cache()
    whls = tmp_path / "whls"
    whls.mkdir()
    packages = [_make_wheel(whls, "qwen-tts", "0.1.1", "qwen_tts"),
                _make_wheel(whls, "fakepkg", "1.0", "fakepkg")]
    # The lockfile's Python must be the *running* interpreter's — the
    # v0.4.2 guard refuses an add-on built for another Python.
    running_py = f"{sys.version_info[0]}.{sys.version_info[1]}"
    lock = {"target": "test-target", "flavor": "cpu", "python": running_py,
            "generated": "2026-12-13", "packages": packages,
            "total_bytes": sum(p["size"] for p in packages)}
    lockdir = tmp_path / "lockfiles"
    lockdir.mkdir()
    (lockdir / "test-target.json").write_text(json.dumps(lock))
    monkeypatch.setattr(qi, "lockfile_dir", lambda: lockdir)
    monkeypatch.setattr(qi, "select_target", lambda profile=None: "test-target")
    return SimpleNamespace(addon=addon, lockdir=lockdir, whls=whls,
                           lock=lock)


def _fake_nvidia(monkeypatch, driver: str, cap: str, *,
                 driver_rc: int = 0, cap_rc: int = 0, present: bool = True):
    """Fake ``nvidia-smi`` for the probe: driver/cap query outputs."""
    monkeypatch.setattr(
        qi.shutil, "which",
        lambda name: "/usr/bin/nvidia-smi" if (present and name == "nvidia-smi")
        else None)

    def run(cmd, **kw):
        joined = " ".join(str(c) for c in cmd)
        if "driver_version" in joined:
            return SimpleNamespace(returncode=driver_rc, stdout=driver,
                                   stderr="")
        return SimpleNamespace(returncode=cap_rc, stdout=cap, stderr="")

    monkeypatch.setattr(qi.subprocess, "run", run)


# --------------------------------------------------------------------------- #
# machine detection — the CUDA-13 gates + the target matrix
# --------------------------------------------------------------------------- #
def test_select_target_matrix():
    assert qi.select_target(
        {"os": "linux", "arch": "x86_64", "cuda": True}) == "linux-x86_64-cuda"
    assert qi.select_target(
        {"os": "linux", "arch": "x86_64", "cuda": False}) == "linux-x86_64-cpu"
    assert qi.select_target(
        {"os": "windows", "arch": "x86_64", "cuda": True}) == "win-x86_64-cuda"
    assert qi.select_target(
        {"os": "windows", "arch": "x86_64", "cuda": False}) == "win-x86_64-cpu"
    # Apple Silicon: the macOS torch build carries MPS — one target
    assert qi.select_target({"os": "macos", "arch": "aarch64"}) == "mac-arm64"
    # no add-on build for these — the pip path is the answer
    assert qi.select_target({"os": "linux", "arch": "aarch64"}) is None
    assert qi.select_target({"os": "windows", "arch": "aarch64"}) is None
    assert qi.select_target({"os": "macos", "arch": "x86_64"}) is None


def test_flavor_for():
    assert qi._flavor_for("linux-x86_64-cuda") == "cuda"
    assert qi._flavor_for("win-x86_64-cpu") == "cpu"
    assert qi._flavor_for("mac-arm64") == "mps"
    assert qi._flavor_for(None) is None


def test_nvidia_probe_gates_cuda13(monkeypatch):
    # a Turing+ chip with a CUDA-13 driver -> capable
    _fake_nvidia(monkeypatch, "580.65.06\n", "12.0\n")
    ok, _reason = qi._nvidia_probe()
    assert ok is True
    # an older driver -> the CPU build (CUDA 13 needs >= 580.65)
    _fake_nvidia(monkeypatch, "570.86.15\n", "12.0\n")
    ok, reason = qi._nvidia_probe()
    assert ok is False and "580" in reason
    # a pre-Turing chip (Pascal) -> dropped by CUDA 13 -> the CPU build
    _fake_nvidia(monkeypatch, "580.65.06\n", "7.0\n")
    ok, reason = qi._nvidia_probe()
    assert ok is False and "7.5" in reason
    # compute_cap not queryable (an older nvidia-smi) -> the driver gate alone
    _fake_nvidia(monkeypatch, "580.65.06\n", "", cap_rc=1)
    ok, _reason = qi._nvidia_probe()
    assert ok is True
    # no nvidia-smi at all -> no CUDA
    _fake_nvidia(monkeypatch, "", "", present=False)
    ok, reason = qi._nvidia_probe()
    assert ok is False and "no NVIDIA" in reason


def test_machine_profile_is_cached(monkeypatch):
    qi.reset_profile_cache()
    calls: list = []

    def _build():
        calls.append(1)
        return {"os": "linux", "arch": "x86_64", "cuda": False,
                "cuda_reason": "", "mps": False, "free_bytes": 0}

    monkeypatch.setattr(qi, "_build_profile", _build)
    p1 = qi.machine_profile()
    p2 = qi.machine_profile()
    assert len(calls) == 1        # the hardware does not change mid-session
    assert p1 == p2
    qi.reset_profile_cache()
    qi.machine_profile()
    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# status + the sys.path hook
# --------------------------------------------------------------------------- #
def test_install_status_fresh(addon_env):
    st = qi.install_status()
    assert st["installed"] is False
    assert st["supported"] is True
    assert st["target"] == "test-target"
    assert st["dir"] == str(addon_env.addon)
    assert st["reason"] is None


def test_install_status_unsupported(addon_env, monkeypatch):
    monkeypatch.setattr(qi, "select_target", lambda profile=None: None)
    monkeypatch.setattr(qi, "machine_profile", lambda: {
        "os": "linux", "arch": "aarch64", "cuda": False, "cuda_reason": "",
        "mps": False, "free_bytes": 0})
    st = qi.install_status()
    assert st["supported"] is False
    assert "pip install" in (st["reason"] or "")


def test_ensure_qwen_path_noop_without_install(addon_env):
    before = list(sys.path)
    assert qi.ensure_qwen_path() is False
    assert sys.path == before


def test_qwen_tts_installed_ensures_the_addon_path(monkeypatch, addon_env):
    # the availability check puts the add-on dir on sys.path first — a runtime
    # install is seen immediately, and every start sees it again
    import importlib.util

    import ownvoicereader.voice.qwen_engine as qe

    calls: list = []
    monkeypatch.setattr(qi, "ensure_qwen_path",
                        lambda: calls.append(True) or False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert qe.qwen_tts_installed() is False
    assert calls == [True]


# --------------------------------------------------------------------------- #
# the install lifecycle (real download / checksum / extract / marker)
# --------------------------------------------------------------------------- #
def test_install_downloads_verifies_extracts(addon_env):
    events: list = []
    st = qi.install_qwen(progress=events.append)
    lib = qi.lib_dir()
    assert st["installed"] is True
    assert st["flavor"] == "cpu"
    # the wheels were extracted: the qwen_tts package + its dep are importable
    assert (lib / "qwen_tts" / "__init__.py").is_file()
    assert (lib / "fakepkg" / "__init__.py").is_file()
    assert qi.marker_path().is_file()
    assert str(lib) in sys.path
    # progress ran: detect -> download -> extract -> done
    phases = [e["phase"] for e in events]
    assert phases[0] == "detect"
    assert phases[-1] == "done"
    assert events[-1]["percent"] == 100.0
    assert "download" in phases and "extract" in phases


def test_install_is_idempotent(addon_env):
    qi.install_qwen()
    events: list = []
    st = qi.install_qwen(progress=events.append)
    assert st["installed"] is True
    # an existing install is reported, never re-downloaded
    assert [e["phase"] for e in events] == ["done"]


def test_install_checksum_mismatch_fails_cleanly(addon_env):
    lock = json.loads((addon_env.lockdir / "test-target.json").read_text())
    lock["packages"][0]["sha256"] = "0" * 64
    (addon_env.lockdir / "test-target.json").write_text(json.dumps(lock))
    with pytest.raises(qi.QwenInstallError, match="checksum"):
        qi.install_qwen()
    assert qi.install_status()["installed"] is False


def test_extract_preserves_the_executable_bit(addon_env, tmp_path):
    # v0.4.2: the wheel zips carry the unix mode in their entries —
    # `extractall` drops it, and a helper binary (triton's ptxas) without +x
    # fails with PermissionError at runtime. The installer restores it.
    import stat
    extra = tmp_path / "extra-1.0-py3-none-any.whl"
    with zipfile.ZipFile(extra, "w") as z:
        info = zipfile.ZipInfo("fakepkg/bin/helper")
        info.external_attr = 0o755 << 16       # the unix mode lives here
        z.writestr(info, b"#!/bin/sh\necho hi\n")
        plain = zipfile.ZipInfo("fakepkg/plain.txt")
        plain.external_attr = 0o644 << 16
        z.writestr(plain, b"x")
    lock = json.loads((addon_env.lockdir / "test-target.json").read_text())
    lock["packages"].append({
        "name": "extra", "version": "1.0", "filename": extra.name,
        "url": extra.as_uri(),
        "sha256": hashlib.sha256(extra.read_bytes()).hexdigest(),
        "size": extra.stat().st_size})
    (addon_env.lockdir / "test-target.json").write_text(json.dumps(lock))
    qi.reset_lockfile_cache()
    qi.install_qwen()
    helper = qi.lib_dir() / "fakepkg" / "bin" / "helper"
    plain = qi.lib_dir() / "fakepkg" / "plain.txt"
    assert helper.stat().st_mode & stat.S_IXUSR
    assert not (plain.stat().st_mode & stat.S_IXUSR)


def test_install_unsupported_machine_fails_cleanly(addon_env, monkeypatch):
    monkeypatch.setattr(qi, "select_target", lambda profile=None: None)
    monkeypatch.setattr(qi, "machine_profile", lambda: {
        "os": "linux", "arch": "aarch64", "cuda": False, "cuda_reason": "",
        "mps": False, "free_bytes": 0})
    with pytest.raises(qi.QwenInstallError):
        qi.install_qwen()


def test_install_disk_check(addon_env, monkeypatch):
    monkeypatch.setattr(qi, "_disk_free", lambda: 1024)
    with pytest.raises(qi.QwenInstallError, match="disk space"):
        qi.install_qwen()


def test_install_already_running_fails_cleanly(addon_env):
    with qi._install_lock:
        with pytest.raises(qi.QwenInstallError, match="already running"):
            qi.install_qwen()


def test_partial_install_is_repaired(addon_env):
    # a lib dir without a marker is an interrupted install — reinstalling
    # clears it and completes
    qi.lib_dir().mkdir(parents=True)
    (qi.lib_dir() / "junk.txt").write_text("x")
    st = qi.install_qwen()
    assert st["installed"] is True
    assert not (qi.lib_dir() / "junk.txt").exists()
    assert (qi.lib_dir() / "qwen_tts" / "__init__.py").is_file()


def test_uninstall_removes_everything(addon_env):
    qi.install_qwen()
    lib = str(qi.lib_dir())
    assert lib in sys.path
    info = qi.uninstall_qwen()
    assert info["removed"] is True
    assert not addon_env.addon.exists()
    assert lib not in sys.path
    assert qi.install_status()["installed"] is False


def test_load_lockfile_guards(addon_env):
    with pytest.raises(qi.QwenInstallError, match="missing"):
        qi.load_lockfile("nope")
    (addon_env.lockdir / "empty.json").write_text('{"packages": []}')
    with pytest.raises(qi.QwenInstallError, match="no packages"):
        qi.load_lockfile("empty")


# --------------------------------------------------------------------------- #
# v0.4.2 guards — the Python-version door + the frozen-app CA bundle
# --------------------------------------------------------------------------- #
def _write_lock(addon_env, python_spec):
    """Rewrite the fake lockfile's Python spec (and drop the cache)."""
    lock = json.loads((addon_env.lockdir / "test-target.json").read_text())
    lock["python"] = python_spec
    (addon_env.lockdir / "test-target.json").write_text(json.dumps(lock))
    qi.reset_lockfile_cache()


def test_python_ok():
    running = f"{sys.version_info[0]}.{sys.version_info[1]}"
    assert qi._python_ok(None) is True     # a missing spec is permissive
    assert qi._python_ok(running) is True
    assert qi._python_ok("9.9") is False


def test_ensure_qwen_path_skips_a_foreign_python(addon_env):
    # A cpXX add-on must never shadow the environment's own stack when it
    # was built for another Python (v0.4.2: this broke every qwen_tts import
    # in a source run) — the dir stays off sys.path.
    qi.install_qwen()                       # matching Python -> exposed
    lib = str(qi.lib_dir())
    assert lib in sys.path
    marker = json.loads(qi.marker_path().read_text())
    marker["lockfile"]["python"] = "9.9"    # pretend it was built for 9.9
    qi.marker_path().write_text(json.dumps(marker))
    while lib in sys.path:
        sys.path.remove(lib)
    assert qi.ensure_qwen_path() is False
    assert lib not in sys.path


def test_install_status_flags_a_foreign_python(addon_env):
    _write_lock(addon_env, "9.9")
    st = qi.install_status()
    assert st["supported"] is False
    assert "pip install" in st["reason"]
    assert f"{sys.version_info[0]}.{sys.version_info[1]}" in st["reason"]


def test_install_refuses_a_foreign_python(addon_env):
    _write_lock(addon_env, "9.9")
    with pytest.raises(qi.QwenInstallError, match="targets Python"):
        qi.install_qwen()
    assert qi.install_status()["installed"] is False


def test_crt_probe_is_true_off_windows(monkeypatch):
    # v0.4.5: the CRT component (torch 2.13+ needs VC++ Redist 14.38+) is a
    # Windows-runtime concern — it never gates Linux/macOS.
    monkeypatch.setattr(qi, "_CRT_OK", None)
    assert qi._crt_ok() is True
    assert qi._crt_missing() is False


def test_crt_probe_detects_a_missing_component(monkeypatch):
    # A Windows machine without vcruntime140_threads.dll: the (real, failed)
    # ctypes load says so — exactly the OSError an older-redist machine gets
    # (pytorch/pytorch#199106). On this Linux test host the DLL does not
    # exist, so the failure is real, not simulated.
    monkeypatch.setattr(qi, "_CRT_OK", None)
    monkeypatch.setattr("sys.platform", "win32")
    assert qi._crt_ok() is False
    assert qi._crt_missing() is True
    # with the component "present" the gate opens:
    monkeypatch.setattr(qi, "_CRT_OK", True)
    assert qi._crt_missing() is False


def test_install_status_names_the_redist_remedy(addon_env, monkeypatch):
    # v0.4.5: a Windows machine whose VC++ Redistributable predates 14.38 —
    # the card disables itself with the remedy instead of offering an install
    # that cannot run (a bare WinError 126 blaming shm.dll at first play).
    monkeypatch.setattr(qi, "_CRT_OK", None)
    monkeypatch.setattr("sys.platform", "win32")
    st = qi.install_status()
    assert st["supported"] is False
    assert "14.38" in st["reason"]
    assert "vc_redist" in st["reason"]


def test_ssl_context_uses_certifi(monkeypatch):
    # The frozen app (macOS/Windows) has no system CA store the bundled
    # OpenSSL can find — downloads verify against certifi's bundle when it
    # is importable (v0.4.2).
    import ssl as ssl_mod
    seen: dict = {}
    monkeypatch.setattr(ssl_mod, "create_default_context",
                        lambda **kw: seen.update(kw) or "ctx")
    certifi = types.ModuleType("certifi")
    certifi.where = lambda: "/fake/cacert.pem"
    monkeypatch.setitem(sys.modules, "certifi", certifi)
    monkeypatch.setattr(qi, "_SSL_CTX", None)
    assert qi._ssl_context() == "ctx"
    assert seen == {"cafile": "/fake/cacert.pem"}


def test_ssl_context_without_certifi_is_the_system_default(monkeypatch):
    import ssl as ssl_mod
    seen: dict = {}
    monkeypatch.setattr(ssl_mod, "create_default_context",
                        lambda **kw: seen.update(kw) or "ctx")
    monkeypatch.setitem(sys.modules, "certifi", None)  # import -> ImportError
    monkeypatch.setattr(qi, "_SSL_CTX", None)
    assert qi._ssl_context() == "ctx"
    assert seen == {}


# --------------------------------------------------------------------------- #
# the server surface — the install summary + the WS commands
# --------------------------------------------------------------------------- #
def _state():
    from ownvoicereader.config import Config
    from ownvoicereader.model import ReadingDocument

    return SimpleNamespace(
        config=Config(), document=ReadingDocument(), load_error=None,
        pdf_path=None, temp_dir=None, tts=None, _tts_tried=True,
        llm=None, _llm_tried=True, ocr=None, _ocr_tried=True,
        _qwen_installing=False,
    )


def _ws_app(st):
    from fastapi import FastAPI

    from ownvoicereader.server.api import build_api_router
    from ownvoicereader.server.stream import build_stream_router

    app = FastAPI()
    app.include_router(build_stream_router(st))
    app.include_router(build_api_router(st))
    return app


def test_qwen_options_carry_the_install_summary(addon_env):
    from ownvoicereader.server.api import _qwen_options

    q = _qwen_options(_state())
    inst = q["install"]
    # the temp add-on dir is empty — the install summary says so
    assert inst["installed"] is False
    assert inst["dir"] == str(addon_env.addon)
    assert {"supported", "target", "flavor", "size_mb", "reason"} <= set(inst)


def test_ws_install_qwen_frames(monkeypatch):
    from starlette.testclient import TestClient

    def fake_install(progress=None):
        if progress:
            progress({"phase": "download", "message": "downloading torch…",
                      "percent": 42.0})
        return {"installed": True}

    monkeypatch.setattr(qi, "install_qwen", fake_install)
    st = _state()
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()   # hello
            ws.send_json({"cmd": "install_qwen"})
            frames: list = []
            for _ in range(8):
                msg = ws.receive_json()
                assert msg["type"] == "qwen_install"
                frames.append(msg)
                if msg.get("state") == "done":
                    break
            # every frame before the finish is a `running` progress frame
            assert all(f["state"] == "running" for f in frames[:-1])
            done = frames[-1]
            assert done["state"] == "done"
            # the finish carries a fresh `voice` payload — the viewer re-gates
            # itself (the install option never shows again once installed)
            assert "voice" in done
            assert st._qwen_installing is False


def test_ws_install_qwen_guard_when_busy():
    from starlette.testclient import TestClient

    st = _state()
    st._qwen_installing = True     # an install is already in flight
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "install_qwen"})
            msg = ws.receive_json()
            assert msg["type"] == "qwen_install"
            assert msg["state"] == "running"
            assert "already running" in msg["message"]


def test_ws_uninstall_qwen(monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setattr(qi, "uninstall_qwen",
                        lambda: {"removed": True, "dir": "/tmp/whatever"})
    st = _state()
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "uninstall_qwen"})
            msg = ws.receive_json()
            assert msg["type"] == "qwen_install"
            assert msg["state"] == "done"
            assert msg["removed"] is True
            assert "voice" in msg