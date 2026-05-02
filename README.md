# PDF → Markdown Converter

A tkinter desktop app that converts PDFs to Markdown files by rendering each page with PyMuPDF and sending the image to the nano-gpt vision API.

## How to run

```bash
pip install -r requirements.txt
python main.py
```

## Retry failures

Delete the `.md` file next to the failed PDF and re-add it to the queue, or re-add only the failed PDFs listed in `failed_pdfs.log`.
