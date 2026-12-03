"""Tests for M1 reading order + cue building (hermetic, no network / no sample).

These feed synthetic :class:`Line` / :class:`Block` objects directly so the
geometry + filtering logic is tested deterministically, plus one integration
test that generates a real 2-column PDF with PyMuPDF.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from ownvoicereader.ingest.reading_order import (
    order_lines,
    _detect_columns,
    _is_stray,
)
from ownvoicereader.ingest.text_extractor import Line, flag_sparse_pages
from ownvoicereader.model import Block, BBox, ReadingDocument, BlockKind
from ownvoicereader.reader.orchestrator import (
    build_cues,
    _is_page_number_or_stray,
    _split_into_chunks,
    _MAX_CHUNK_CHARS,
)

# The real sample PDFs (used by the integration regression test below; the test
# skips cleanly when a sample is absent).
_PDF_DIR = Path(__file__).resolve().parent.parent / "test_pdfs"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def L(page, text, x0, y0, x1=None, y1=None, fs=11.0):
    x1 = x1 if x1 is not None else x0 + 200
    y1 = y1 if y1 is not None else y0 + fs
    return Line(page=page, text=text, x0=x0, y0=y0, x1=x1, y1=y1, font_size=fs)


# --------------------------------------------------------------------------- #
# Column detection
# --------------------------------------------------------------------------- #
def test_single_column_no_gutter():
    lines = [L(0, "a", 50, 100), L(0, "b", 50, 120), L(0, "c", 50, 140)]
    slots = _detect_columns(lines, page_width=612, page_height=792)
    assert len(slots) == 1
    assert slots[0][0] == 0.0 and slots[0][1] == 612.0


def test_two_columns_detected():
    # Left column x~50..250, right column x~320..520, gutter ~250..320 empty.
    lines = []
    for y in (100, 120, 140, 160):
        lines.append(L(0, "left", 50, y, 250, y + 11))
        lines.append(L(0, "right", 320, y, 520, y + 11))
    slots = _detect_columns(lines, page_width=612, page_height=792)
    assert len(slots) == 2, slots
    # The first slot must be the left column, the second the right.
    assert slots[0][1] < 300
    assert slots[1][0] > 300


def test_full_width_line_does_not_open_a_false_gutter():
    # A single full-width line spanning the whole page should NOT be treated as
    # two columns, and its own x-extent must not hide the real gutter.
    lines = [
        L(0, "A full width title spanning the page", 40, 60, 580, 80),  # spans across
    ]
    for y in (100, 120, 140):
        lines.append(L(0, "left column body line here", 50, y, 250, y + 11))
        lines.append(L(0, "right column body line here", 320, y, 520, y + 11))
    slots = _detect_columns(lines, page_width=612, page_height=792)
    # The full-width line is excluded from the projection, so the body gutter
    # is still found => 2 columns.
    assert len(slots) == 2, slots


# --------------------------------------------------------------------------- #
# Full-width spans (M1.6): a table/figure read as a single-column *lane*, with
# the body around it keeping its multi-column order.
# --------------------------------------------------------------------------- #
def test_full_width_table_lanes_and_body_keeps_two_columns():
    """The M1.6 regression for the reported bug: a full-width table at the top of
    a 2-column page must be read as a single spanning lane (its rows in y, x
    order), and the body *below* it must read left-column-before-right-column —
    not with the two columns interleaved (the old 1-column collapse)."""
    W, H = 612.0, 792.0
    lines = [
        # the full-width table (a few rows), x spanning the page
        L(0, "Table 1 Overview of the methods used", 50, 100, 562, 111),
        L(0, "Method  Result  Setting", 50, 120, 562, 131),
        L(0, "Alpha   0.81   default", 50, 140, 562, 151),
        # body below the table, two columns (left x~50..250, right x~320..520)
        L(0, "left body line one here", 50, 250, 250, 261),
        L(0, "left body line two here", 50, 270, 250, 281),
        L(0, "right body line one here", 320, 250, 520, 261),
        L(0, "right body line two here", 320, 270, 520, 281),
    ]
    bboxes = {0: [BBox(50, 100, 562, 151)]}  # the full-width table
    blocks = order_lines(lines, page_geometry=[(W, H)], page_count=1,
                         element_bboxes=bboxes)
    text = " ".join(b.text for b in blocks)
    # The table lane is read first (top of the page), row by row, left→right.
    assert (text.index("Table 1") < text.index("Method  Result")
            < text.index("Alpha   0.81")), text
    # The body reads the whole left column before the whole right column.
    assert (text.index("left body line one") < text.index("left body line two")
            < text.index("right body line one") < text.index("right body line two")), text


def test_full_width_element_is_one_spanning_lane():
    """A full-width element's lines form one single-column lane (ordered y, x),
    not split across the two body columns."""
    W, H = 612.0, 792.0
    lines = [
        # a full-width table row whose cells sit on *both* sides of the gutter
        L(0, "col-A cell", 50, 120, 180, 131),
        L(0, "gutter-side cell", 320, 120, 450, 131),
        # a body column far below
        L(0, "left column body line here", 50, 300, 250, 311),
        L(0, "right column body line here", 320, 300, 520, 311),
    ]
    bboxes = {0: [BBox(50, 110, 450, 140)]}  # the full-width table's band
    blocks = order_lines(lines, page_geometry=[(W, H)], page_count=1,
                         element_bboxes=bboxes)
    text = " ".join(b.text for b in blocks)
    # Both cells of the row are read together (in the lane, left→right) before
    # the body; the lane is a single column, so "col-A" precedes "gutter-side".
    assert text.index("col-A cell") < text.index("gutter-side cell")
    assert text.index("gutter-side cell") < text.index("left column body")
    # and the body still separates its two columns.
    assert (text.index("left column body") < text.index("right column body")), text


def test_no_bboxes_preserves_plain_reading_order():
    """Without element_bboxes the page is read by the plain whole-page detector,
    so a caller that does not pass bboxes gets the unchanged behaviour."""
    W, H = 612.0, 792.0
    lines = []
    for y in (100, 120, 140):
        lines.append(L(0, "left body line here", 50, y, 250, y + 11))
        lines.append(L(0, "right body line here", 320, y, 520, y + 11))
    with_plain = order_lines(lines, page_geometry=[(W, H)], page_count=1)
    with_empty = order_lines(lines, page_geometry=[(W, H)], page_count=1,
                             element_bboxes={})
    assert [b.text for b in with_plain] == [b.text for b in with_empty]
    # and left column precedes the right column.
    text = " ".join(b.text for b in with_plain)
    assert text.index("left body line here") < text.index("right body line here"), text


# --------------------------------------------------------------------------- #
# Regression: the reported bug on the real 2-column_springer.pdf (M1.6).
# A full-width Table 7 used to collapse the page to one column so the body
# below read the two columns interleaved, and "Abstract"/"References" cells
# spawned dozens of false sections. Uses the real sample; skips if absent.
# --------------------------------------------------------------------------- #
def test_springer_table7_body_reads_left_before_right():
    import pytest
    from ownvoicereader.ingest import open_pdf, build_document
    from ownvoicereader.model import BlockKind

    springer = _PDF_DIR / "2-column_springer.pdf"
    if not springer.exists():
        pytest.skip("sample 2-column_springer.pdf not present")

    doc = open_pdf(springer)
    build_document(doc, ocr_enabled=False)
    # Table 7 is on 0-indexed page 19 (printed p.394). Its body must read the
    # whole left column before the whole right column — the old 1-column collapse
    # interleaved the two columns (left, right, left, right …).
    p19 = [b for b in doc.blocks if b.kind is BlockKind.TEXT and b.page == 19]
    assert p19, "expected text blocks on page 19"
    W = 595.28  # springer page width (pt)
    # Body blocks *below* the full-width table (y > 200) that are one-column wide:
    # a full-width table row spans the page and is read as its own lane, so the
    # width test excludes it here and leaves just the two body columns.
    body = [b for b in p19
            if b.bbox and b.bbox.y0 > 200 and (b.bbox.x1 - b.bbox.x0) < W * 0.6]
    left = [i for i, b in enumerate(body) if b.bbox.x0 < W / 2]
    right = [i for i, b in enumerate(body) if b.bbox.x0 >= W / 2]
    assert left and right, f"need both columns below the table: {[b.text[:30] for b in body]}"
    # No interleaving: every left-column block precedes every right-column block
    # in reading order (the columns are read separately).
    assert max(left) < min(right), (
        f"columns interleaved: left idx {left} right idx {right}")
    # The full document has exactly one Abstract and one References section (the
    # old code spawned ~17 abstract + ~14 references false sections).
    from ownvoicereader.reader.orchestrator import _build
    _, secs = _build(doc)
    from collections import Counter
    kinds = Counter(s.kind for s in secs)
    assert kinds.get("abstract", 0) == 1, dict(kinds)
    assert kinds.get("references", 0) == 1, dict(kinds)


# --------------------------------------------------------------------------- #
# ACL / SBC enhanced section detection (the "skip / rollback" fix).
#
# A 2-column ACL template splits the section *number* onto its own baseline
# ("1" beside "Introduction"), so the heading glues onto its body and the whole
# body collapses into one "abstract" section — skip / rollback can only move
# abstract -> acknowledgments -> references. The fix (pair-join + heading-aware
# flush in reading order, a generalized numbered regex + two-tier prominence in
# sections) must un-collapse the body. These real-PDF regressions skip cleanly
# when a sample is absent (test_pdfs/ is gitignored), matching the springer test.
# --------------------------------------------------------------------------- #
def test_acl_body_sections_detected():
    """The reported ACL case: without the fix the whole body collapses into one
    "abstract" section; with it the 5 numbered body sections are detected and
    abstract / references stay singletons."""
    import pytest
    from collections import Counter
    from ownvoicereader.ingest import open_pdf, build_document
    from ownvoicereader.reader.orchestrator import _build

    acl = _PDF_DIR / "2-column_acl.pdf"
    if not acl.exists():
        pytest.skip("sample 2-column_acl.pdf not present")

    doc = open_pdf(acl)
    build_document(doc, ocr_enabled=False)
    _, secs = _build(doc)
    kinds = Counter(s.kind for s in secs)
    body = [s for s in secs if s.kind in ("section", "subsection")]
    # the body no longer collapses into one giant "abstract" section
    assert len(body) >= 3, [s.label for s in secs]
    assert kinds.get("abstract", 0) == 1, dict(kinds)
    assert kinds.get("references", 0) == 1, dict(kinds)
    labels = [s.label for s in secs]
    for want in ("1 Introduction", "2 Related Work", "3 Methodology",
                 "4 Experiments", "5 Discussion and Conclusion"):
        assert any(want in l for l in labels), f"ACL missing {want!r}: {labels}"


def test_sbc_dotted_sections_detected():
    """SBC's numbered headings use a dot separator ("1. Introduction"); the fix
    heals this template the same way — 5 body sections, abstract / references
    singletons."""
    import pytest
    from collections import Counter
    from ownvoicereader.ingest import open_pdf, build_document
    from ownvoicereader.reader.orchestrator import _build

    sbc = _PDF_DIR / "1-column_sbc.pdf"
    if not sbc.exists():
        pytest.skip("sample 1-column_sbc.pdf not present")

    doc = open_pdf(sbc)
    build_document(doc, ocr_enabled=False)
    _, secs = _build(doc)
    kinds = Counter(s.kind for s in secs)
    assert kinds.get("abstract", 0) == 1, dict(kinds)
    assert kinds.get("references", 0) == 1, dict(kinds)
    labels = [s.label for s in secs]
    for want in ("1. Introduction", "2. Related Work", "3. Finetuned",
                 "4. Experimental Evaluation", "5. Conclusion"):
        assert any(want in l for l in labels), f"SBC missing {want!r}: {labels}"


def test_acm_and_1col_springer_no_regression():
    """The fix must not regress the templates that already worked: ACM and
    1-col Springer keep their real numbered body sections and abstract /
    references stay singletons (no author-name false sections)."""
    import pytest
    from collections import Counter
    from ownvoicereader.ingest import open_pdf, build_document
    from ownvoicereader.reader.orchestrator import _build

    cases = [
        ("2-column_acm-sigconf.pdf",
         ("1 Introduction", "2 The Framework",
          "3 Experimental Showcase", "4 Conclusion, Limitations, and Future Work")),
        ("1-column_springer.pdf",
         ("1 Introduction", "2 Related Work",
          "3 Measuring KGEM (In)stability",
          "4 Experimentation", "5 Discussion and Conclusion")),
    ]
    for name, wants in cases:
        pdf = _PDF_DIR / name
        if not pdf.exists():
            pytest.skip(f"sample {name} not present")
        doc = open_pdf(pdf)
        build_document(doc, ocr_enabled=False)
        _, secs = _build(doc)
        kinds = Counter(s.kind for s in secs)
        assert kinds.get("abstract", 0) == 1, f"{name}: {dict(kinds)}"
        assert kinds.get("references", 0) == 1, f"{name}: {dict(kinds)}"
        labels = [s.label for s in secs]
        for want in wants:
            assert any(want in l for l in labels), f"{name} missing {want!r}: {labels}"


def test_springer_2col_real_sections_present():
    """2-col Springer was already broken at baseline (a few known false
    positives) and the fix exposes numbered *list* items; we do NOT assert an
    exact total, but the 7 REAL numbered sections must be present and abstract /
    references must stay singletons."""
    import pytest
    from collections import Counter
    from ownvoicereader.ingest import open_pdf, build_document
    from ownvoicereader.reader.orchestrator import _build

    springer = _PDF_DIR / "2-column_springer.pdf"
    if not springer.exists():
        pytest.skip("sample 2-column_springer.pdf not present")

    doc = open_pdf(springer)
    build_document(doc, ocr_enabled=False)
    _, secs = _build(doc)
    kinds = Counter(s.kind for s in secs)
    assert kinds.get("abstract", 0) == 1, dict(kinds)
    assert kinds.get("references", 0) == 1, dict(kinds)
    labels = [s.label for s in secs]
    for want in ("1 Introduction", "2 Citation recommendation",
                 "3 Comparison of citation recommendation",
                 "4 Data sets for citation recommendation",
                 "5 Evaluation methods and challenges",
                 "6 Potential future work", "7 Conclusions and outlook"):
        assert any(want in l for l in labels), f"2-col springer missing {want!r}: {labels}"


# --------------------------------------------------------------------------- #
# Reading order
# --------------------------------------------------------------------------- #
def test_two_column_reading_order():
    lines = []
    # Left column: A1 (y100), A2 (y120); right column: B1 (y100), B2 (y120)
    lines.append(L(0, "alpha first line here", 50, 100, 250, 111))
    lines.append(L(0, "alpha second line here", 50, 120, 250, 131))
    lines.append(L(0, "beta first line here", 320, 100, 520, 111))
    lines.append(L(0, "beta second line here", 320, 120, 520, 131))
    blocks = order_lines(lines, page_geometry=[(612, 792)], page_count=1)
    text = " ".join(b.text for b in blocks)
    # Left column must be fully read before the right column.
    assert text.index("alpha first") < text.index("alpha second") < \
        text.index("beta first") < text.index("beta second"), text


def test_pages_read_in_order():
    lines = [
        L(0, "p0-left", 50, 100, 250, 111),
        L(1, "p1-left", 50, 100, 250, 111),
        L(0, "p0-right", 320, 100, 520, 111),
    ]
    blocks = order_lines(lines, page_geometry=[(612, 792), (612, 792)], page_count=2)
    text = " ".join(b.text for b in blocks)
    assert text.index("p0-left") < text.index("p0-right") < text.index("p1-left"), text


# --------------------------------------------------------------------------- #
# Sparse-page detection
# --------------------------------------------------------------------------- #
def test_sparse_page_flagged():
    lines = [
        L(0, "a long enough line of text here to count", 50, 100),  # > 30 chars
        L(1, "hi", 50, 100),  # tiny
    ]
    sparse = flag_sparse_pages(lines, page_count=2, min_chars=30)
    assert 1 in sparse and 0 not in sparse, sparse


# --------------------------------------------------------------------------- #
# Stray / page-number filtering
# --------------------------------------------------------------------------- #
def test_stray_detection():
    assert _is_stray("9024") is True
    assert _is_stray(" 12 ") is True
    assert _is_stray("3.1") is True
    assert _is_stray("Introduction") is False
    assert _is_stray("E‡") is True  # footnote marker
    assert _is_page_number_or_stray("9025") is True
    assert _is_page_number_or_stray("This is a sentence.") is False


# --------------------------------------------------------------------------- #
# Cue building (integration over the Block contract)
# --------------------------------------------------------------------------- #
def _doc_with(blocks):
    d = ReadingDocument()
    d.blocks = blocks
    return d


def test_build_cues_drops_page_numbers_and_dups():
    blocks = [
        Block.text_block("Hello world this is the first real sentence here.", 0,
                         BBox(50, 100, 250, 111)),
        Block.text_block("9024", 0, BBox(300, 750, 314, 760)),  # page number
        Block.text_block("CIKM 2026, Rome, Italy", 0, BBox(53, 61, 558, 70)),  # header
        Block.text_block("CIKM 2026, Rome, Italy", 1, BBox(53, 61, 558, 70)),  # dup header
        Block.text_block("Second real paragraph with more words in it indeed.", 1,
                         BBox(50, 100, 250, 111)),
    ]
    cues = build_cues(_doc_with(blocks))
    texts = [c.text for c in cues]
    joined = " ".join(texts)
    assert "9024" not in joined  # page number dropped
    # The duplicate header appears at most once.
    assert joined.count("CIKM 2026") == 1
    assert len(cues) >= 2  # the two real paragraphs survive


def test_generated_two_column_pdf_orders_columns():
    """End-to-end: a real 2-column PDF reads left column before right."""
    import tempfile
    from ownvoicereader.ingest import open_pdf, build_document

    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    # Left column (x 50..250), then right column (x 320..520).
    page.insert_text((50, 150), "LEFTCOL-A first line", fontsize=12)
    page.insert_text((50, 180), "LEFTCOL-B second line", fontsize=12)
    page.insert_text((320, 150), "RIGHTCOL-A first line", fontsize=12)
    page.insert_text((320, 180), "RIGHTCOL-B second line", fontsize=12)
    doc.save(tmp.name)
    doc.close()

    rd = open_pdf(tmp.name)
    build_document(rd)
    text = " ".join(b.text for b in rd.blocks)
    # Both columns present, and left column reads before right column.
    assert "LEFTCOL-A" in text and "RIGHTCOL-A" in text
    assert text.index("LEFTCOL-A") < text.index("LEFTCOL-B") < text.index("RIGHTCOL-A"), text


# --------------------------------------------------------------------------- #
# Chunker — the "no sentence is ever dropped" invariant (M1.5)
#
# A prior version of _split_into_chunks silently dropped a whole sentence
# whenever a sentence didn't fit the rest of the running chunk and was itself
# under the max — which made prose vanish mid-paragraph during playback. These
# tests pin the invariant so it can't regress.
# --------------------------------------------------------------------------- #
def test_split_into_chunks_drops_no_sentence():
    # A body with short, medium, and long (> max) sentences, plus line-broken
    # hyphenation like a real PDF ("pre- diction").
    text = (
        "First sentence is short. "
        "This one is a little bit longer but still under the chunk character "
        "limit that the synthesizer prefers so it stays a natural phrase. "
        "Embedding models constitute the main link pre- diction approach to "
        "complete knowledge graphs and they have become especially valuable for "
        "recommender systems, web search, and a great many other downstream "
        "applications across academia and industry in recent years. "
        "x " * 40 + "x. "  # a single over-long "sentence" that must word-break
        "We find that high-performance models produce divergent predictions. "
        "Short. Another short one. And yet another."
    )
    chunks = _split_into_chunks(text)
    # 1) No word is lost: the multiset of whitespace tokens is identical.
    assert " ".join(chunks).split() == text.split()
    # 2) No chunk exceeds the cap (over-long sentences are word-broken).
    assert all(len(c) <= _MAX_CHUNK_CHARS for c in chunks)
    # 3) No empty chunks.
    assert all(c.strip() for c in chunks)


def test_split_into_chunks_springer_front_matter_regression():
    """The exact front-matter block that used to lose ~40% of its words."""
    block = (
        "Link Prediction or Perdition: the Seeds of Instability in Knowledge "
        "Graph Embeddings Guillaume Meroue[0009-0004-7111-3202], Fabien Gandon, "
        "and Pierre Monnin. Universite Cote d'Azur, Inria, CNRS, I3S, France "
        "firstname.lastname@inria.fr arXiv:2606.03365v1 [cs.LG] 2 Jun 2026 "
        "Abstract. Embedding models (KGEMs) constitute the main link pre- "
        "diction approach to complete knowledge graphs. Standard evaluation "
        "protocols emphasize rank-based metrics such as MRR or Hits@K, but "
        "usually overlook the influence of random seeds on result stability. "
        "Moreover, these metrics conceal potential instabilities in individual "
        "predictions and in the organization of embedding spaces. In this work, "
        "we conduct a systematic stability analysis of multiple KGEMs across "
        "several datasets. We find that high-performance models actually produce "
        "divergent predictions at the triple level and highly variable embedding "
        "spaces. By isolating stochastic factors, we show that each independently "
        "induces instability of comparable magnitude. Furthermore, for a given "
        "model, hy- perparameter configurations with better MRR are not "
        "guaranteed to be more stable. Moreover, voting, albeit a known "
        "remediation mechanism, only provides a limited enhancement of stability."
    )
    chunks = _split_into_chunks(block)
    assert " ".join(chunks).split() == block.split()  # 0 words lost
    # The specific sentences that used to vanish are all present.
    joined = " ".join(chunks)
    for probe in ("Embedding models (KGEMs) constitute the main link pre-",
                  "conceal potential instabilities in individual predictions",
                  "high-performance models actually produce divergent",
                  "hy- perparameter configurations with better MRR"):
        assert probe in joined, probe


def test_split_into_chunks_is_idempotent_on_rejoin():
    """Re-chunking the concatenation never changes the word multiset."""
    text = ("Alpha beta gamma delta epsilon. " * 30)
    once = _split_into_chunks(text)
    twice = _split_into_chunks(" ".join(once))
    assert " ".join(once).split() == " ".join(twice).split() == text.split()
