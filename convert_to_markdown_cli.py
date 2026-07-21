#!/usr/bin/env python3
"""Headless PDF/DOCX/DOC → Markdown converter for AI agents.

A no-GUI, no-LLM variant of ``convert_pdf_to_markdown_llm_editable.py``.
Deterministic local extraction only:

    .pdf   → OpenDataLoader PDF   (needs Java 11+)
    .docx  → MarkItDown
    .doc   → Word COM → temp .docx → MarkItDown   (Windows + MS Word only)

With ``--page-numbers`` it emits per-page markers for every file type. PDFs are
split into single-page PDFs and converted page by page; DOCX files are split on
explicit page-break marks (falling back to whole-doc when none are present).

Output contract (for the calling agent):
  * Human ``[INFO]/[OK]/[WARN]/[ERR]`` log lines → stderr.
  * One final JSON summary → stdout.
  * Exit code 0 if every file succeeded or was skipped, 1 if any failed.

Run ``python convert_to_markdown_cli.py --help`` for options.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path

# ── Patch: mock transformers to avoid a slow (~53s) import. ────────────────
# markitdown/docling import transformers for VLM/ASR features this script does
# not use. The mock supplies the referenced symbols so the real import (which
# scans hundreds of model dirs) never happens.
if "transformers" not in sys.modules:
    _mock_tf = types.ModuleType("transformers")
    _mk = lambda name: type(name, (), {})
    _mock_tf.AutoTokenizer = _mk("AutoTokenizer")
    _mock_tf.AutoModel = _mk("AutoModel")
    _mock_tf.AutoModelForCausalLM = _mk("AutoModelForCausalLM")
    _mock_tf.AutoModelForSeq2SeqLM = _mk("AutoModelForSeq2SeqLM")
    _mock_tf.AutoModelForSpeechSeq2Seq = _mk("AutoModelForSpeechSeq2Seq")
    _mock_tf.AutoModelForVision2Seq = _mk("AutoModelForVision2Seq")
    _mock_tf.AutoProcessor = _mk("AutoProcessor")
    _mock_tf.pipeline = lambda *a, **kw: None
    _mock_tf.AutoImageProcessor = _mk("AutoImageProcessor")
    _mock_tf.AutoFeatureExtractor = _mk("AutoFeatureExtractor")
    sys.modules["transformers"] = _mock_tf


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".doc"}
DEFAULT_MARKER = "--- {n} ---"


# ── Logging (stderr only — stdout is reserved for the JSON summary) ─────────
def log(level: str, msg: str) -> None:
    print(f"[{level}] {msg}", file=sys.stderr, flush=True)


@contextmanager
def _stdout_to_stderr():
    """Redirect OS-level stdout (fd 1) to stderr for the duration of the block.

    OpenDataLoader's Java process logs to stdout; without this its noise would
    corrupt the JSON summary the agent parses from stdout. Redirecting at the
    file-descriptor level (not just ``sys.stdout``) also captures subprocess
    output. The redirect is always restored in ``finally``.
    """
    sys.stdout.flush()
    saved_fd = os.dup(1)
    try:
        os.dup2(2, 1)  # point fd 1 at whatever stderr (fd 2) is
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved_fd, 1)
        os.close(saved_fd)


# ── Page-range parsing (1-based spec → sorted 0-based indices) ──────────────
def parse_page_range(spec: str, page_count: int) -> list[int]:
    """Parse a 1-based page spec like "1-3, 5, 8-10" into sorted 0-based indices.

    Empty/whitespace -> all pages. Out-of-range values are skipped. Raises
    ValueError on malformed tokens (non-numeric, reversed ranges, trailing dash).
    """
    if not spec or not spec.strip():
        return list(range(page_count))

    selected: set[int] = set()
    for raw in spec.split(","):
        token = raw.strip()
        if not token:
            continue
        if "-" in token:
            lo_str, _, hi_str = token.partition("-")
            lo_str, hi_str = lo_str.strip(), hi_str.strip()
            if not lo_str.isdigit() or not hi_str.isdigit():
                raise ValueError(f"Invalid page range: '{token}'")
            lo, hi = int(lo_str), int(hi_str)
            if lo > hi:
                raise ValueError(f"Reversed page range: '{token}'")
            for n in range(lo, hi + 1):
                if 1 <= n <= page_count:
                    selected.add(n - 1)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid page number: '{token}'")
            n = int(token)
            if 1 <= n <= page_count:
                selected.add(n - 1)
    return sorted(selected)


def format_marker(template: str, page_no: int) -> str:
    """Render a page marker for ``page_no`` (1-based) from ``template``.

    ``{n}`` is substituted with the page number. A template without ``{n}`` is
    used verbatim. Raises ValueError for an otherwise-malformed template.
    """
    try:
        return template.format(n=page_no)
    except (KeyError, IndexError) as exc:
        raise ValueError(f"Invalid marker template '{template}': {exc}") from exc


def assemble_pages(page_texts: list[tuple[int, str]], marker_template: str) -> str:
    """Join ``[(page_no, md), ...]`` into one document with page markers."""
    parts = []
    for page_no, md in page_texts:
        parts.append(format_marker(marker_template, page_no))
        parts.append("")
        parts.append(md.strip())
        parts.append("")
    return "\n".join(parts).strip() + "\n"


# ── .doc → .docx (Microsoft Word COM) ──────────────────────────────────────
def convert_doc_to_docx(doc_path: Path) -> Path:
    """Convert .doc to .docx via Word COM. Returns a temp .docx path."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        raise RuntimeError(
            "pywin32 is not installed. Install it with: pip install pywin32"
        )

    tmp_dir = Path(tempfile.mkdtemp(prefix="doc2docx_"))
    docx_path = tmp_dir / f"{doc_path.stem}.docx"
    log("INFO", f"Converting {doc_path.name} to DOCX via Microsoft Word...")

    try:
        pythoncom.CoInitialize()
        word = win32com.client.Dispatch("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(str(doc_path.resolve()))
        doc.SaveAs2(str(docx_path.resolve()), FileFormat=16)  # 16 = .docx
        doc.Close(False)
        word.Quit()
    except Exception as exc:
        raise RuntimeError(f"Word COM conversion failed: {exc}") from exc
    finally:
        pythoncom.CoUninitialize()

    if not docx_path.exists():
        raise RuntimeError(f"Conversion produced no output: {docx_path}")
    return docx_path


# ── PDF → Markdown (OpenDataLoader) ─────────────────────────────────────────
def _odl_convert_pdf(pdf_path: Path, output_dir: Path) -> str:
    """Run OpenDataLoader on one PDF, return its markdown, clean image folders."""
    import opendataloader_pdf

    with _stdout_to_stderr():
        opendataloader_pdf.convert(
            input_path=[str(pdf_path)],
            output_dir=str(output_dir),
            format="markdown",
            image_output="off",
        )
    md_path = output_dir / f"{pdf_path.stem}.md"
    if not md_path.is_file():
        raise RuntimeError(f"OpenDataLoader produced no markdown for {pdf_path.name}")
    text = md_path.read_text(encoding="utf-8")
    img_dir = output_dir / pdf_path.stem
    if img_dir.is_dir():
        shutil.rmtree(img_dir, ignore_errors=True)
    return text


def convert_pdf(
    pdf_path: Path,
    md_path: Path,
    *,
    page_numbers: bool,
    pages_spec: str,
    marker_template: str,
) -> int:
    """Convert a PDF to markdown. Returns the number of page blocks written.

    Fast path (no page numbers, no subset): one whole-document OpenDataLoader
    call. Otherwise the PDF is split into single-page PDFs, each converted
    separately, and reassembled with page markers using original page numbers.
    """
    import fitz  # PyMuPDF

    with fitz.open(str(pdf_path)) as doc:
        page_count = doc.page_count

    subset = bool(pages_spec.strip())
    if not page_numbers and not subset:
        text = _odl_convert_pdf(pdf_path, md_path.parent)
        md_path.write_text(text, encoding="utf-8")
        return 1

    indices = parse_page_range(pages_spec, page_count)
    if not indices:
        raise ValueError("No valid pages selected for conversion.")

    tmp_dir = Path(tempfile.mkdtemp(prefix="pdfpages_"))
    try:
        src = fitz.open(str(pdf_path))
        try:
            single_pdfs: list[tuple[int, Path]] = []
            for i in indices:
                one = fitz.open()
                one.insert_pdf(src, from_page=i, to_page=i)
                out = tmp_dir / f"p{i + 1}.pdf"
                one.save(str(out))
                one.close()
                single_pdfs.append((i + 1, out))
        finally:
            src.close()

        log("INFO", f"  {pdf_path.name}: converting {len(single_pdfs)} page(s)...")
        page_texts: list[tuple[int, str]] = []
        for page_no, one_pdf in single_pdfs:
            text = _odl_convert_pdf(one_pdf, tmp_dir)
            page_texts.append((page_no, text))

        md_path.write_text(assemble_pages(page_texts, marker_template), encoding="utf-8")
        return len(page_texts)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ── DOCX → Markdown (MarkItDown, split on page breaks) ──────────────────────
def _has_hard_page_break(block) -> bool:
    from docx.oxml.ns import qn

    return any(
        br.get(qn("w:type")) == "page" for br in block.findall(".//" + qn("w:br"))
    )


def _has_rendered_break(block) -> bool:
    from docx.oxml.ns import qn

    return block.find(".//" + qn("w:lastRenderedPageBreak")) is not None


def _docx_group_ranges(docx_path: Path) -> tuple[int, list[tuple[int, int]]]:
    """Compute per-page block-index ranges for a DOCX.

    Returns ``(block_count, [(start, end), ...])`` over the body's block-level
    children (``w:p`` / ``w:tbl``, in order). A hard page break ends the current
    group after its block; a ``lastRenderedPageBreak`` starts a new group before
    its block. With no marks, a single range spanning all blocks is returned.
    """
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(docx_path))
    body = doc.element.body
    blocks = [c for c in body if c.tag in (qn("w:p"), qn("w:tbl"))]
    n = len(blocks)
    if n == 0:
        return 0, [(0, -1)]

    ranges: list[tuple[int, int]] = []
    start = 0
    for i, blk in enumerate(blocks):
        if _has_rendered_break(blk) and i > start:
            ranges.append((start, i - 1))
            start = i
        if _has_hard_page_break(blk):
            ranges.append((start, i))
            start = i + 1
    if start <= n - 1:
        ranges.append((start, n - 1))
    if not ranges:
        ranges = [(0, n - 1)]
    return n, ranges


def convert_docx(
    docx_path: Path,
    md_path: Path,
    *,
    page_numbers: bool,
    marker_template: str,
) -> int:
    """Convert a DOCX to markdown. Returns the number of page blocks written.

    Without ``page_numbers``: one whole-document MarkItDown call. Otherwise the
    document is split on explicit page-break marks; each group is written to a
    temp DOCX and converted separately. No marks → whole-doc as page 1 (WARN).
    """
    from docx import Document
    from docx.oxml.ns import qn
    from markitdown import MarkItDown

    mid = MarkItDown()

    if not page_numbers:
        text = mid.convert(str(docx_path)).text_content
        md_path.write_text(text, encoding="utf-8")
        return 1

    _n, ranges = _docx_group_ranges(docx_path)
    if len(ranges) <= 1:
        log(
            "WARN",
            f"  {docx_path.name}: no page-break marks found; "
            "emitting whole document as page 1.",
        )
        text = mid.convert(str(docx_path)).text_content
        md_path.write_text(
            assemble_pages([(1, text)], marker_template), encoding="utf-8"
        )
        return 1

    tmp_dir = Path(tempfile.mkdtemp(prefix="docxpages_"))
    try:
        page_texts: list[tuple[int, str]] = []
        for page_no, (start, end) in enumerate(ranges, start=1):
            doc = Document(str(docx_path))
            body = doc.element.body
            blocks = [c for c in body if c.tag in (qn("w:p"), qn("w:tbl"))]
            for i, blk in enumerate(blocks):
                if i < start or i > end:
                    body.remove(blk)
            part_path = tmp_dir / f"page{page_no}.docx"
            doc.save(str(part_path))
            text = mid.convert(str(part_path)).text_content
            page_texts.append((page_no, text))

        log("INFO", f"  {docx_path.name}: split into {len(page_texts)} page(s).")
        md_path.write_text(
            assemble_pages(page_texts, marker_template), encoding="utf-8"
        )
        return len(page_texts)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ── Per-file dispatch ───────────────────────────────────────────────────────
def process_file(
    file_path: Path,
    *,
    page_numbers: bool,
    pages_spec: str,
    marker_template: str,
    out_dir: Path | None,
    overwrite: bool,
) -> dict:
    """Convert a single file. Returns a result dict for the JSON summary."""
    ext = file_path.suffix.lower()
    dest_dir = out_dir if out_dir else file_path.parent
    md_path = dest_dir / f"{file_path.stem}.md"
    result = {
        "file": str(file_path),
        "status": "failed",
        "output": None,
        "pages": 0,
        "error": None,
    }

    if md_path.exists() and not overwrite:
        log("INFO", f"Skip (exists): {md_path.name}")
        result["status"] = "skipped"
        result["output"] = str(md_path)
        return result

    dest_dir.mkdir(parents=True, exist_ok=True)
    log("INFO", f"Processing: {file_path.name}")
    temp_docx = None
    try:
        if ext == ".pdf":
            pages = convert_pdf(
                file_path,
                md_path,
                page_numbers=page_numbers,
                pages_spec=pages_spec,
                marker_template=marker_template,
            )
        elif ext == ".docx":
            pages = convert_docx(
                file_path,
                md_path,
                page_numbers=page_numbers,
                marker_template=marker_template,
            )
        elif ext == ".doc":
            temp_docx = convert_doc_to_docx(file_path)
            pages = convert_docx(
                temp_docx,
                md_path,
                page_numbers=page_numbers,
                marker_template=marker_template,
            )
        else:
            raise RuntimeError(f"Unsupported file type: {ext}")

        result["status"] = "converted"
        result["output"] = str(md_path)
        result["pages"] = pages
        log("OK", f"Saved: {md_path.name} ({pages} page block(s))")
    except Exception as exc:
        result["error"] = str(exc)
        log("ERR", f"{file_path.name}: {exc}")
    finally:
        if temp_docx and temp_docx.exists():
            shutil.rmtree(temp_docx.parent, ignore_errors=True)
    return result


def collect_inputs(input_path: Path) -> list[Path]:
    """Resolve a file or folder argument to a sorted list of supported files."""
    if input_path.is_file():
        if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise SystemExit(
                f"Unsupported file type: {input_path.suffix}. "
                f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )
        return [input_path]
    if input_path.is_dir():
        files = sorted(
            f
            for f in input_path.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
        )
        if not files:
            raise SystemExit(f"No PDF/DOCX/DOC files found in {input_path}")
        return files
    raise SystemExit(f"Input not found: {input_path}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="convert_to_markdown_cli.py",
        description="Headless PDF/DOCX/DOC → Markdown converter (no GUI, no LLM).",
    )
    p.add_argument("input", help="A file or a folder of PDF/DOCX/DOC files.")
    p.add_argument(
        "--page-numbers",
        action="store_true",
        help="Emit per-page markers (splits PDF pages and DOCX page breaks).",
    )
    p.add_argument(
        "--pages",
        default="",
        metavar='"1-3,5"',
        help="Convert only these pages (PDF only; implies --page-numbers).",
    )
    p.add_argument(
        "--marker",
        default=DEFAULT_MARKER,
        help=f'Page marker template ({{n}} = page number). Default: "{DEFAULT_MARKER}"',
    )
    p.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="Output directory (default: beside each source file).",
    )
    p.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-convert even if the .md already exists (default: skip).",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    # Force UTF-8 so non-ASCII paths/content (and the JSON summary written with
    # ensure_ascii=False) never crash on a legacy Windows cp1252 console.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)

    pages_spec = args.pages.strip()
    page_numbers = args.page_numbers or bool(pages_spec)
    out_dir = Path(args.out) if args.out else None

    # Validate the marker template early (fail fast, before any conversion).
    try:
        format_marker(args.marker, 1)
    except ValueError as exc:
        raise SystemExit(str(exc))

    input_files = collect_inputs(Path(args.input))
    log("INFO", f"Files to process: {len(input_files)}")

    results: list[dict] = []
    interrupted = False
    try:
        for f in input_files:
            results.append(
                process_file(
                    f,
                    page_numbers=page_numbers,
                    pages_spec=pages_spec,
                    marker_template=args.marker,
                    out_dir=out_dir,
                    overwrite=args.overwrite,
                )
            )
    except KeyboardInterrupt:
        interrupted = True
        log("WARN", "Interrupted; summarizing work done so far.")

    converted = sum(1 for r in results if r["status"] == "converted")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    failed = sum(1 for r in results if r["status"] == "failed")
    summary = {
        "ok": failed == 0 and not interrupted,
        "interrupted": interrupted,
        "total": len(input_files),
        "converted": converted,
        "skipped": skipped,
        "failed": failed,
        "results": results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
