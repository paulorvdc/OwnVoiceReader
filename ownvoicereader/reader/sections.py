"""reader/sections.py — M1.5 checkpoint 2: section-aware navigation.

Detect a flat list of *sections* from a reading document's ordered, *spoken*
blocks, each with the cue-index range it owns, so the reader can:

  * snap skip / rollback to **section / subsection** boundaries instead of an
    arbitrary 200-char cue (A9), and
  * **announce** a section's name ("Section 3, Method") when the reader jumps in,
  * show a **"now reading: <section>"** indicator, and
  * count front matter (title / authors / abstract / …) as its own landmarks.

Detection is purely heuristic (A10) — font prominence, numbering, and known
front-matter / section keywords — so it stays fully offline. An LLM refine is
an opt-in flag for a later milestone, not used here.

The function operates on the *spoken* block list (after page-number / running-
header filtering), so ``block_start`` maps cleanly onto cue indices.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from ..model import Block
from .references import caption_target

# Section "kinds" — the landmarks the reader can navigate to / announce.
# Front matter (identity + abstract) first, then body sections, then back matter.
KIND_TITLE = "title"
KIND_AUTHORS = "authors"
KIND_ABSTRACT = "abstract"
KIND_KEYWORDS = "keywords"
KIND_CCS = "ccs"
KIND_SECTION = "section"
KIND_SUBSECTION = "subsection"
KIND_REFERENCES = "references"
KIND_ACKS = "acknowledgments"

# Kinds we speak a lead-in for when the reader *jumps* into the section. Title /
# authors / keywords / CCS / abstract are NOT announced: they are either the very
# first thing heard (no "you just jumped here" value) or already name themselves
# in their own text ("Abstract. …", "Keywords: …"), so a lead-in would only
# double up.
_ANNOUNCE_KINDS = frozenset(
    {
        KIND_SECTION,
        KIND_SUBSECTION,
        KIND_REFERENCES,
        KIND_ACKS,
    }
)

# A body line's "prominent" font is this multiple of the body font size or larger.
# Used for *un-numbered* headings, whose only signal is typographic weight, so a
# higher floor keeps body-font lines (and body-font list items) out.
_PROMINENT_MULT = 1.12
# A *numbered* heading is accepted at a lower prominence floor: the section number
# is itself the signal, so a heading that is only a hair above the body font
# (ACL ~1.08x, SBC ~1.08x) still counts, while a body-font list item at exactly
# 1.0x does not.
_PROMINENT_MULT_NUMBERED = 1.05
# A heading is short: at most this many words.
_MAX_HEADING_WORDS = 12
# The leading number of a section is capped: a "2024. …" / "2019. …" reference year
# that happens to sit at a block start is not a section.
_MAX_SECTION_NUM = 30

# Numbered subsection: "3.2 Subtitle", "1.1.4 Deep" (a dot *or* a space after the
# number).
_SUB_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)*)[.\s]+(\S.*)?$")
# Top-level numbered section: "1 Introduction" or "1. Introduction" — a *space or
# dot* after the number, then a Capitalized word. A body sentence "10
# experiments…" has a lowercase word after the number, so it is not a heading.
_SECTION_RE = re.compile(r"^(\d+)[.\s]+([A-Z]\S.*)$")
# "Appendix A …"
_APPENDIX_RE = re.compile(r"^(appendix\s+[A-Z]\.?\s+\S.*)$")
# A *numbered* heading label: "1 …", "3.2 …", "Appendix A …". Used to mark the
# start of the body (after the first numbered heading, an un-numbered prominent
# block may be a section; before it, a prominent page-0 block is more likely an
# author name in a 2-column layout than a heading).
_NUMBERED_RE = re.compile(r"^(?:\d+(?:\.\d+)*|appendix\s+[A-Z])\b", re.IGNORECASE)


def _is_numbered_label(label: str) -> bool:
    """True if ``label`` is a numbered section/subsection (``"1 …"``, ``"3.2 …"``,
    ``"Appendix A …"``) — the shape that unambiguously marks the body."""
    return bool(_NUMBERED_RE.match(label.strip()))


# --- Label guards (kill decorative / URL / year false positives) ------------- #
# A heading label must *read* like a heading: contain a letter (so a decorative
# "123" token a page can repeat is not a heading) and carry no URL (so a "3
# http://dblp.org/…" footnote is not). Applied before any shape match.
_HAS_LETTER = re.compile(r"[A-Za-z]")
_URL_RE = re.compile(r"http|://|https")


def _leading_section_num(num: str) -> int:
    """The leading integer of a section number ("3.1" -> 3, "10" -> 10,
    "2024" -> 2024), used to reject reference years like "2024. …"."""
    m = re.match(r"\d+", num.strip())
    return int(m.group(0)) if m else 0


def _label_ok(text: str) -> bool:
    """True if ``text`` reads like a heading label. Applied before any shape
    match, so the guards reject false positives on *every* path:

      * must contain a letter — a decorative "123" token a page can repeat is not
        a heading;
      * must carry no URL — a "3 http://dblp.org/…" footnote is not a heading;
      * a leading number beyond the sensible section range (a reference year,
        "2024. …") is not a heading — this also covers the *un-numbered* path,
        where a bold short "2024. A survey…" block would otherwise be accepted.
    """
    t = text.strip()
    if not _HAS_LETTER.search(t):
        return False
    if _URL_RE.search(t):
        return False
    if _leading_section_num(t) > _MAX_SECTION_NUM:
        return False
    return True


# --------------------------------------------------------------------------- #
# Front/back-matter landmarks by *heading shape* (M1.6)
#
# "Abstract", "Keywords", "CCS Concepts", "References", "Acknowledgments" are
# recognized as section openers only when they *open the block as a heading* —
# they sit at the very start, are followed by a separator (a space, ``.`` /
# ``:`` / an em-/en-dash, or the end of the block) and then a Capitalized word or
# the end. A lowercase continuation ("Abstract of not all…", "references citation
# contexts…") is a *table cell or a body sentence*, not a heading, so it must not
# open a section. The keyword match is case-insensitive; the continuation check is
# on the *original* text so "Abstract—Events" / "REFERENCES In general" count while
# "Abstract of not all" does not.
#
# The check is deliberately font-cue-free, so it also holds on OCR'd scans whose
# lines carry no font metadata.
# --------------------------------------------------------------------------- #
# One regex per landmark keyword, anchored at the start of the (lower-cased) text.
_KIND_RX = {
    "abstract": re.compile(r"^abstracts?"),
    "keywords": re.compile(r"^keywords?"),
    "ccs": re.compile(r"^ccs"),
    "references": re.compile(r"^(?:references?|bibliography)"),
    "acknowledgments": re.compile(r"^acknowledgments?"),
}
# A separator that, right after the keyword, marks a *labeled* heading
# ("Keywords: a, b", "Abstract: this"): space, the common terminators, and the
# em-/en-dashes a title-case caption uses.
_HEADING_SEP = " .:\t\u2014\u2013-"


def _front_back_opener(text: str) -> Optional[str]:
    """Return the front/back-matter *kind* if ``text`` opens a block as such a
    heading, else ``None``. See the note above: the keyword must sit at the start
    and be followed by a separator and a Capitalized word or the end — a lowercase
    continuation (a table cell / a body sentence) is *not* a heading."""
    t = text.strip()
    low = t.lower()
    for kind, rx in _KIND_RX.items():
        m = rx.match(low)
        if not m:
            continue
        rest = t[m.end():].lstrip()  # strip leading whitespace after the keyword
        if not rest:
            return kind  # a bare "Abstract" / "References" / "Keywords"
        first = rest[0]
        if first in _HEADING_SEP:
            return kind  # "Keywords: …", "Abstract: …", "Abstract—…": a labeled heading
        # A bare letter continuation: a Capital opens the next heading word
        # ("Abstract—Events" — the dash was already stripped by lstrip's not
        # applying to letters, so a Capital here means a real next word); a
        # lowercase letter is a cell/sentence continuation ("Abstract of…").
        if first.isalpha():
            return kind if first.isupper() else None
        return kind  # a non-letter, non-separator (e.g. a digit) still reads as a heading
    return None


def _is_caption_or_cell(block: Block, text: str) -> bool:
    """True if ``block`` is a figure/table *caption* or a *grid cell* — neither
    opens a section. A grid cell is joined with `` | `` by the table extractor;
    a caption opens with a "Figure N" / "Table N" label (see
    :func:`ownvoicereader.reader.references.caption_target`)."""
    if " | " in text:
        return True
    try:
        return caption_target(block) is not None
    except Exception:  # pragma: no cover - a malformed caption must never abort
        return False
# Known un-numbered section names (start-of-line).
_NAMED_SECTIONS = (
    "introduction",
    "conclusion",
    "related work",
    "related works",
    "background",
    "discussion",
    "evaluation",
    "experiments",
    "results",
    "method",
    "methods",
    "overview",
    "abstract",
)


@dataclass
class Section:
    """One navigable landmark: a title, front-matter block, or section/subsection.

    ``block_start`` is the index of the section's first block *within the spoken
    block list*; ``cue_start`` / ``cue_end`` (one-past) are filled in by
    :func:`build_cues` once the blocks are split into cues, so the navigation
    can jump the playhead to ``cue_start``.
    """

    index: int
    kind: str
    label: str  # short label for "now reading" (e.g. "1 Introduction")
    block_start: int
    cue_start: int = -1  # filled by build_cues
    cue_end: int = -1  # one past the last cue of the section
    announce_label: str = ""  # spoken lead-in when jumping in ("" = don't announce)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "kind": self.kind,
            "label": self.label,
            "cue_start": self.cue_start,
            "cue_end": self.cue_end,
            "announce": bool(self.announce_label),
        }


def _body_font_size(blocks: list[Block]) -> float:
    """Estimate the dominant *body* font size: the size carrying the most text.

    A robust estimate (char-weighted mode) that ignores a few large heading lines
    and lets a heading's prominence be measured *relative* to the body.
    """
    tally: dict[float, int] = {}
    for b in blocks:
        if b.font_size > 0:
            tally[round(b.font_size, 1)] = tally.get(round(b.font_size, 1), 0) + len(
                b.text
            )
    if not tally:
        return 0.0
    # The body is the size with the most characters.
    return max(tally, key=lambda s: tally[s])


def _heading_kind(block: Block, text: str, body_fs: float,
                  allow_prominent: bool = True) -> Optional[tuple[str, str]]:
    """Classify a *body* block as a section/subsection heading, or ``None``.

    Returns ``(kind, label)`` for a heading, else ``None`` (the block is ordinary
    body prose that belongs to the current section).

    A *body* heading must stand out. A **numbered** heading (a section number is
    the signal) is accepted when **bold or at the lower numbered prominence
    floor** (~1.05x body), so a heading only a hair above the body still counts
    (ACL/SBC ~1.08x) but a body-font list item at exactly 1.0x does not. An
    **un-numbered** heading must be **bold or prominent** at the higher 1.12x
    floor (its only signal is typographic weight), so a body-sized "2 Méroué et
    al." running header does NOT count. A label must also *read* like a heading
    (a letter, no URL — kills a decorative "123" token and a footnote URL).
    Front-matter / back-matter landmarks (Abstract / Keywords / CCS / References /
    Acknowledgments) are recognized by keyword alone, since they are unambiguous.

    ``allow_prominent`` gates the *prominent-but-unnumbered* rule: in the front
    matter (page 0, before the abstract) author names are set in a larger face and
    would otherwise be mistaken for sections, so the prominent rule is disabled
    there and only the unambiguous numbered / keyword rules apply.
    """
    low = text.lower().strip()
    words = len(text.split())
    # Two prominence tiers. The higher 1.12x floor (``standout``) is for
    # *un-numbered* headings, whose only signal is typographic weight, so a
    # body-font line (and a body-font list item at exactly 1.0x) stays out. A
    # *numbered* heading is accepted at the lower numbered floor: the section
    # number is itself the signal, so a heading only a hair above the body
    # (ACL/SBC ~1.08x) counts without admitting a body-font list item.
    prominent = body_fs > 0 and block.font_size >= body_fs * _PROMINENT_MULT
    numbered_prominent = (body_fs > 0
                          and block.font_size >= body_fs * _PROMINENT_MULT_NUMBERED)
    standout = block.is_bold or prominent
    numbered_stands_out = block.is_bold or numbered_prominent

    # A heading label must read like a heading (a letter, no URL) — kills a
    # decorative "123" token and a "3 http://dblp.org/…" footnote before any
    # shape match.
    if not _label_ok(text):
        return None

    # Back-matter / front-matter landmarks by *heading shape* (M1.6): so a body
    # sentence "references citation contexts…" is not mistaken for the References
    # heading. The full position + singleton handling lives in
    # :func:`detect_sections`; here we only decide "is this a references /
    # acknowledgments heading shape" — which also keeps ``is_heading`` /
    # ``_is_running_header`` shape-aware.
    opener = _front_back_opener(text)
    if opener == "acknowledgments":
        return KIND_ACKS, "Acknowledgments"
    if opener == "references":
        return KIND_REFERENCES, "References"

    # Numbered subsection "3.2 Subtitle" / top-level "1 Introduction" / "Appendix A".
    # A *numbered* shape needs the lower numbered floor (the number is the signal);
    # it still rejects a body-font list item at exactly 1.0x. The appendix label is
    # un-numbered (a letter, not a digit), so it keeps the higher ``standout`` floor.
    m = _SUB_RE.match(text)
    if m and words <= _MAX_HEADING_WORDS and numbered_stands_out:
        return KIND_SUBSECTION, text
    if _APPENDIX_RE.match(text) and words <= _MAX_HEADING_WORDS and standout:
        return KIND_SECTION, text
    m = _SECTION_RE.match(text)
    if m and words <= _MAX_HEADING_WORDS and numbered_stands_out:
        return KIND_SECTION, text

    # A prominent or bold *short* block that isn't front matter: an *un-numbered*
    # section name set in a larger/bold face (e.g. "Introduction", "Related
    # Work"). Only outside the front matter, so author names (a larger face on
    # page 0) are not flagged as sections.
    if (
        allow_prominent
        and words <= 10
        and standout
        and not low.startswith(("abstract", "keywords", "ccs", "author"))
    ):
        return KIND_SECTION, text

    return None


def _announce_text(kind: str, label: str) -> str:
    """A spoken lead-in for a section, e.g. "Section 3, Method" / "References"."""
    if kind not in _ANNOUNCE_KINDS:
        return ""
    if kind in (KIND_SECTION, KIND_SUBSECTION):
        m = re.match(r"^(\d+(?:\.\d+)*)\s*(.*)$", label.strip())
        if m:
            num, rest = m.group(1), m.group(2).strip()
            return "Section " + num + ((", " + rest) if rest else "")
        # Un-numbered section (e.g. "Introduction"): just its name.
        return label
    return label  # "References", "Acknowledgments"


def is_heading(block: Block, text: str, body_fs: float) -> bool:
    """True if ``block`` (a *body* block) looks like a section/subsection heading
    — used to keep a genuine heading that happens to sit at the top of a later
    page from being mistaken for a running header."""
    return _heading_kind(block, text, body_fs) is not None


def detect_sections(blocks: list[Block]) -> list[Section]:
    """Detect the ordered sections over a *spoken* block list.

    Returns the section list; each section's ``cue_start`` / ``cue_end`` are left
    at -1 for :func:`build_cues` to fill. Detection order:

      1. The first spoken block is the **title**.
      2. A block that *opens as a* front-matter/back-matter heading — "Abstract",
         "Keywords", "CCS Concepts", "References", "Acknowledgments" (by shape, not
         mere prefix, so a table cell "Abstract of…" or a body sentence "references
         citation contexts…" does not match; each is a singleton in its canonical
         region: front matter / back matter) — is its own section.
      3. Page-0 blocks before the abstract (names, affiliations, e-mails) form the
         **authors** section.
      4. Everything else starts a new **section/subsection** only when it looks
         like a heading (font / numbering / keyword); otherwise it joins the
         current section.
    """
    if not blocks:
        return []

    body_fs = _body_font_size(blocks)
    n = len(blocks)
    half = n / 2.0
    sections: list[Section] = []
    seen_abstract = False
    seen_numbered_section = False
    refs = False  # the References landmark has opened: back matter begins
    authors_started = False
    # Front/back-matter kinds that have already opened — they are singletons, so a
    # later echo (a "References:" table header, a duplicate "Abstract") is body
    # prose, not a new section.
    taken: set[str] = set()

    def new_section(i: int, kind: str, label: str) -> None:
        sec = Section(
            index=len(sections),
            kind=kind,
            label=label,
            block_start=i,
            announce_label=_announce_text(kind, label),
        )
        sections.append(sec)

    for i, block in enumerate(blocks):
        text = block.text.strip()

        if i == 0:
            # The first spoken block is the title (largest font, top of p0).
            new_section(i, KIND_TITLE, text)
            continue

        # A figure/table caption or a grid cell never opens a section.
        if _is_caption_or_cell(block, text):
            continue

        # Front/back-matter landmark, recognized by *heading shape* + canonical
        # position + singleton, so a table cell ("Abstract of not all…") or a body
        # sentence ("references citation contexts…") does NOT open a section. The
        # keyword opens the block as a heading: it sits at the start, is followed
        # by a separator and a Capitalized word or the end (see
        # :func:`_front_back_opener`).
        opener = _front_back_opener(text)
        if opener is not None:
            # ``abstract`` lives in the front matter (first half, or page 0);
            # ``references`` in the back matter (second half). ``keywords`` / ``ccs``
            # / ``acknowledgments`` have no region but are still singletons.
            if opener == "abstract" and "abstract" not in taken and (i < half or block.page == 0):
                new_section(i, KIND_ABSTRACT, "Abstract")
                seen_abstract = True
                taken.add("abstract")
                continue
            if opener == "keywords" and "keywords" not in taken:
                new_section(i, KIND_KEYWORDS, "Keywords")
                taken.add("keywords")
                continue
            if opener == "ccs" and "ccs" not in taken:
                new_section(i, KIND_CCS, "CCS Concepts")
                taken.add("ccs")
                continue
            if opener == "references" and "references" not in taken and i >= half:
                new_section(i, KIND_REFERENCES, "References")
                taken.add("references")
                refs = True
                continue
            if opener == "acknowledgments" and "acknowledgments" not in taken:
                new_section(i, KIND_ACKS, "Acknowledgments")
                taken.add("acknowledgments")
                continue
            # The shape matched but a guard rejected it (a wrong-region echo or a
            # duplicate): it is body prose, so skip it here rather than let the
            # body-heading path below re-accept it.
            continue

        # A *body* heading ends the front matter (and starts a body section) even
        # on page 0 — so a numbered "1 Introduction" is not swallowed into the
        # authors/front-matter region. Checked before the authors branch below.
        #
        # The *prominent-but-un-numbered* rule is gated to *after the body
        # begins*: a larger-face page-0 block before the first numbered heading is
        # far more likely an author name (a 2-column layout reads the right-column
        # authors after the abstract) than a section. Once the body has started, a
        # prominent block may be a heading. A *numbered* heading is still caught
        # here, since that shape is unambiguous even in the front matter.
        allow_prominent = block.page > 0 or seen_numbered_section
        hb = _heading_kind(block, text, body_fs, allow_prominent=allow_prominent)
        if hb is not None:
            kind, label = hb
            # Region guard (back matter): after the References landmark an
            # *un-numbered* section must stand out by *size*, not merely by bold —
            # a bold body-font reference-entry fragment otherwise masquerades as a
            # section (the 2-col-springer "analysis and publication…" /
            # "Appl. Ling. 25(1)…" fragments, all ~8.5pt bold). Numbered / appendix
            # headings and size-prominent headings (a later "APPENDICES A …", ~1.2x
            # body) still pass, so a genuine post-References appendix is kept.
            if (refs and kind in (KIND_SECTION, KIND_SUBSECTION)
                    and not _is_numbered_label(label)
                    and not (body_fs > 0 and block.font_size >= body_fs * _PROMINENT_MULT)):
                continue
            new_section(i, kind, label)
            if kind in (KIND_SECTION, KIND_SUBSECTION) and _is_numbered_label(label):
                seen_numbered_section = True
            continue

        # Authors + affiliations: page-0 blocks before the abstract (names,
        # institutions, e-mails). A heading was ruled out above.
        if not seen_abstract and block.page == 0:
            if not authors_started:
                new_section(i, KIND_AUTHORS, "Authors & institutions")
                authors_started = True
            continue  # remaining front-matter lines join the authors section

        # Otherwise it's ordinary body prose that joins the current section.

    # Fill cue_end for each section (the next section's block_start, or the end).
    # cue_start / cue_end are left at -1 for the orchestrator's _build to fill
    # once blocks are split into cues (a section's cue range is the next
    # section's cue_start .. end). detect_sections only establishes block_start.
    return sections


def section_for_block(sections: list[Section], block_index: int) -> Optional[Section]:
    """Return the section that owns ``block_index`` (the last whose range contains
    it). ``None`` for blocks that precede the first section (shouldn't happen)."""
    chosen = None
    for sec in sections:
        if sec.block_start <= block_index:
            chosen = sec
        else:
            break
    return chosen
