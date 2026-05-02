# PDF → Markdown Converter

A tkinter desktop app that converts PDFs to Markdown files by rendering each page with PyMuPDF and sending the image to the nano-gpt vision API.

## How to run

```bash
pip install -r requirements.txt
python main.py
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
