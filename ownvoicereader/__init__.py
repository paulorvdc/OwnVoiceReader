"""OwnVoiceReader — your model, your voice, your machine.

A lightweight local web app that renders an academic PDF, reads it aloud
(the whole paper, jumping between its sections) in a chosen voice + style, and
uses your LLM
(local Ollama or cloud) to explain figures and tables at the right moment.
"""

# The version is NOT hardcoded here: it is the one declared in pyproject.toml
# ([project].version) and materialized at install time as the package metadata.
# We read it back via importlib.metadata so a single edit to pyproject.toml
# propagates everywhere; the fallback only covers a source checkout that was
# never installed (no metadata yet).
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version

try:
    __version__ = _pkg_version("ownvoicereader")
except PackageNotFoundError:
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
