#!/usr/bin/env python3
"""packaging/frozen_repro.py — the Qwen3-TTS add-on first-run check, on a
LOCALLY-BUILT binary.

WHY THIS EXISTS: CI's smoke steps (smoke_tts.py / diagnose_tts.py) drive the
*Bundled Piper* voice — they never touch the runtime-downloaded Qwen3-TTS
add-on. So a packaging error in the add-on path (a stdlib import the frozen
build never bundled, a torch DLL that will not load, a weights download that
dies) was invisible until a tag was cut, a CI run finished, an artifact was
downloaded and installed — the v0.4.0→v0.4.3 rounds. This script runs that
exact path HERE: launch the built binary on a paper, drive the first cue over
the WS (the add-on installs / the model downloads on a cold cache / torch
imports / the cue synthesizes), and report the frame sequence + the app's log
tail. A failure surfaces the REAL cause on screen, before a tag.

It is the local twin of what the user's .deb / AppImage / .exe does on first
run — the check that would have caught the add-on errors before a release.

USAGE
    python packaging/frozen_repro.py            # after a build (defaults below)

ENV (all optional)
    OV_REPRO_BIN   the binary to test
                   (default: dist/OwnVoiceReader/OwnVoiceReader — the local build)
    OV_REPRO_PDF   a paper with a text layer to read
                   (default: test_pdfs/1-column_ceur.pdf)
    HF_HOME        the model cache — point it at a COLD dir to exercise the
                   one-time weights download (the default cache may already
                   hold the model, which would skip that half of the path)
    OWNVOICEREADER_QWEN_DIR   the add-on dir (default: the installed add-on)

EXIT: 0 when the first cue reaches audio (the add-on path is green); 1 on any
failure (the binary never came up, a NOTICE named a cause, no audio in time).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("OV_REPRO_BIN", REPO / "dist" / "OwnVoiceReader" / "OwnVoiceReader"))
PDF = Path(os.environ.get("OV_REPRO_PDF", REPO / "test_pdfs" / "1-column_ceur.pdf"))
LOG = Path(os.environ.get("OV_REPRO_LOG", "/tmp/ov_frozen_repro.log"))

# The app's own log file (a console-less / release build writes here, not to a
# stdout pipe) — cli.py:_windowed_log_path. Tailed for the diagnosis.
if sys.platform == "win32":
    _base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
elif sys.platform == "darwin":
    _base = str(Path.home() / "Library" / "Logs")
else:
    _base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
APP_LOG = Path(_base) / "OwnVoiceReader" / "logs" / "OwnVoiceReader.log"


def _die(msg: str) -> None:
    print(f"frozen_repro: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def _precheck() -> None:
    if not BIN.is_file():
        _die(f"binary not found: {BIN} — build it first "
             f"(bash packaging/build_linux_local.sh, or set OV_REPRO_BIN)")
    if not PDF.is_file():
        _die(f"paper not found: {PDF} — set OV_REPRO_PDF to a PDF with a text "
             f"layer (the add-on path needs a cue to synthesize)")
    try:
        import websockets  # noqa: F401
    except ImportError:
        _die("this needs the 'websockets' client — run it with the build venv's "
             "python (the [server] extra carries websockets)")


def _tail(path: Path, n: int = 40) -> str:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return "(no log)"
    return "\n".join(lines[-n:]) if lines else "(empty log)"


def _free_port() -> int:
    """A port nothing is holding — so the repro never collides with an instance
    the user already has open (the .deb / a dev run on the default 6767). The
    OS assigns one; we hand it to the binary via --port and drive THAT."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _drive() -> int:
    """Launch the binary, drive the first cue, report frames. Returns an exit
    code: 0 when the cue reached audio, 1 otherwise."""
    import websockets

    port = int(os.environ.get("OV_REPRO_PORT") or 0) or _free_port()
    base = f"http://127.0.0.1:{port}"
    logf = open(LOG, "w")
    proc = subprocess.Popen([str(BIN), str(PDF), "--port", str(port)],
                            stdout=logf, stderr=subprocess.STDOUT)
    print(f"started {BIN} (pid {proc.pid}) on {PDF.name} @ 127.0.0.1:{port}",
          flush=True)

    # Wait for the server on the port we assigned.
    info = None
    for _ in range(90):
        try:
            with urllib.request.urlopen(base + "/api/info", timeout=2) as r:
                info = json.load(r)
            break
        except Exception:
            if proc.poll() is not None:
                print("app exited early; log tail:")
                print(_tail(LOG))
                return 1
            time.sleep(1)
    if info is None:
        print(f"server never came up on :{port} (90s); log tail:")
        print(_tail(LOG))
        return 1

    voice = info.get("voice", {})
    q = voice.get("qwen", {})
    print(f"loaded: {info.get('loaded')} | engine: {voice.get('engine')} "
          f"| available: {voice.get('available')}", flush=True)
    print(f"qwen: installed={q.get('installed')} "
          f"install={json.dumps(q.get('install', {}), default=str)[:200]}",
          flush=True)
    if not q.get("installed"):
        print("NOTE: the add-on is not installed — this checks the *add-on* "
              "path; install it first (the landing card) for the full loop.",
              flush=True)

    rc = 1
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws",
                                      max_size=None) as ws:
            hello = json.loads(await ws.recv())
            print(f"hello: {hello['type']} | cues: {hello.get('cue_count')}",
                  flush=True)
            await ws.send(json.dumps({"cmd": "continue"}))
            # The first cue triggers the model load (download on a cold cache)
            # + synthesis. Every frame type matters — a NOTICE names the real
            # cause; qwen_model frames are the first-run download progress.
            deadline = time.time() + 300
            got_audio = False
            counted = 0
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=180)
                except asyncio.TimeoutError:
                    print("(no frame within 180s — stopping)", flush=True)
                    break
                if isinstance(raw, (bytes, bytearray)):
                    print(f"<binary WAV frame ({len(raw)} bytes)>", flush=True)
                    got_audio = True
                    break   # audio in hand — the cue is green; no more are coming
                msg = json.loads(raw)
                t = msg.get("type")
                if t == "event":
                    ev = msg.get("event", {})
                    print(f"event: {ev.get('type')} page={ev.get('page')} "
                          f"text={str(ev.get('text'))[:60]!r}", flush=True)
                elif t == "audio":
                    print(f"audio: cue={msg.get('cue_index')} "
                          f"sr={msg.get('sample_rate')} len={msg.get('length')}",
                          flush=True)
                elif t == "notice":
                    print(f"NOTICE: {msg.get('text')}", flush=True)
                    break   # the first cue's outcome is decided — it failed
                elif t == "error":
                    print(f"ERROR: {msg.get('text')}", flush=True)
                elif t == "qwen_model":
                    # the first-run download progress — evidence, not a cue;
                    # NEVER counted toward the frame budget (they stream every
                    # ~1.5s through a multi-GB download and would crowd out the
                    # cue's own event/audio otherwise)
                    print(f"qwen_model: {msg.get('state')} "
                          f"{msg.get('percent')}% "
                          f"({msg.get('downloaded_mb')}/{msg.get('total_mb')} MB)"
                          + (f" err={msg.get('error')}" if msg.get("error") else ""),
                          flush=True)
                    continue
                elif t == "vision_explain":
                    # the background vision status — incidental, not a cue
                    print(f"vision_explain: {msg.get('state')} "
                          f"{msg.get('filled')}/{msg.get('total')}", flush=True)
                    continue
                elif t == "end":
                    print("end", flush=True)
                    break
                else:
                    print(f"{t}: {str(msg)[:120]}", flush=True)
                counted += 1
                if got_audio or counted >= 6:
                    break
            rc = 0 if got_audio else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        logf.close()

    print("\n=== app log tail ===")
    print(_tail(APP_LOG) if APP_LOG.is_file() else _tail(LOG))
    return rc


if __name__ == "__main__":
    _precheck()
    sys.exit(asyncio.run(_drive()))