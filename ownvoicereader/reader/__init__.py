"""Reader layer: the "right-moment" reading engine.

M1 wires the text path end to end via :class:`Orchestrator` (cues + playback
controls). M2 adds figure/table references and the EXPLAIN timeline; M1.5 adds
section-aware navigation (jumping between sections + spoken section names).
"""

from .orchestrator import Cue, Orchestrator, build_cues
from .sections import (
    Section,
    _body_font_size,
    detect_sections,
    is_heading,
    section_for_block,
)

__all__ = [
    "Cue",
    "Orchestrator",
    "Section",
    "_body_font_size",
    "build_cues",
    "detect_sections",
    "is_heading",
    "section_for_block",
]
