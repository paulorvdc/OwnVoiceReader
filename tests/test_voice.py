"""Tests for the voice layer (M1). Skips cleanly when no TTS engine is present
so the suite stays green in a minimal environment."""

from __future__ import annotations

import io
import wave
from pathlib import Path

import pytest

from ownvoicereader.voice import (
    STYLES,
    build_tts_engine,
    ensure_default_voice,
    get_style,
    style_names,
)
from ownvoicereader.voice.tts_engine import wrap_pcm16_le


def test_wrap_pcm16_le_header():
    pcm = (b"\x00\x01" * 1000)  # 1000 16-bit mono samples
    wav = wrap_pcm16_le(pcm, sample_rate=22050, channels=1, bits=16)
    assert wav[:4] == b"RIFF"
    assert wav[8:12] == b"WAVE"
    assert wav[36:40] == b"data"
    assert len(wav) == 44 + len(pcm)
    # It must parse as a valid WAV.
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getnchannels() == 1
        assert w.getframerate() == 22050
        assert w.getnframes() == 1000


def test_styles_present():
    names = style_names()
    for s in ("academic-calm", "quick-scan", "narrative", "lecture"):
        assert s in names
    assert get_style("quick-scan").name == "quick-scan"
    # Unknown style falls back to the default.
    assert get_style("does-not-exist").name == "academic-calm"
    assert "length_scale" in STYLES["academic-calm"].to_dict()


def test_build_engine_or_none():
    eng = build_tts_engine()
    # Either we have a working engine, or a graceful None. Both are valid.
    assert eng is None or hasattr(eng, "synthesize")
    if eng is not None:
        assert eng.available in (True, False)


def test_piper_smoke_if_available():
    import asyncio

    eng = build_tts_engine()
    if eng is None:
        pytest.skip("no local TTS engine available")
    if eng.name != "piper":
        pytest.skip("piper not the active engine")
    wav = asyncio.run(eng.synthesize("Hello. This is a smoke test."))
    assert wav and wav[:4] == b"RIFF"


def test_piper_uses_file_output_not_stdout(monkeypatch, tmp_path):
    """Regression guard (v0.2.5): Piper's WAV goes to a temp FILE (--output-dir) and is
    read back — never a stdout pipe. A frozen Windows GUI-subsystem exe (the OV_CONSOLE=0
    release build) does not flush stdout through a pipe, so --output-raw once handed the
    app 0 bytes per cue -> a 0-length WAV -> the reader zipped with no voice. The source
    must stay on the file path on every platform. Model-free + deterministic: subprocess.run
    is mocked, so this runs on every push with no build and no voice model."""
    import ownvoicereader.voice.tts_engine as mod
    from ownvoicereader.voice.styles import get_style
    from ownvoicereader.voice.tts_engine import PiperEngine

    # A resolvable model (so _model_path() succeeds) + a "binary" that exists. Its contents
    # don't matter — subprocess.run is mocked, so only the *command we build* is asserted.
    fake_bin = tmp_path / "OwnVoiceReader"
    fake_bin.write_text("X")
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    onnx = voice_dir / "en_US-lessac-medium.onnx"
    onnx.write_bytes(b"FAKE-ONNX")
    (onnx.with_suffix(".onnx.json")).write_text('{"sampling_rate": 22050}')

    eng = PiperEngine(binary=str(fake_bin), voice_dir=voice_dir, self_mode=False)
    style = get_style("academic-calm")

    captured = {}
    WAV = b"RIFF" + b"\x00" * 4 + b"WAVEfmt " + b"\x00" * 16 + b"data" + b"\x00" * 200

    def fake_run(cmd, input=None, capture_output=False, timeout=None, **kwargs):
        """Emulate Piper writing a non-empty WAV to the --output-dir we were handed."""
        captured["cmd"] = cmd
        out_dir = cmd[cmd.index("--output-dir") + 1]
        (Path(out_dir) / "out.wav").write_bytes(WAV)

        class _CP:  # a stand-in for subprocess.CompletedProcess
            returncode = 0
            stdout = b""  # the bug's signature: an empty stdout we must NOT read back
            stderr = b""
        return _CP()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    result = eng._synthesize_sync("hello world, a non-empty cue", style, None)

    cmd = captured["cmd"]
    assert "--output-dir" in cmd, "must write Piper's WAV to a temp file, not a stdout pipe"
    assert "--output-raw" not in cmd, "regressed to the stdout-pipe path that broke Windows"
    assert result == WAV, "must read the WAV back from the file, not from proc.stdout"
    assert result[:4] == b"RIFF"


def test_piper_cli_imports_from_piper_tts():
    """Regression guard (v0.3.1): the frozen entry runs Piper's CLI from
    piper_tts.__main__ — the location piper-tts 1.9.0 (Dec 2026) moved it to when
    it renamed the package piper -> piper_tts (a collision with libratbag/piper).
    The old piper.__main__ no longer exists, so a frozen build that kept that path
    crashed with "No module named 'piper.__main__'" (the smoke_tts.py failure);
    pyproject pins piper-tts>=1.9, so the new location is guaranteed. Model-free
    (no synthesis); skips cleanly where piper-tts is not installed."""
    try:
        from piper_tts.__main__ import main
    except ModuleNotFoundError:
        pytest.skip("piper-tts (>=1.9, the piper_tts package) not installed in this env")
    assert callable(main)
    assert main.__module__ == "piper_tts.__main__"



# --------------------------------------------------------------------------- #
# M6 Phase 2: the bundled default voice, copied on first run
# --------------------------------------------------------------------------- #
def _make_bundled_voice(bundled_dir, voice="en_US-lessac-medium"):
    """Lay down a fake bundled voice: a tiny .onnx + its .onnx.json config."""
    bundled_dir.mkdir(parents=True, exist_ok=True)
    (bundled_dir / f"{voice}.onnx").write_bytes(b"FAKE-ONNX-MODEL-BYTES")
    (bundled_dir / f"{voice}.onnx.json").write_text('{"sampling_rate": 22050}')


def test_ensure_default_voice_copies_on_first_run(tmp_path):
    """A bundled voice is copied into a (missing) user voice dir on first run."""
    bundled = tmp_path / "bundled"
    _make_bundled_voice(bundled)
    target = tmp_path / "voices"  # does not exist yet
    out = ensure_default_voice(voice_dir=target, bundled_dir=bundled)
    assert out == target / "en_US-lessac-medium.onnx"
    assert out.is_file()
    assert out.read_bytes() == b"FAKE-ONNX-MODEL-BYTES"
    # the config travels with the model
    assert (target / "en_US-lessac-medium.onnx.json").is_file()


def test_ensure_default_voice_is_idempotent(tmp_path):
    """A second run with the same voice present is a no-op (matched by name + size)."""
    bundled = tmp_path / "bundled"
    _make_bundled_voice(bundled)
    target = tmp_path / "voices"
    first = ensure_default_voice(voice_dir=target, bundled_dir=bundled)
    assert first is not None
    second = ensure_default_voice(voice_dir=target, bundled_dir=bundled)
    assert second == first
    # exactly one copy, never duplicated
    assert list(target.glob("*.onnx")) == [target / "en_US-lessac-medium.onnx"]


def test_ensure_default_voice_no_bundled_voice_is_a_noop(tmp_path):
    """With no bundled voice there is nothing to copy: None, and nothing created."""
    target = tmp_path / "voices"
    out = ensure_default_voice(voice_dir=target, bundled_dir=tmp_path / "empty-bundled")
    assert out is None
    assert not target.exists()  # a missing target is not created for nothing


def test_ensure_default_voice_degrades_on_bad_target(tmp_path):
    """A target that can't be written is logged, never fatal (degrade, never abort)."""
    bundled = tmp_path / "bundled"
    _make_bundled_voice(bundled)
    a_file = tmp_path / "a-file"      # voice_dir points at a *file* -> mkdir raises
    a_file.write_text("x")
    out = ensure_default_voice(voice_dir=a_file, bundled_dir=bundled)
    assert out is None


def test_build_tts_engine_ensures_default_voice(monkeypatch, tmp_path):
    """build_tts_engine ensures the bundled voice is present before picking an engine."""
    from ownvoicereader.voice import tts_engine

    calls = []
    monkeypatch.setattr(
        tts_engine, "ensure_default_voice",
        lambda *a, **k: calls.append((a, k)) or None,
    )
    tts_engine.build_tts_engine(voice_dir=tmp_path / "voices")
    assert calls, "build_tts_engine should call ensure_default_voice on every build"
