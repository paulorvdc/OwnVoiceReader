#!/usr/bin/env python3
"""packaging/diagnose_tts.py — a faithful probe of the app's REAL TTS path.

This is the CI / local regression guard for the v0.2.5 Windows voice bug. The
bug: a frozen Windows GUI-subsystem exe (the OV_CONSOLE=0 release build) does not
reliably flush its stdout through a pipe, so Piper's ``--output-raw`` handed the
app **0 bytes per cue** -> a 0-length WAV -> ``dur=Infinity`` -> the reader zipped
through the paper with no audible voice. The fix (ownvoicereader/voice/tts_engine.py)
writes Piper's WAV to a temp FILE (``--output-dir``) and reads it back — the one
mechanism that is delivered on every OS.

Why this probe exists alongside smoke_tts.py: smoke_tts.py already runs the frozen
binary in ``--output-dir`` mode, but that proved a *different* path than the (old)
app's ``--output-raw`` stdout pipe — which is precisely why CI was green while
Windows was broken. This probe closes the blind spot two ways:

  1. It runs the app's *exact* per-cue invocation (the PIPER_SENTINEL + --model +
     --data-dir + the academic-calm style params + text on stdin) on BOTH paths:
       * ``--output-raw``  (stdout pipe)  -> REPORT only: 0 bytes on a frozen Windows
                                            exe is the bug itself, so it is not fatal.
       * ``--output-dir``  (a temp file)   -> the GUARD: a non-empty WAV MUST appear;
                                              this is the path the fixed app uses.
  2. A model-free unit test (tests/test_voice.py::test_piper_uses_file_output_not_stdout)
     asserts the *source* builds ``--output-dir`` and never ``--output-raw`` — so a
     future pipe-regression is caught on every push, with no build or voice model.

Usage:
    python packaging/diagnose_tts.py                 # CI: the just-built dist/ binary
    OV_BIN=/path/to/OwnVoiceReader.exe python ...    # local: an installed exe
    OV_MODEL=/path/to/en_US-lessac-medium.onnx ...   # local: an explicit voice
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
APP = "OwnVoiceReader"
# The sentinel that turns the frozen binary into a Piper subprocess (see
# ownvoicereader.voice.tts_engine.PIPER_SENTINEL / packaging/ownvoicereader_entry.py).
PIPER_SENTINEL = "--__ov_piper"
# The academic-calm style the app applies to every cue (voice/styles.py) — the exact
# knobs the real per-cue call adds, so the probe mirrors the app's actual invocation.
STYLE = ["--length-scale", "1.05", "--noise-scale", "0.55", "--sentence-silence", "0.35"]
TEXT = "Hello. This is the bundled Piper voice, reading a paper at a measured academic pace."


# --------------------------------------------------------------------------- #
# Locate the binary + the voice model, the way the app does (per-platform).
# --------------------------------------------------------------------------- #
def _find_binary() -> Path | None:
    """The single native executable: an override, the CI dist/, or a Windows install."""
    if os.environ.get("OV_BIN"):
        p = Path(os.environ["OV_BIN"])
        return p if p.exists() else None
    is_win = os.name == "nt"
    exe = f"{APP}.exe" if is_win else APP
    # CI: the one-dir bundle the build just produced.
    for cand in (REPO / "dist" / APP / exe, REPO / "dist" / APP / exe):
        if cand.exists():
            return cand
    # Local: a common install location (Inno's default Program Files dir).
    if is_win:
        for base in (r"C:\Program Files\OwnVoiceReader",
                     r"C:\Program Files (x86)\OwnVoiceReader"):
            cand = Path(base) / exe
            if cand.exists():
                return cand
    return None


def _find_model() -> Path | None:
    """The voice .onnx: an override, the bundled voice under dist/, or the user cache."""
    if os.environ.get("OV_MODEL"):
        p = Path(os.environ["OV_MODEL"])
        return p if p.exists() else None
    # CI: the bundled voice the build carried into the bundle's voice/models dir.
    for base in (REPO / "dist" / APP / "_internal" / "voice" / "models",
                 REPO / "dist" / APP / "voice" / "models"):
        if base.is_dir():
            found = next(base.glob("*.onnx"), None)
            if found:
                return found
    # Local: the user voice cache (where the app downloads the model on first run).
    if os.name == "nt":
        for base in (Path(os.path.expanduser("~")) / ".cache" / "ownvoicereader" / "voices",
                     Path(os.environ.get("LOCALAPPDATA", "")) / "ownvoicereader" / "voices"
                     if os.environ.get("LOCALAPPDATA") else None):
            if base and base.is_dir():
                found = next(base.glob("*.onnx"), None)
                if found:
                    return found
    else:
        base = Path(os.path.expanduser("~")) / ".cache" / "ownvoicereader" / "voices"
        if base.is_dir():
            found = next(base.glob("*.onnx"), None)
            if found:
                return found
    return None


# --------------------------------------------------------------------------- #
# The two invocations the app can take (the trap vs. the fix).
# --------------------------------------------------------------------------- #
def _cmd(binary: Path, model: Path, mode: str) -> list[str]:
    """Build the app's exact per-cue command: sentinel + model + data-dir + <mode> + style.

    ``mode`` is either ``--output-raw`` (the stdout-pipe path that broke Windows) or
    ``--output-dir <dir>`` (the temp-file path that works everywhere). The --data-dir is
    the model's own directory (where its .onnx.json sidecar lives), exactly as the app.
    """
    cmd = [str(binary), PIPER_SENTINEL, "--model", str(model),
           "--data-dir", str(model.parent)]
    if mode == "pipe":
        cmd.append("--output-raw")
    else:
        out_dir = tempfile.mkdtemp(prefix="ov_diag_")
        cmd += ["--output-dir", out_dir]
    cmd += STYLE
    return cmd


def _run_file(binary: Path, model: Path) -> int:
    """The GUARD: the app's real path (--output-dir). A non-empty WAV MUST appear."""
    cmd = _cmd(binary, model, "file")
    out_dir = cmd[cmd.index("--output-dir") + 1]
    proc = subprocess.run(cmd, input=TEXT.encode("utf-8"), capture_output=True, timeout=180)
    if proc.returncode != 0:
        print(f"FAIL (file): Piper exited {proc.returncode}:\n"
              f"  {(proc.stderr or b'').decode(errors='replace')[-400:]}", file=sys.stderr)
        return 1
    wavs = [p for p in Path(out_dir).glob("*.wav") if p.stat().st_size > 0]
    if not wavs:
        print("FAIL (file): Piper ran but produced no non-empty WAV "
              "(this is the bug — the app would zip through with no voice)", file=sys.stderr)
        return 1
    n = wavs[0].stat().st_size
    print(f"OK   (file): --output-dir produced {wavs[0].name} ({n} bytes) "
          f"— the path the fixed app uses. WAV non-empty, so the voice will be heard.")
    return 0


def _run_pipe(binary: Path, model: Path) -> None:
    """REPORT only: the --output-raw stdout pipe. 0 bytes on a frozen Windows exe is
    the bug itself, so this never fails the probe — it documents the contrast."""
    cmd = _cmd(binary, model, "pipe")
    try:
        proc = subprocess.run(cmd, input=TEXT.encode("utf-8"), capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        print("INFO (pipe): --output-raw timed out (expected on a frozen GUI exe).")
        return
    n = len(proc.stdout)
    if n == 0:
        print("INFO (pipe): --output-raw returned 0 bytes "
              "(the Windows bug — a stdout pipe a frozen GUI exe does not flush). "
              "The file path above is why the fix works.")
    else:
        print(f"INFO (pipe): --output-raw returned {n} bytes "
              "(stdout flushed here — e.g. a console build or Linux; the pipe is fine, the file still is).")


def main() -> int:
    binary = _find_binary()
    model = _find_model()
    if binary is None:
        print("FAIL: no executable found. Build first (pyinstaller packaging/ownvoicereader.spec), "
              "or set OV_BIN=/path/to/OwnVoiceReader[.exe].", file=sys.stderr)
        return 1
    if model is None:
        print("FAIL: no voice model found. Set OV_MODEL=/path/to/<voice>.onnx "
              "(the user cache or the bundled voice/models dir).", file=sys.stderr)
        return 1
    print(f"diagnose_tts: {binary}  with voice {model}")
    _run_pipe(binary, model)   # report the trap
    return _run_file(binary, model)  # guard the fix


if __name__ == "__main__":
    raise SystemExit(main())
