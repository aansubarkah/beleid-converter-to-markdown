# AGENTS.md — beleid-converter-to-markdown

## Run

```bash
pip install -r requirements.txt
python main.py
```

Entrypoint: `main.py` → `beleid_converter.app.main()` → `App().mainloop()`.

## Architecture

Single-file tkinter GUI that converts PDFs to Markdown via nano-gpt vision API.

**Data flow:**
1. `App` (main thread) collects PDF paths + settings, spawns daemon `worker_thread`
2. `run_batch` (worker thread, `worker.py`) pre-scans PDFs with PyMuPDF, then processes each PDF via `ThreadPoolExecutor` (one thread per page)
3. `_process_page` (pool threads) renders page → PNG bytes (`renderer.py`), calls `api_client.convert_image_to_markdown`
4. Results → `event_queue: queue.Queue`; GUI polls every 100ms via `App._drain_events`
5. Output `.md` files written next to each source PDF

**Thread-safety contract:** Worker threads never touch tkinter. All GUI updates happen in `_handle_event`, called from `_drain_events` on the main thread.

## Key modules

| Module | Role |
|---|---|
| `app.py` | tkinter shell, event loop, all widget code |
| `worker.py` | `RunState` (pause/cancel primitives), `run_batch` orchestrator |
| `api_client.py` | POST to `https://nano-gpt.com/api/v1/chat/completions` with exponential backoff; strips markdown code fences from responses |
| `config.py` | `Config` dataclass persisted as `config.json`; `MODEL_PRESETS` and `DEFAULT_PROMPT` live here |
| `renderer.py` | Thin wrapper over `fitz` (PyMuPDF): `open_pdf` + `render_page_png` |
| `events.py` | Typed dataclasses for all worker→GUI messages |

## Pause/cancel

`RunState` uses two `threading.Event`s:
- `cancel_event` — cancelling a whole batch sets this; a per-PDF page failure also sets it temporarily (cleared between PDFs at `worker.py:138-140`)
- `pause_event` — workers call `.wait()` before each blocking operation

## Skip logic

If a `.md` file already exists beside a PDF, that PDF is skipped without touching the API.

## Retry failures

Delete the `.md` next to the failed PDF and re-add it, or re-add only PDFs listed in `failed_pdfs.log`.

## Config

Persisted to `config.json` (gitignored — contains API key). `Config.load()` merges saved values over defaults from `config.py`.

## Dependencies

- `pymupdf>=1.24` — PDF rendering
- `requests>=2.32` — HTTP client

Python 3.12+ required (`.python-version`). No test framework. No lint/format/typecheck config.

## Git state

Single branch. 14 commits. No tags, no PRs.
