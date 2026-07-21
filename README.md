# PDF → Markdown Converter

A tkinter desktop app that converts PDFs to Markdown files by rendering each page with PyMuPDF and sending the image to the nano-gpt vision API.

## How to run

```bash
uv sync
uv run python main.py
```

## Usage

1. Paste your nano-gpt API key and select a model.
2. Add PDFs via **Add PDF…**, **Add PDFs…**, or **Add Folder…**.
3. Adjust DPI, concurrency, and retries if needed.
4. Click **Start**.
5. Converted `.md` files are written next to each source PDF.

**Skip-if-exists:** If a `.md` already exists for a PDF, it is skipped automatically.

## Retry failures

Delete the `.md` file next to the failed PDF and re-add it to the queue, or re-add only the failed PDFs listed in `failed_pdfs.log`.

---

# CLI (headless, for AI agents)

`convert_to_markdown_cli.py` is a no-GUI, **no-LLM** converter meant to be
driven by an AI agent. It converts PDF/DOCX/DOC to Markdown with deterministic
local engines and can emit **per-page markers** for every file type.

| Input   | Engine                                   | Requires            |
|---------|------------------------------------------|---------------------|
| `.pdf`  | OpenDataLoader PDF                        | Java 11+            |
| `.docx` | MarkItDown                               | —                   |
| `.doc`  | Word COM → temp `.docx` → MarkItDown     | Windows + MS Word   |

Images are **not** supported (there is no non-LLM way to read them).

## Run

Always run through `uv` from this folder (the environment is pinned to Python
3.12, which MarkItDown requires — the repo's anaconda 3.9 cannot run it):

```bash
uv sync
uv run python convert_to_markdown_cli.py INPUT [options]
```

## Options

```
INPUT                    a file, or a folder (batches all PDF/DOCX/DOC inside)
--page-numbers           emit per-page markers (default off = fast whole-doc)
--pages "1-3,5"          convert only these pages (PDF only; implies --page-numbers)
--marker "--- {n} ---"   page marker template; {n} = 1-based original page number
--out DIR                output directory (default: beside each source file)
--overwrite              re-convert even if the .md exists (default: skip)
```

- Default (no `--page-numbers`, no `--pages`): one whole-document conversion per
  file, no markers — the fast path.
- With `--page-numbers`: PDFs are split into single-page PDFs and converted page
  by page; DOCX files are split on explicit page-break marks. A DOCX with **no**
  page-break marks falls back to the whole document as page 1 (logged `[WARN]`).
- `--pages` subsetting applies to **PDF only**; markers always use the original
  page number.

## Output contract (for the calling agent)

- **stderr** — human `[INFO]/[OK]/[WARN]/[ERR]` log lines (progress only).
- **stdout** — one JSON summary, and nothing else. Parse this:

```json
{
  "ok": true,
  "interrupted": false,
  "total": 2,
  "converted": 1,
  "skipped": 1,
  "failed": 0,
  "results": [
    {"file": "a.pdf", "status": "converted", "output": "a.md", "pages": 5, "error": null},
    {"file": "b.docx", "status": "skipped",   "output": "b.md", "pages": 0, "error": null}
  ]
}
```

- **Exit code** — `0` if every file succeeded or was skipped, `1` if any failed
  (or the run was interrupted). `status` is one of `converted` / `skipped` /
  `failed`; on failure `error` holds the reason and that file's `output` is null.

To capture only the JSON, discard stderr: `... 2>/dev/null`. (OpenDataLoader's
Java logging is redirected off stdout internally so the JSON stays clean.)

## Examples

```bash
# Whole-doc, fast, output beside sources
uv run python convert_to_markdown_cli.py ./docs

# Per-page markers for a single PDF, custom marker, force re-convert
uv run python convert_to_markdown_cli.py report.pdf --page-numbers \
    --marker "<!-- page {n} -->" --overwrite

# Only pages 1-3 and 5 of a PDF, into a separate output folder
uv run python convert_to_markdown_cli.py report.pdf --pages "1-3,5" --out ./out
```

## Tests

```bash
uv run pytest test_convert_cli.py -q
```

Unit tests cover page-range parsing, marker templating, and DOCX page-break
splitting. The PDF/OpenDataLoader and Word COM paths need Java / MS Word and are
verified by running the CLI directly.
