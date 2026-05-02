from __future__ import annotations
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import events as ev
from .config import Config, MODEL_PRESETS, DEFAULT_PROMPT
from .worker import RunState, run_batch


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PDF → Markdown Converter")
        self.geometry("900x650")
        self.cfg = Config.load()
        self.pdf_paths: list[str] = []
        self.event_queue: queue.Queue = queue.Queue()
        self.run_state: RunState | None = None
        self.worker_thread: threading.Thread | None = None
        self.total_pages = 0
        self.pages_done = 0
        self.pdf_index = 0
        self.pdf_total = 0
        self.after(100, self._drain_events)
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
        ttk.Button(btns, text="Add PDF…", command=self._add_pdf).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Add PDFs…", command=self._add_pdfs).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Add Folder…", command=self._add_folder).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Clear", command=self._clear_queue).pack(side="left", padx=(0, 4))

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
        self.btn_start = ttk.Button(f, text="Start", command=self._start)
        self.btn_pause = ttk.Button(f, text="Pause", command=self._pause, state="disabled")
        self.btn_resume = ttk.Button(f, text="Resume", command=self._resume, state="disabled")
        self.btn_cancel = ttk.Button(f, text="Cancel", command=self._cancel, state="disabled")
        for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_cancel):
            b.pack(side="left", padx=(0, 4))
        self.progress = ttk.Progressbar(f, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=(8, 4))
        self.progress_label = ttk.Label(f, text="Idle")
        self.progress_label.pack(side="left")
        return f

    def _build_log(self, parent) -> ttk.Frame:
        f = ttk.LabelFrame(parent, text="Log", padding=4)
        self.log = tk.Text(f, height=10, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        ttk.Button(f, text="Open output folder", command=self._open_output_folder).pack(anchor="e", pady=(4, 0))
        return f

    # ---------- file pickers ----------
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

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------- controls ----------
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

    def _on_close(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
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


def main() -> None:
    App().mainloop()
