# Beleid Converter to Markdown

A tkinter GUI application that batch-converts PDFs to Markdown using a vision LLM API (nano-gpt). Designed for converting Indonesian government accounting anthologies (_bunga rampai KSAP_) but works with any PDF.

## Features

- **Batch processing** — queue multiple PDFs via file picker or folder import
- **Vision LLM** — each page is rendered to PNG and sent to a vision-capable model (`qwen/qwen3.5-397b-a17b` on nano-gpt)
- **Configurable** — DPI (100–300), concurrency (1–10), retries, custom prompt
- **Pause / Resume / Cancel** — stop and restart a running batch without losing progress
- **Skip existing** — PDFs with a matching `.md` file are automatically skipped
- **Failure logging** — failed PDFs and their reasons are written to `failed_pdfs.log`

## Requirements

- Python 3.12+
- A nano-gpt API key

## Quick start

```bash
# Install dependencies
uv sync

# Run the GUI
uv run python main.py
```

1. Enter your nano-gpt API key
2. Add PDFs (single, multi-select, or entire folder)
3. Press **Start**

Output `.md` files are written next to each source PDF.

## Project structure

```
beleid_converter/
├── app.py          # tkinter GUI, event loop, all widget code
├── worker.py       # RunState (pause/cancel), batch orchestrator
├── api_client.py   # nano-gpt vision API client with retry logic
├── config.py       # Config dataclass, model presets, default prompt
├── renderer.py     # PyMuPDF wrapper (open, render page → PNG)
└── events.py       # Typed events for worker → GUI communication
main.py             # Entrypoint
config.json         # Persisted settings (API key, model, DPI, etc.)
```

## Architecture

- **GUI thread** — tkinter main loop, drains `queue.Queue` every 100ms
- **Worker thread** — `run_batch` orchestrator with `ThreadPoolExecutor` (one thread per page)
- Workers never touch tkinter directly; all GUI updates happen on the main thread via typed event dataclasses

## Config

Settings are persisted to `config.json` and editable in the GUI:

| Setting | Default |
|---|---|
| API key | _(empty)_ |
| Model | `qwen/qwen3.5-397b-a17b` |
| DPI | 150 |
| Concurrency | 5 |
| Retries/page | 5 |
| Prompt | _"Convert this page to clean GitHub-flavored Markdown..."_ |

## License

Proprietary — internal tool.
