"""voice/tts_engine.py — M1: text-to-speech, engine-agnostic.

The reader never talks to a specific synthesizer directly; it asks a
:class:`TtsEngine` for WAV audio for a chunk of text. This keeps voice
switching (M4) and the "no cloud TTS" decision (A1) clean: only local
engines ship in core.

Engines
-------
* :class:`PiperEngine` (primary, A1): the ``piper`` CLI driven by a voice model
  (.onnx). Natural-sounding, fully local. A voice model is downloaded to a
  cache dir on first use (see :func:`locate_voice_dir`).
* :class:`EspeakEngine` (fallback): the ``espeak-ng`` binary, if present — a
  robotic but zero-model smoke-test voice.

Both return **WAV bytes** so the browser can play them with a plain HTML5
``<audio>`` element (A9). Engines that cannot run report ``available = False``
instead of raising, so the orchestrator can degrade gracefully and show a
notice.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

log = logging.getLogger("ownvoicereader.voice.tts")

# Where Piper voice models are looked up / stored.
VOICE_DIR_ENV = "OWNVOICEREADER_VOICE_DIR"
DEFAULT_VOICE_DIR = Path.home() / ".cache" / "ownvoicereader" / "voices"
# Default voice model (a clear, natural English voice; ~60 MB, downloaded once).
DEFAULT_VOICE = "en_US-lessac-medium"

# Piper's fixed synthesis parameters — the previous default ("academic-calm")
# reading. The selectable reader-style presets were removed (M8 follow-up):
# Piper simply keeps these, so its voice is unchanged. Qwen3-TTS carries the
# style control instead (its natural-language ``instruct``).
PIPER_LENGTH_SCALE = 1.05        # >1 slower
PIPER_NOISE_SCALE = 0.55         # expressiveness
PIPER_SENTENCE_SILENCE = 0.35    # seconds of pause between sentences

# The sentinel that turns the *frozen* main binary into a Piper TTS subprocess.
# The release build ships ONE native executable (no sibling piper exe): when the app
# needs speech it re-runs itself as  <binary> --__ov_piper --model ... < text  and the
# entry dispatches that invocation to Piper's own CLI (see packaging/ownvoicereader_entry.py).
# This is what lets the same single binary be a real .app on macOS (a bundle holds one
# executable), an AppImage on Linux, and an .exe on Windows. Stripped before Piper's
# argparse sees it, so it never collides with Piper's own flags.
PIPER_SENTINEL = "--__ov_piper"


# The frozen entry (packaging/ownvoicereader_entry.py) runs Piper's own CLI in its
# Piper mode via `from piper_tts.__main__ import main`. piper-tts 1.9.0 (Dec 2026)
# renamed the package piper -> piper_tts (a collision with libratbag/piper) and moved
# the CLI there; pyproject pins piper-tts>=1.9, so that location is guaranteed and no
# legacy piper.__main__ fallback is needed.


# --------------------------------------------------------------------------- #
# Audio helpers
# --------------------------------------------------------------------------- #
def wrap_pcm16_le(pcm: bytes, sample_rate: int, channels: int = 1,
                  bits: int = 16) -> bytes:
    """Wrap raw little-endian PCM16 in a minimal (canonical) WAV container."""
    byte_rate = sample_rate * channels * bits // 8
    block_align = channels * bits // 8
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE",
        b"fmt ", 16, 1, channels, sample_rate, byte_rate, block_align, bits,
        b"data", len(pcm),
    )
    return header + pcm


# --------------------------------------------------------------------------- #
# Engine interface
# --------------------------------------------------------------------------- #
class TtsEngine(ABC):
    """A local text-to-speech engine producing WAV audio."""

    name: str = "abstract"
    # Populated by subclasses: sample rate of the WAV they emit.
    sample_rate: int = 22050
    channels: int = 1

    @property
    @abstractmethod
    def available(self) -> bool:
        """True if this engine can synthesize right now."""

    @abstractmethod
    def _synthesize_sync(self, text: str, voice: str | None) -> bytes:
        """Blocking synthesis → WAV bytes. Runs in an executor."""

    def list_voices(self) -> list[str]:
        return []

    async def synthesize(self, text: str, voice: str | None = None) -> bytes:
        """Synthesize ``text`` (in a thread) and return WAV bytes."""
        loop = __import__("asyncio").get_running_loop()
        return await loop.run_in_executor(
            None, self._synthesize_sync, text, voice
        )


# --------------------------------------------------------------------------- #
# Piper
# --------------------------------------------------------------------------- #
class PiperEngine(TtsEngine):
    """Drive the ``piper`` CLI with an ONNX voice model. Fully local (A1)."""

    name = "piper"

    def __init__(self, binary: str, voice_dir: Path, voice: str | None = None,
                 self_mode: bool = False):
        self.binary = binary
        self.voice_dir = Path(voice_dir)
        self._voice = voice or DEFAULT_VOICE
        # In a frozen, self-contained build the "piper binary" IS the app binary, which
        # we re-run in Piper mode via PIPER_SENTINEL (no sibling exe ships). A system or
        # PATH piper is a real external binary and needs no sentinel.
        self.self_mode = self_mode
        self.sample_rate = self._read_sample_rate() or 22050

    @property
    def available(self) -> bool:
        return bool(shutil.which(self.binary) or _bin_exists(self.binary)) \
            and bool(self._model_path())

    def _model_path(self) -> Path | None:
        """Find the .onnx model file for the current voice in the voice dir."""
        if not self.voice_dir.is_dir():
            return None
        # Exact match first, then prefix match.
        for onnx in sorted(self.voice_dir.glob("*.onnx")):
            stem = onnx.stem  # e.g. en_US-lessac-medium
            if stem == self._voice or self._voice in stem:
                return onnx
        # Fall back to any model present.
        any_onnx = sorted(self.voice_dir.glob("*.onnx"))
        return any_onnx[0] if any_onnx else None

    def _read_sample_rate(self) -> int | None:
        model = self._model_path()
        if not model:
            return None
        cfg = model.with_suffix(model.suffix + ".json")
        try:
            data = json.loads(cfg.read_text())
            return int(data.get("sampling_rate") or 22050)
        except Exception:  # noqa: BLE001
            return None

    def list_voices(self) -> list[str]:
        if not self.voice_dir.is_dir():
            return []
        return sorted(p.stem for p in self.voice_dir.glob("*.onnx"))

    def _synthesize_sync(self, text: str, voice: str | None) -> bytes:
        if not text.strip():
            return wrap_pcm16_le(b"", self.sample_rate)
        model = self._model_path()
        if not model:
            raise TtsUnavailable(f"no voice model found in {self.voice_dir}")
        cmd = [self.binary]
        # Frozen self-contained build: this binary is the app, not a piper exe, so
        # hand it the sentinel that the entry uses to dispatch to Piper's CLI.
        if self.self_mode:
            cmd.append(PIPER_SENTINEL)
        # Write the WAV to a temp FILE, never a stdout pipe. A frozen Windows
        # GUI-subsystem exe (the OV_CONSOLE=0 release build) does not reliably
        # flush its stdout through a pipe, so --output-raw handed the parent 0
        # bytes -> a 0-length WAV per cue -> dur=Infinity -> the reader zipped
        # through the paper with no audible voice. A file is delivered on every
        # OS (CI's smoke_tts.py --output-dir path proves it everywhere), so it
        # is the one mechanism that works on every platform; piper's own .wav
        # carries its own sample rate, so we read it back verbatim rather than
        # wrapping raw PCM ourselves.
        out_dir = tempfile.mkdtemp(prefix="ov_tts_")
        cmd += [
            "--model", str(model),
            "--data-dir", str(self.voice_dir),
            "--output-dir", out_dir,
            # Piper's fixed synthesis parameters (the previous default reading —
            # the selectable style presets were removed; see PIPER_* above).
            "--length-scale", f"{PIPER_LENGTH_SCALE}",
            "--noise-scale", f"{PIPER_NOISE_SCALE}",
            "--sentence-silence", f"{PIPER_SENTENCE_SILENCE}",
        ]
        try:
            proc = subprocess.run(
                cmd, check=False, input=text.encode("utf-8"), capture_output=True,
                timeout=120,
            )
            if proc.returncode != 0:
                raise TtsUnavailable(
                    f"piper failed (rc={proc.returncode}): {proc.stderr.decode()[:300]}"
                )
            wavs = sorted(Path(out_dir).glob("*.wav"))
            if not wavs:
                raise TtsUnavailable(
                    f"piper produced no WAV output: {proc.stderr.decode()[:300]}"
                )
            return wavs[0].read_bytes()
        except FileNotFoundError as exc:
            raise TtsUnavailable(f"piper binary not found: {self.binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise TtsUnavailable("piper timed out synthesizing a chunk") from exc
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# espeak-ng (fallback / smoke test)
# --------------------------------------------------------------------------- #
class EspeakEngine(TtsEngine):
    """Drive the ``espeak-ng`` binary. Zero-model, robotic, local."""

    name = "espeak-ng"
    sample_rate = 22050

    def __init__(self, binary: str, voice: str | None = None):
        self.binary = binary
        self._voice = voice or "en"

    @property
    def available(self) -> bool:
        return bool(shutil.which(self.binary) or _bin_exists(self.binary))

    def _synthesize_sync(self, text: str, voice: str | None) -> bytes:
        if not text.strip():
            return b""
        cmd = [self.binary, "-w"]
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            out = Path(tmp.name)
        try:
            cmd += [str(out)]
            proc = subprocess.run(cmd, check=False, input=text.encode("utf-8"),
                                  capture_output=True, timeout=60)
            if proc.returncode != 0:
                raise TtsUnavailable(
                    f"espeak-ng failed (rc={proc.returncode}): "
                    f"{proc.stderr.decode()[:300]}"
                )
            return out.read_bytes()
        except FileNotFoundError as exc:
            raise TtsUnavailable(f"espeak-ng binary not found: {self.binary}") from exc
        finally:
            out.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Errors + discovery
# --------------------------------------------------------------------------- #
class TtsUnavailable(Exception):
    """The engine could not produce audio (binary/model missing or failed)."""


def _bin_exists(path: str) -> bool:
    p = Path(path).expanduser()
    return p.is_file() and os.access(p, os.X_OK)


def locate_piper_binary() -> str | None:
    """Find the ``piper`` TTS binary (env override, PATH, the env bin dir, or self).

    Resolution order:
      1. ``OWNVOICEREADER_PIPER_BIN`` — an explicit override (a real, external piper).
      2. ``piper`` on ``PATH`` — a system / pip-installed piper.
      3. ``<interp>/piper`` — the ``piper`` console script next to the running
         interpreter (a pip/conda dev install; non-frozen only).
      4. **frozen**: the app binary *is* Piper — it re-runs itself in Piper mode via
         :data:`PIPER_SENTINEL`, so a self-contained build ships no sibling exe.
    """
    env_bin = os.environ.get("OWNVOICEREADER_PIPER_BIN")
    if env_bin and _bin_exists(env_bin):
        return env_bin
    found = shutil.which("piper")
    if found:
        return found
    # Non-frozen dev install: the piper-tts console script sits next to the interpreter.
    cand = Path(sys.executable).parent / "piper"
    if _bin_exists(str(cand)):
        return str(cand)
    # Frozen, self-contained build: the main binary is Piper (runs itself in piper mode).
    if getattr(sys, "frozen", False):
        return sys.executable
    return None


def locate_voice_dir() -> Path:
    """Resolve the voice-model directory (env override, else the default cache)."""
    env_dir = os.environ.get(VOICE_DIR_ENV)
    if env_dir:
        return Path(env_dir).expanduser()
    return DEFAULT_VOICE_DIR


def _bundled_voice_dir() -> Path:
    """Locate the voice models shipped inside the app (M6 Phase 2).

    In a normal (pip/conda) install they live next to the package
    (``<pkg>/voice/models``). Under a frozen build they're extracted beside the
    executable (one-dir) or into a temp ``_MEIPASS`` dir (one-file) — resolve
    against that, mirroring the viewer dir resolver in ``server/app.py``.
    """
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable)))
        cand = base / "voice" / "models"
        if cand.is_dir():
            return cand
    return Path(__file__).resolve().parent / "models"


def ensure_default_voice(voice_dir: Path | None = None,
                        voice: str = DEFAULT_VOICE,
                        bundled_dir: Path | None = None) -> Path | None:
    """Copy the bundled default voice into the (writable) user voice dir, first run.

    Out-of-the-box voice: the app ships ``en_US-lessac-medium``; this copies it into
    the user's voice cache the first time, so the reader has a natural voice with no
    download and no setup. Best-effort and idempotent: a voice already present
    (matched by name *and* size) is left alone, and a copy that fails (a read-only
    target, …) is logged, never fatal — "degrade, never abort." ``OWNVOICEREADER_VOICE_DIR``
    still overrides the target. Returns the model path it ensured, or ``None`` if
    there is no bundled voice to copy (e.g. a bare pip install that omits the model).
    """
    src_dir = Path(bundled_dir) if bundled_dir else _bundled_voice_dir()
    onnx_src = src_dir / f"{voice}.onnx"
    if not onnx_src.is_file():
        return None  # no bundled voice -> nothing to ensure
    dst_dir = Path(voice_dir) if voice_dir else locate_voice_dir()
    onnx_dst = dst_dir / onnx_src.name
    # Idempotent: an identical-size copy already present means we're done.
    if onnx_dst.is_file() and onnx_dst.stat().st_size == onnx_src.stat().st_size:
        return onnx_dst
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(onnx_src, onnx_dst)
        cfg_src = src_dir / f"{voice}.onnx.json"
        if cfg_src.is_file():
            shutil.copy2(cfg_src, dst_dir / f"{voice}.onnx.json")
    except OSError as exc:
        log.warning("could not copy the bundled voice to %s: %s", dst_dir, exc)
        return None
    log.info("ensured default voice on first run: %s -> %s", onnx_src.name, onnx_dst)
    return onnx_dst


def build_tts_engine(config=None, voice: str | None = None,
                     voice_dir: Path | None = None) -> TtsEngine | None:
    """Pick the best available local engine.

    An explicit **Qwen3-TTS** preference (M8: ``config.tts_engine`` /
    ``OWNVOICEREADER_TTS_ENGINE``) wins when the ``[qwen]`` extra is installed;
    otherwise it warns and falls back. Otherwise: prefers Piper (a natural
    voice) when a model is present; falls back to espeak-ng; returns ``None``
    when nothing local can run (the orchestrator then shows a "TTS unavailable"
    notice and reads silently / headless).
    """
    # M8: the saved engine preference — "qwen3-tts" is opt-in and heavier, so a
    # missing extra degrades to Piper (a warning), never a crash.
    pref = (getattr(config, "tts_engine", None) or "piper") if config else "piper"
    if pref == "qwen3-tts":
        try:
            from .qwen_engine import QwenTtsEngine, qwen_tts_installed

            if qwen_tts_installed():
                engine = QwenTtsEngine(
                    model=getattr(config, "qwen_model", None),
                    speaker=getattr(config, "qwen_speaker", None),
                    instruct=getattr(config, "qwen_instruct", None),
                )
                log.info("TTS: using Qwen3-TTS (model=%s, speaker=%s)",
                         engine.model, engine.speaker)
                return engine
            log.warning("TTS: the 'qwen3-tts' engine was requested but the [qwen] "
                        "extra is not installed (pip install 'ownvoicereader[qwen]'); "
                        "falling back to Piper.")
        except Exception:  # pragma: no cover - never abort on engine discovery
            log.exception("TTS: Qwen3-TTS engine discovery failed; falling back")

    vdir = Path(voice_dir) if voice_dir else locate_voice_dir()
    vname = voice or (config.voice if config else None) or DEFAULT_VOICE

    # Phase 2: make sure the bundled default voice is in the user's voice dir, so a
    # fresh install reads out of the box, offline. A no-op when no voice ships.
    ensure_default_voice(vdir, voice=vname)

    piper_bin = locate_piper_binary()
    if piper_bin:
        # A frozen, self-contained build re-runs its own binary in Piper mode, so the
        # located binary *is* the app and needs the sentinel. An external piper (env or
        # PATH) is a real binary and does not.
        self_mode = bool(getattr(sys, "frozen", False)) and \
            os.path.realpath(piper_bin) == os.path.realpath(sys.executable)
        engine = PiperEngine(piper_bin, vdir, voice=vname, self_mode=self_mode)
        if engine.available:
            log.info("TTS: using Piper (%s, model=%s%s)", engine.name,
                     engine._model_path().name,
                     ", self-exec" if self_mode else "")
            return engine

    espeak = shutil.which("espeak-ng") or os.environ.get("OWNVOICEREADER_ESPEAK_BIN")
    if espeak:
        engine = EspeakEngine(espeak, voice="en")
        if engine.available:
            log.info("TTS: using espeak-ng (fallback)")
            return engine

    log.warning("TTS: no local engine available (piper/espeak-ng). "
                "Voice output will be unavailable.")
    return None
