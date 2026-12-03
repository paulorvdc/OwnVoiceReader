"""ingest/reading_order.py — M1: turn extracted lines into a reading-ordered
sequence of :class:`Block` objects.

This is the #1 correctness risk in BUILD_PLAN.md §5: multi-column papers
(academic PDFs are usually 2-column) must be read column-by-column, top→bottom,
left→right — not in PyMuPDF's raw layout order. The algorithm:

  1. For each page, detect the column boundaries with a *vertical projection*:
     bin the x-axis, and mark bins that any "narrow" line (body text, not a
     full-width header/figure) covers. Runs of *uncovered* bins are inter-column
     gutters; the gutters split the page into columns.
  2. Assign every line to a column by its horizontal center.
  3. Order lines by (column, y0) — i.e. read each column top→bottom, then the
     next column.
  4. Merge consecutive same-column lines into paragraph-sized :class:`Block`
     objects (a larger vertical gap starts a new block).

The detector is layout-agnostic: it yields 1 column when there is no gutter
(single-column book-like PDF) and N columns when there are N gutters, so it
works for 1-, 2-, 3- and 4-column pages without being told the count.

**Full-width spans (M1.6).** A *full-width* element — a table or figure whose
x-span covers most of the page — sits *across* the columns. Its narrow text
cells sit *inside* the inter-column gutter and, projected over the whole page,
fill that gutter, so the detector collapses the page to one column and the body
*below* the element is then read with the two columns interleaved ("reads the
two columns together"). The fix (``order_lines(..., element_bboxes=...)``):

  * split the page into vertical **bands** at the full-width elements' y-extents;
  * detect the gutter from the *clean body* — the lines *outside* every full-width
    band — so a wide table can no longer hide it (a body-less page keeps 1
    column; a body whose own gutter is undetectable inherits the document's
    *modal* column layout);
  * read each full-width element as a single-column **spanning lane** (its lines
    in (y, x) order), interleaved between the body's column reads.

When a page carries no full-width element the page is read exactly as before, so
the behaviour is unchanged for ordinary 1-/2-/3-column pages (and for every
caller that does not pass bboxes).
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from ..model import Block, BBox
from .text_extractor import Line

log = logging.getLogger("ownvoicereader.ingest.order")

# Gutter detection tuning.
_GUTTER_MIN_FRACTION = 0.02  # a gutter must be >= 2% of page width to count
_GUTTER_COVERAGE_FRACTION = 0.10  # a "gutter" bin holds <=10% of peak coverage
_PROJ_BINS = 400  # vertical-projection resolution across the page width
# A new paragraph block starts when the vertical gap to the previous line exceeds
# this multiple of the local line height.
_PARAGRAPH_GAP_MULT = 1.6
# Fallback absolute gap (points) when line height is unknown.
_PARAGRAPH_GAP_ABS = 10.0
# A line wider than this fraction of the page is "full-width" (title, running
# header, abstract bar, full-width figure caption) and is excluded from the
# gutter projection so it doesn't fill in the inter-column gutters.
_FULL_WIDTH_FRACTION = 0.55
# A bare page number / marker: digits (and optional separators) only.
_DIGITS_RE = re.compile(r"[\d\-\.]+")
# M1.5 checkpoint 2: split blocks at *heading* boundaries so a section heading
# (e.g. "1 Introduction") and the front matter (title / authors / abstract) don't
# merge into the following body. Two triggers, in addition to the vertical gap:
#   * a font-size change larger than this (a heading stands out by being bigger)
#   * a line that *starts* a known front-matter / section marker
_FONT_SPLIT_PT = 1.5
# A line that opens a new section / front-matter unit: "Abstract.", "Keywords:",
# "CCS Concepts", "References", "Acknowledgments", or a numbered section "1 …" /
# "3.2 …" / "Appendix A …". (Numbered requires a following Capitalized word so a
# body sentence like "10 experiments" is not mistaken for a heading.) The
# front-matter keywords and the word "Appendix" are matched case-insensitively
# (they start with capitals, e.g. "Abstract." / "Appendix A"), while the
# numbered alternative's trailing letter stays capital-only.
_MARKER_RE = re.compile(
    r"^(?:"
    r"(?i:abstract|keywords|ccs concept|reference|bibliography|acknowledg)"
    r"|(?i:appendix)\s+[A-Z]\.?\b"
    r"|\d+(?:\.\d+)*[.\s]+[A-Z]"
    r")"
)


# --- Heading un-gluing (the pair-join + heading-aware flush) ---------------- #
#
# A two-column template (e.g. ACL) splits the section *number* onto its own
# baseline beside the title ("1" at x0~70.9 next to "Introduction" at x0~88.8,
# body below). Without un-gluing the heading and the first body line merge into
# one giant block ("1 Introduction Citations are essential…") that fails the
# short-heading cap in sections.py, so no section opens. Two steps fix it:
#   1. _pair_join fuses the lone number/label with its same-baseline title, so
#      the heading reads as one line ("1 Introduction").
#   2. _merge_into_blocks flushes at a *definite* heading so the heading never
#      glues onto the body that follows it.
# A lone section number / label ("1", "3.2", "Appendix A") — the shape the layout
# may leave on its own baseline.
_LONENUM_RE = re.compile(r"^(?:\d+(?:\.\d+)*|Appendix\s+[A-Z])\.?$", re.I)
# A *definite* numbered heading: "N …" / "N.N …" with a following Capitalized word
# (a body sentence "10 experiments…" has a lowercase word after the number, so it
# is not a heading).
_NUMHEAD_RE = re.compile(r"^\d+(?:\.\d+)*[.\s]+[A-Z]")
# A heading flushed by the heading-aware rule may be at most this many words, so
# a multi-line body paragraph that happens to start with a heading-shaped line is
# not broken into fragments.
_MAX_HEAD_FLUSH_WORDS = 10
# A heading can wrap to a second short, lowercase, same-font line ("3 Comparison
# of citation recommendation" / "approaches"); that is a *continuation*, not body.
_MAX_CONT_WORDS = 6


def _pair_join(column_lines: list[Line]) -> list[Line]:
    """Fuse a lone section number / label with the Capitalized title on its own
    baseline, so a heading the layout split across two same-baseline lines
    ("1" | "Introduction") reads as one line ("1 Introduction") and can open a
    section.

    The number line matches :data:`_LONENUM_RE`; its title is the next
    same-baseline line in the column that starts with a Capital and is short
    (1–6 words). A lone number with no such title (a page number, a stray
    marker) is passed through unchanged.
    """
    lines = sorted(column_lines, key=lambda ln: ln.y0)
    out: list[Line] = []
    skip: set[int] = set()
    for i, ln in enumerate(lines):
        if i in skip:
            continue
        if not _LONENUM_RE.fullmatch(ln.text.strip()):
            out.append(ln)
            continue
        # A lone number/label: pair it with the next same-baseline Capitalized
        # title, if there is one.
        joined = False
        for j in range(i + 1, min(i + 3, len(lines))):
            if j in skip:
                continue
            nx = lines[j]
            ntxt = nx.text.strip()
            if (abs(nx.y0 - ln.y0) <= (ln.height or 8.0)
                    and re.match(r"^[A-Z]", ntxt)
                    and 1 <= len(ntxt.split()) <= 6):
                out.append(
                    Line(
                        page=ln.page,
                        text=(ln.text.strip() + " " + ntxt).strip(),
                        x0=min(ln.x0, nx.x0), y0=min(ln.y0, nx.y0),
                        x1=max(ln.x1, nx.x1), y1=max(ln.y1, nx.y1),
                        font_size=max(ln.font_size, nx.font_size),
                        is_bold=ln.is_bold or nx.is_bold,
                        source=ln.source,
                    )
                )
                skip.add(j)
                joined = True
                break
        if not joined:
            out.append(ln)
    return out


def _is_heading_continuation(cur_lines: list[Line], ln: Line) -> bool:
    """True if ``ln`` is a wrapped *second* heading line — short, lowercase-first,
    same font as the current heading line — so the heading-aware flush must not end
    the block on it (the heading still wraps)."""
    t = ln.text.strip()
    if not t or not t[0].islower():
        return False
    if len(t.split()) > _MAX_CONT_WORDS:
        return False
    return abs(ln.font_size - cur_lines[-1].font_size) <= _FONT_SPLIT_PT


def _project(lines: list[Line], page_width: float) -> tuple[list[int], float, float]:
    """Vertical projection of *body* lines over x.

    Returns ``(coverage, peak, gutter_threshold)``. Stray short lines — page
    numbers and footnote markers like "9025" or "E‡" — are excluded because they
    often sit in the inter-column gutter and would otherwise hide it.
    """
    bin_w = page_width / _PROJ_BINS
    coverage = [0] * _PROJ_BINS
    for ln in lines:
        if ln.width >= _FULL_WIDTH_FRACTION * page_width:
            continue  # full-width element; excluded from the gutter projection
        if _is_page_number(ln.text):
            continue  # page numbers / markers sit in the gutter
        lo = max(0, int(ln.x0 / bin_w))
        hi = min(_PROJ_BINS - 1, int(ln.x1 / bin_w))
        for b in range(lo, hi + 1):
            coverage[b] += 1
    peak = max(coverage) if coverage else 0
    # A "gutter" bin is one whose coverage is a small fraction of the peak.
    # Strict zero is too brittle (a lone page number pokes the gutter); a
    # fraction of the peak cleanly separates a near-empty gutter from a column.
    threshold = max(1, int(_GUTTER_COVERAGE_FRACTION * peak))
    return coverage, float(peak), float(threshold)


def _is_page_number(text: str) -> bool:
    """True for page numbers / pure markers — the lines that intrude into the
    inter-column gutter and would otherwise hide it from the projection."""
    t = text.strip()
    if not t:
        return True
    if len(t) <= 2:
        return True  # "•", "1", "2": footnote / page markers
    return bool(_DIGITS_RE.fullmatch(t.replace(" ", "")))


def _is_stray(text: str) -> bool:
    """A line that is a page number, a lone section/footnote marker, etc.

    These are not readable prose and are frequently positioned in the column
    gutter; excluding them keeps the gutter detection robust.
    """
    t = text.strip()
    if not t:
        return True
    if len(t) <= 3:
        # "1", "2", "•", "E‡", "—": footnote / section markers.
        return True
    # A bare page number (optionally with a hyphen / dot).
    if _DIGITS_RE.fullmatch(t.replace(" ", "")):
        return True
    return False


def _detect_columns(
    lines: list[Line], page_width: float, page_height: float
) -> list[tuple[float, float]]:
    """Return column slots ``[(left, right), ...]`` for a page.

    Uses a *threshold* vertical projection over x of the body lines: a run of
    low-coverage bins is an inter-column gutter. Returns a single
    ``[(0, page_width)]`` slot when no gutter is found (single column).
    """
    if page_width <= 0:
        return [(0.0, 1.0)]

    coverage, peak, threshold = _project(lines, page_width)
    if peak <= 0:
        # No body text at all: treat as single column (e.g. an image page).
        return [(0.0, page_width)]

    min_gutter_bins = max(1, int(_GUTTER_MIN_FRACTION * _PROJ_BINS))
    gutters: list[tuple[int, int]] = []  # (start_bin, end_bin)
    run_start = None
    for i, c in enumerate(coverage):
        if c <= threshold:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                if i - run_start >= min_gutter_bins:
                    gutters.append((run_start, i))
                run_start = None
    if run_start is not None and _PROJ_BINS - run_start >= min_gutter_bins:
        gutters.append((run_start, _PROJ_BINS))

    if not gutters:
        return [(0.0, page_width)]

    # Cap the column count to keep things sane on noisy pages.
    gutters = gutters[:3]  # => at most 4 columns

    bin_w = page_width / _PROJ_BINS
    slots: list[tuple[float, float]] = []
    prev = 0.0
    for gs, ge in gutters:
        left = prev
        right = gs * bin_w
        if right - left > 0:
            slots.append((left, right))
        prev = ge * bin_w
    if page_width - prev > 0:
        slots.append((prev, page_width))
    return slots or [(0.0, page_width)]


def _column_index(center_x: float, slots: list[tuple[float, float]]) -> int:
    """Assign a line's x-center to a column index (nearest slot if in a gutter)."""
    best_i = 0
    best_d = float("inf")
    for i, (lo, hi) in enumerate(slots):
        if lo <= center_x <= hi:
            return i
        d = min(abs(center_x - lo), abs(center_x - hi))
        if d < best_d:
            best_d = d
            best_i = i
    return best_i


def _merge_into_blocks(column_lines: list[Line]) -> list[Block]:
    """Merge vertically-adjacent lines of one column into paragraph blocks.

    A lone section number / label that the layout put on its own baseline is first
    pair-joined with its title (:func:`_pair_join`); the merge loop then flushes
    at a *definite* heading so a heading never glues onto the body below it (see
    the module note above).
    """
    if not column_lines:
        return []
    lines = _pair_join(column_lines)
    blocks: list[Block] = []
    cur_lines: list[Line] = []
    cur_gap_ref = 0.0

    def flush() -> None:
        if not cur_lines:
            return
        text = " ".join(ln.text for ln in cur_lines)
        x0 = min(ln.x0 for ln in cur_lines)
        y0 = min(ln.y0 for ln in cur_lines)
        x1 = max(ln.x1 for ln in cur_lines)
        y1 = max(ln.y1 for ln in cur_lines)
        # Typographic signal for section detection (M1.5): a heading is the
        # most *prominent* line in the block (largest font), and "bold" is taken
        # from the longest (main) line — a heading block is a single bold line, a
        # body block has no bold line.
        font_size = max(ln.font_size for ln in cur_lines)
        main = max(cur_lines, key=lambda ln: len(ln.text))
        # All lines in a block share a page's origin: a fully-scanned page yields
        # all-OCR lines, a typed page all-TEXT lines, so the block's source is the
        # first line's (they never mix within a page).
        blocks.append(
            Block.text_block(
                text,
                cur_lines[0].page,
                BBox(x0, y0, x1, y1),
                source=cur_lines[0].source,
                font_size=round(font_size, 2),
                is_bold=main.is_bold,
            )
        )

    for i, ln in enumerate(lines):
        if not cur_lines:
            cur_lines.append(ln)
            cur_gap_ref = ln.height or _PARAGRAPH_GAP_ABS
            continue
        gap = ln.y0 - cur_lines[-1].y1
        threshold = max(_PARAGRAPH_GAP_ABS, _PARAGRAPH_GAP_MULT * cur_gap_ref)
        # A new block also starts at a *heading*: a notable font-size change (a
        # heading stands out by being bigger) or a line that opens a section /
        # front-matter unit ("Abstract.", "1 Introduction", …). This is what
        # separates the front matter and section headings from the body.
        font_break = abs(ln.font_size - cur_lines[-1].font_size) > _FONT_SPLIT_PT
        marker = _MARKER_RE.match(ln.text.strip()) is not None
        # Heading-aware flush: when the block accumulated so far is a *numbered*
        # heading ("1 Introduction", "3.2 …"), end it on the first genuine body
        # line so the heading never glues onto the paragraph below it. A wrapped
        # second heading line (a short lowercase continuation, e.g. "3 …" /
        # "approaches") does not end the block. Keyword openers ("Abstract.",
        # "References") are NOT handled here — they already force a split via the
        # ``marker`` condition above and must stay merged with their own
        # paragraph, so the numbered shape is the only thing this adds.
        curtext = " ".join(x.text for x in cur_lines)
        heading_done = (
            _NUMHEAD_RE.match(curtext.strip()) is not None
            and len(curtext.split()) <= _MAX_HEAD_FLUSH_WORDS
            and not _is_heading_continuation(cur_lines, ln)
        )
        if gap > threshold or font_break or marker or heading_done:
            flush()
            cur_lines = []
            cur_gap_ref = ln.height or _PARAGRAPH_GAP_ABS
        cur_lines.append(ln)
    flush()
    return blocks


# --------------------------------------------------------------------------- #
# Full-width spans: lanes + per-band gutter (M1.6)
#
# A full-width element (a table / figure spanning most of the page) is read as a
# single-column *lane*; the body in the gaps between lanes is read column-by-
# column. The gutter is detected from the *clean body* (lines outside the lanes)
# so a wide table can't fill the inter-column gutter and collapse the page to one
# column.
# --------------------------------------------------------------------------- #
def _full_width_intervals(
    page_bboxes: list[BBox], page_width: float
) -> list[tuple[float, float]]:
    """The sorted, merged ``(y0, y1)`` intervals of the page's *full-width*
    elements — a table/figure whose x-span covers at least
    ``_FULL_WIDTH_FRACTION`` of the page. Adjacent or overlapping intervals
    collapse into one lane (a table with a caption directly beneath it is one
    lane, not two)."""
    thr = _FULL_WIDTH_FRACTION * page_width
    ivs: list[tuple[float, float]] = []
    for bb in page_bboxes:
        if (bb.x1 - bb.x0) < thr:
            continue  # column-confined element: not a full-width lane
        ivs.append((min(bb.y0, bb.y1), max(bb.y0, bb.y1)))
    ivs.sort()
    merged: list[tuple[float, float]] = []
    for y0, y1 in ivs:
        if merged and y0 <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], y1))
        else:
            merged.append((y0, y1))
    return merged


def _line_in_intervals(ln: Line, intervals: list[tuple[float, float]],
                       tol: float = 1.0) -> bool:
    """True if a line's vertical center sits inside any full-width interval."""
    yc = (ln.y0 + ln.y1) / 2.0
    for y0, y1 in intervals:
        if y0 - tol <= yc <= y1 + tol:
            return True
    return False


def _page_bands(
    page_lines: list[Line], intervals: list[tuple[float, float]],
    page_height: float,
) -> list[tuple[str, list[Line]]]:
    """Partition the page, top→bottom, into alternating ``("body", lines)`` /
    ``("lane", lines)`` bands by y-position. A full-width interval is a *lane*;
    the gaps are *body* bands. Each band gets the lines whose top (``y0``) falls
    in its y-range; the final band is open-ended so a stray line beyond the page
    height still lands somewhere."""
    boundaries: list[tuple[str, float, float]] = []
    prev = 0.0
    for y0, y1 in intervals:
        if y0 > prev:
            boundaries.append(("body", prev, y0))
        boundaries.append(("lane", y0, y1))
        prev = max(prev, y1)
    if (page_height or 0.0) > prev:
        boundaries.append(("body", prev, page_height if page_height > 0 else float("inf")))

    bands: list[tuple[str, list[Line]]] = []
    for i, (kind, ys, ye) in enumerate(boundaries):
        end = float("inf") if i == len(boundaries) - 1 else ye
        bands.append((kind, [ln for ln in page_lines if ys <= ln.y0 < end]))
    return bands


def _read_columns(page_lines: list[Line], slots: list[tuple[float, float]]) -> list[Block]:
    """Read body lines column-by-column: assign each to a column by its x-center,
    then read the columns left→right, each top→bottom. Shared by the plain
    whole-page path and by the body bands of a page with full-width lanes."""
    by_col: dict[int, list[Line]] = {}
    for ln in page_lines:
        by_col.setdefault(_column_index(ln.center_x, slots), []).append(ln)
    out: list[Block] = []
    for ci in sorted(by_col):
        out.extend(_merge_into_blocks(by_col[ci]))
    return out


def _clean_body_slots(
    page_lines: list[Line], intervals: list[tuple[float, float]],
    page_width: float, page_height: float, modal_slots: Optional[list[tuple[float, float]]],
) -> list[tuple[float, float]]:
    """The column slots for a page that carries full-width lanes: detected from
    the *clean body* (the lines outside every full-width interval) so a wide
    table can't fill the gutter. A body-less page (a full-page element) keeps one
    column; a body whose own gutter is undetectable inherits the document's
    modal layout."""
    body = [ln for ln in page_lines if not _line_in_intervals(ln, intervals)]
    if not body:
        return [(0.0, page_width)]  # the whole page is one lane
    slots = _detect_columns(body, page_width, page_height)
    if len(slots) <= 1 and modal_slots is not None:
        slots = modal_slots
    return slots


def _slot_key(slots: list[tuple[float, float]], page_width: float) -> tuple:
    """A coarse key for a slot layout (boundaries snapped to ~1% of the page) so
    near-identical multi-column layouts across pages cluster to one mode."""
    bin_w = max(1.0, page_width * 0.01)
    return tuple(round(b / bin_w) for s in slots for b in s)


def _modal_slots(
    by_page: dict[int, list[Line]], page_geometry: list[tuple[float, float]],
    page_count: int, element_bboxes: dict[int, list[BBox]],
) -> Optional[list[tuple[float, float]]]:
    """The document's *normal* multi-column slot layout, used as a fallback for a
    table-dominant page whose own clean body is too small to detect a gutter.

    It is the most common slot layout among the pages that carry **no** full-width
    element (a wide table/figure hides the raw gutter, so those pages are skipped —
    they are the unreliable ones, not the normal layout). It is applied *only when
    the document is predominantly multi-column* — the multi-column pages must
    outnumber the single-column ones — so a single-column paper (or one whose
    references happen to sit in 3 columns) is left to its per-page result and a
    wide table never drags a genuinely single-column page into false columns.
    Returns ``None`` when no normal page confidently detects a gutter, or when the
    layout is not a clear multi-column majority (a tie forces nothing)."""
    col_counts: dict[int, int] = {}
    key_counts: dict[tuple, int] = {}
    reps: dict[tuple, list[tuple[float, float]]] = {}
    for pno in range(page_count):
        page_lines = by_page.get(pno, [])
        if not page_lines:
            continue
        w, h = page_geometry[pno] if pno < len(page_geometry) else (0.0, 0.0)
        if w <= 0:
            continue
        if _full_width_intervals(element_bboxes.get(pno, []), w):
            continue  # a full-width page hides the raw gutter: skip it
        slots = _detect_columns(page_lines, w, h)
        ncol = len(slots)
        col_counts[ncol] = col_counts.get(ncol, 0) + 1
        if ncol > 1:
            key = _slot_key(slots, w)
            key_counts[key] = key_counts.get(key, 0) + 1
            reps.setdefault(key, slots)
    if not col_counts:
        return None
    modal_ncol = max(col_counts, key=col_counts.get)
    if modal_ncol <= 1:
        return None  # a single-column document: never force a gutter
    if col_counts.get(1, 0) >= col_counts[modal_ncol]:
        return None  # not a multi-column majority (a tie leaves it alone)
    cand = [k for k in key_counts if len(reps[k]) == modal_ncol]
    if not cand:
        return None
    return reps[max(cand, key=key_counts.get)]


def _order_banded_page(
    page_lines: list[Line], page_width: float, page_height: float,
    page_bboxes: list[BBox], modal_slots: Optional[list[tuple[float, float]]],
) -> list[Block]:
    """Read one page that carries full-width element bboxes. The full-width
    elements become single-column *lanes* (their lines in (y, x) order) placed at
    their y-position; the body between lanes is read column-by-column using a
    gutter detected from the clean body (with a modal fallback). When no element
    is actually full-width the page is read exactly as the plain whole-page path."""
    intervals = _full_width_intervals(page_bboxes, page_width)
    if not intervals:
        return _read_columns(page_lines, _detect_columns(page_lines, page_width, page_height))
    slots = _clean_body_slots(page_lines, intervals, page_width, page_height, modal_slots)
    out: list[Block] = []
    for kind, band_lines in _page_bands(page_lines, intervals, page_height):
        if kind == "lane":
            lane = sorted(band_lines, key=lambda ln: (ln.y0, ln.x0))
            out.extend(_merge_into_blocks(lane))
        else:
            out.extend(_read_columns(band_lines, slots))
    return out


def order_lines(
    lines: list[Line],
    page_geometry: list[tuple[float, float]],
    page_count: int,
    element_bboxes: Optional[dict[int, list[BBox]]] = None,
) -> list[Block]:
    """Return text :class:`Block` objects in reading order across all pages.

    ``page_geometry`` is a list of ``(width, height)`` per page (from
    :meth:`PdfSource.page_widths_heights`).

    ``element_bboxes`` (optional) maps a page number to the list of that page's
    full-width element bboxes (tables / figures, from M2). When supplied, a
    full-width element is read as a single-column *lane* and the body around it
    keeps its multi-column reading order (M1.6). When omitted, every page is read
    with the plain whole-page detector, so the behaviour is unchanged for callers
    that do not pass bboxes (and for pages that carry no full-width element).
    """
    lines = lines or []  # a missing/None line list yields no blocks, never a crash
    by_page: dict[int, list[Line]] = {}
    for ln in lines:
        by_page.setdefault(ln.page, []).append(ln)
    element_bboxes = element_bboxes or {}

    # The document's modal multi-column layout, a fallback for table-dominant
    # pages whose own clean body is too small to detect a gutter.
    modal_slots = _modal_slots(by_page, page_geometry, page_count, element_bboxes)

    ordered: list[Block] = []
    for pno in range(page_count):
        page_lines = by_page.get(pno, [])
        if not page_lines:
            continue
        w, h = page_geometry[pno] if pno < len(page_geometry) else (0.0, 0.0)
        page_bboxes = element_bboxes.get(pno, [])
        if page_bboxes:
            ordered.extend(
                _order_banded_page(page_lines, w, h, page_bboxes, modal_slots)
            )
            continue
        # No full-width element on this page: the plain whole-page reading.
        slots = _detect_columns(page_lines, w, h)
        # Assign each line to a column.
        by_col: dict[int, list[Line]] = {}
        for ln in page_lines:
            ci = _column_index(ln.center_x, slots)
            by_col.setdefault(ci, []).append(ln)
        # Read columns left → right; within a column top → bottom.
        for ci in sorted(by_col):
            ordered.extend(_merge_into_blocks(by_col[ci]))

    log.info(
        "reading order: %d line(s) -> %d block(s) over %d page(s)",
        len(lines),
        len(ordered),
        page_count,
    )
    return ordered
