"""Unit tests for convert_to_markdown_cli.py (no Java/Word/network needed)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

import convert_to_markdown_cli as cli


# ── parse_page_range ────────────────────────────────────────────────────────
def test_parse_empty_returns_all():
    assert cli.parse_page_range("", 3) == [0, 1, 2]
    assert cli.parse_page_range("   ", 3) == [0, 1, 2]


def test_parse_single_and_range():
    assert cli.parse_page_range("1-3, 5", 10) == [0, 1, 2, 4]


def test_parse_dedup_and_sort():
    assert cli.parse_page_range("5, 1, 1-2", 10) == [0, 1, 4]


def test_parse_out_of_range_skipped():
    assert cli.parse_page_range("1, 99", 3) == [0]
    assert cli.parse_page_range("50-60", 3) == []


def test_parse_reversed_range_raises():
    with pytest.raises(ValueError):
        cli.parse_page_range("5-1", 10)


def test_parse_non_numeric_raises():
    with pytest.raises(ValueError):
        cli.parse_page_range("a", 10)
    with pytest.raises(ValueError):
        cli.parse_page_range("1-", 10)


# ── marker templating ───────────────────────────────────────────────────────
def test_format_marker_default():
    assert cli.format_marker("--- {n} ---", 7) == "--- 7 ---"


def test_format_marker_no_placeholder():
    assert cli.format_marker("PAGE BREAK", 3) == "PAGE BREAK"


def test_format_marker_bad_template_raises():
    with pytest.raises(ValueError):
        cli.format_marker("--- {bogus} ---", 1)


def test_assemble_pages():
    out = cli.assemble_pages([(1, "hello"), (2, "world")], "--- {n} ---")
    assert out == "--- 1 ---\n\nhello\n\n--- 2 ---\n\nworld\n"


# ── DOCX group splitting ────────────────────────────────────────────────────
def _make_docx(paragraphs_with_breaks: list[tuple[str, bool]]) -> Path:
    """Build a temp docx. Each item is (text, hard_page_break_after)."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    for text, brk in paragraphs_with_breaks:
        p = doc.add_paragraph(text)
        if brk:
            run = p.add_run()
            br = OxmlElement("w:br")
            br.set(qn("w:type"), "page")
            run._r.append(br)
    path = Path(tempfile.mkdtemp(prefix="docxtest_")) / "t.docx"
    doc.save(str(path))
    return path


def test_docx_groups_split_on_hard_break():
    path = _make_docx([("one", True), ("two", False), ("three", True), ("four", False)])
    n, ranges = cli._docx_group_ranges(path)
    assert n == 4
    # break after block 0 → [0,0]; break after block 2 → [1,2]; tail → [3,3]
    assert ranges == [(0, 0), (1, 2), (3, 3)]


def test_docx_groups_no_breaks_single_range():
    path = _make_docx([("only", False), ("text", False)])
    n, ranges = cli._docx_group_ranges(path)
    assert n == 2
    assert ranges == [(0, 1)]


def test_docx_convert_no_page_numbers_whole_doc(monkeypatch):
    path = _make_docx([("alpha", True), ("beta", False)])
    md = path.parent / "out.md"
    pages = cli.convert_docx(path, md, page_numbers=False, marker_template="--- {n} ---")
    assert pages == 1
    assert "--- 1 ---" not in md.read_text(encoding="utf-8")


def test_docx_convert_with_page_numbers_splits():
    path = _make_docx([("alpha", True), ("beta", False)])
    md = path.parent / "out.md"
    pages = cli.convert_docx(path, md, page_numbers=True, marker_template="--- {n} ---")
    text = md.read_text(encoding="utf-8")
    assert pages == 2
    assert "--- 1 ---" in text and "--- 2 ---" in text
    assert "alpha" in text and "beta" in text


def test_docx_convert_page_numbers_no_breaks_falls_back():
    path = _make_docx([("just", False), ("prose", False)])
    md = path.parent / "out.md"
    pages = cli.convert_docx(path, md, page_numbers=True, marker_template="--- {n} ---")
    text = md.read_text(encoding="utf-8")
    assert pages == 1
    assert "--- 1 ---" in text


# ── input collection ────────────────────────────────────────────────────────
def test_collect_inputs_rejects_unsupported(tmp_path):
    bad = tmp_path / "x.txt"
    bad.write_text("hi")
    with pytest.raises(SystemExit):
        cli.collect_inputs(bad)


def test_collect_inputs_missing(tmp_path):
    with pytest.raises(SystemExit):
        cli.collect_inputs(tmp_path / "nope.pdf")
