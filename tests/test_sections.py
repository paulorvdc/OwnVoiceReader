"""Tests for M1.5 checkpoint 2 — section-aware navigation (hermetic).

These pin the section-detection + navigation logic that the "skip to next
section" / "roll back to section" controls depend on:

  * front matter (title / authors / abstract / keywords) is detected as its own
    landmarks and read in order;
  * a *variant* author running header on a later page is dropped by role+position
    (not just by exact-string dedup) and never becomes a section;
  * numbered / un-numbered headings become sections, but a body-sized running
    header ("2 Meroue et al.") does not, and author names in the front matter do
    not (the ``allow_prominent`` gate);
  * ``next_section`` / ``prev_section`` move the playhead to section starts by
    cue index and flag the spoken lead-in.

The geometry is fed as synthetic :class:`Line` / :class:`Block` objects so it is
deterministic and needs no network, sample, or TTS engine.
"""

from __future__ import annotations

import asyncio

from ownvoicereader.ingest.reading_order import order_lines, _pair_join, _MARKER_RE
from ownvoicereader.ingest.text_extractor import Line
from ownvoicereader.model import Block, BBox, ReadingDocument
from ownvoicereader.reader.orchestrator import (
    _build,
    build_cues,
    Orchestrator,
)
from ownvoicereader.reader.sections import (
    detect_sections,
    is_heading,
    _body_font_size,
    _heading_kind,
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def L(page, text, x0, y0, x1=None, y1=None, fs=11.0):
    x1 = x1 if x1 is not None else x0 + 200
    y1 = y1 if y1 is not None else y0 + fs
    return Line(page=page, text=text, x0=x0, y0=y0, x1=x1, y1=y1, font_size=fs)


def B(text, page, x0, y0, x1=None, y1=None, fs=9.0, bold=False):
    """A synthetic body block at a fixed geometry (for section detection)."""
    x1 = x1 if x1 is not None else x0 + 500
    y1 = y1 if y1 is not None else y0 + fs
    return Block.text_block(text, page, BBox(x0, y0, x1, y1),
                            font_size=fs, is_bold=bold)


def _doc_with(blocks):
    d = ReadingDocument()
    d.blocks = blocks
    d.page_count = max((b.page for b in blocks), default=0) + 1
    return d


# A small, fully-known document: front matter + three numbered sections + refs.
def _sectioned_doc():
    blocks = [
        B("The Great Paper Title", 0, 50, 60, fs=17),
        B("Jane A. Author", 0, 50, 110, fs=11),
        B("University of Nowhere, Someplace", 0, 50, 124, fs=9),
        B("Abstract. This paper does a thing and shows it works well on data.", 0, 50, 160),
        B("1 Introduction", 0, 50, 200, fs=11, bold=True),
        B("Introduction body sentence one here for the reader to hear and follow.", 0, 50, 216),
        B("Introduction body sentence two continues the thought stated above it.", 0, 50, 230),
        B("2 Method", 1, 50, 100, fs=11, bold=True),
        B("Method body sentence describing the approach in detail here now.", 1, 50, 116),
        B("3 Results", 1, 50, 140, fs=11, bold=True),
        B("Results body sentence reporting the numbers we measured in here.", 1, 50, 156),
        B("References", 2, 50, 100, fs=11, bold=True),
        B("Some reference one here with an author and a year and a title in it.", 2, 50, 116),
    ]
    return _doc_with(blocks)


# --------------------------------------------------------------------------- #
# Detection: front matter + numbered sections + back matter
# --------------------------------------------------------------------------- #
def test_detect_sections_front_matter_and_body():
    cues, sections = _build(_sectioned_doc())
    kinds = [s.kind for s in sections]
    # Front matter first, in order, then the body sections, then back matter.
    assert kinds[0] == "title"
    assert kinds[1] == "authors"
    assert "abstract" in kinds
    assert "references" in kinds
    # The author name did NOT spawn its own section (the front-matter gate).
    labels = [s.label for s in sections]
    assert "Jane A. Author" not in labels
    # The numbered sections are detected with their labels.
    by_label = {s.label: s for s in sections}
    for label in ("1 Introduction", "2 Method", "3 Results"):
        assert label in by_label, labels
    # Each section's cue range is contiguous and ordered.
    for a, b in zip(sections, sections[1:]):
        assert a.cue_start < b.cue_start, (a.label, b.label, a.cue_start, b.cue_start)
        assert a.cue_end <= b.cue_start
    # "1 Introduction" owns a span of cues (heading + its two body cues).
    intro = by_label["1 Introduction"]
    assert intro.cue_end - intro.cue_start >= 3


def test_section_cues_are_stamped():
    """Every cue carries its section index/label/kind so the UI can show it."""
    cues, sections = _build(_sectioned_doc())
    by_idx = {s.index: s for s in sections}
    # A body cue inside "2 Method" must report that section.
    method = by_idx[next(s.index for s in sections if s.label == "2 Method")]
    stamped = [c for c in cues if c.section_index == method.index]
    assert stamped, "no cue stamped with the 2 Method section"
    assert all(c.section_label == "2 Method" for c in stamped)
    # Only the section-start cue carries a lead-in; the rest are spoken plainly.
    assert stamped[0].lead_in == "Section 2, Method"
    assert all(c.lead_in == "" for c in stamped[1:])
    start = [c for c in cues if c.lead_in]
    assert any(c.section_label == "1 Introduction" for c in start)


# --------------------------------------------------------------------------- #
# Front-matter / running-header de-duplication
# --------------------------------------------------------------------------- #
def test_variant_author_running_header_dropped():
    """A *variant* author running header (not an exact dup) is dropped by
    role+position so it is neither spoken nor mistaken for a section."""
    blocks = [
        B("Title Here", 0, 50, 60, fs=17),
        B("Jane A. Author", 0, 50, 110, fs=11),
        B("Abstract. Some abstract text that is reasonably long to be read out.", 0, 50, 150),
        B("Jane A. Author, John B. Coauthor", 1, 50, 60, fs=9),   # variant running header
        B("1 Introduction", 1, 50, 100, fs=11, bold=True),
        B("Body sentence of the introduction here for the reader to hear.", 1, 50, 116),
    ]
    cues = build_cues(_doc_with(blocks))
    joined = " ".join(c.text for c in cues)
    # The variant running header is dropped; the real page-0 author line survives.
    assert "Jane A. Author, John B. Coauthor" not in joined
    assert "Jane A. Author" in joined
    # It also did not become a section.
    _, sections = _build(_doc_with(blocks))
    labels = [s.label for s in sections]
    assert "Jane A. Author, John B. Coauthor" not in labels
    assert "1 Introduction" in labels


def test_body_sized_running_header_is_not_a_section():
    """A small-font "2 Meroue et al." running header is not a numbered section,
    even though it matches the numbered shape — only prominence/bold counts."""
    body_fs = 9.0
    header = B("2 Meroue et al.", 1, 50, 92, fs=9)   # body-sized, top band
    assert is_heading(header, "2 Meroue et al.", body_fs) is False
    # The same shape, but a real (prominent or bold) heading, is detected.
    heading = B("3 Method", 1, 50, 100, fs=11, bold=True)
    assert is_heading(heading, "3 Method", body_fs) is True


def test_allow_prominent_gate_blocks_front_matter_authors():
    """In the front matter (page 0, before the abstract) a large-font author name
    is NOT a section; the same shape outside the front matter IS."""
    body_fs = 9.0
    author = B("Paulo do Carmo", 0, 50, 110, fs=11.9)  # prominent, page 0
    # allow_prominent=False (front matter) => not a section.
    from ownvoicereader.reader.sections import _heading_kind
    assert _heading_kind(author, "Paulo do Carmo", body_fs, allow_prominent=False) is None
    # allow_prominent=True (body / later page) => a short prominent block is a section.
    got = _heading_kind(author, "Paulo do Carmo", body_fs, allow_prominent=True)
    assert got is not None and got[0] == "section"


# --------------------------------------------------------------------------- #
# The merge stage separates front matter + headings from body
# --------------------------------------------------------------------------- #
def test_font_and_marker_split_separates_units():
    """A title, an author line, an "Abstract." marker, and a "1 Introduction"
    heading each become their own block even with a small vertical gap, because
    a font-size change or a marker forces a split."""
    lines = [
        L(0, "The Great Paper Title", 50, 60, 550, 78, fs=17),
        L(0, "Jane A. Author", 50, 90, 300, 102, fs=11),       # font break 17->11
        L(0, "Abstract. Some abstract text here now.", 50, 110, 550, 119, fs=9),  # marker
        L(0, "The approach is then described in detail here now.", 50, 122, 550, 131, fs=9),
        L(0, "1 Introduction", 50, 140, 250, 154, fs=11),  # marker + font break
        L(0, "Introduction body sentence here for the reader now.", 50, 156, 550, 165, fs=9),
    ]
    blocks = order_lines(lines, page_geometry=[(612, 792)], page_count=1)
    texts = [b.text for b in blocks]
    # The title is its own block (font break 17->11).
    titles = [t for t in texts if t.startswith("The Great Paper Title")]
    assert len(titles) == 1 and "Jane" not in titles[0]
    # "Abstract." starts a new block (marker); its continuation joins it.
    abstracts = [t for t in texts if t.startswith("Abstract.")]
    assert len(abstracts) == 1
    assert "The approach is then described" in abstracts[0]
    # "1 Introduction" is its own block (marker + font break), separate from body.
    heads = [t for t in texts if t.startswith("1 Introduction")]
    assert len(heads) == 1 and "body sentence" not in heads[0]


def test_marker_regex_matches_known_openers():
    for opener in ("Abstract.", "Keywords", "CCS Concepts", "References",
                   "Acknowledgments", "1 Introduction", "3.2 Subtitle",
                   "Appendix A Extra"):
        assert _MARKER_RE.match(opener), opener
    # A body sentence that starts with a number is NOT a marker opener.
    assert _MARKER_RE.match("10 experiments were run") is None


# --------------------------------------------------------------------------- #
# Navigation: next_section / prev_section move the playhead by cue index
# --------------------------------------------------------------------------- #
def test_next_section_moves_playhead_to_section_starts():
    orch = Orchestrator(_sectioned_doc(), None)
    secs = orch.sections
    by_label = {s.label: s for s in secs}
    assert by_label["1 Introduction"].cue_start == 4
    assert by_label["2 Method"].cue_start == 7
    assert by_label["3 Results"].cue_start == 9
    assert by_label["References"].cue_start == 11

    # From the very start, jump forward lands on the next section (authors).
    assert orch.next_section() == 1            # authors start
    # Jump into "1 Introduction" flags the spoken lead-in.
    orch.pos = 3                               # at "Abstract"
    p = orch.next_section()
    assert p == 4                              # "1 Introduction" start
    assert orch._announce_next is True

    # Walking the sections forward by cue index.
    orch.pos = 4
    assert orch.next_section() == 7            # -> "2 Method"
    assert orch.next_section() == 9            # -> "3 Results"
    assert orch.next_section() == 11           # -> "References"
    # At the last section, a further forward jump is a no-op.
    assert orch.next_section() == 11


def test_prev_section_rolls_back_to_section_starts():
    orch = Orchestrator(_sectioned_doc(), None)
    # Mid-"1 Introduction" (cues 4..6): roll back to the section's own start.
    orch.pos = 5
    assert orch.prev_section() == 4
    # At the section start: roll back to the *previous* section's start.
    orch.pos = 4
    assert orch.prev_section() == 3            # "Abstract"
    # At the very start: roll back is a no-op.
    orch.pos = 0
    assert orch.prev_section() == 0


def test_section_jump_spokes_the_lead_in():
    """On a jump into a numbered section, the first spoken cue leads with its
    name ("Section 1, Introduction") so the listener knows where they landed."""
    orch = Orchestrator(_sectioned_doc(), None)
    orch.pos = 3
    assert orch.next_section() == 4            # into "1 Introduction", announce set
    ev, _audio = asyncio.run(orch.emit_next())
    assert ev.text.startswith("Section 1, Introduction"), ev.text
    # The flag is consumed: the next cue is spoken plainly.
    assert orch._announce_next is False
    ev2, _ = asyncio.run(orch.emit_next())
    assert "Section" not in ev2.text.split(" ")[0:1] or not ev2.text.startswith("Section 1")


def test_jump_does_not_speak_lead_in_for_non_announced_kind():
    """Front-matter kinds (title/abstract/keywords) are NOT announced on a jump —
    they either open the paper or name themselves in their own text."""
    orch = Orchestrator(_sectioned_doc(), None)
    # Jump from title to "authors" — authors is not an announced kind.
    assert orch.next_section() == 1
    assert orch._announce_next is False


def test_body_font_size_ignores_headings():
    """The body font size is the char-weighted mode, so a few large heading
    lines don't skew it (headings are measured *relative* to the body)."""
    blocks = [
        B("1 Introduction", 0, 50, 100, fs=12),       # large, few chars
        B("2 Method", 1, 50, 100, fs=12),
        B("A body sentence with a fair amount of words in it to count here.", 0, 50, 120, fs=9),
        B("Another body sentence with even more words to carry the mode along now.", 0, 50, 130, fs=9),
    ]
    assert _body_font_size(blocks) == 9.0


# --------------------------------------------------------------------------- #
# Fine per-cue navigation: next_cue / prev_cue move exactly one cue
# --------------------------------------------------------------------------- #
def test_next_cue_advances_by_one():
    """A fine forward step is +1 cue (a ~paragraph), not a section snap."""
    orch = Orchestrator(_sectioned_doc(), None)
    orch.pos = 5                       # mid-"1 Introduction" (cues 4..6)
    assert orch.next_cue() == 6
    assert orch._announce_next is False        # 6 is not a section start


def test_prev_cue_rolls_back_by_one_not_to_section_start():
    """The fine rollback goes back ONE cue, not to the current section's start.
    At cue 6 (mid "1 Introduction", 4..6) the coarse prev_section snaps to 4,
    whereas the fine prev_cue goes to 5."""
    coarse = Orchestrator(_sectioned_doc(), None)
    coarse.pos = 6
    assert coarse.prev_section() == 4            # coarse: section start

    fine = Orchestrator(_sectioned_doc(), None)
    fine.pos = 6
    assert fine.prev_cue() == 5                 # fine: one cue back, still mid-section
    assert fine._announce_next is False         # 5 is not a section start


def test_fine_jump_landing_on_section_start_announces():
    """A fine jump that happens to land on a section start still flags its name
    for the spoken lead-in (same path as the coarse jump)."""
    orch = Orchestrator(_sectioned_doc(), None)
    # "3 Results" starts at cue 9; from cue 8 a +1 step lands exactly on it.
    orch.pos = 8
    assert orch.next_cue() == 9
    assert orch._announce_next is True
    ev, _ = asyncio.run(orch.emit_next())
    assert ev.text.startswith("Section 3, Results"), ev.text


def test_fine_jumps_clamp_at_bounds():
    orch = Orchestrator(_sectioned_doc(), None)
    n = orch.n
    orch.pos = 0
    assert orch.prev_cue() == 0                # can't roll back past the start
    assert orch._announce_next is False        # the title is not an announced kind
    orch.pos = n
    assert orch.next_cue() == n                # can't advance past the end


# --------------------------------------------------------------------------- #
# Double-click on ⏮: prev_section_skip lands at the *previous* section's start
# (a full-section skip, not a re-hear of the current section).
# --------------------------------------------------------------------------- #
def test_prev_section_skip_goes_to_previous_section_start():
    """A double-click skip lands at the start of the section *before* the current
    one — a full-section skip, not the current section's start (which a single
    click's prev_section gives)."""
    orch = Orchestrator(_sectioned_doc(), None)
    orch.pos = 6                       # mid-"1 Introduction" (cues 4..6)
    assert orch.prev_section() == 4            # single click: re-hear this section
    orch.pos = 6
    assert orch.prev_section_skip() == 3       # double click: skip to "Abstract"
    assert orch._announce_next is False        # abstract is not an announced kind


def test_prev_section_skip_landing_on_numbered_section_announces():
    """Skipping from "3 Results" (cues 9..10) lands on "2 Method" (cue 7), a
    numbered section, so its name is spoken on the next cue."""
    orch = Orchestrator(_sectioned_doc(), None)
    orch.pos = 10
    assert orch.prev_section_skip() == 7
    assert orch._announce_next is True
    ev, _ = asyncio.run(orch.emit_next())
    assert ev.text.startswith("Section 2, Method"), ev.text


def test_prev_section_skip_clamps_at_first():
    """At the very start there is no previous section, so the skip is a no-op."""
    orch = Orchestrator(_sectioned_doc(), None)
    orch.pos = 0
    assert orch.prev_section_skip() == 0
    assert orch._announce_next is False        # the title is not an announced kind


# --------------------------------------------------------------------------- #
# M1.6: front/back-matter landmarks by *heading shape* (no false sections)
#
# A table cell ("Abstract of not all…"), a list entry ("References: [1]…"), and a
# body sentence ("references citation contexts…") must NOT open a section — only a
# heading-shape opener (keyword + separator + Capital/end) does, and each landmark
# is a singleton in its canonical region. The detection is font-cue-free, so it
# also holds on OCR'd scans (font_size=0, is_bold=False).
# --------------------------------------------------------------------------- #
def _doc_from(blocks):
    d = ReadingDocument()
    d.blocks = blocks
    d.page_count = max((b.page for b in blocks), default=0) + 1
    return d


def test_table_cells_and_body_sentences_are_not_sections():
    """The reported false positives: a "Abstract of…" table cell, a "References:
    [1]…" list entry, and a "references citation contexts…" body sentence must not
    become sections (a lowercase continuation is not a heading, and a front-matter
    "References:" fails the back-matter position guard)."""
    blocks = [
        B("The Paper Title", 0, 50, 60, fs=17),
        B("Abstract of not all papers carry a usable metadata field here.", 0, 50, 100, fs=9),
        B("References: [1] Smith, J. A survey. 2020.", 1, 50, 100, fs=9),
        B("references citation contexts are important for evaluation.", 1, 50, 200, fs=9),
        B("1 Introduction", 0, 50, 200, fs=11, bold=True),
        B("Introduction body sentence here for the reader to hear and follow.", 0, 50, 216, fs=9),
    ]
    secs = detect_sections(blocks)
    kinds = [s.kind for s in secs]
    assert "abstract" not in kinds, [s.label for s in secs]
    assert "references" not in kinds, [s.label for s in secs]
    # the genuine title and numbered section are still detected
    assert kinds[0] == "title"
    assert "section" in kinds


def test_font_cue_free_abstract_and_references_detected():
    """An OCR'd scan carries no font metadata (font_size=0, is_bold=False); the
    heading-shape + position detection must still find the real Abstract (front
    matter) and References (back matter) — it does not lean on font cues."""
    blocks = [
        B("The Scanned Paper", 0, 50, 60, fs=0.0),
        B("author names and their affiliations here", 0, 50, 100, fs=0.0),
        B("Abstract This paper does a thing and shows it works.", 0, 50, 140, fs=0.0),
        B("intro body sentence one here for the reader to follow along.", 0, 50, 180, fs=0.0),
        B("method body sentence here now describing the approach in detail.", 1, 50, 100, fs=0.0),
        B("results body sentence reporting the numbers we measured here.", 1, 50, 140, fs=0.0),
        B("References", 2, 50, 100, fs=0.0),
        B("Smith, J. A survey of the topic. 2020.", 2, 50, 120, fs=0.0),
    ]
    secs = detect_sections(blocks)
    kinds = [s.kind for s in secs]
    assert "abstract" in kinds, [s.label for s in secs]
    assert "references" in kinds, [s.label for s in secs]
    # the real landmarks, not the body sentences
    abstracts = [s for s in secs if s.kind == "abstract"]
    refs = [s for s in secs if s.kind == "references"]
    assert len(abstracts) == 1 and abstracts[0].label == "Abstract"
    assert len(refs) == 1 and refs[0].label == "References"


def test_references_singleton_takes_first_back_matter():
    """'References' is a singleton: only the first back-matter occurrence opens the
    section; a later echo (a duplicate heading, a 'References:' list header) does
    not. The real heading (first) wins, not a journal that happens to be named
    'references'."""
    blocks = [
        B("Title", 0, 50, 60, fs=17),
        B("Abstract. This paper does a thing.", 0, 50, 100, fs=9),
        B("1 Introduction", 0, 50, 140, fs=11, bold=True),
        B("intro body one here for the reader to follow along now.", 0, 50, 160, fs=9),
        B("References", 1, 50, 100, fs=11, bold=True),          # the real heading
        B("Smith, J. A survey. 2020.", 1, 50, 120, fs=9),
        B("references. J. Assoc. Inf. Sci. 66(11), 2215.", 1, 50, 140, fs=9),  # a journal named "references"
        B("Jones, K. Another paper. 2021.", 1, 50, 160, fs=9),
    ]
    secs = detect_sections(blocks)
    refs = [s for s in secs if s.kind == "references"]
    assert len(refs) == 1, [s.label for s in secs]
    assert refs[0].block_start == 4  # the first (real) "References" heading


# --------------------------------------------------------------------------- #
# ACL/SBC enhanced detection (reading-order un-gluing + two-tier prominence)
#
# A 2-column ACL template splits the section *number* onto its own baseline
# ("1" beside "Introduction"), so without the fix the heading glues onto its body
# and the whole body collapses into one "abstract" section. These pin the fix:
# the pair-join + heading-aware flush un-glues the heading, the generalized
# regex accepts a dot separator ("1. Introduction"), the two-tier prominence
# catches a numbered heading a hair above the body font, the label guards reject
# decorative / URL / year tokens, and the region guard keeps post-References
# fragments out.
# --------------------------------------------------------------------------- #
def test_pair_join_un_glues_split_number_heading():
    """ACL splits the section number onto its own baseline beside the title
    ("1" next to "Introduction", body below). pair_join fuses them into one
    "1 Introduction" line and the heading-aware flush keeps it separate from the
    body paragraph — so it can open a section."""
    lines = [
        L(0, "1", 70.9, 593.0, 80.9, 605.0, fs=11.96),          # lone number, own baseline
        L(0, "Introduction", 88.8, 593.0, 190.0, 605.0, fs=11.96),  # its title, same baseline
        L(0, "Citations are essential building blocks in scientific",
          70.9, 614.7, 320.0, 625.0, fs=10.89),                # body, below
    ]
    blocks = order_lines(lines, page_geometry=[(612, 792)], page_count=1)
    texts = [b.text for b in blocks]
    # "1" and "Introduction" are fused into one heading block …
    heads = [t for t in texts if t.startswith("1 Introduction")]
    assert len(heads) == 1, texts
    # … and that heading block is separate from the body paragraph.
    assert all("Citations are essential" not in t for t in heads), texts
    assert any(t.startswith("Citations are essential") for t in texts), texts


def test_pair_join_leaves_lone_number_without_title():
    """A lone number with no same-baseline Capitalized title (a page number /
    footnote marker) is passed through untouched."""
    lines = [
        L(0, "1", 70.0, 593.0, 80.0, 605.0, fs=11.96),
        L(0, "body text that does not start capitalized", 70.0, 615.0, 320.0, 626.0, fs=10.89),
    ]
    joined = _pair_join(lines)
    assert [ln.text for ln in joined] == ["1", "body text that does not start capitalized"]


def test_dotted_numbered_heading_detected():
    """SBC's numbered headings use a dot separator ("1. Introduction"); the
    generalized regex accepts space OR dot, so both open sections."""
    blocks = [
        B("Paper Title", 0, 50, 60, fs=17),
        B("Abstract. A short abstract here for the reader.", 0, 50, 100, fs=9),
        B("1. Introduction", 0, 50, 140, fs=10.8),
        B("intro body sentence one here for the reader to follow along.", 0, 50, 160, fs=9),
        B("2. Related Work", 1, 50, 100, fs=10.8),
        B("related work body sentence here now for the reader to hear.", 1, 50, 116, fs=9),
        B("References", 1, 50, 140, fs=9),
        B("Smith, J. A survey. 2020.", 1, 50, 156, fs=9),
    ]
    secs = detect_sections(blocks)
    labels = [s.label for s in secs]
    assert "1. Introduction" in labels, labels
    assert "2. Related Work" in labels, labels


def test_numbered_prominence_is_two_tiered():
    """The numbered heading is accepted at a lower prominence floor than an
    un-numbered one: a numbered heading only ~1.08x the body font (not bold) IS
    detected; a numbered *list item* at exactly body font (not bold) is NOT; an
    un-numbered body sentence at ~1.08x is NOT (the 1.12x gate is intact); a
    bold numbered heading is always accepted."""
    body_fs = 9.0
    near = B("1. Introduction", 0, 50, 100, fs=round(9.0 * 1.08, 3))  # 9.72
    assert is_heading(near, "1. Introduction", body_fs) is True
    listitem = B("1. Approach A variety of methods", 0, 50, 120, fs=9.0)
    assert is_heading(listitem, "1. Approach A variety of methods", body_fs) is False
    unnum = B("Discussion and Conclusion", 0, 50, 140, fs=round(9.0 * 1.08, 3))
    assert is_heading(unnum, "Discussion and Conclusion", body_fs) is False
    bold = B("2. Method", 0, 50, 160, fs=9.0, bold=True)
    assert is_heading(bold, "2. Method", body_fs) is True


def test_label_guards_reject_decorative_urls_and_years():
    """A heading label must read like a heading: an all-digit decorative token
    ("123"), a URL footnote ("3 http://dblp.org/…"), and a reference year
    ("2024. …", a leading number > 30) are all rejected even when bold."""
    body_fs = 9.0
    deco = B("123", 1, 50, 100, fs=14.9, bold=True)
    assert is_heading(deco, "123", body_fs) is False
    url = B("3 http://dblp.org/pers/homes", 1, 50, 120, fs=11, bold=True)
    assert is_heading(url, "3 http://dblp.org/pers/homes", body_fs) is False
    year = B("2024. A survey of the topic", 1, 50, 140, fs=11, bold=True)
    assert is_heading(year, "2024. A survey of the topic", body_fs) is False


def test_region_guard_rejects_post_references_fragments():
    """After the References landmark an *un-numbered* section must stand out by
    size, not merely by bold — a bold body-font reference-entry fragment is NOT a
    section, but a later size-prominent appendix still is."""
    blocks = [
        B("Title", 0, 50, 60, fs=17),
        B("Abstract. A short abstract here for the reader.", 0, 50, 100, fs=10),
        B("1 Introduction", 0, 50, 140, fs=12, bold=True),
        B("intro body sentence one here for the reader to follow along and hear now.", 0, 50, 160, fs=10),
        B("intro body sentence two continues the thought stated above the heading it.", 0, 50, 180, fs=10),
        B("References", 1, 50, 100, fs=12, bold=True),
        B("Smith, J. A survey of the topic. 2020.", 1, 50, 120, fs=8.5),
        B("analysis and publication prior analysis", 1, 50, 140, fs=8.5, bold=True),  # bold body-font fragment
        B("APPENDICES A Other Metrics", 2, 50, 100, fs=12, bold=True),              # a real appendix
    ]
    secs = detect_sections(blocks)
    labels = [s.label for s in secs]
    assert not any("analysis and publication" in l for l in labels), labels
    assert any("APPENDICES A" in l for l in labels), labels


def test_glued_heading_block_still_opens_a_section():
    """Even when the heading is glued to its body into one block ("1 Introduction
    Citations are essential…"), it still opens a section at that block — the
    detection is boundary-correct even if the label is not perfectly peeled."""
    blocks = [
        B("Paper Title", 0, 50, 60, fs=17),
        B("Abstract. A short abstract here for the reader.", 0, 50, 100, fs=9),
        B("1 Introduction Citations are essential building blocks in scientific writing",
          0, 50, 140, fs=11, bold=True),
        B("2 Related Work A survey of prior work and its limits",
          0, 50, 160, fs=11, bold=True),
        B("References", 1, 50, 100, fs=11, bold=True),
        B("Smith, J. A survey. 2020.", 1, 50, 120, fs=9),
    ]
    secs = detect_sections(blocks)
    labels = [s.label for s in secs]
    glued = [s for s in secs if s.label.startswith("1 Introduction")]
    assert glued and glued[0].block_start == 2, labels
    assert any(l.startswith("2 Related Work") for l in labels), labels


def test_acl_like_document_navigates_by_body_sections():
    """An ACL-like document (split-number headings healed into "1 Introduction"…)
    yields navigable body sections; next / prev / skip move by section start."""
    blocks = [
        B("CiteBART: A Title", 0, 50, 60, fs=17),
        B("Authors and institutions here for the paper.", 0, 50, 100, fs=9),
        B("Abstract. A short abstract here for the reader to follow.", 0, 50, 140, fs=10),
        B("1 Introduction", 0, 50, 200, fs=12, bold=True),
        B("intro body one here for the reader to hear and follow along now.", 0, 50, 220, fs=10),
        B("2 Related Work", 1, 50, 100, fs=12, bold=True),
        B("related work body sentence here for the reader to hear now.", 1, 50, 120, fs=10),
        B("3 Methodology", 1, 50, 140, fs=12, bold=True),
        B("methodology body sentence here describing the approach in detail now.", 1, 50, 160, fs=10),
        B("References", 2, 50, 100, fs=12, bold=True),
        B("Smith, J. A survey. 2020.", 2, 50, 120, fs=9),
    ]
    orch = Orchestrator(_doc_with(blocks), None)
    labels = [s.label for s in orch.sections]
    for lbl in ("1 Introduction", "2 Related Work", "3 Methodology"):
        assert lbl in labels, labels
    starts = {s.label: s.cue_start for s in orch.sections if s.kind == "section"}
    refs_start = next(s.cue_start for s in orch.sections if s.kind == "references")
    # forward walk: 1 Introduction -> 2 Related Work -> 3 Methodology -> References
    orch.pos = starts["1 Introduction"]
    assert orch.next_section() == starts["2 Related Work"]
    assert orch.next_section() == starts["3 Methodology"]
    assert orch.next_section() == refs_start
    # mid-"3 Methodology": a single rollback re-hears the section start; a
    # double-click skip lands on the *previous* section's start.
    orch.pos = starts["3 Methodology"] + 1
    assert orch.prev_section() == starts["3 Methodology"]
    assert orch.prev_section_skip() == starts["2 Related Work"]
