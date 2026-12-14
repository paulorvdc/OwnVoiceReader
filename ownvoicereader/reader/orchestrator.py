"""reader/orchestrator.py — M1: the reading engine.

Turns a :class:`ReadingDocument` into a spoken reading. It:

  1. **Builds cues** — splits the reading-ordered text blocks into TTS-sized
     sentence-group chunks, and decides *what is speakable*: it drops page
     numbers and de-duplicates running headers (which repeat on every page) so
     the reader doesn't say "nine zero two four" or repeat the conference line.
  2. **Drives playback** — a small state machine (idle / playing / paused /
     stopped) that the viewer controls with start / pause / resume / stop /
     skip / replay. Each step synthesizes one cue and returns its
     :class:`ReadingEvent` + WAV audio for the transport to stream.

The orchestrator is **transport-agnostic**: the browser path pulls cues from it
over the WebSocket; the headless ``--auto`` path (:meth:`run_to_end`) feeds a
system :class:`~ownvoicereader.voice.player.Player` instead. TTS failures are
degraded to a :data:`NOTICE` event, not a crash (graceful degradation).
"""

from __future__ import annotations

import logging
import re
from collections import deque
from dataclasses import dataclass

from ..model import (
    BBox,
    Block,
    BlockKind,
    ReadingDocument,
    ReadingEvent,
    ReadingEventType,
)
from ..voice.tts_engine import TtsEngine, TtsUnavailable
from .references import build_index
from .sections import (
    Section,
    _body_font_size,
    detect_sections,
    is_heading,
    section_for_block,
)
from .timeline import (
    ExplainItem,
    build_explain_schedule,
    end_marker_text,
    start_marker_text,
)

log = logging.getLogger("ownvoicereader.reader.orchestrator")

# TTS chunk sizing: a sentence-group cue of roughly this many characters keeps
# each unit short enough to interrupt quickly, yet long enough to be a natural
# phrase for Piper.
_MAX_CHUNK_CHARS = 200
_MIN_CHUNK_CHARS = 40
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
# A line that is only a page number / marker (digits, dashes, dots, spaces).
_DIGITS_ONLY = re.compile(r"^[\d\s\.\-]+$")


# --------------------------------------------------------------------------- #
# Cues
# --------------------------------------------------------------------------- #
@dataclass
class Cue:
    """One unit the reader speaks: a chunk of text, with its source location."""

    index: int
    text: str
    block_id: str
    page: int
    bbox: BBox | None = None
    kind: ReadingEventType = ReadingEventType.TEXT
    is_header: bool = False
    # M1.5 checkpoint 2: section-aware navigation.
    section_index: int = -1        # which detected section this cue belongs to
    section_label: str = ""        # e.g. "1 Introduction", "Abstract", "References"
    section_kind: str = ""         # title | authors | abstract | section | …
    lead_in: str = ""             # spoken section name when jumping in ("" = none)

    @property
    def meta(self) -> dict:
        d = {"index": self.index, "page": self.page,
             "kind": self.kind.value, "is_header": self.is_header}
        if self.bbox is not None:
            d["bbox"] = self.bbox.to_dict()
        if self.section_index >= 0:
            d["section"] = {
                "index": self.section_index,
                "label": self.section_label,
                "kind": self.section_kind,
            }
        return d


@dataclass
class _Speak:
    """A ready-to-speak explanation unit: a marker or a pre-cut body chunk.

    The pending-explanation queue (:attr:`Orchestrator._pending_explain`) holds
    either an :class:`ExplainItem` — a figure/table whose composed text is split
    into TTS-sized cues *at fire time* so a late vision description is spoken in
    full — or a ``_Speak``: a marker or a body chunk already cut to size, emitted
    verbatim. Every unit becomes one ``EXPLAIN`` event + WAV and carries **no**
    ``index`` (an explanation is a pending follow-on, not a cue).
    """

    text: str
    meta: dict


# The top band of a page (PDF points) holds the running header. A short block in
# this band on a *later* page is a repeated venue / author / title header.
_HEADER_Y = 90.0
_MAX_HEADER_CHARS = 120


def _is_running_header(block: Block, text: str, body_fs: float) -> bool:
    """A short block at the very top of a *later* page that is not a genuine
    heading — the repeated running header (venue / author / title), de-duplicated
    by *role & position* rather than exact string, so a *variant* author line is
    caught too. A real heading at the top of a page is kept."""
    if block.page <= 0:
        return False
    if not block.bbox or block.bbox.y0 > _HEADER_Y:
        return False
    if len(text) >= _MAX_HEADER_CHARS:
        return False
    return not is_heading(block, text, body_fs)


def _lead_in_spoken(lead_in: str, text: str) -> str:
    """Compose the spoken form when jumping into a section.

    If the first cue of the section is a *standalone* heading (short, no ending
    punctuation), the lead-in *replaces* it so we don't hear "Section 3, Method
    3. Method". For a merged heading+body cue we prepend instead."""
    if not lead_in:
        return text
    words = text.split()
    if len(words) <= 10 and not text.rstrip().endswith((".", "!", "?")):
        return lead_in
    return lead_in + " " + text


def _is_page_number_or_stray(text: str) -> bool:
    """True for page numbers and lone markers we should never speak."""
    t = text.strip()
    if len(t) <= 3:
        return True
    return bool(_DIGITS_ONLY.fullmatch(t))


def _split_into_chunks(text: str) -> list[str]:
    """Split prose into TTS-sized sentence-group chunks.

    **No sentence is ever dropped.** When a sentence does not fit the rest of the
    current chunk it becomes the start of the *next* chunk — the remainder is
    carried forward, not discarded (a prior version lost it, which is what made
    whole sentences vanish mid-paragraph during playback). A single over-long
    "sentence" is broken on word boundaries. Consequently the concatenation of the
    returned chunks contains every word of the input — asserted in the test-suite.
    """
    parts = _SENTENCE_SPLIT.split(text.strip())
    chunks: list[str] = []
    cur = ""

    def flush() -> None:
        nonlocal cur
        if cur:
            chunks.append(cur)
        cur = ""

    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(p) > _MAX_CHUNK_CHARS:
            # An over-long single "sentence": flush the pending chunk, then break
            # it on word boundaries so no chunk exceeds the limit.
            flush()
            buf = ""
            for w in p.split():
                if buf and len(buf) + 1 + len(w) > _MAX_CHUNK_CHARS:
                    chunks.append(buf)
                    buf = w
                else:
                    buf = w if not buf else buf + " " + w
            cur = buf
            continue
        # A normal sentence: append it to the running chunk if it fits, else start
        # a fresh chunk with it. The sentence is never lost either way.
        if not cur:
            cur = p
        elif len(cur) + 1 + len(p) <= _MAX_CHUNK_CHARS:
            cur = cur + " " + p
        else:
            flush()
            cur = p
    flush()
    return chunks


def _build(doc: ReadingDocument, config=None, scope=None) -> tuple[list[Cue], list[Section]]:
    """Build the ordered, speakable cue list *and* the section list together.

    * Figure / table blocks are skipped for now (M2 explains them).
    * Page numbers, stray markers, and **running headers** (repeated venue /
      author / title lines on later pages) are dropped — the running header is
      de-duplicated by *role*, so a variant author line is caught.
    * Remaining blocks are detected into **sections** (title / authors /
      abstract / numbered sections / …); every cue is stamped with its section,
      and the first cue of an announced section carries a spoken ``lead_in``.

    Returns ``(cues, sections)``; ``build_cues`` is the cues-only wrapper.
    """
    text_blocks = [b for b in doc.blocks if b.kind.value == "text"]
    body_fs = _body_font_size(text_blocks)

    # Filter to the spoken blocks (page numbers, running headers, exact dups).
    spoken: list[tuple[Block, str]] = []
    seen: set[str] = set()
    for b in text_blocks:
        text = " ".join(b.text.split())
        if not text or _is_page_number_or_stray(text):
            continue
        if _is_running_header(b, text, body_fs):
            continue  # repeated running header — spoken once, in the front matter
        norm = re.sub(r"\s+", " ", text).lower()
        if norm in seen:
            continue  # duplicate running header / repeated block
        seen.add(norm)
        spoken.append((b, text))

    sections = detect_sections([b for b, _ in spoken])

    cues: list[Cue] = []
    section_first_cue: dict[int, int] = {}
    idx = 0
    for bi, (b, text) in enumerate(spoken):
        sec = section_for_block(sections, bi)
        is_header = bool(b.bbox and b.bbox.y0 < _HEADER_Y and len(text) < _MAX_HEADER_CHARS)
        is_section_start = sec is not None and bi == sec.block_start
        lead_in = sec.announce_label if (is_section_start and sec and sec.announce_label) else ""
        for chunk in _split_into_chunks(text):
            cues.append(Cue(
                index=idx, text=chunk, block_id=b.id, page=b.page,
                bbox=b.bbox, is_header=is_header,
                section_index=sec.index if sec else -1,
                section_label=sec.label if sec else "",
                section_kind=sec.kind if sec else "",
                lead_in=lead_in,
            ))
            if is_section_start and sec is not None and sec.index not in section_first_cue:
                section_first_cue[sec.index] = idx
            idx += 1

    # Fill each section's cue range. Two passes: first every cue_start, then
    # every cue_end (which is the *next* section's cue_start, or the total).
    # A single pass would read a neighbour's cue_start before it is set.
    for sec in sections:
        sec.cue_start = section_first_cue.get(sec.index, -1)
    for j, sec in enumerate(sections):
        nxt = sections[j + 1] if j + 1 < len(sections) else None
        sec.cue_end = nxt.cue_start if (nxt and nxt.cue_start >= 0) else idx

    log.info("built %d cue(s) over %d section(s) from %d block(s)",
             len(cues), len(sections), len(doc.blocks))
    return cues, sections


def build_cues(doc: ReadingDocument, config=None, scope=None) -> list[Cue]:
    """Build the ordered, speakable cue list (public; returns cues only)."""
    return _build(doc, config, scope)[0]


# --------------------------------------------------------------------------- #
# Orchestrator
# --------------------------------------------------------------------------- #
class Orchestrator:
    """Playback state machine over a document's cues."""

    def __init__(self, doc: ReadingDocument, tts: TtsEngine | None,
                 config=None, scope=None, llm=None, vision_notify=None):
        self.doc = doc
        self.tts = tts
        self.config = config
        self.llm = llm
        self.cues, self.sections = _build(doc, config, scope)
        self.n = len(self.cues)
        self.pos = 0
        self.state = "idle"  # idle | playing | paused | stopped
        self._voice = config.voice if config else None
        self._last: tuple[Cue, bytes | None, ReadingEvent] | None = None
        # v0.4.3: the last TTS failure's *real* cause. A cue whose synthesis
        # failed used to become a bare "skipped (voice unavailable)" NOTICE —
        # the cause went only to the log, so a broken model download (the
        # v0.4.2 .deb / Windows reports) was indistinguishable from "no voice".
        # The NOTICE now carries it (and ``meta.tts_error`` the full string).
        self._tts_last_error: str | None = None
        # M1.5 checkpoint 2: speak a section's name when the reader jumps in.
        # On by default (the user's choice).
        self.announce = True
        self._announce_next = False
        # M2 C4 (A7 "right moment"): explain each figure/table at its *first prose
        # reference*. ``explain_schedule`` maps a cue index to the figure/tables to
        # speak *immediately after* that cue; ``_pending_explain`` holds the ones
        # queued by a just-played cue, emitted ahead of the next text cue so the cue
        # playhead (and thus navigation) is untouched. The composer is the A2
        # caption+context base; M2.5 layers vision on top (below).
        self.reference_index = build_index(doc.blocks)
        self.explain_schedule = build_explain_schedule(self.cues, doc.blocks, self.reference_index)
        # A spoken explanation may span several cues (a long vision description is
        # split into TTS-sized chunks) and is bracketed by spoken markers. The
        # queue holds a mix of :class:`ExplainItem` (split at fire time) and
        # :class:`_Speak` (a marker / a pre-cut chunk).
        self._pending_explain: deque = deque()
        # M5 C6: the figure/table media (a cropped image / a cell grid) the viewer
        # shows *below* the spoken text while an explanation plays — the "cut sent
        # to the VLM". Computed unconditionally (a cheap block scan, no LLM) so the
        # cut shows whether or not a vision model is present.
        self.media_by_target = self._build_media()
        # Spoken bookends around each explanation ("Now, a closer look…" / "Back
        # to the text."). On by default; off for a plainer read.
        self.explain_markers = True
        # M7: the vision precompute lifecycle, surfaced to the viewer by the
        # re-generate button's status — ``unavailable`` (red: no vision client /
        # server unreachable) · ``running`` (yellow: a background run is in
        # flight) · ``done`` (green: the run finished with the client reachable).
        # ``_vision_notify`` is an optional hook the stream sets so a finished
        # run is pushed to the viewer without a reload; it is called on the
        # *worker* thread and must marshal to the event loop itself.
        self._vision_state = "unavailable"
        self._vision_filled = 0
        self._vision_total = sum(len(v) for v in self.explain_schedule.values())
        self._vision_thread: threading.Thread | None = None
        self._vision_notify = vision_notify
        # M2.5: a vision LLM (if any) enhances each item's explanation in the
        # background, so by the time the reader reaches the reference the
        # description is usually ready; if not, the A2 base is spoken.
        if llm is not None:
            self._start_vision()

    # --- M2.5 / M7 vision ------------------------------------------------- #
    def _start_vision(self) -> None:
        """Kick off the load-time vision precompute (M2.5). Same path as the M7
        re-generate button (:meth:`regenerate_vision`)."""
        self._run_vision()

    def _run_vision(self) -> None:
        """Enhance each scheduled explanation with a vision description, in a
        background thread, so the slow LLM call never blocks the first cue.

        The thread links each figure/table to its media block (pixels / grid),
        runs the vision precompute, and caches the result on the shared
        :class:`ExplainItem`s. The main loop reads ``item.text`` at fire time, so
        an item is spoken with whatever is ready — the A2 base, or the vision
        description once the thread has filled it in. A failure is swallowed (the
        read continues on the base).

        M7: the run is lifecycle-tracked (``_vision_state``: running → done /
        unavailable) and hands its final status to ``_vision_notify`` (the
        stream's push hook) when it finishes, so the viewer's re-generate button
        updates without a reload.
        """
        import threading

        from ..llm.explainer import Explainer, link_media

        media = link_media(self.doc.blocks)
        explainer = Explainer(self.llm, self.config)
        self._vision_state = "running"
        self._vision_filled = 0

        def _run() -> None:
            filled = 0
            try:
                filled = explainer.precompute(self.explain_schedule, media, doc=self.doc)
            except Exception:  # a vision failure must never take down the read
                log.exception("vision precompute failed")
            finally:
                self._vision_filled = filled
                # Green only while the client is still reachable; a server that
                # went down mid-run keeps the button red (a click re-probes it).
                self._vision_state = ("done" if self._client_available()
                                      else "unavailable")
                self._notify_vision()

        self._vision_thread = threading.Thread(
            target=_run, name="vision-precompute", daemon=True,
        )
        self._vision_thread.start()

    def _client_available(self) -> bool:
        """Best-effort reachability of the shared vision client (never raises —
        a failed probe counts as "not available")."""
        try:
            return bool(self.llm is not None and self.llm.available)
        except Exception:  # pragma: no cover - defensive  # noqa: BLE001
            return False

    def _notify_vision(self) -> None:
        """Hand the final precompute status to the stream's push hook (M7). Runs
        on the *worker* thread; the hook marshals it to the event loop itself. A
        hook failure must never affect the read."""
        if self._vision_notify is None:
            return
        try:
            self._vision_notify(self.vision_status())
        except Exception:  # pragma: no cover - the push is cosmetic
            log.exception("vision status notify failed")

    def vision_status(self) -> dict:
        """The M7 vision-explanation lifecycle for the re-generate button:
        ``state`` (unavailable / running / done), how many scheduled
        explanations got a description (``filled``), and how many there are
        (``total``)."""
        return {
            "state": self._vision_state,
            "filled": self._vision_filled,
            "total": self._vision_total,
        }

    def regenerate_vision(self) -> dict:
        """Re-run the vision precompute for the open document (M7: the settings
        bar's re-generate button), with the **currently selected** model
        (``set_model`` updates the shared client, as on a PDF load).

        A run already in flight is **not** retriggered — the current status is
        returned instead — so two VLM batches never conflict. When the client is
        unavailable (the red state), its probe is refreshed first, so starting
        Ollama and clicking turns the button green."""
        if self._vision_state == "running":
            return self.vision_status()
        if self.llm is None:
            return self.vision_status()  # no vision client at all — stay red
        refresh = getattr(self.llm, "refresh", None)
        if callable(refresh):
            try:
                refresh()  # re-probe: a red button may be a server just started
            except Exception:  # pragma: no cover - a read-only client  # noqa: BLE001, S110
                pass
        self._run_vision()
        return self.vision_status()

    # --- introspection --------------------------------------------------- #
    @property
    def done(self) -> bool:
        return self.pos >= self.n

    def status(self) -> dict:
        sec = self.section_at(self.pos)
        return {
            "state": self.state,
            "pos": self.pos,
            "n": self.n,
            "engine": self.tts.name if self.tts else None,
            "voice": self._voice,
            "llm_model": self.config.llm_model if self.config else None,
            "ollama_host": self.config.ollama_host if self.config else None,
            "local_only": self.config.local_only if self.config else True,
            "current_page": self.cues[self.pos].page if 0 <= self.pos < self.n else None,
            "section": sec.to_dict() if sec else None,
            # M7: the vision-explanation lifecycle (the re-generate button's
            # status) rides along on every `state` frame, so a reconnect resyncs.
            "vision_explain": self.vision_status(),
            # M8: the TTS engine preference + the Qwen3-TTS settings (defaults
            # resolved) ride along too, so a reconnect resyncs the viewer's
            # engine / speaker / instruct controls.
            **self._qwen_status(),
        }

    def _qwen_status(self) -> dict:
        """The effective Qwen3-TTS settings (M8): the config-backed choices
        with the engine defaults resolved, for the viewer's Qwen controls."""
        from ..voice.qwen_engine import (
            DEFAULT_QWEN_INSTRUCT,
            DEFAULT_QWEN_MODEL,
            DEFAULT_QWEN_SPEAKER,
        )

        cfg = self.config
        instruct = getattr(cfg, "qwen_instruct", None) if cfg else None
        return {
            "tts_engine": (getattr(cfg, "tts_engine", None) if cfg else None) or "piper",
            "qwen_model": (getattr(cfg, "qwen_model", None) if cfg else None) or DEFAULT_QWEN_MODEL,
            "qwen_speaker": (getattr(cfg, "qwen_speaker", None) if cfg else None) or DEFAULT_QWEN_SPEAKER,
            # An explicit "" is kept as "speak without an instruction".
            "qwen_instruct": instruct if instruct is not None else DEFAULT_QWEN_INSTRUCT,
        }

    # --- section navigation (M1.5 checkpoint 2) -------------------------- #
    def section_at(self, pos: int) -> Section | None:
        """The section whose cue range contains ``pos`` (last one started at or
        before ``pos``). ``None`` if there are no sections."""
        cur: Section | None = None
        for sec in self.sections:
            if sec.cue_start < 0:
                continue
            if sec.cue_start <= pos:
                cur = sec
            else:
                break
        return cur

    def next_section_start(self, pos: int) -> int:
        """Cue-index of the section *after* the one at ``pos`` (a forward jump).
        Returns ``pos`` (no-op) if we are already at the last section."""
        cur = self.section_at(pos)
        cur_idx = cur.index if cur else -1
        for sec in self.sections:
            if sec.index > cur_idx and sec.cue_start >= 0:
                return sec.cue_start
        return pos

    def prev_section_start(self, pos: int) -> int:
        """Cue-index to roll back to: the *start of the current section* if we are
        past it (re-hear the section), else the *previous* section's start."""
        cur = self.section_at(pos)
        if cur is None:
            return 0
        if pos > cur.cue_start:
            return cur.cue_start
        cur_idx = cur.index
        prev: Section | None = None
        for sec in self.sections:
            if sec.index < cur_idx:
                prev = sec
            else:
                break
        return prev.cue_start if prev else 0

    def prev_section_skip_start(self, pos: int) -> int:
        """Cue-index to *skip back* to: the start of the section *before* the one
        containing ``pos`` — i.e. skip the whole current section. Unlike
        :meth:`prev_section_start` (which, mid-section, returns the current
        section's *start* so you can re-hear it), this always lands on the
        *previous* section's start, so a double-click jumps back a full section.
        Clamps to 0 when there is no previous section."""
        cur = self.section_at(pos)
        if cur is None:
            return 0
        prev: Section | None = None
        for sec in self.sections:
            if sec.index < cur.index:
                prev = sec
            else:
                break
        return prev.cue_start if (prev and prev.cue_start >= 0) else 0

    def _jump_to(self, target: int) -> int:
        """Set the playhead to ``target`` and flag the section name to be spoken
        on the next cue (the rollback / skip lead-in)."""
        target = max(0, min(target, self.n))
        self.pos = target
        sec = self.section_at(target)
        self._announce_next = bool(sec and sec.cue_start == target and sec.announce_label)
        return self.pos

    def next_section(self) -> int:
        """Skip forward to the start of the next section (announces its name)."""
        return self._jump_to(self.next_section_start(self.pos))

    def prev_section(self) -> int:
        """Roll back to the start of the current / previous section."""
        return self._jump_to(self.prev_section_start(self.pos))

    def prev_section_skip(self) -> int:
        """Skip back a *whole* section: land at the start of the section *before*
        the current one (a double-click on ⏮).

        Unlike :meth:`prev_section` — which, mid-section, re-hears the current
        section's *start* — this skips the section you are in and lands on the
        *previous* section's start. A section name is announced if we land on a
        section start (``_jump_to`` handles that)."""
        return self._jump_to(self.prev_section_skip_start(self.pos))

    def next_cue(self) -> int:
        """Skip forward exactly one cue (a ~paragraph).

        The fine complement to :meth:`next_section`: instead of snapping to a
        section boundary, it advances the playhead by a single cue and announces
        a section name only if the new position happens to land on a section
        start (``_jump_to`` already handles that).
        """
        return self._jump_to(self.pos + 1)

    def prev_cue(self) -> int:
        """Roll back exactly one cue (a ~paragraph).

        Unlike :meth:`prev_section` (which, mid-section, snaps to the current
        section's *start*), this always moves back by a single cue, so from the
        start of a cue it re-hears the previous paragraph rather than jumping to
        the section start. A section name is announced if we land on a section
        start.
        """
        return self._jump_to(self.pos - 1)

    # --- live settings (M4) --------------------------------------------- #
    def set_voice(self, voice: str | None) -> str | None:
        self._voice = voice
        return voice

    def set_model(self, model: str | None) -> str | None:
        """Switch the vision/LLM model live. Updates the shared client (so the
        badge + next document load use it) and records it on the config (so
        "Save" persists it). Vision for the *current* document is already
        pre-computed in the background, so the new model fully takes effect on the
        next document load / re-read."""
        if model and self.llm is not None and hasattr(self.llm, "model"):
            try:
                self.llm.model = model
            except Exception:  # pragma: no cover - a read-only model property  # noqa: BLE001, S110
                pass
        if self.config is not None:
            self.config.llm_model = model
        return model

    def set_local_only(self, local_only: bool) -> bool:
        """Toggle the local-only (no cloud egress) setting live. Persists via
        "Save"; has no effect on a read that is already local-only by default."""
        if self.config is not None:
            self.config.local_only = bool(local_only)
        return bool(local_only)

    def set_ollama_host(self, host: str | None) -> str | None:
        """Point the shared vision client at a different Ollama server, live
        (M4: the viewer's host picker / "Refresh models" button). Updates the shared
        client's host (so the next probe / document load reaches the new server) and
        records it on the config (so "Save" persists it). ``None`` / empty reverts to
        the ``OLLAMA_HOST`` env var / default. Vision for the *open* document is
        pre-computed in the background, so the new host fully applies on the next load
        / re-read; the caller re-probes so the model picker refreshes now."""
        if self.llm is not None:
            try:
                self.llm.set_host(host or None)
            except Exception:  # pragma: no cover - a read-only / foreign client  # noqa: BLE001, S110
                pass
        if self.config is not None:
            self.config.ollama_host = host or None
        return host or None

    # --- controls -------------------------------------------------------- #
    def pause(self) -> None:
        if self.state == "playing":
            self.state = "paused"

    def resume(self) -> None:
        if self.state in ("paused", "idle", "stopped"):
            self.state = "playing"

    def stop(self) -> None:
        self.state = "stopped"
        self.pos = 0
        self._last = None

    def skip(self) -> int:
        """Advance past the current cue; returns the new position."""
        self.pos = min(self.pos + 1, self.n)
        return self.pos

    # --- production ------------------------------------------------------ #
    def _event_for(self, cue: Cue, spoken: str | None = None) -> ReadingEvent:
        return ReadingEvent(
            type=ReadingEventType.TEXT,
            text=spoken if spoken is not None else cue.text,
            block_id=cue.block_id,
            page=cue.page,
            meta=cue.meta,
        )

    async def _synthesize(self, text: str) -> bytes | None:
        """Synthesize ``text`` with the current voice. Returns the WAV
        bytes, or ``None`` when there is no TTS or synthesis failed — the caller
        decides whether a failure becomes a NOTICE. On failure the *real* cause
        is kept on :attr:`_tts_last_error` (v0.4.3) so the NOTICE can name it
        instead of a bare "voice unavailable"."""
        if self.tts is None:
            return None
        try:
            audio = await self.tts.synthesize(text, self._voice)
        except TtsUnavailable as exc:
            self._tts_last_error = str(exc)
            log.warning("TTS unavailable: %s", exc)
            return None
        except Exception as exc:  # pragma: no cover - defensive
            self._tts_last_error = f"{type(exc).__name__}: {exc}"
            log.exception("TTS error")
            return None
        self._tts_last_error = None
        return audio

    def _build_media(self) -> dict:
        """Map each figure/table **target** to the block that holds its pixels
        (a FIGURE's cropped image) or cells (a TABLE's grid) — the media the
        viewer renders below the spoken text while the explanation plays (M5 C6).

        Reuses the M2.5 ``link_media`` pairing (each media block with the nearest
        same-page caption's target). It is a pure block scan with **no** LLM call,
        so it runs for *every* read (vision on or off) and is safe to fail: a
        media error must never take down the spoken read, so we degrade to ``{}``."""
        try:
            from ..llm.explainer import link_media

            return link_media(self.doc.blocks)
        except Exception:  # pragma: no cover - media is cosmetic; never abort the read
            log.exception("could not link figure/table media")
            return {}

    def _media_for(self, item: ExplainItem):
        """The media the viewer shows below the text for ``item``'s explanation:

          * a **figure** → its cropped image, as a base64 data URI so the whole
            "cut" travels in the event frame (no separate fetch, no state to keep
            in sync on unload — fine for a local, offline app);
          * a **table** → its cell grid, which the viewer renders as a markdown
            table (a "markdown version of the table").

        ``None`` when the target has no linked media block (e.g. its caption sits
        on another page, so ``link_media`` did not pair it), in which case the
        spoken base plays with no visual.
        """
        block = self.media_by_target.get(item.target)
        if block is None:
            return None
        if item.kind is BlockKind.TABLE:
            grid = block.table_grid
            if not grid:
                return None
            return {"kind": "table", "caption": item.caption or "", "grid": grid}
        # A figure: its cropped image, if any (a vector-only figure may carry none).
        image = block.image
        if not image:
            return None
        import base64

        data_uri = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
        return {"kind": "figure", "caption": item.caption or "", "image": data_uri}

    def _explain_meta(self, item: ExplainItem, phase: str) -> dict:
        """The event meta for an explanation unit (a body chunk or a start marker).

        Carries the figure/table's target / page / bbox for the follow-along
        highlight, plus ``phase`` ("start" / "body" / "end") so the viewer can
        style it. M5 C6 also attaches the ``media`` (the "cut sent to the VLM" — a
        figure's cropped image or a table's cell grid) so the viewer can render it
        below the spoken text while the explanation plays. There is **no**
        ``index`` on purpose: an explanation is a pending follow-on, not a cue, so
        the cue counter is never advanced by it."""
        meta = dict(item.meta)
        meta["phase"] = phase
        media = self._media_for(item)
        if media is not None:
            meta["media"] = media
        return meta

    def _queue_explanation_group(self, items: list[ExplainItem], *,
                                more_text_after: bool) -> None:
        """Enqueue an explanation *group* (the figures/tables one cue references)
        as a spoken sequence: an opening marker, then each item's body (split into
        TTS-sized cues *at fire time*), then — only when prose actually follows —
        a closing marker. Markers are skipped when ``explain_markers`` is off.

        A group shares *one* opening and *one* closing marker rather than one pair
        per item, because an interleaved two-column cue can reference several
        figures/tables at once. The end marker is a pure transition (no target /
        page / bbox), so the next *text* cue owns the view once we return."""
        if self.explain_markers:
            self._pending_explain.append(
                _Speak(start_marker_text(items), self._explain_meta(items[0], "start")))
        for item in items:
            self._pending_explain.append(item)
        if self.explain_markers and more_text_after:
            self._pending_explain.append(
                _Speak(end_marker_text(), {"kind": "explain", "phase": "end"}))

    async def emit_next(self) -> tuple[ReadingEvent, bytes | None] | None:
        """Return the next reading unit and its WAV bytes (or ``None``).

        A **pending figure/table explanation** (A7) is emitted *first* — it was
        queued by the cue just spoken, so "…as shown in Fig. 3, the results…" is
        followed by "Figure 3 shows …" before the next prose cue. An explanation
        may span *several* cues (its text is split into TTS-sized chunks) and is
        bracketed by spoken markers ("Now, a closer look at this figure." / "Back
        to the text."), each a pending follow-on that does not advance the cue
        playhead. Otherwise the text cue at ``pos`` is played and any explanation
        scheduled for it is queued to speak next.

        Returns ``None`` only when the reading is finished *and* no explanation
        is pending. On a TTS failure a text cue becomes a NOTICE (graceful degradation); a
        failed explanation is simply skipped (no NOTICE noise).
        """
        # 1) A pending explanation fires first (checked before done, so a
        #    last-cue explanation is never dropped).
        if self._pending_explain:
            unit = self._pending_explain.popleft()
            if isinstance(unit, _Speak):
                # A marker or a body chunk already cut to size: speak verbatim.
                text, meta = unit.text, unit.meta
            else:
                # A figure/table item: split its (possibly vision-enhanced) text
                # *now* so a late vision description is spoken in full, speak the
                # first chunk, and re-queue the rest so each is its own cue / WAV.
                cues = _split_into_chunks(unit.text) or [unit.text]
                meta = self._explain_meta(unit, "body")
                for extra in reversed(cues[1:]):
                    self._pending_explain.appendleft(_Speak(extra, meta))
                text = cues[0]
            event = ReadingEvent(
                type=ReadingEventType.EXPLAIN,
                text=text,
                block_id=None,
                page=meta.get("page"),
                meta=meta,
            )
            audio = await self._synthesize(text)
            self._last = (None, audio, event)
            return event, audio
        # 2) Done.
        if self.pos >= self.n:
            return None
        # 3) Play the next text cue; queue its explanations to speak next.
        cue = self.cues[self.pos]
        self.pos += 1
        # Section lead-in (M1.5): spoken only when we jumped into this cue.
        spoken = cue.text
        if self.announce and self._announce_next and cue.lead_in:
            spoken = _lead_in_spoken(cue.lead_in, cue.text)
        self._announce_next = False
        event = self._event_for(cue, spoken=spoken)
        audio = await self._synthesize(spoken)
        # A TTS failure on a *text* cue is a NOTICE so the reader never stalls
        # silent on it; the cue is advanced past regardless. v0.4.3: the NOTICE
        # names the *real* cause (kept on ``_tts_last_error``) instead of a bare
        # "voice unavailable" — a broken first-use model download was otherwise
        # indistinguishable from "no voice", and the cause only reached the log.
        if self.tts is not None and audio is None:
            reason = (self._tts_last_error or "").strip()
            if reason:
                # v0.4.5: 400 (was 160) — a Windows DLL failure's cause *and*
                # its remedy (the VC++ Redistributable URL) only fit on screen
                # at this length; the log always carried the full string.
                short = reason if len(reason) <= 400 else reason[:397] + "…"
                text = f"skipped (voice unavailable: {short})"
            else:
                text = "skipped (voice unavailable)"
            meta = dict(cue.meta)
            if reason:
                meta["tts_error"] = reason
            # v0.4.4: every message the viewer shows as a colored line gets a
            # log counterpart — the notice text and the *full* cause (the UI
            # string is truncated, so the log is the only complete record).
            log.warning("now-reading notice: %s | cause: %s",
                        text, reason or "(none)")
            event = ReadingEvent(
                type=ReadingEventType.NOTICE,
                text=text,
                block_id=cue.block_id, page=cue.page,
                meta=meta,
            )
        # Queue this cue's explanation group (if any). ``more_text_after`` gates
        # the closing "Back to the text." marker so we never return to prose that
        # isn't there.
        items = self.explain_schedule.get(cue.index, [])
        if items:
            self._queue_explanation_group(items, more_text_after=self.pos < self.n)
        self._last = (cue, audio, event)
        return event, audio

    async def replay(self) -> tuple[ReadingEvent, bytes | None] | None:
        """Re-synthesize and return the most recently spoken unit.

        That unit may be a *cue* or an *explanation* (a pending follow-on, whose
        ``_last`` entry has a ``None`` cue). For an explanation we re-synthesize
        its text from the stored event rather than a cue."""
        if not self._last:
            return None
        cue, _audio, event = self._last
        text = event.text if cue is None else cue.text
        return event, await self._synthesize(text)

    async def run_to_end(self, player) -> int:
        """Headless read to completion (``--auto``). Plays via ``player``.

        Returns the number of *spoken units* — text cues plus any figure/table
        explanation cues and markers. Used by the headless / CI path.
        """
        from ..voice.player import NullPlayer

        spoken = 0
        player = player or NullPlayer()
        # `emit_next` returns a pending explanation even once the text cues are
        # exhausted, so loop until it returns None (nothing left to speak) rather
        # than stopping at `done` — that would drop a last-cue explanation.
        while True:
            result = await self.emit_next()
            if result is None:
                break
            event, audio = result
            if event.type == ReadingEventType.NOTICE:
                log.warning(event.text)
                continue
            if audio:
                try:
                    player.play(audio)
                except Exception:  # pragma: no cover
                    log.exception("player error")
            spoken += 1
        return spoken
