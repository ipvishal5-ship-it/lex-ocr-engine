# Lex OCR engine: read this first

This repo is the licence-clean document engine behind Kairologic Lex: OCR, merge, split, compress, paginate, seal and page clean-up for court e-filing bundles. The web app that calls it is a separate private repo, kairologic2.0 (`LawDesk-main/`). That repo's `CLAUDE.md` and `docs/BRAIN.md` hold the full product context, decisions and roadmap.

- Code lives in `prototype/`: `court_ocr/` (stage 1 pipeline), `pdf_workflow.py` (merge, split, stamp, paginate, normalise pages, deskew), and `ocr_prototype.py` (Tesseract OCR with a per-page confidence score).
- Active branch: `stage1-document-engine`.
- **Licences:** use permissive dependencies only (pypdfium2, Tesseract, pypdf, Pillow, reportlab, pikepdf). Never add PyMuPDF/fitz, Ghostscript, Apryse or ocrmypdf. `test_stage1.py` enforces this.
- **Never lose or reorder a page**, and never overwrite the input file.
- **This repo is public.** Never commit real case papers or client names; tests use synthetic pages.
- Tests: `python -m pytest -q test_stage1.py` and `python test_workflow.py`.
