from __future__ import annotations
import fitz  # PyMuPDF


def open_pdf(pdf_path: str) -> fitz.Document:
    """Open a PDF; raises fitz exceptions for encrypted/corrupt files."""
    doc = fitz.open(pdf_path)
    if doc.is_encrypted:
        doc.close()
        raise ValueError("encrypted")
    if doc.page_count == 0:
        doc.close()
        raise ValueError("unreadable")
    return doc


def render_page_png(doc: fitz.Document, page_index: int, dpi: int) -> bytes:
    """Render a single page to PNG bytes at the given DPI."""
    page = doc.load_page(page_index)
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    return pix.tobytes("png")
