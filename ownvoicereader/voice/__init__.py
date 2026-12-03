"""Voice layer: TTS engine, reader styles, and audio playback."""

from .player import NullPlayer, Player, SystemPlayer, build_player
from .styles import DEFAULT_STYLE, STYLES, Style, get_style, style_names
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
    "DEFAULT_STYLE",
    "DEFAULT_VOICE",
    "PIPER_SENTINEL",
    "STYLES",
    "EspeakEngine",
    "NullPlayer",
    "PiperEngine",
    "Player",
    "Style",
    "SystemPlayer",
    "TtsEngine",
    "TtsUnavailable",
    "build_player",
    "build_tts_engine",
    "ensure_default_voice",
    "get_style",
    "locate_piper_binary",
    "locate_voice_dir",
    "style_names",
]
