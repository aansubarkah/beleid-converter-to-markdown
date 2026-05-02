from __future__ import annotations
import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .config import Config, MODEL_PRESETS, DEFAULT_PROMPT


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PDF → Markdown Converter")
        self.geometry("900x650")
        self.cfg = Config.load()
        self.pdf_paths: list[str] = []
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

    def _on_close(self) -> None:
        try:
            self._gather_config().save()
        except Exception:
            pass
        self.destroy()


def main() -> None:
    App().mainloop()
