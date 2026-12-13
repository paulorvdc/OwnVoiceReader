"""Voice layer: TTS engine and audio playback."""

from .player import NullPlayer, Player, SystemPlayer, build_player
from .qwen_engine import (
    DEFAULT_QWEN_INSTRUCT,
    DEFAULT_QWEN_MODEL,
    DEFAULT_QWEN_SPEAKER,
    QWEN_MODELS,
    QWEN_SPEAKERS,
    QwenTtsEngine,
    model_supports_instruct,
    qwen_tts_installed,
    speaker_labels,
)
from .tts_engine import (
    DEFAULT_VOICE,
    PIPER_SENTINEL,
    EspeakEngine,
    PiperEngine,
    TtsEngine,
    TtsUnavailable,
    build_tts_engine,
    ensure_default_voice,
    locate_piper_binary,
    locate_voice_dir,
)

__all__ = [
    "DEFAULT_QWEN_INSTRUCT",
    "DEFAULT_QWEN_MODEL",
    "DEFAULT_QWEN_SPEAKER",
    "DEFAULT_VOICE",
    "PIPER_SENTINEL",
    "QWEN_MODELS",
    "QWEN_SPEAKERS",
    "EspeakEngine",
    "NullPlayer",
    "PiperEngine",
    "Player",
    "QwenTtsEngine",
    "SystemPlayer",
    "TtsEngine",
    "TtsUnavailable",
    "build_player",
    "build_tts_engine",
    "ensure_default_voice",
    "locate_piper_binary",
    "locate_voice_dir",
    "model_supports_instruct",
    "qwen_tts_installed",
    "speaker_labels",
]
