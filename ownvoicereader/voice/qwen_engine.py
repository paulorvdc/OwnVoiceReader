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
import sys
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

# v0.4.5: the remedy for a Windows DLL-load failure. Since torch 2.13 the
# wheel's ``torch_cpu.dll`` imports ``VCRUNTIME140_THREADS.dll`` (C11
# ``<threads.h>``), which only ships with the VC++ Redistributable **14.38+**
# — and torch's own pre-check probes only the older trio
# (``vcruntime140``/``msvcp140``/``vcruntime140_1``, present in every 14.x
# redist), so an older machine fails with a bare ``WinError 126`` blaming an
# unrelated DLL (``shm.dll`` — the first in glob order that depends on
# ``torch_cpu.dll``), with no hint (pytorch/pytorch#199106). Name the remedy
# on the error itself, so the notice/log say what to do.
_CRT_URL = "https://aka.ms/vc14/vc_redist.x64.exe"


def _windows_crt_hint(text: str) -> str:
    """The actionable tail for a Windows DLL-load failure — ``""`` anywhere
    else, or when the failure is not a DLL-load one."""
    if sys.platform != "win32":
        return ""
    if not any(k in text for k in ("WinError 126", "WinError 1114",
                                   "Error loading")):
        return ""
    return (f" — this Windows machine's Microsoft Visual C++ Redistributable "
            f"is missing or older than 14.38 (the runtime torch 2.13+ needs): "
            f"install the latest from {_CRT_URL} and try again")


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
        # v0.4.3: the model download/load lifecycle + the last failure. The
        # first-use weights download is a one-time, multi-GB fetch that used to
        # block the first cue *in silence* and end in a bare "skipped (voice
        # unavailable)" when it failed — the viewer now shows its progress
        # (:meth:`model_progress`) and the real error rides the notice.
        self._model_state = "idle"   # idle | downloading | loading | ready | failed
        self._model_error: str | None = None

    # --- availability ---------------------------------------------------- #
    @property
    def available(self) -> bool:
        return qwen_tts_installed()

    @property
    def model_ready(self) -> bool:
        """True once the model is loaded (the first-use download is done)."""
        return self._model_obj is not None

    @property
    def model_state(self) -> str:
        """v0.4.3: the model download/load lifecycle — ``idle`` / ``downloading``
        / ``loading`` / ``ready`` / ``failed``. The viewer's first-run progress
        bar keys off it (via :meth:`model_progress`)."""
        return self._model_state

    def model_progress(self) -> dict:
        """v0.4.3: the model's download/load state + progress, for the viewer's
        first-run progress bar. Cheap and side-effect-free: a cache-dir size
        scan (+ a *cached*, best-effort Hugging Face API total), so the WS
        watcher can poll it every couple of seconds without touching the model.

        ``state`` is the lifecycle above; ``percent`` / ``total_mb`` are ``None``
        when the total size is unknown (offline) — the bar then degrades to a
        downloaded-MB count. ``error`` is the last failure's real cause (it is
        what the notice now surfaces, instead of a bare "voice unavailable")."""
        state = self._model_state
        downloaded = _cache_dir_bytes(_model_cache_dir(self.model))
        total = _model_total_bytes(self.model)
        percent = None
        if total:
            percent = round(min(100.0, downloaded * 100.0 / total), 1)
        if state == "failed":
            message = self._model_error or "the voice model could not be loaded"
        elif state == "ready":
            message = "voice model ready"
        elif state in ("downloading", "loading"):
            message = "downloading the voice model — first run, one-time"
        else:
            message = ""
        return {
            "state": state,
            "percent": percent,
            "downloaded_mb": round(downloaded / (1024 * 1024), 1) if downloaded else None,
            "total_mb": round(total / (1024 * 1024), 1) if total else None,
            "message": message,
            "error": self._model_error,
        }

    # --- model lifecycle -------------------------------------------------- #
    def _ensure_model(self):
        """Load (and download on first use) the model — thread-safe + cached."""
        if self._model_obj is not None:
            return self._model_obj
        with self._load_lock:
            if self._model_obj is not None:
                return self._model_obj
            # v0.4.3: the first-use weights download (when the model is not
            # cached yet) happens inside ``from_pretrained`` — mark the
            # lifecycle so the viewer shows progress instead of a silent
            # multi-GB stall that ends in a bare "voice unavailable".
            self._model_state = "downloading"
            self._model_error = None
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
                self._model_state = "ready"
            except ImportError as exc:
                self._model_state = "failed"
                if getattr(exc, "name", None) == "qwen_tts":
                    self._model_error = (
                        "the [qwen] extra is not installed: "
                        "pip install 'ownvoicereader[qwen]'")
                    raise TtsUnavailable(self._model_error) from exc
                # A dependency import failed *inside* the stack (a broken or
                # mismatched install) — surface the real cause instead of
                # mislabeling it as "not installed" (v0.4.2). On Windows a
                # DLL-load failure also names the VC++ Redistributable remedy
                # (v0.4.5 — pytorch/pytorch#199106).
                self._model_error = (
                    f"the Qwen3-TTS stack could not be imported: {exc}"
                    + _windows_crt_hint(str(exc)))
                raise TtsUnavailable(self._model_error) from exc
            except Exception as exc:  # a download/load failure must degrade
                self._model_state = "failed"
                self._model_error = (
                    f"could not load the Qwen3-TTS model: {exc}"
                    + _windows_crt_hint(str(exc)))
                raise TtsUnavailable(self._model_error) from exc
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
        # v0.4.3: mark the lifecycle *synchronously* (the download thread sets
        # the terminal state when it finishes) — a watcher polling
        # :meth:`model_progress` right after this call never sees a gap where
        # the download is running but the state still reads ``idle``.
        self._model_state = "downloading"
        self._model_error = None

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


# --- v0.4.3: first-run model-download progress ----------------------------- #
# The weights download (inside ``from_pretrained``) is a one-time, multi-GB
# fetch with no callback. These helpers let the WS watcher report its progress
# by *observing the HF cache dir* (cheap: a size scan) + a cached, best-effort
# HF API total — no change to the download path itself.

_MODEL_TOTALS: dict = {}   # model_id -> total bytes (or None), cached per id


def _model_cache_dir(model_id: str):
    """The HF cache directory ``model_id``'s weights land in. ``huggingface_hub``
    is always importable when the engine runs (the add-on carries it); the
    default-path fallback keeps this honest if that ever changes."""
    import os
    from pathlib import Path

    name = "models--" + model_id.replace("/", "--")
    try:
        from huggingface_hub import constants
        return Path(constants.HF_HUB_CACHE) / name
    except Exception:  # noqa: BLE001 - fall back to the default HF hub path
        hf_home = Path(os.environ.get("HF_HOME")
                       or (Path.home() / ".cache" / "huggingface"))
        return hf_home / "hub" / name


def _cache_dir_bytes(d) -> int:
    """Bytes of the regular files under ``d`` (the downloaded weights). The
    ``snapshots/`` tree is symlinks into ``blobs/`` — skipped so the bytes are
    counted once. 0 when the directory is absent (nothing downloaded yet)."""
    from pathlib import Path

    total = 0
    try:
        for f in Path(d).rglob("*"):
            try:
                if f.is_file() and not f.is_symlink():
                    total += f.stat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return total


def _model_total_bytes(model_id: str):
    """The model's total download size (bytes) — **cached and never blocking**.

    The HF API round-trip runs on a daemon thread that populates the cache;
    until it lands (offline / slow / unknown) this returns ``None`` and the
    progress bar degrades to a downloaded-MB count instead of stalling the
    watcher that polls :meth:`QwenTtsEngine.model_progress` every couple of
    seconds. One fetch per model id per process."""
    if model_id in _MODEL_TOTALS:
        return _MODEL_TOTALS[model_id]
    # Mark in-flight (None) so repeated polls don't re-fire the fetch, then
    # resolve it in the background.
    _MODEL_TOTALS[model_id] = None
    threading.Thread(
        target=_fetch_model_total, args=(model_id,),
        name="qwen-model-total", daemon=True).start()
    return None


def _fetch_model_total(model_id: str) -> None:
    """Resolve + cache the model's total size from the HF API (best-effort)."""
    try:
        from huggingface_hub import HfApi

        info = HfApi().model_info(model_id, files_metadata=True)
        s = 0
        for sib in (getattr(info, "siblings", None) or []):
            sz = getattr(sib, "size", None)
            if sz:
                s += int(sz)
        _MODEL_TOTALS[model_id] = s or None
    except Exception:  # noqa: BLE001 - offline / unknown -> indeterminate bar
        _MODEL_TOTALS[model_id] = None