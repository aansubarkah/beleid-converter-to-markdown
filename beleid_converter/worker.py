from __future__ import annotations
import datetime as dt
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor, Future, as_completed
from pathlib import Path

from . import events as ev
from .api_client import PageConversionError, convert_image_to_markdown
from .config import Config
from .renderer import open_pdf, render_page_png


PAGE_SEP = "\n\n<!-- page {n} -->\n\n"
FAILED_LOG = Path("failed_pdfs.log")


class RunState:
    def __init__(self) -> None:
        self.pause_event = threading.Event()
        self.pause_event.set()  # running
        self.cancel_event = threading.Event()

    def pause(self) -> None: self.pause_event.clear()
    def resume(self) -> None: self.pause_event.set()
    def cancel(self) -> None:
        self.cancel_event.set()
        self.pause_event.set()  # unblock anyone waiting

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


def _md_path_for(pdf_path: str) -> Path:
    p = Path(pdf_path)
    return p.with_suffix(".md")


def _append_failed(pdf_path: str, reason: str) -> None:
    line = f"{pdf_path}\t{reason}\t{dt.datetime.now().isoformat(timespec='seconds')}\n"
    with FAILED_LOG.open("a", encoding="utf-8") as f:
        f.write(line)


def _process_page(
    pdf_path: str,
    page_index: int,
    dpi: int,
    cfg: Config,
    state: RunState,
) -> tuple[int, str]:
    state.pause_event.wait()
    if state.cancelled:
        raise RuntimeError("cancelled")
    doc = open_pdf(pdf_path)
    try:
        png = render_page_png(doc, page_index, dpi)
    finally:
        doc.close()
    state.pause_event.wait()
    if state.cancelled:
        raise RuntimeError("cancelled")
    md = convert_image_to_markdown(
        png,
        prompt=cfg.prompt,
        model=cfg.model,
        api_key=cfg.api_key,
        page_index=page_index,
        max_attempts=cfg.retries,
    )
    return page_index, md


def run_batch(
    pdf_paths: list[str],
    cfg: Config,
    state: RunState,
    out_queue: queue.Queue,
) -> None:
    """Orchestrator entry point. Run in a dedicated thread."""
    # Pre-scan: count pages, mark skipped for existing .md.
    pdfs_to_run: list[tuple[str, int]] = []
    total_pages = 0
    for pdf_path in pdf_paths:
        md_path = _md_path_for(pdf_path)
        if md_path.exists():
            out_queue.put(ev.PdfSkipped(pdf_path, "markdown already exists"))
            continue
        try:
            doc = open_pdf(pdf_path)
            page_count = doc.page_count
            doc.close()
        except Exception as e:
            out_queue.put(ev.PdfFailed(pdf_path, str(e) or e.__class__.__name__))
            _append_failed(pdf_path, str(e) or e.__class__.__name__)
            continue
        pdfs_to_run.append((pdf_path, page_count))
        total_pages += page_count

    out_queue.put(ev.BatchStarted(total_pdfs=len(pdfs_to_run), total_pages=total_pages))

    pdfs_done = pdfs_failed = 0
    pdfs_skipped = len(pdf_paths) - len(pdfs_to_run)

    for pdf_path, page_count in pdfs_to_run:
        if state.cancelled:
            break
        out_queue.put(ev.PdfStarted(pdf_path, page_count))
        results: dict[int, str] = {}
        first_failure: PageConversionError | None = None

        with ThreadPoolExecutor(max_workers=cfg.concurrency) as pool:
            futures: dict[Future, int] = {
                pool.submit(_process_page, pdf_path, i, cfg.dpi, cfg, state): i
                for i in range(page_count)
            }
            for fut in as_completed(futures):
                page_index = futures[fut]
                try:
                    started = time.monotonic()
                    idx, md = fut.result()
                    results[idx] = md
                    out_queue.put(ev.PageDone(pdf_path, idx, time.monotonic() - started))
                except PageConversionError as e:
                    out_queue.put(ev.PageFailed(pdf_path, e.page_index, e.attempts, e.reason))
                    if first_failure is None:
                        first_failure = e
                        state.cancel_event.set()  # short-circuit other in-flight pages
                except RuntimeError as e:
                    if str(e) != "cancelled":
                        out_queue.put(ev.LogLine(f"unexpected error: {e}"))
                except Exception as e:
                    out_queue.put(ev.LogLine(f"unexpected error: {e!r}"))

        if state.cancel_event.is_set() and not state.cancelled:
            # Cancel was set only by per-PDF failure short-circuit; clear for next PDF.
            state.cancel_event.clear()

        if first_failure is not None:
            reason = str(first_failure)
            out_queue.put(ev.PdfFailed(pdf_path, reason))
            _append_failed(pdf_path, reason)
            pdfs_failed += 1
            continue

        if state.cancelled:
            break

        # Assemble markdown
        md_path = _md_path_for(pdf_path)
        ordered = [results[i] for i in range(page_count)]
        body = ""
        for i, page_md in enumerate(ordered):
            if i > 0:
                body += PAGE_SEP.format(n=i + 1)
            elif page_count > 1:
                body += f"<!-- page 1 -->\n\n"
            body += page_md
        md_path.write_text(body, encoding="utf-8")
        out_queue.put(ev.PdfDone(pdf_path, str(md_path)))
        pdfs_done += 1

    out_queue.put(ev.BatchDone(pdfs_done=pdfs_done, pdfs_failed=pdfs_failed, pdfs_skipped=pdfs_skipped))
