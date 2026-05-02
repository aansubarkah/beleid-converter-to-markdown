# PDF → Markdown Converter (tkinter GUI) — Design

**Date:** 2026-05-02
**Status:** Approved, ready for implementation plan

## Overview

A single-window tkinter desktop app that converts PDFs to Markdown via the
nano-gpt vision API. Each PDF page is rendered to a PNG locally, sent to a
vision LLM, and the returned per-page markdown is concatenated into one `.md`
file per source PDF (written next to the PDF).

Inputs: a single PDF, multiple PDFs, or a folder (recursively globbed for
`*.pdf`). One `.md` per PDF.

## Stack

- Python 3.12
- tkinter (stdlib)
- PyMuPDF (`pymupdf`) — render pages to PNG in-memory
- requests — HTTP to `https://nano-gpt.com/api/v1/chat/completions`
- `concurrent.futures.ThreadPoolExecutor` — bounded parallel page calls
- `queue.Queue` + `root.after()` — thread-safe GUI updates

No tests in v1.

## Module layout

```
beleid_converter/
  __init__.py
  app.py            # entry point; builds tkinter UI, wires events
  config.py         # load/save config.json + default prompt constant
  renderer.py       # render_pdf_page(pdf_path, page_index, dpi) -> bytes (PNG)
  api_client.py     # convert_image_to_markdown(png, prompt, model, key, ...) -> str
  worker.py         # orchestrator + per-page worker pool + pause/cancel
  events.py         # dataclasses for queue messages
main.py             # python -m beleid_converter
requirements.txt    # pymupdf, requests
config.json         # created on first save
failed_pdfs.log     # tab-separated list of failed PDFs
```

## GUI layout

Single window ~900×650, three vertical regions.

**Top — Inputs panel**
- Buttons: `Add PDF…` `Add PDFs…` `Add Folder…` `Clear`
- Queue table (ttk.Treeview, scrollable). Columns: File, Pages, Done, Status
  (Pending / Running / Done / Failed / Skipped)
- Settings (LabelFrame):
  - API key (Entry, masked, `Show` toggle)
  - Model (Combobox, editable; presets include `qwen/qwen3.5-397b-a17b`)
  - DPI (Combobox: 100/150/200/300, default **150**)
  - Concurrency (Spinbox 1–10, default **5**)
  - Retries per page (Spinbox 1–10, default **5**)
- Prompt (multi-line Text, ~4 rows, prefilled with default; `Reset prompt`)

**Middle — Controls bar**
- `Start` `Pause` `Resume` `Cancel` (state-driven enable/disable)
- Overall progress bar + label: `Pages X / Y · PDF i / N`

**Bottom — Log panel**
- Read-only Text widget, autoscroll, ~12 rows
- `Open output folder` button

Settings persist to `config.json` on Start and on window close. Loaded on
launch; missing file → defaults.

## Data flow & threading

**Three thread tiers:**

1. **GUI thread** — owns widgets, never blocks. Polls `event_queue` every
   100ms via `root.after`.
2. **Orchestrator thread** (one) — iterates PDF queue sequentially. For each
   PDF: opens with fitz, dispatches pages to a `ThreadPoolExecutor`, waits for
   all pages, writes the `.md`. Posts events.
3. **Worker threads** (pool, size = concurrency) — render page → PNG → API
   call with retries → return `(page_index, markdown)`.

**Control state (shared):**
```python
class RunState:
    pause_event: threading.Event   # set = running, cleared = paused
    cancel_event: threading.Event  # set = abort
```
Workers check `cancel_event` before render and before HTTP call; call
`pause_event.wait()` before render to avoid burning API quota while paused.

**Event queue messages** (dataclasses in `events.py`):
`BatchStarted`, `PdfStarted(path, total_pages)`, `PageDone(path, idx, elapsed)`,
`PageFailed(path, idx, attempts, reason)`, `PdfDone(path, md_path)`,
`PdfFailed(path, reason)`, `PdfSkipped(path, reason)`, `LogLine(text)`,
`BatchDone(summary)`.

**Result assembly:** orchestrator collects `{page_index: markdown}`, joins in
page order with `\n\n<!-- page N -->\n\n` separators, writes UTF-8 to
`<pdf_basename>.md` next to the source PDF.

**Skip-if-exists:** before processing, if the `.md` already exists → emit
`PdfSkipped` and continue.

## API client

**Endpoint:** `POST https://nano-gpt.com/api/v1/chat/completions`

**Request body:**
```json
{
  "model": "<from GUI>",
  "messages": [{
    "role": "user",
    "content": [
      {"type": "text", "text": "<prompt from GUI>"},
      {"type": "image_url",
       "image_url": {"url": "data:image/png;base64,<...>"}}
    ]
  }],
  "temperature": 0
}
```

**Headers:** `Authorization: Bearer <api_key>`, `Content-Type: application/json`.

**Response:** extract `choices[0].message.content`. Strip surrounding
```` ```markdown … ``` ```` fences if present.

## Retry policy (per page)

- Max attempts = `retries` from GUI (default **5**).
- Exponential backoff: 1s, 2s, 4s, 8s, 16s (capped at 30s).
- Retry on: connection errors, timeouts, HTTP 408/429/500/502/503/504.
- Do not retry on: 400/401/403/404 — fail immediately.
- Do not retry on: 413 (image too large) — fail with reason
  `image too large (try lower DPI)`.
- Per-attempt timeout: `connect=10s, read=120s`.
- All retries exhausted → raise `PageConversionError(page_index, attempts, reason)`.

**Failure propagation:** on first `PageConversionError` for a PDF, orchestrator
sets a per-PDF cancel flag, waits for in-flight pages, then:
- Does NOT write the `.md`.
- Appends to `failed_pdfs.log` (tab-separated: `path \t reason \t timestamp`).
- Emits `PdfFailed`, moves to next PDF.

## Config

`config.json`, plaintext, in cwd:
```json
{
  "api_key": "...",
  "model": "qwen/qwen3.5-397b-a17b",
  "dpi": 150,
  "concurrency": 5,
  "retries": 5,
  "prompt": "<default strict prompt>",
  "last_input_dir": "..."
}
```
Saved on Start and on window close. Missing fields → defaults.

## Default prompt

> Convert this page to clean GitHub-flavored Markdown. Preserve headings,
> lists, and tables. Do not add commentary. Do not wrap output in code fences.
> Output only the markdown.

## Edge cases

- Encrypted PDF → `PdfFailed("encrypted")`, skip.
- Zero-page / corrupt PDF → `PdfFailed("unreadable")`.
- Folder picker → recursive `**/*.pdf` glob, case-insensitive; de-dupe.
- Duplicate Add → silently ignore queued paths.
- Window close mid-run → confirm dialog; on yes, set cancel, join up to 5s,
  exit.
- HTTP 413 → page fails immediately (no retry) with DPI hint.

## Out of scope (v1)

- Resume from interrupted PDF (page-level cache) — skip-if-md-exists is enough.
- Multi-language UI.
- Streaming responses.
- Cost estimation.
- Automated tests.
