"""voice/qwen_engine.py — M8: Qwen3-TTS, an optional heavier TTS engine.

Piper (core) is the light, always-available voice; **Qwen3-TTS** is a
natural-sounding, instruction-controllable alternative that ships in the
``[qwen]`` extra. The engine honors the same :class:`TtsEngine` contract as
Piper — WAV bytes out, ``available`` instead of raising, ``TtsUnavailable`` on
failure ("degrade, never abort") — so the orchestrator, the WS transport, and
the viewer need **no branching on the engine**.

Two deliberate weight decisions keep a bare install light:

* the ``qwen_tts`` library is imported **lazily** inside methods (the
  ``llm/client.py`` ollama pattern) — a core install never touches it;
* the model **weights download on first use** (a one-time, multi-GB fetch from
  Hugging Face into the HF cache, like ``pip install``) — :meth:`prefetch`
  starts that download in a background daemon thread when the engine is
  selected, so playback is not stalled by it (the vision-precompute pattern).

The ``instruct`` parameter is the Qwen engine's *style* control: a short
natural-language description of the tone (e.g. ``"speak in a calm and clear
academic tone"``). Only the 1.7B CustomVoice model supports it — the 0.6B
model has no instruction control, so an instruct is **omitted** for it.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import threading

from .tts_engine import TtsEngine, TtsUnavailable, wrap_pcm16_le

log = logging.getLogger("ownvoicereader.voice.qwen")

# The two released CustomVoice models (M8). The 1.7B one accepts natural-
# language *style instructions*; the 0.6B one is smaller/faster and does not
# change its voice behavior after an instruct (no instruction control).
QWEN_MODELS: tuple[dict, ...] = (
    {
        "id": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "label": "1.7B — natural voice + style instructions",
        "supports_instruct": True,
    },
    {
        "id": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
        "label": "0.6B — smaller, faster (no style instructions)",
        "supports_instruct": False,
    },
)

# The 9 premium timbres (name / description / native language) — the single
# source of truth for the viewer's speaker dropdown ("Speaker (Native language)").
QWEN_SPEAKERS: tuple[dict, ...] = (
    {"name": "Vivian", "description": "Bright, slightly edgy young female voice.", "native": "Chinese"},
    {"name": "Serena", "description": "Warm, gentle young female voice.", "native": "Chinese"},
    {"name": "Uncle_Fu", "description": "Seasoned male voice with a low, mellow timbre.", "native": "Chinese"},
    {"name": "Dylan", "description": "Youthful Beijing male voice with a clear, natural timbre.", "native": "Chinese (Beijing Dialect)"},
    {"name": "Eric", "description": "Lively Chengdu male voice with a slightly husky brightness.", "native": "Chinese (Sichuan Dialect)"},
    {"name": "Ryan", "description": "Dynamic male voice with strong rhythmic drive.", "native": "English"},
    {"name": "Aiden", "description": "Sunny American male voice with a clear midrange.", "native": "English"},
    {"name": "Ono_Anna", "description": "Playful Japanese female voice with a light, nimble timbre.", "native": "Japanese"},
    {"name": "Sohee", "description": "Warm Korean female voice with rich emotion.", "native": "Korean"},
)

DEFAULT_QWEN_MODEL = QWEN_MODELS[0]["id"]        # the 1.7B CustomVoice model
DEFAULT_QWEN_SPEAKER = "Aiden"                    # an English-native voice
DEFAULT_QWEN_INSTRUCT = "speak in a calm and clear academic tone"
# v1 is english-only (BUILD_PLAN §1.3); multilingual is a future refinement.
QWEN_LANGUAGE = "English"
# Where the *other* style-instruction descriptions live (the viewer hints at it).
QWEN_DOCS_URL = "https://github.com/QwenLM/Qwen3-TTS"


def qwen_tts_installed() -> bool:
    """True when the ``qwen-tts`` library is importable — cheap (no import).

    v0.4.0: first puts the in-app add-on's dir on ``sys.path`` (a no-op unless the
    add-on is installed), so a packaged app that downloaded the stack at
    runtime sees it immediately — and sees it again on every start, with no
    restart dance.
    """
    try:
        from .qwen_install import ensure_qwen_path

        ensure_qwen_path()
    except Exception:  # pragma: no cover - discovery must never break  # noqa: BLE001, S110
        pass
    try:
        return importlib.util.find_spec("qwen_tts") is not None
    except (ImportError, ValueError):  # a broken/partial install
        return False


def model_supports_instruct(model_id: str | None) -> bool:
    """True when ``model_id`` is a CustomVoice model with instruction control
    (the 1.7B one). Unknown ids fall back to the default model's capability."""
    for m in QWEN_MODELS:
        if m["id"] == (model_id or DEFAULT_QWEN_MODEL):
            return bool(m["supports_instruct"])
    return QWEN_MODELS[0]["supports_instruct"]


def speaker_labels() -> list[dict]:
    """The speaker table as plain dicts (the viewer's dropdown source)."""
    return [dict(s) for s in QWEN_SPEAKERS]


class QwenTtsEngine(TtsEngine):
    """Qwen3-TTS: a local neural TTS engine with natural-language style control.

    The model loads lazily on first synthesis (downloading its weights the
    first time); :meth:`prefetch` warms it in a background thread so the first
    cue is not stalled by the download. ``speaker`` / ``instruct`` / ``model``
    are live-settable (the viewer's Qwen controls) and take effect on the next
    cue.
    """

    name = "qwen3-tts"

    def __init__(self, model: str | None = None, speaker: str | None = None,
                 instruct: str | None = None):
        self.model = model or DEFAULT_QWEN_MODEL
        self.speaker = speaker or DEFAULT_QWEN_SPEAKER
        # ``None`` means "unset -> use the default"; an explicit "" is kept as
        # "speak without an instruction".
        self.instruct = instruct if instruct is not None else DEFAULT_QWEN_INSTRUCT
        self._model_obj = None
        self._load_lock = threading.Lock()
        self._prefetch_thread: threading.Thread | None = None

    # --- availability ---------------------------------------------------- #
    @property
    def available(self) -> bool:
        return qwen_tts_installed()

    @property
    def model_ready(self) -> bool:
        """True once the model is loaded (the first-use download is done)."""
        return self._model_obj is not None

    # --- model lifecycle -------------------------------------------------- #
    def _ensure_model(self):
        """Load (and download on first use) the model — thread-safe + cached."""
        if self._model_obj is not None:
            return self._model_obj
        with self._load_lock:
            if self._model_obj is not None:
                return self._model_obj
            try:
                from qwen_tts import Qwen3TTSModel
                log.info("loading Qwen3-TTS model %s (first use downloads "
                         "the weights — this happens once)…", self.model)
                kwargs = _load_kwargs()
                try:
                    self._model_obj = Qwen3TTSModel.from_pretrained(
                        self.model, **kwargs)
                except Exception as exc:
                    if not kwargs:
                        raise
                    # A device-specific load failure (an MPS op gap on Apple
                    # Silicon, a driver quirk) degrades to the plain CPU load —
                    # "degrade, never abort".
                    log.warning("Qwen3-TTS: load with %s failed (%s) — "
                                "retrying on CPU", kwargs, exc)
                    self._model_obj = Qwen3TTSModel.from_pretrained(self.model)
            except ImportError as exc:
                if getattr(exc, "name", None) == "qwen_tts":
                    raise TtsUnavailable(
                        "the [qwen] extra is not installed: "
                        "pip install 'ownvoicereader[qwen]'"
                    ) from exc
                # A dependency import failed *inside* the stack (a broken or
                # mismatched install) — surface the real cause instead of
                # mislabeling it as "not installed" (v0.4.2).
                raise TtsUnavailable(
                    f"the Qwen3-TTS stack could not be imported: {exc}"
                ) from exc
            except Exception as exc:  # a download/load failure must degrade
                raise TtsUnavailable(f"could not load the Qwen3-TTS model: {exc}") from exc
            log.info("Qwen3-TTS model ready: %s", self.model)
            return self._model_obj

    def prefetch(self) -> None:
        """Start the model load/download in a background daemon thread, so
        selecting the engine does not stall the first cue. A no-op when the
        extra is absent or the model is already loading/loaded."""
        if not self.available or self._model_obj is not None:
            return
        t = self._prefetch_thread
        if t is not None and t.is_alive():
            return

        def _run() -> None:
            try:
                self._ensure_model()
            except Exception as exc:  # e.g. no network — retry on first use  # noqa: BLE001
                log.warning("Qwen3-TTS prefetch failed (%s); will retry on "
                            "first use", exc)

        self._prefetch_thread = threading.Thread(
            target=_run, name="qwen-model-prefetch", daemon=True)
        self._prefetch_thread.start()

    def set_model(self, model_id: str | None) -> str:
        """Switch the model id live; the (re)load is lazy — the next synthesis
        (or a prefetch) downloads/loads it. An unknown id is ignored."""
        if model_id and any(m["id"] == model_id for m in QWEN_MODELS):
            with self._load_lock:
                self.model = model_id
                self._model_obj = None   # force a (re)load on the next use
            self.prefetch()
        return self.model

    # --- synthesis --------------------------------------------------------- #
    def _synthesize_sync(self, text: str, voice: str | None) -> bytes:
        if not text.strip():
            return wrap_pcm16_le(b"", self.sample_rate)
        if not self.available:
            raise TtsUnavailable(
                "the [qwen] extra is not installed: "
                "pip install 'ownvoicereader[qwen]'")
        model = self._ensure_model()
        kwargs = {"text": text, "language": QWEN_LANGUAGE, "speaker": self.speaker}
        instruct = (self.instruct or "").strip()
        # Only the 1.7B CustomVoice model has instruction control; the 0.6B
        # model does not change its voice behavior after an instruct, so an
        # instruct is omitted for it (and an empty one is omitted everywhere).
        if instruct and model_supports_instruct(self.model):
            kwargs["instruct"] = instruct
        try:
            wavs, sr = model.generate_custom_voice(**kwargs)
        except Exception as exc:
            raise TtsUnavailable(f"Qwen3-TTS synthesis failed: {exc}") from exc
        if not wavs:
            raise TtsUnavailable("Qwen3-TTS produced no audio")
        self.sample_rate = int(sr)   # the audio frame + WAV header carry it
        return _wav_bytes(wavs[0], int(sr))


def _load_kwargs() -> dict:
    """``from_pretrained`` extras for the fastest, lightest load:

    * **CUDA first** — a GPU present means ``device_map="cuda:0"`` +
      ``bfloat16`` (the HF-recommended setup for Qwen3-TTS);
    * **flash-attn when available** — with a CUDA build, ``flash_attention_2``
      is passed when the ``flash-attn`` library is importable (it lowers GPU
      memory use; the Qwen3-TTS README recommends it). Without it the library
      falls back to its manual PyTorch attention path;
    * **MPS on Apple Silicon** (v0.4.0) — the macOS build is arm64-only, so its
      GPU path is MPS (the macOS torch wheel carries it; there is no CUDA on
      macOS). The weights are bf16 — the dtype is left at the model default,
      and :meth:`QwenTtsEngine._ensure_model` retries on CPU if an MPS load
      fails, so an op gap degrades instead of breaking;
    * **CPU fallback** — no GPU (or torch absent) means the plain library
      default (CPU), so a CPU-only machine still runs, just slower.
    """
    try:
        import torch
        if torch.cuda.is_available():
            kwargs: dict = {"device_map": "cuda:0", "dtype": torch.bfloat16}
            try:
                import flash_attn  # noqa: F401  (import = availability check)
                kwargs["attn_implementation"] = "flash_attention_2"
            except ImportError:
                pass
            return kwargs
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            return {"device_map": "mps"}
    except Exception:  # noqa: BLE001, S110
        pass
    return {}


def _wav_bytes(audio, sample_rate: int) -> bytes:
    """Wrap a waveform (a numpy array) as WAV bytes via ``soundfile`` (an
    in-memory write — the WAV carries its own sample rate). ``soundfile`` is
    a hard dependency of ``qwen-tts``, so it is present whenever the engine
    can run; it is imported lazily like the rest of the extra."""
    import soundfile as sf

    buf = io.BytesIO()
    sf.write(buf, audio, sample_rate, format="WAV")
    return buf.getvalue()