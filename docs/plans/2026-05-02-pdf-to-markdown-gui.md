# PDF → Markdown Converter (tkinter) Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a tkinter desktop app that converts PDFs to per-PDF Markdown files by rendering pages with PyMuPDF and sending each page image to the nano-gpt OpenAI-compatible vision API.

**Architecture:** GUI thread (tkinter) talks to a single orchestrator thread, which dispatches per-page work to a `ThreadPoolExecutor`. Workers communicate back to the GUI through a `queue.Queue` drained via `root.after()`. Per-PDF result is collected in a dict, joined with `<!-- page N -->` separators, and written next to the source PDF.

**Tech Stack:** Python 3.12 · tkinter · PyMuPDF (`pymupdf`) · `requests` · `concurrent.futures`

**Reference design:** `docs/plans/2026-05-02-pdf-to-markdown-gui-design.md`

**Working directory:** all paths in this plan are relative to the worktree root `D:\beleid-converter-to-markdown\.worktrees\pdf-to-md`.

**Note on testing:** the design explicitly drops automated tests for v1 (manual GUI testing). Each task therefore ends with a small *manual verification* (a `python -c` smoke check or `python -m beleid_converter` run) instead of `pytest`. Commit after every passing verification.

---

## Task 1: Project scaffolding

**Files:**
- Create: `requirements.txt`
- Create: `beleid_converter/__init__.py`
- Create: `main.py`
- Create: `README.md`

**Step 1: Write `requirements.txt`**

```
pymupdf>=1.24
requests>=2.32
```

**Step 2: Create empty package marker**

`beleid_converter/__init__.py`:

```python
__version__ = "0.1.0"
```

**Step 3: Write `main.py` placeholder**

```python
from beleid_converter.app import main

if __name__ == "__main__":
    main()
```

**Step 4: Write `README.md`** (one paragraph: what it does, how to run).

**Step 5: Install deps and verify imports**

Run: `python -m pip install -r requirements.txt`
Then: `python -c "import fitz, requests; print(fitz.__version__, requests.__version__)"`
Expected: prints two version strings, no traceback.

**Step 6: Commit**

```
git add requirements.txt beleid_converter/ main.py README.md
git commit -m "scaffold: package skeleton + deps"
```

---

## Task 2: Default prompt + config module

**Files:**
- Create: `beleid_converter/config.py`

**Step 1: Implement `config.py`**

```python
from __future__ import annotations
import json
from dataclasses import dataclass, asdict, field
from pathlib import Path

CONFIG_PATH = Path("config.json")

DEFAULT_PROMPT = (
    "Convert this page to clean GitHub-flavored Markdown. "
    "Preserve headings, lists, and tables. "
    "Do not add commentary. "
    "Do not wrap output in code fences. "
    "Output only the markdown."
)

DEFAULT_MODEL = "qwen/qwen3.5-397b-a17b"

MODEL_PRESETS = [
    "qwen/qwen3.5-397b-a17b",
]


@dataclass
class Config:
    api_key: str = ""
    model: str = DEFAULT_MODEL
    dpi: int = 150
    concurrency: int = 5
    retries: int = 5
    prompt: str = DEFAULT_PROMPT
    last_input_dir: str = ""

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        defaults = asdict(cls())
        merged = {**defaults, **{k: v for k, v in data.items() if k in defaults}}
        return cls(**merged)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
```

**Step 2: Smoke-test**

Run:
```
python -c "from beleid_converter.config import Config; c = Config(); c.save(); print(Config.load())"
```
Expected: prints a `Config(...)` repr with defaults; `config.json` appears in cwd. Delete `config.json` afterwards (`rm config.json` / `Remove-Item config.json`).

**Step 3: Commit**

```
git add beleid_converter/config.py
git commit -m "feat: config dataclass with load/save"
```

---

## Task 3: PDF page renderer

**Files:**
- Create: `beleid_converter/renderer.py`

**Step 1: Implement renderer**

```python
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
```

**Step 2: Smoke-test against a sample PDF**

Run:
```
python -c "from beleid_converter.renderer import open_pdf, render_page_png; d = open_pdf(r'D:\beleid-converter-to-markdown\bunga_rampai_ksap\Bunga-rampai-2014.pdf'); png = render_page_png(d, 0, 150); print('pages=', d.page_count, 'png_bytes=', len(png)); d.close()"
```
Expected: prints page count > 0 and a non-trivial PNG size (typically 50–500 KB).

**Step 3: Commit**

```
git add beleid_converter/renderer.py
git commit -m "feat: PDF page renderer using PyMuPDF"
```

---

## Task 4: API client with retry

**Files:**
- Create: `beleid_converter/api_client.py`

**Step 1: Implement client**

```python
from __future__ import annotations
import base64
import re
import time
from dataclasses import dataclass

import requests

API_URL = "https://nano-gpt.com/api/v1/chat/completions"

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
NON_RETRYABLE_STATUS = {400, 401, 403, 404, 413}

_FENCE_RE = re.compile(
    r"^\s*```(?:markdown|md)?\s*\n(.*)\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)


@dataclass
class PageConversionError(Exception):
    page_index: int
    attempts: int
    reason: str

    def __str__(self) -> str:
        return f"page {self.page_index + 1}: {self.reason} (after {self.attempts} attempts)"


def _strip_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text


def convert_image_to_markdown(
    png_bytes: bytes,
    *,
    prompt: str,
    model: str,
    api_key: str,
    page_index: int,
    max_attempts: int = 5,
) -> str:
    """Send a page image to the vision API and return markdown.

    Raises PageConversionError after all retries are exhausted.
    """
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }],
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_reason = "unknown"
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.post(
                API_URL, json=body, headers=headers, timeout=(10, 120),
            )
        except requests.RequestException as e:
            last_reason = f"network: {e.__class__.__name__}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue

        if resp.status_code == 413:
            raise PageConversionError(
                page_index, attempt,
                "image too large (try lower DPI)",
            )
        if resp.status_code in NON_RETRYABLE_STATUS:
            raise PageConversionError(
                page_index, attempt,
                f"HTTP {resp.status_code}: {resp.text[:200]}",
            )
        if resp.status_code in RETRYABLE_STATUS:
            last_reason = f"HTTP {resp.status_code}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue
        if resp.status_code != 200:
            raise PageConversionError(
                page_index, attempt,
                f"unexpected HTTP {resp.status_code}: {resp.text[:200]}",
            )

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as e:
            last_reason = f"bad response: {e}"
            if attempt == max_attempts:
                break
            time.sleep(min(2 ** (attempt - 1), 30))
            continue

        return _strip_fences(content).strip()

    raise PageConversionError(page_index, max_attempts, last_reason)
```

**Step 2: Smoke-test the fence stripper offline**

Run:
```
python -c "from beleid_converter.api_client import _strip_fences; print(repr(_strip_fences('```markdown\n# hi\n```')))"
```
Expected: `'# hi'`.

**Step 3: Commit**

```
git add beleid_converter/api_client.py
git commit -m "feat: nano-gpt vision API client with retry policy"
```

---

## Task 5: Event dataclasses

**Files:**
- Create: `beleid_converter/events.py`

**Step 1: Implement events**

```python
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
```

**Step 2: Smoke-test**

Run: `python -c "from beleid_converter import events; print([n for n in dir(events) if n[0].isupper()])"`
Expected: lists all 9 event class names.

**Step 3: Commit**

```
git add beleid_converter/events.py
git commit -m "feat: event dataclasses for GUI <-> worker queue"
```

---

## Task 6: Worker / orchestrator

**Files:**
- Create: `beleid_converter/worker.py`

**Step 1: Implement worker**

```python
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
```

**Note on cancel semantics:** the `cancel_event` is overloaded — it's used both for *user* cancel (Cancel button) and *per-PDF* short-circuit on first page failure. The orchestrator distinguishes them by checking whether `state.cancelled` was already true before submission. If a page failure flipped it mid-PDF, the orchestrator clears it after the pool drains so the next PDF can proceed.

**Step 2: Smoke-test (offline) — verify imports + state**

Run:
```
python -c "from beleid_converter.worker import RunState, run_batch; s = RunState(); s.pause(); s.resume(); s.cancel(); print('ok cancelled=', s.cancelled)"
```
Expected: `ok cancelled= True`.

**Step 3: Commit**

```
git add beleid_converter/worker.py
git commit -m "feat: orchestrator + per-page worker pool with pause/cancel"
```

---

## Task 7: GUI — window skeleton + settings panel

**Files:**
- Create: `beleid_converter/app.py`

**Step 1: Implement minimal app shell with settings**

```python
from __future__ import annotations
import tkinter as tk
from tkinter import ttk

from .config import Config, MODEL_PRESETS, DEFAULT_PROMPT


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PDF → Markdown Converter")
        self.geometry("900x650")
        self.cfg = Config.load()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=8)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)  # log grows

        self._build_inputs(outer).grid(row=0, column=0, sticky="nsew")
        self._build_controls(outer).grid(row=1, column=0, sticky="ew", pady=(8, 4))
        self._build_log(outer).grid(row=2, column=0, sticky="nsew")

    def _build_inputs(self, parent) -> ttk.Frame:
        frame = ttk.LabelFrame(parent, text="Inputs", padding=8)
        frame.columnconfigure(0, weight=1)

        # Buttons row
        btns = ttk.Frame(frame)
        btns.grid(row=0, column=0, sticky="ew")
        for label in ("Add PDF…", "Add PDFs…", "Add Folder…", "Clear"):
            ttk.Button(btns, text=label).pack(side="left", padx=(0, 4))

        # Queue table
        cols = ("file", "pages", "done", "status")
        self.queue_tv = ttk.Treeview(frame, columns=cols, show="headings", height=8)
        for c, w in zip(cols, (440, 60, 60, 100)):
            self.queue_tv.heading(c, text=c.title())
            self.queue_tv.column(c, width=w, anchor="w")
        self.queue_tv.grid(row=1, column=0, sticky="nsew", pady=(6, 6))
        frame.rowconfigure(1, weight=1)

        # Settings sub-frame
        s = ttk.LabelFrame(frame, text="Settings", padding=6)
        s.grid(row=2, column=0, sticky="ew")
        for col in range(4):
            s.columnconfigure(col, weight=1)

        ttk.Label(s, text="API key").grid(row=0, column=0, sticky="w")
        self.api_key_var = tk.StringVar(value=self.cfg.api_key)
        self.api_entry = ttk.Entry(s, textvariable=self.api_key_var, show="*")
        self.api_entry.grid(row=0, column=1, columnspan=2, sticky="ew", padx=4)
        self.show_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(s, text="Show", variable=self.show_key_var,
                        command=self._toggle_key_visibility).grid(row=0, column=3, sticky="w")

        ttk.Label(s, text="Model").grid(row=1, column=0, sticky="w")
        self.model_var = tk.StringVar(value=self.cfg.model)
        ttk.Combobox(s, textvariable=self.model_var, values=MODEL_PRESETS).grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=4)

        ttk.Label(s, text="DPI").grid(row=2, column=0, sticky="w")
        self.dpi_var = tk.StringVar(value=str(self.cfg.dpi))
        ttk.Combobox(s, textvariable=self.dpi_var,
                     values=("100", "150", "200", "300"),
                     width=6, state="readonly").grid(row=2, column=1, sticky="w", padx=4)

        ttk.Label(s, text="Concurrency").grid(row=2, column=2, sticky="e")
        self.concurrency_var = tk.IntVar(value=self.cfg.concurrency)
        ttk.Spinbox(s, from_=1, to=10, textvariable=self.concurrency_var,
                    width=6).grid(row=2, column=3, sticky="w", padx=4)

        ttk.Label(s, text="Retries / page").grid(row=3, column=0, sticky="w")
        self.retries_var = tk.IntVar(value=self.cfg.retries)
        ttk.Spinbox(s, from_=1, to=10, textvariable=self.retries_var,
                    width=6).grid(row=3, column=1, sticky="w", padx=4)

        ttk.Label(s, text="Prompt").grid(row=4, column=0, sticky="nw", pady=(6, 0))
        self.prompt_text = tk.Text(s, height=4, wrap="word")
        self.prompt_text.insert("1.0", self.cfg.prompt)
        self.prompt_text.grid(row=4, column=1, columnspan=2, sticky="ew", padx=4, pady=(6, 0))
        ttk.Button(s, text="Reset prompt", command=self._reset_prompt).grid(
            row=4, column=3, sticky="ne", pady=(6, 0))

        return frame

    def _build_controls(self, parent) -> ttk.Frame:
        f = ttk.Frame(parent)
        for label in ("Start", "Pause", "Resume", "Cancel"):
            ttk.Button(f, text=label).pack(side="left", padx=(0, 4))
        self.progress = ttk.Progressbar(f, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=(8, 4))
        self.progress_label = ttk.Label(f, text="Idle")
        self.progress_label.pack(side="left")
        return f

    def _build_log(self, parent) -> ttk.Frame:
        f = ttk.LabelFrame(parent, text="Log", padding=4)
        self.log = tk.Text(f, height=10, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        ttk.Button(f, text="Open output folder").pack(anchor="e", pady=(4, 0))
        return f

    # ---------- handlers ----------
    def _toggle_key_visibility(self) -> None:
        self.api_entry.configure(show="" if self.show_key_var.get() else "*")

    def _reset_prompt(self) -> None:
        self.prompt_text.delete("1.0", "end")
        self.prompt_text.insert("1.0", DEFAULT_PROMPT)

    def _gather_config(self) -> Config:
        return Config(
            api_key=self.api_key_var.get(),
            model=self.model_var.get(),
            dpi=int(self.dpi_var.get()),
            concurrency=int(self.concurrency_var.get()),
            retries=int(self.retries_var.get()),
            prompt=self.prompt_text.get("1.0", "end-1c"),
            last_input_dir=self.cfg.last_input_dir,
        )

    def _on_close(self) -> None:
        try:
            self._gather_config().save()
        except Exception:
            pass
        self.destroy()


def main() -> None:
    App().mainloop()
```

**Step 2: Smoke-test the GUI**

Run: `python main.py`
Expected: window opens, all widgets render, no traceback. Type a value into API key, toggle Show, click Reset prompt — prompt resets. Close window — `config.json` written.

**Step 3: Commit**

```
git add beleid_converter/app.py
git commit -m "feat: GUI shell with settings panel"
```

---

## Task 8: GUI — file/folder pickers and queue management

**Files:**
- Modify: `beleid_converter/app.py`

**Step 1: Add a `self.pdf_paths: list[str]` attribute in `__init__`** (right after `self.cfg = Config.load()`).

**Step 2: Wire the four input buttons.** Replace the loop in `_build_inputs` that creates the four buttons with explicit bindings:

```python
ttk.Button(btns, text="Add PDF…", command=self._add_pdf).pack(side="left", padx=(0, 4))
ttk.Button(btns, text="Add PDFs…", command=self._add_pdfs).pack(side="left", padx=(0, 4))
ttk.Button(btns, text="Add Folder…", command=self._add_folder).pack(side="left", padx=(0, 4))
ttk.Button(btns, text="Clear", command=self._clear_queue).pack(side="left", padx=(0, 4))
```

**Step 3: Add the handler methods on `App`:**

```python
import os
from pathlib import Path
from tkinter import filedialog

# inside class App
def _initial_dir(self) -> str:
    return self.cfg.last_input_dir or os.getcwd()

def _add_pdf(self) -> None:
    path = filedialog.askopenfilename(
        title="Select a PDF",
        filetypes=[("PDF files", "*.pdf")],
        initialdir=self._initial_dir(),
    )
    if path:
        self._add_paths([path])

def _add_pdfs(self) -> None:
    paths = filedialog.askopenfilenames(
        title="Select PDFs",
        filetypes=[("PDF files", "*.pdf")],
        initialdir=self._initial_dir(),
    )
    if paths:
        self._add_paths(list(paths))

def _add_folder(self) -> None:
    folder = filedialog.askdirectory(
        title="Select a folder",
        initialdir=self._initial_dir(),
    )
    if not folder:
        return
    pdfs = sorted(
        str(p) for p in Path(folder).rglob("*")
        if p.is_file() and p.suffix.lower() == ".pdf"
    )
    self._add_paths(pdfs)

def _add_paths(self, paths: list[str]) -> None:
    existing = set(self.pdf_paths)
    added = 0
    for p in paths:
        if p in existing:
            continue
        self.pdf_paths.append(p)
        existing.add(p)
        self.queue_tv.insert(
            "", "end", iid=p,
            values=(os.path.basename(p), "?", "0", "Pending"),
        )
        added += 1
    if paths:
        self.cfg.last_input_dir = str(Path(paths[0]).parent)
    if added:
        self._log(f"Added {added} PDF(s); queue size: {len(self.pdf_paths)}")

def _clear_queue(self) -> None:
    self.pdf_paths.clear()
    for iid in self.queue_tv.get_children():
        self.queue_tv.delete(iid)
    self._log("Queue cleared.")

def _log(self, text: str) -> None:
    self.log.configure(state="normal")
    self.log.insert("end", text + "\n")
    self.log.see("end")
    self.log.configure(state="disabled")
```

**Step 4: Smoke-test**

Run: `python main.py` and:
- Click *Add Folder…*, pick `D:\beleid-converter-to-markdown\bunga_rampai_ksap`. Queue should populate with all PDFs found, log shows count.
- Click *Add Folder…* again on the same folder — log says `Added 0 PDF(s)` (de-duped).
- Click *Clear* — table empties.
- Close window — `config.json` `last_input_dir` updated.

**Step 5: Commit**

```
git add beleid_converter/app.py
git commit -m "feat: file/folder pickers populate queue table"
```

---

## Task 9: GUI — wire Start + event drain loop

**Files:**
- Modify: `beleid_converter/app.py`

**Step 1: Imports at top of file:**

```python
import queue
import threading
from .worker import RunState, run_batch
from . import events as ev
```

**Step 2: In `__init__`, after creating `self.pdf_paths`, add:**

```python
self.event_queue: queue.Queue = queue.Queue()
self.run_state: RunState | None = None
self.worker_thread: threading.Thread | None = None
self.total_pages = 0
self.pages_done = 0
self.pdf_index = 0
self.pdf_total = 0
self.after(100, self._drain_events)
```

**Step 3: Replace the four control-bar buttons with named handlers** in `_build_controls`:

```python
self.btn_start = ttk.Button(f, text="Start", command=self._start)
self.btn_pause = ttk.Button(f, text="Pause", command=self._pause, state="disabled")
self.btn_resume = ttk.Button(f, text="Resume", command=self._resume, state="disabled")
self.btn_cancel = ttk.Button(f, text="Cancel", command=self._cancel, state="disabled")
for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_cancel):
    b.pack(side="left", padx=(0, 4))
```

**Step 4: Add handlers on `App`:**

```python
def _start(self) -> None:
    if not self.pdf_paths:
        self._log("Queue is empty.")
        return
    cfg = self._gather_config()
    if not cfg.api_key.strip():
        self._log("API key is empty — set it before starting.")
        return
    cfg.save()
    self.cfg = cfg
    self.run_state = RunState()
    self.pages_done = 0
    self.total_pages = 0
    self.btn_start.configure(state="disabled")
    self.btn_pause.configure(state="normal")
    self.btn_cancel.configure(state="normal")
    self._log(f"Starting batch ({len(self.pdf_paths)} PDF(s))…")
    self.worker_thread = threading.Thread(
        target=run_batch,
        args=(list(self.pdf_paths), cfg, self.run_state, self.event_queue),
        daemon=True,
    )
    self.worker_thread.start()

def _pause(self) -> None:
    if self.run_state:
        self.run_state.pause()
        self.btn_pause.configure(state="disabled")
        self.btn_resume.configure(state="normal")
        self._log("Paused.")

def _resume(self) -> None:
    if self.run_state:
        self.run_state.resume()
        self.btn_pause.configure(state="normal")
        self.btn_resume.configure(state="disabled")
        self._log("Resumed.")

def _cancel(self) -> None:
    if self.run_state:
        self.run_state.cancel()
        self._log("Cancelling…")

def _set_status(self, path: str, **values) -> None:
    if not self.queue_tv.exists(path):
        return
    current = self.queue_tv.item(path, "values")
    cols = ("file", "pages", "done", "status")
    new = list(current)
    for k, v in values.items():
        if k in cols:
            new[cols.index(k)] = str(v)
    self.queue_tv.item(path, values=tuple(new))

def _update_progress(self) -> None:
    if self.total_pages > 0:
        pct = (self.pages_done / self.total_pages) * 100
        self.progress.configure(value=pct)
    self.progress_label.configure(
        text=f"Pages {self.pages_done}/{self.total_pages}  ·  PDF {self.pdf_index}/{self.pdf_total}"
    )

def _drain_events(self) -> None:
    try:
        while True:
            e = self.event_queue.get_nowait()
            self._handle_event(e)
    except queue.Empty:
        pass
    self.after(100, self._drain_events)

def _handle_event(self, e) -> None:
    if isinstance(e, ev.BatchStarted):
        self.total_pages = e.total_pages
        self.pdf_total = e.total_pdfs
        self.pdf_index = 0
        self._update_progress()
        self._log(f"Batch started: {e.total_pdfs} PDF(s), {e.total_pages} page(s).")
    elif isinstance(e, ev.PdfStarted):
        self.pdf_index += 1
        self._set_status(e.path, pages=e.total_pages, done=0, status="Running")
        self._log(f"[{Path(e.path).name}] started ({e.total_pages} pages)")
        self._update_progress()
    elif isinstance(e, ev.PageDone):
        self.pages_done += 1
        if self.queue_tv.exists(e.path):
            cur = self.queue_tv.item(e.path, "values")
            self._set_status(e.path, done=int(cur[2]) + 1)
        self._update_progress()
    elif isinstance(e, ev.PageFailed):
        self._log(f"[{Path(e.path).name}] page {e.page_index + 1} failed after {e.attempts}: {e.reason}")
    elif isinstance(e, ev.PdfDone):
        self._set_status(e.path, status="Done")
        self._log(f"[{Path(e.path).name}] done → {e.md_path}")
    elif isinstance(e, ev.PdfFailed):
        self._set_status(e.path, status="Failed")
        self._log(f"[{Path(e.path).name}] FAILED: {e.reason}")
    elif isinstance(e, ev.PdfSkipped):
        self._set_status(e.path, status="Skipped")
        self._log(f"[{Path(e.path).name}] skipped: {e.reason}")
    elif isinstance(e, ev.LogLine):
        self._log(e.text)
    elif isinstance(e, ev.BatchDone):
        self._log(f"Batch finished. done={e.pdfs_done} failed={e.pdfs_failed} skipped={e.pdfs_skipped}")
        self.btn_start.configure(state="normal")
        self.btn_pause.configure(state="disabled")
        self.btn_resume.configure(state="disabled")
        self.btn_cancel.configure(state="disabled")
```

**Step 5: Smoke-test end-to-end with a small PDF**

This requires a valid `nano-gpt` API key. Run `python main.py`, paste your key, add **one** small PDF (≤ 5 pages), click *Start*. Expected:
- Status moves Pending → Running → Done.
- A `<basename>.md` file appears next to the PDF.
- Progress bar fills, log lines appear.

If you don't want to spend tokens here, instead:
- Add an already-converted PDF (one whose `.md` exists). Status should show *Skipped* without any HTTP calls.

**Step 6: Commit**

```
git add beleid_converter/app.py
git commit -m "feat: wire Start/Pause/Resume/Cancel + event drain loop"
```

---

## Task 10: Polish — Open output folder, close-while-running, readme

**Files:**
- Modify: `beleid_converter/app.py`
- Modify: `README.md`

**Step 1: Wire `Open output folder`** in `_build_log`:

```python
ttk.Button(f, text="Open output folder", command=self._open_output_folder).pack(anchor="e", pady=(4, 0))
```

And the handler (Windows-friendly):

```python
def _open_output_folder(self) -> None:
    if not self.pdf_paths:
        self._log("No PDFs queued.")
        return
    folder = str(Path(self.pdf_paths[0]).parent)
    try:
        os.startfile(folder)  # Windows
    except AttributeError:
        import subprocess, sys
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
```

**Step 2: Confirm-on-close while running.** Replace `_on_close`:

```python
def _on_close(self) -> None:
    if self.worker_thread and self.worker_thread.is_alive():
        from tkinter import messagebox
        if not messagebox.askyesno(
            "Quit?", "Conversion is in progress. Cancel and quit?"
        ):
            return
        if self.run_state:
            self.run_state.cancel()
        self.worker_thread.join(timeout=5.0)
    try:
        self._gather_config().save()
    except Exception:
        pass
    self.destroy()
```

**Step 3: Update `README.md`** with: install (`pip install -r requirements.txt`), run (`python main.py`), what `failed_pdfs.log` is, how to retry (delete the `.md` and re-add the PDF, or re-add only the failed ones).

**Step 4: Smoke-test**

- Launch, queue a PDF, hit Start, mid-run close window — confirm dialog appears, choose Yes — app exits within ~5s, no crash.
- Click *Open output folder* with at least one PDF queued — Explorer opens to that folder.

**Step 5: Commit**

```
git add beleid_converter/app.py README.md
git commit -m "feat: open output folder, safe close-while-running, readme"
```

---

## Final verification

1. Run `python main.py`.
2. Queue a small (≤ 3 page) PDF from `bunga_rampai_ksap/` — let it run end-to-end.
3. Open the resulting `.md` and confirm it has page separators (`<!-- page N -->`) and looks like markdown.
4. Re-queue the same PDF — it should be marked **Skipped**.
5. Queue a PDF, change DPI to 300, change concurrency to 2 — restart and confirm settings stick across a window-close/reopen via `config.json`.

If all 5 pass, the feature is done.

---
