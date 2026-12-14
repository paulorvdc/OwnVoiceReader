"""Tests for M8 — Qwen3-TTS as an optional TTS engine.

Hermetic coverage of the M8 checkboxes (no model download, no GPU, no server):

  * the engine honors the :class:`TtsEngine` contract — WAV bytes out,
    ``available`` instead of raising, ``TtsUnavailable`` on failure. The
    ``qwen_tts`` library + ``soundfile`` are faked via ``sys.modules``, so the
    suite stays green without the ``[qwen]`` extra;
  * engine selection: the saved preference picks Qwen3-TTS when the extra is
    installed, and **degrades to Piper** (never crashes) when it is not;
  * the synthesis call carries text / language / speaker / instruct — and the
    instruct is **omitted** for the 0.6B model (no instruction control) and for
    an empty one;
  * the model prefetch + the live model switch;
  * the CUDA-first / CPU-fallback load kwargs (flash-attn prioritized when a
    GPU + the library are present);
  * the config layering (env + yaml + CLI) + persistence of the new fields;
  * the API surface: ``/api/info`` + ``/api/save`` + the WS engine/qwen
    commands (a ``state`` reply resyncs the viewer).
"""

from __future__ import annotations

import io
import sys
import types
import wave
from types import SimpleNamespace

import pytest

from ownvoicereader.config import Config
from ownvoicereader.voice import (
    DEFAULT_QWEN_INSTRUCT,
    DEFAULT_QWEN_MODEL,
    DEFAULT_QWEN_SPEAKER,
    QWEN_MODELS,
    QWEN_SPEAKERS,
    QwenTtsEngine,
    TtsUnavailable,
    build_tts_engine,
    model_supports_instruct,
    qwen_tts_installed,
    speaker_labels,
)

SMALL_MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"


# --------------------------------------------------------------------------- #
# fakes — the qwen_tts library + soundfile, injected via sys.modules
# --------------------------------------------------------------------------- #
class FakeQwenModel:
    """Stand-in for ``qwen_tts.Qwen3TTSModel``: records the load + generation
    calls so a test can assert exactly what the engine asked for."""

    loaded: list = []          # (model_id, kwargs) per from_pretrained call
    generated: list = []       # kwargs per generate_custom_voice call
    fail_generate = False
    empty_wavs = False

    def __init__(self, model_id):
        self.model_id = model_id

    @classmethod
    def from_pretrained(cls, model_id, **kwargs):
        cls.loaded.append((model_id, kwargs))
        return cls(model_id)

    def generate_custom_voice(self, **kwargs):
        FakeQwenModel.generated.append(kwargs)
        if self.fail_generate:
            raise RuntimeError("boom")
        if self.empty_wavs:
            return [], 24000
        # a "waveform" the fake soundfile below wraps as a real WAV
        return [b"\x00\x01" * 100], 24000


def _fake_qwen_module():
    mod = types.ModuleType("qwen_tts")
    mod.Qwen3TTSModel = FakeQwenModel
    return mod


def _fake_soundfile_module():
    """``soundfile.write(file, data, sr, format=...)`` -> a canonical WAV."""
    mod = types.ModuleType("soundfile")

    def write(file, data, samplerate, format=None, **kwargs):
        pcm = data if isinstance(data, bytes) else b"\x00\x01" * 100
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(samplerate)
            w.writeframes(pcm)
        file.write(buf.getvalue())

    mod.write = write
    return mod


@pytest.fixture
def fake_qwen(monkeypatch):
    """Inject fake ``qwen_tts`` + ``soundfile`` modules (and report the extra as
    installed), and reset the recorded calls between tests."""
    import ownvoicereader.voice.qwen_engine as qe

    FakeQwenModel.loaded = []
    FakeQwenModel.generated = []
    FakeQwenModel.fail_generate = False
    FakeQwenModel.empty_wavs = False
    monkeypatch.setitem(sys.modules, "qwen_tts", _fake_qwen_module())
    monkeypatch.setitem(sys.modules, "soundfile", _fake_soundfile_module())
    monkeypatch.setattr(qe, "qwen_tts_installed", lambda: True)
    return FakeQwenModel


# --------------------------------------------------------------------------- #
# the constants + capability tables
# --------------------------------------------------------------------------- #
def test_qwen_models_table():
    assert [m["id"] for m in QWEN_MODELS] == [
        "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        SMALL_MODEL,
    ]
    # the 1.7B one takes natural-language style instructions; the 0.6B one does
    # not change its voice behavior after an instruct
    assert QWEN_MODELS[0]["supports_instruct"] is True
    assert QWEN_MODELS[1]["supports_instruct"] is False
    assert DEFAULT_QWEN_MODEL == "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"


def test_qwen_speakers_table():
    # the 9 premium timbres, each with a name / description / native language
    assert len(QWEN_SPEAKERS) == 9
    names = [s["name"] for s in QWEN_SPEAKERS]
    assert "Aiden" in names and "Ryan" in names
    aidan = next(s for s in QWEN_SPEAKERS if s["name"] == "Aiden")
    assert aidan["native"] == "English"
    assert aidan["description"]
    assert DEFAULT_QWEN_SPEAKER == "Aiden"
    assert DEFAULT_QWEN_INSTRUCT == "speak in a calm and clear academic tone"
    # the table the viewer's "Speaker (Native language)" dropdown is built from
    labels = speaker_labels()
    assert labels[0]["name"] == "Vivian"
    assert all({"name", "description", "native"} <= set(s) for s in labels)


def test_model_supports_instruct():
    assert model_supports_instruct("Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice") is True
    assert model_supports_instruct(SMALL_MODEL) is False
    # an unknown id falls back to the default model's capability
    assert model_supports_instruct(None) is True
    assert model_supports_instruct("some/other-model") is True


def test_qwen_tts_installed_reflects_the_extra(monkeypatch):
    import importlib.util
    import ownvoicereader.voice.qwen_engine as qe

    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name: object() if name == "qwen_tts" else None)
    assert qe.qwen_tts_installed() is True
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert qe.qwen_tts_installed() is False


# --------------------------------------------------------------------------- #
# engine selection — opt-in, with a graceful Piper fallback
# --------------------------------------------------------------------------- #
def test_build_engine_qwen_when_installed(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setattr(qe, "qwen_tts_installed", lambda: True)
    cfg = Config(tts_engine="qwen3-tts", qwen_speaker="Ryan",
                 qwen_model=SMALL_MODEL, qwen_instruct="")
    eng = build_tts_engine(cfg)
    assert isinstance(eng, QwenTtsEngine)
    assert eng.name == "qwen3-tts"
    assert eng.speaker == "Ryan"
    assert eng.model == SMALL_MODEL
    assert eng.instruct == ""          # an explicit empty instruct is kept
    # unset settings resolve to the engine defaults
    eng2 = build_tts_engine(Config(tts_engine="qwen3-tts"))
    assert eng2.speaker == DEFAULT_QWEN_SPEAKER
    assert eng2.model == DEFAULT_QWEN_MODEL
    assert eng2.instruct == DEFAULT_QWEN_INSTRUCT


def test_build_engine_qwen_missing_extra_falls_back(monkeypatch):
    # degrade, never abort: a missing extra falls back to Piper (or None)
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setattr(qe, "qwen_tts_installed", lambda: False)
    eng = build_tts_engine(Config(tts_engine="qwen3-tts"))
    assert eng is None or eng.name != "qwen3-tts"


def test_build_engine_default_is_not_qwen():
    # Qwen is opt-in and heavier — the default config never picks it
    eng = build_tts_engine(Config())
    assert eng is None or eng.name != "qwen3-tts"


# --------------------------------------------------------------------------- #
# synthesis — the TtsEngine contract, with the library faked
# --------------------------------------------------------------------------- #
def test_synthesize_call_args(fake_qwen):
    eng = QwenTtsEngine()
    wav = eng._synthesize_sync("Hello. This is a smoke test.", None)
    assert wav[:4] == b"RIFF"
    assert len(fake_qwen.generated) == 1
    kw = fake_qwen.generated[0]
    assert kw["text"] == "Hello. This is a smoke test."
    assert kw["language"] == "English"        # v1 is english-only
    assert kw["speaker"] == DEFAULT_QWEN_SPEAKER
    assert kw["instruct"] == DEFAULT_QWEN_INSTRUCT
    assert eng.sample_rate == 24000            # the model's rate, not the default


def test_synthesize_omits_instruct_for_06b(fake_qwen):
    eng = QwenTtsEngine(model=SMALL_MODEL)
    eng._synthesize_sync("Hello.", None)
    kw = fake_qwen.generated[0]
    # the 0.6B model has no instruction control — an instruct is omitted
    assert "instruct" not in kw
    assert kw["speaker"] == DEFAULT_QWEN_SPEAKER


def test_synthesize_omits_empty_instruct(fake_qwen):
    eng = QwenTtsEngine(instruct="")
    eng._synthesize_sync("Hello.", None)
    assert "instruct" not in fake_qwen.generated[0]


def test_synthesize_empty_text_makes_no_call(fake_qwen):
    eng = QwenTtsEngine()
    wav = eng._synthesize_sync("   ", None)
    assert wav[:4] == b"RIFF"
    assert fake_qwen.generated == []            # nothing was synthesized


def test_synthesize_failure_degrades(fake_qwen):
    fake_qwen.fail_generate = True
    eng = QwenTtsEngine()
    with pytest.raises(TtsUnavailable):
        eng._synthesize_sync("Hello.", None)


def test_synthesize_empty_audio_degrades(fake_qwen):
    fake_qwen.empty_wavs = True
    eng = QwenTtsEngine()
    with pytest.raises(TtsUnavailable):
        eng._synthesize_sync("Hello.", None)


def test_available_reflects_the_extra(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setattr(qe, "qwen_tts_installed", lambda: False)
    assert QwenTtsEngine().available is False
    monkeypatch.setattr(qe, "qwen_tts_installed", lambda: True)
    assert QwenTtsEngine().available is True


# --------------------------------------------------------------------------- #
# model lifecycle — prefetch + the live switch
# --------------------------------------------------------------------------- #
def test_prefetch_loads_the_model_in_background(fake_qwen):
    eng = QwenTtsEngine()
    eng.prefetch()
    assert eng._prefetch_thread is not None
    eng._prefetch_thread.join(timeout=10)
    assert eng.model_ready
    assert fake_qwen.loaded and fake_qwen.loaded[0][0] == DEFAULT_QWEN_MODEL
    # a second prefetch is a no-op (the model is already loaded)
    before = len(fake_qwen.loaded)
    eng.prefetch()
    eng._prefetch_thread.join(timeout=10)
    assert len(fake_qwen.loaded) == before


def test_set_model_switches_and_reloads(fake_qwen):
    eng = QwenTtsEngine()
    eng._ensure_model()
    assert eng.model_ready
    assert fake_qwen.loaded[-1][0] == DEFAULT_QWEN_MODEL
    assert eng.set_model(SMALL_MODEL) == SMALL_MODEL
    # the switch re-warms the new model in the background — the cached model
    # was forgotten, so the reload loads the *new* id, not the old one
    eng._prefetch_thread.join(timeout=10)
    assert eng.model_ready
    assert fake_qwen.loaded[-1][0] == SMALL_MODEL
    # an unknown id is ignored
    assert eng.set_model("no/such-model") == SMALL_MODEL


# --------------------------------------------------------------------------- #
# load kwargs — CUDA first, flash-attn prioritized, MPS on Apple Silicon,
# CPU fallback (+ the device-load CPU retry, v0.4.0)
# --------------------------------------------------------------------------- #
def _fake_torch(cuda: bool):
    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: cuda)
    torch.bfloat16 = "bf16"
    return torch


def _fake_torch_mps(cuda: bool, mps: bool):
    torch = _fake_torch(cuda)
    torch.backends = types.SimpleNamespace(
        mps=types.SimpleNamespace(is_available=lambda: mps))
    return torch


def test_load_kwargs_cuda_first_with_flash_attn(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(True))
    monkeypatch.setitem(sys.modules, "flash_attn", types.ModuleType("flash_attn"))
    kw = qe._load_kwargs()
    assert kw["device_map"] == "cuda:0"
    assert kw["dtype"] == "bf16"
    # flash-attn is prioritized when a GPU + the library are present
    assert kw["attn_implementation"] == "flash_attention_2"


def test_load_kwargs_cuda_without_flash_attn(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(True))
    # sys.modules[name] = None makes `import flash_attn` raise ImportError
    monkeypatch.setitem(sys.modules, "flash_attn", None)
    kw = qe._load_kwargs()
    assert kw["device_map"] == "cuda:0"
    assert "attn_implementation" not in kw


def test_load_kwargs_cpu_fallback(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(False))
    assert qe._load_kwargs() == {}


def test_load_kwargs_no_torch(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", None)   # import torch -> ImportError
    assert qe._load_kwargs() == {}


def test_load_kwargs_mps_on_apple_silicon(monkeypatch):
    # v0.4.0: macOS has no CUDA — the GPU path there is MPS (the arm64 torch
    # build carries it; the macOS binary is Apple-Silicon-only). The dtype
    # stays at the model default; a load that fails on MPS degrades to the
    # plain CPU retry in _ensure_model.
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch_mps(False, True))
    assert qe._load_kwargs() == {"device_map": "mps"}


def test_load_kwargs_cuda_wins_over_mps(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch_mps(True, True))
    monkeypatch.setitem(sys.modules, "flash_attn",
                        types.ModuleType("flash_attn"))
    kw = qe._load_kwargs()
    assert kw["device_map"] == "cuda:0"
    assert kw["attn_implementation"] == "flash_attention_2"


def test_load_kwargs_mps_unavailable_is_cpu(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "torch", _fake_torch_mps(False, False))
    assert qe._load_kwargs() == {}


def test_load_failure_with_device_kwargs_retries_on_cpu(monkeypatch):
    # v0.4.0: a device-specific load failure (an MPS op gap, a driver quirk)
    # degrades to the plain CPU load — "degrade, never abort"; the retry
    # carries no device kwargs.
    import ownvoicereader.voice.qwen_engine as qe

    calls: list = []

    class Flaky:
        @classmethod
        def from_pretrained(cls, model_id, **kwargs):
            calls.append(kwargs)
            if kwargs:
                raise RuntimeError("mps op gap")
            return cls()

    mod = types.ModuleType("qwen_tts")
    mod.Qwen3TTSModel = Flaky
    monkeypatch.setitem(sys.modules, "qwen_tts", mod)
    monkeypatch.setattr(qe, "_load_kwargs", lambda: {"device_map": "mps"})
    eng = qe.QwenTtsEngine()
    eng._ensure_model()
    assert eng.model_ready is True
    assert calls == [{"device_map": "mps"}, {}]


def test_load_failure_without_kwargs_degrades(monkeypatch):
    import ownvoicereader.voice.qwen_engine as qe

    class Always:
        @classmethod
        def from_pretrained(cls, model_id, **kwargs):
            raise RuntimeError("boom")

    mod = types.ModuleType("qwen_tts")
    mod.Qwen3TTSModel = Always
    monkeypatch.setitem(sys.modules, "qwen_tts", mod)
    monkeypatch.setattr(qe, "_load_kwargs", lambda: {})
    eng = qe.QwenTtsEngine()
    with pytest.raises(TtsUnavailable):
        eng._ensure_model()


def test_load_failure_without_qwen_tts_says_not_installed(monkeypatch):
    # v0.4.2: the ModuleNotFoundError *for qwen_tts itself* is the "extra not
    # installed" case — anything else surfaces its real cause instead.
    import ownvoicereader.voice.qwen_engine as qe
    monkeypatch.setitem(sys.modules, "qwen_tts", None)  # import -> ImportError
    eng = qe.QwenTtsEngine()
    with pytest.raises(TtsUnavailable, match="not installed"):
        eng._ensure_model()


def test_load_failure_from_a_dependency_surfaces_its_cause(monkeypatch):
    # A dependency import failing *inside* the stack must not be mislabeled
    # as "not installed" — the real cause rides the notice (v0.4.2).
    import ownvoicereader.voice.qwen_engine as qe
    mod = types.ModuleType("qwen_tts")

    def _boom(name):
        raise ModuleNotFoundError("No module named 'librosa'", name="librosa")

    mod.__getattr__ = _boom
    monkeypatch.setitem(sys.modules, "qwen_tts", mod)
    eng = qe.QwenTtsEngine()
    with pytest.raises(TtsUnavailable, match="librosa"):
        eng._ensure_model()


# --------------------------------------------------------------------------- #
# config — layering + persistence of the new fields
# --------------------------------------------------------------------------- #
def test_qwen_config_fields_layer(tmp_path, monkeypatch):
    monkeypatch.setenv("OWNVOICEREADER_TTS_ENGINE", "qwen3-tts")
    monkeypatch.setenv("OWNVOICEREADER_QWEN_MODEL", SMALL_MODEL)
    monkeypatch.setenv("OWNVOICEREADER_QWEN_SPEAKER", "Sohee")
    monkeypatch.setenv("OWNVOICEREADER_QWEN_INSTRUCT", "")
    c = Config.from_env(use_yaml=False)
    assert c.tts_engine == "qwen3-tts"
    assert c.qwen_model == SMALL_MODEL
    assert c.qwen_speaker == "Sohee"
    assert c.qwen_instruct == ""       # an empty instruct survives the env layer
    # the yaml round-trip persists every new field
    p = tmp_path / "config.yaml"
    c.save(p)
    text = p.read_text()
    for f in ("tts_engine", "qwen_model", "qwen_speaker", "qwen_instruct"):
        assert f in text
    c2 = Config.load(p)
    assert c2.tts_engine == "qwen3-tts"
    assert c2.qwen_instruct == ""


def test_cli_tts_engine_flag():
    from ownvoicereader.cli import build_parser

    args = build_parser().parse_args(["--tts-engine", "qwen3-tts"])
    c = Config().override_from_args(args)
    assert c.tts_engine == "qwen3-tts"


# --------------------------------------------------------------------------- #
# the API surface — /api/info options + /api/save persistence
# --------------------------------------------------------------------------- #
def _rest_state(**cfg_kwargs):
    return SimpleNamespace(config=Config(**cfg_kwargs), tts=None, _tts_tried=True)


def test_voice_info_carries_the_engine_options():
    from ownvoicereader.server.api import _voice_info

    info = _voice_info(_rest_state())
    # no engine at all -> the Qwen option table is still reported
    assert info["available"] is False
    q = info["qwen"]
    assert {"installed", "model", "speaker", "instruct", "models", "speakers"} <= set(q)
    assert q["model"] == DEFAULT_QWEN_MODEL
    assert q["speaker"] == DEFAULT_QWEN_SPEAKER
    assert q["instruct"] == DEFAULT_QWEN_INSTRUCT
    assert len(q["models"]) == 2 and len(q["speakers"]) == 9


def test_save_settings_persists_qwen_fields(tmp_path):
    from ownvoicereader.server.api import save_settings

    st = _rest_state()
    save_settings(st, tts_engine="qwen3-tts", qwen_model=SMALL_MODEL,
                  qwen_speaker="Ryan", qwen_instruct="",
                  path=tmp_path / "config.yaml")
    assert st.config.tts_engine == "qwen3-tts"
    assert st.config.qwen_speaker == "Ryan"
    assert st.config.qwen_instruct == ""
    text = (tmp_path / "config.yaml").read_text()
    for f in ("tts_engine", "qwen_model", "qwen_speaker", "qwen_instruct"):
        assert f in text


def test_settings_payload_carries_qwen_fields():
    from ownvoicereader.server.api import _settings_payload

    st = _rest_state(tts_engine="qwen3-tts", qwen_speaker="Aiden")
    sp = _settings_payload(st)
    assert sp["tts_engine"] == "qwen3-tts"
    assert sp["qwen_speaker"] == "Aiden"


# --------------------------------------------------------------------------- #
# the WS surface — engine switch + Qwen settings (real stream.py handler)
# --------------------------------------------------------------------------- #
def _ws_state(llm=None, document=None):
    from ownvoicereader.model import ReadingDocument

    return SimpleNamespace(
        config=Config(),
        document=document if document is not None else ReadingDocument(),
        load_error=None, pdf_path=None, temp_dir=None,
        tts=None, _tts_tried=True,
        llm=llm, _llm_tried=True,
        ocr=None, _ocr_tried=True,
    )


def _ws_app(st):
    from fastapi import FastAPI

    from ownvoicereader.server.api import build_api_router
    from ownvoicereader.server.stream import build_stream_router

    app = FastAPI()
    app.include_router(build_stream_router(st))
    app.include_router(build_api_router(st))
    return app


class _FakePiperEngine:
    name = "piper"


class _FakeQwenEngine:
    name = "qwen3-tts"

    def __init__(self):
        self.prefetched = False
        self.model_ready = True

    def prefetch(self):
        self.prefetched = True


def _patch_builder(monkeypatch, qwen_available):
    """Patch the engine *builder* (which ``get_tts_engine`` looks up at call
    time) so the real caching runs and ``state.tts`` is populated faithfully.
    ``qwen_available`` False emulates a missing [qwen] extra: the builder
    always hands back the Piper fallback."""
    import ownvoicereader.voice as voice_pkg

    def fake_build(config=None, voice=None, voice_dir=None):
        if qwen_available and getattr(config, "tts_engine", None) == "qwen3-tts":
            return _FakeQwenEngine()
        return _FakePiperEngine()

    monkeypatch.setattr(voice_pkg, "build_tts_engine", fake_build)


def test_ws_set_tts_engine_swaps_and_replies(monkeypatch):
    from starlette.testclient import TestClient

    st = _ws_state()
    _patch_builder(monkeypatch, qwen_available=True)
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()   # hello
            ws.send_json({"cmd": "set_tts_engine", "engine": "qwen3-tts"})
            reply = ws.receive_json()
            assert reply["type"] == "state"
            assert reply["tts_engine"] == "qwen3-tts"
            assert st.config.tts_engine == "qwen3-tts"
            # the shared engine was rebuilt + swapped, and the model prefetch
            # was started (the one-time download never stalls playback)
            assert st.tts is not None and st.tts.name == "qwen3-tts"
            assert st.tts.prefetched


def test_ws_set_tts_engine_missing_extra_notifies(monkeypatch):
    from starlette.testclient import TestClient

    st = _ws_state()
    # the extra is missing: the builder always falls back to piper
    _patch_builder(monkeypatch, qwen_available=False)
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()   # hello
            ws.send_json({"cmd": "set_tts_engine", "engine": "qwen3-tts"})
            frames = [ws.receive_json(), ws.receive_json()]
            types = [f.get("type") for f in frames]
            # a notice explains the fallback, then the state resyncs the UI
            assert "notice" in types and "state" in types
            notice = next(f for f in frames if f.get("type") == "notice")
            assert "qwen" in notice["text"].lower()


def test_ws_set_qwen_settings(monkeypatch):
    from starlette.testclient import TestClient

    st = _ws_state()

    class LiveQwen:
        name = "qwen3-tts"

        def __init__(self):
            self.speaker = DEFAULT_QWEN_SPEAKER
            self.instruct = DEFAULT_QWEN_INSTRUCT
            self.model = DEFAULT_QWEN_MODEL
            self.switched = []

        def set_model(self, m):
            self.model = m
            self.switched.append(m)
            return m

    live = LiveQwen()
    st.tts = live
    st._tts_tried = True
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()   # hello
            ws.send_json({"cmd": "set_qwen_speaker", "speaker": "Ryan"})
            reply = ws.receive_json()
            assert reply["type"] == "state"
            assert reply["qwen_speaker"] == "Ryan"
            assert st.config.qwen_speaker == "Ryan"
            assert live.speaker == "Ryan"     # the live engine was updated too

            ws.send_json({"cmd": "set_qwen_instruct", "instruct": ""})
            reply = ws.receive_json()
            assert reply["qwen_instruct"] == ""
            assert st.config.qwen_instruct == ""
            assert live.instruct == ""

            ws.send_json({"cmd": "set_qwen_model", "model": SMALL_MODEL})
            reply = ws.receive_json()
            assert reply["qwen_model"] == SMALL_MODEL
            assert st.config.qwen_model == SMALL_MODEL
            assert live.model == SMALL_MODEL
            assert live.switched == [SMALL_MODEL]


# --------------------------------------------------------------------------- #
# the orchestrator status carries the engine + Qwen fields (reconnect resync)
# --------------------------------------------------------------------------- #
def test_status_carries_qwen_fields():
    from ownvoicereader.model import ReadingDocument
    from ownvoicereader.reader.orchestrator import Orchestrator

    orch = Orchestrator(ReadingDocument(), None,
                        Config(tts_engine="qwen3-tts", qwen_speaker="Sohee"))
    st = orch.status()
    assert st["tts_engine"] == "qwen3-tts"
    assert st["qwen_speaker"] == "Sohee"
    assert st["qwen_model"] == DEFAULT_QWEN_MODEL        # resolved default
    assert st["qwen_instruct"] == DEFAULT_QWEN_INSTRUCT  # resolved default


# --------------------------------------------------------------------------- #
# v0.4.3 — the first-run model download is visible, and a failure is named
# --------------------------------------------------------------------------- #
def test_model_state_ready_after_load(fake_qwen, monkeypatch, tmp_path):
    # The lifecycle moves idle -> ready once the (fake) model loads.
    import ownvoicereader.voice.qwen_engine as qe

    monkeypatch.setattr(qe, "_model_cache_dir", lambda mid: tmp_path)
    # a pre-cached total -> model_progress() never reaches the HF API
    monkeypatch.setitem(qe._MODEL_TOTALS, SMALL_MODEL, None)
    monkeypatch.setattr(qe, "_load_kwargs", lambda: {})
    eng = QwenTtsEngine(model=SMALL_MODEL)
    assert eng.model_state == "idle"
    eng._ensure_model()
    assert eng.model_state == "ready"
    assert eng.model_ready is True
    prog = eng.model_progress()
    assert prog["state"] == "ready"
    assert prog["message"] == "voice model ready"


def test_model_state_failed_on_load_error(monkeypatch):
    # A download/load failure marks the lifecycle *failed* and keeps the real
    # cause — the notice now names it instead of a bare "voice unavailable".
    import ownvoicereader.voice.qwen_engine as qe

    class Always:
        @classmethod
        def from_pretrained(cls, model_id, **kwargs):
            raise RuntimeError("disk on fire")

    mod = types.ModuleType("qwen_tts")
    mod.Qwen3TTSModel = Always
    monkeypatch.setitem(sys.modules, "qwen_tts", mod)
    monkeypatch.setattr(qe, "_load_kwargs", lambda: {})
    eng = qe.QwenTtsEngine()
    with pytest.raises(TtsUnavailable, match="disk on fire"):
        eng._ensure_model()
    assert eng.model_state == "failed"
    assert "disk on fire" in (eng._model_error or "")


def test_model_progress_structure(monkeypatch, tmp_path):
    # The progress dict the viewer's bar is driven from: a cache-dir byte scan
    # + a (pre-cached, here) total -> a percent. No network, no model.
    import ownvoicereader.voice.qwen_engine as qe

    cdir = tmp_path / "models--Qwen--x"
    (cdir / "blobs").mkdir(parents=True)
    (cdir / "blobs" / "deadbeef").write_bytes(b"x" * (1024 * 1024))   # 1 MiB
    monkeypatch.setattr(qe, "_model_cache_dir", lambda mid: cdir)
    monkeypatch.setitem(qe._MODEL_TOTALS, "m", 2 * 1024 * 1024)       # 2 MiB
    eng = qe.QwenTtsEngine(model="m")
    prog = eng.model_progress()
    assert set(prog) == {"state", "percent", "downloaded_mb", "total_mb",
                         "message", "error"}
    assert prog["state"] == "idle"
    assert prog["downloaded_mb"] == pytest.approx(1.0)
    assert prog["total_mb"] == pytest.approx(2.0)
    assert prog["percent"] == pytest.approx(50.0)
    # the byte counter skips symlinks (the snapshots/ tree) and absent dirs
    assert qe._cache_dir_bytes(cdir) == 1024 * 1024
    assert qe._cache_dir_bytes(tmp_path / "nope") == 0


def test_notice_carries_the_tts_failure_cause():
    # v0.4.3: a cue whose synthesis failed names the *real* cause (kept on
    # _tts_last_error) instead of a bare "skipped (voice unavailable)" — the
    # .deb / Windows reports were a broken model download indistinguishable
    # from "no voice".
    import asyncio

    from ownvoicereader.config import Config
    from ownvoicereader.model import (
        Block,
        ReadingDocument,
        ReadingEventType,
    )
    from ownvoicereader.reader.orchestrator import Orchestrator
    from ownvoicereader.voice import TtsUnavailable

    cause = "could not load the Qwen3-TTS model: disk on fire"

    class FailingTTS:
        name = "qwen3-tts"
        sample_rate = 24000

        async def synthesize(self, text, voice=None):
            raise TtsUnavailable(cause)

    doc = ReadingDocument()
    doc.blocks = [Block.text_block("Hello world.", 0)]
    orch = Orchestrator(doc, FailingTTS(), Config())
    event, audio = asyncio.run(orch.emit_next())
    assert audio is None
    assert event.type == ReadingEventType.NOTICE
    assert "voice unavailable" in event.text
    assert "disk on fire" in event.text          # the real cause rides the notice
    assert event.meta["tts_error"] == cause       # …and the full string in meta


def test_notice_is_mirrored_into_the_log(caplog):
    # v0.4.4: every colored line in the "now reading" box gets a log
    # counterpart — the notice text AND the *full* cause (the UI string is
    # truncated at 160 chars, so the log is the only complete record).
    import asyncio
    import logging

    from ownvoicereader.config import Config
    from ownvoicereader.model import Block, ReadingDocument
    from ownvoicereader.reader.orchestrator import Orchestrator
    from ownvoicereader.voice import TtsUnavailable

    cause = "the Qwen3-TTS stack could not be imported: No module named 'cmath'"

    class FailingTTS:
        name = "qwen3-tts"
        sample_rate = 24000

        async def synthesize(self, text, voice=None):
            raise TtsUnavailable(cause)

    doc = ReadingDocument()
    doc.blocks = [Block.text_block("Hello world.", 0)]
    orch = Orchestrator(doc, FailingTTS(), Config())
    with caplog.at_level(logging.WARNING):
        asyncio.run(orch.emit_next())
    assert "now-reading notice" in caplog.text
    assert cause in caplog.text                   # the full cause, not the short one


def test_windows_dll_failure_names_the_redist_remedy(monkeypatch):
    # v0.4.5: a Windows DLL-load failure (the VC++ Redistributable older than
    # 14.38 — pytorch/pytorch#199106) gets the actionable remedy ON the error
    # itself, not a bare WinError 126 blaming an unrelated DLL (shm.dll).
    import ownvoicereader.voice.qwen_engine as qe

    cause = ('[WinError 126] The specified module could not be found. '
             'Error loading "C:\\Users\\x\\AppData\\Local\\OwnVoiceReader'
             '\\qwen\\lib\\torch\\lib\\shm.dll" or one of its dependencies.')

    class Always:
        @classmethod
        def from_pretrained(cls, model_id, **kwargs):
            raise OSError(cause)

    mod = types.ModuleType("qwen_tts")
    mod.Qwen3TTSModel = Always
    monkeypatch.setitem(sys.modules, "qwen_tts", mod)
    monkeypatch.setattr(qe, "_load_kwargs", lambda: {})
    monkeypatch.setattr("sys.platform", "win32")
    eng = qe.QwenTtsEngine()
    with pytest.raises(TtsUnavailable, match="vc_redist"):
        eng._ensure_model()
    assert cause in eng._model_error              # the real cause still leads
    assert "14.38" in (eng._model_error or "")    # …and the remedy names it


def test_dll_hint_is_windows_only_and_dll_only(monkeypatch):
    # The remedy is appended for Windows DLL-load failures only — never off
    # Windows, and never for an unrelated failure.
    import ownvoicereader.voice.qwen_engine as qe

    dll_text = ('[WinError 126] The specified module could not be found. '
                'Error loading "C:\\x\\torch\\lib\\shm.dll" or one of its '
                'dependencies.')
    assert qe._windows_crt_hint(dll_text) == ""       # this host: not Windows
    monkeypatch.setattr("sys.platform", "win32")
    assert "vc_redist" in qe._windows_crt_hint(dll_text)
    assert qe._windows_crt_hint("disk on fire") == ""  # not a DLL failure


def test_ws_pushes_qwen_model_progress(monkeypatch):
    # v0.4.3: the WS watcher pushes `qwen_model` frames while the model is
    # downloading, so the viewer shows progress instead of a silent stall.
    from starlette.testclient import TestClient

    st = _ws_state()

    class ProgQwen:
        name = "qwen3-tts"
        sample_rate = 24000

        def model_progress(self):
            return {"state": "downloading", "percent": 42.0,
                    "downloaded_mb": 1.0, "total_mb": 2.0,
                    "message": "downloading the voice model", "error": None}

    st.tts = ProgQwen()
    st._tts_tried = True
    with TestClient(_ws_app(st)) as client:
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "hello"   # hello stays first
            frame = ws.receive_json()
            assert frame["type"] == "qwen_model"
            assert frame["state"] == "downloading"
            assert frame["percent"] == 42.0