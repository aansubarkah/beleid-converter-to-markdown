# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
pip install -r requirements.txt
python main.py
```

Config is persisted to `config.json` in the working directory. Failed conversions are appended to `failed_pdfs.log`.

## Architecture

The app is a tkinter desktop GUI (`beleid_converter/app.py`) that converts PDFs to Markdown using a vision LLM API.

**Data flow:**
1. `App` (main thread) collects PDF paths and settings, spawns a daemon `worker_thread`
2. `run_batch` (worker thread, `worker.py`) pre-scans PDFs with PyMuPDF, then processes each PDF using a `ThreadPoolExecutor` (one thread per page)
3. `_process_page` (pool threads) renders each page to PNG via `renderer.py`, then calls `api_client.convert_image_to_markdown`
4. Results are communicated back to the main thread exclusively via `event_queue: queue.Queue` — the GUI polls this queue every 100ms via `App._drain_events`
5. Output `.md` files are written next to each source PDF

**Thread-safety contract:** Worker threads never touch tkinter widgets directly. All GUI updates happen only in `_handle_event`, called from `_drain_events` which runs on the main thread.

**Key modules:**
- `events.py` — typed dataclasses for all worker→GUI messages (`BatchStarted`, `PdfStarted`, `PageDone`, `PageFailed`, `PdfDone`, `PdfFailed`, `PdfSkipped`, `LogLine`, `BatchDone`)
- `worker.py` — `RunState` (pause/cancel threading primitives) and `run_batch` orchestrator
- `api_client.py` — POST to `https://nano-gpt.com/api/v1/chat/completions` with exponential backoff; strips markdown code fences from responses
- `config.py` — `Config` dataclass persisted as `config.json`; `MODEL_PRESETS` and `DEFAULT_PROMPT` live here
- `renderer.py` — thin wrapper over `fitz` (PyMuPDF) to open a PDF and rasterize a page to PNG bytes

**Pause/cancel:** `RunState` uses two `threading.Event`s. Cancelling a whole batch sets `cancel_event`; a per-PDF page failure also sets `cancel_event` temporarily (cleared between PDFs at `worker.py:138-140`). Workers call `pause_event.wait()` before each blocking operation.

**Skip logic:** If a `.md` file already exists beside a PDF, that PDF is skipped without touching the API.
