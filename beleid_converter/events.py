from __future__ import annotations
from dataclasses import dataclass


@dataclass
class BatchStarted:
    total_pdfs: int
    total_pages: int


@dataclass
class PdfStarted:
    path: str
    total_pages: int


@dataclass
class PageDone:
    path: str
    page_index: int
    elapsed_s: float


@dataclass
class PageFailed:
    path: str
    page_index: int
    attempts: int
    reason: str


@dataclass
class PdfDone:
    path: str
    md_path: str


@dataclass
class PdfFailed:
    path: str
    reason: str


@dataclass
class PdfSkipped:
    path: str
    reason: str


@dataclass
class LogLine:
    text: str


@dataclass
class BatchDone:
    pdfs_done: int
    pdfs_failed: int
    pdfs_skipped: int
