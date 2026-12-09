# OCR rebuild: technology and migration record

Status: IN PROGRESS — not production ready, not yet license-cleared. The original-reference folder is a separate snapshot for study, not the rebuilt application; it still contains PyMuPDF and references to Ghostscript. Never deploy it as the replacement.

## Goal and boundaries
Build an independently tested equivalent of the existing court filing workflow, retaining page order, searchable text, page geometry, and original inputs. Original project is read-only. This snapshot excludes virtual environments, private configuration, customer input/output, logs, and generated files.

## Proposed technology
- Python 3.11+: application language; existing workflow uses Python.
- pypdfium2 (Apache-2.0 OR BSD-3-Clause; PDFium and its bundled dependencies carry their own licenses): render pages and inspect text. Review exact wheel notices before distribution. https://pypdfium2.readthedocs.io/en/stable/readme.html
- Tesseract OCR (Apache-2.0): local OCR and searchable PDF output. Review language pack licenses. https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE and https://tesseract-ocr.github.io/tessdoc/FAQ
- pypdf (BSD-3-Clause): assemble pages and read/search text. https://pypi.org/project/pypdf/
- Pillow (MIT-CMU): image handling. The installed Pillow 13.0.0 Windows wheel was inspected locally: it reports bundled libtiff 4.7.2 and includes the libtiff permission/warranty notice plus the BSD-style Lempel-Ziv & Welch notice in `pillow-13.0.0.dist-info/licenses/LICENSE`. These are permissive notices, not an MPL exception; retain the bundled license file when distributing the wheel. Other wheels/platforms still require separate review. https://pillow.readthedocs.io/en/stable/installation/basic-installation.html
- pikepdf (MPL-2.0, qpdf Apache-2.0): `split_to_limit` now uses `pypdf`; pikepdf remains only for `compact`, whose unreferenced-resource removal and object-stream generation `pypdf 6.21.4` cannot reproduce. Removal from `ocr-rebuild` and its MPL exception is **not currently proposed**. The Spike B Pillow JPEG/G4 + pypdf compression paths and the Stage 1 engine do not require pikepdf. Reconsider removal only after a tested replacement for `compact` lands. https://github.com/pikepdf/pikepdf/blob/main/README.md
- ReportLab open-source edition (BSD): candidate for generated covers, pagination, and stamps; test font and layout support. https://pypi.org/project/reportlab/
- PaddleOCR: optional research candidate, not selected for production. Its source is Apache-2.0; review individual model weights and dependencies and compare accuracy and cost before adoption. https://github.com/PaddlePaddle/PaddleOCR

Free software does not remove hosting, computing, maintenance, or license-notice obligations. Pin and review exact versions, transitive dependencies, models, fonts, and container packages before deployment. No benchmark proves one engine best for every document.

## Existing application inventory
court_ocr/ocr_engine.py uses PyMuPDF to inspect, render, generate searchable pages, and join output. pdf_ops.py handles images, merging, text, covers, compression, pagination, bookmarks, and splitting. stamp.py, optimize.py, pipeline.py and the GUI also use PyMuPDF. The installed pdf2docx 0.5.13 explicitly depends on PyMuPDF; its own MIT license does not remove that dependency. Ghostscript is present in optional compression and deployment scripts and needs a separate licensing decision.

## Migration map and completion gates
1. OCR/searchable PDFs: PDFium renders for Tesseract and maps the invisible text layer back to the original PDF page. Generated fixtures pass checks for visible appearance and text placement on cropped scans at all four page rotations. Representative document and multilingual quality checks remain. IN PROGRESS.
2. Merge/images/bookmarks: basic prototype implemented; compare output with original and test multipage images. IN PROGRESS.
3. Covers/index/pagination/stamps: simple ASCII cover, numbering and image stamp prototyped; Unicode, index and visual comparisons remain. IN PROGRESS.
4. Compression/splitting: basic page-count splitting and lossless content stream compression prototyped; size limits, bookmarks, target compression and no lost pages remain to test. IN PROGRESS.
5. PDF-to-Word: replace pdf2docx or explicitly defer feature; evaluate output fidelity and licenses. NOT STARTED.
6. GUI/CLI/web worker and deployment: integrate only after core tests; remove direct and transitive restricted dependencies, setup references and containers. NOT STARTED.
7. Run dependency/license inventory and full regression, real English/Hindi/Marathi court scans with ground truth and independent page review. NOT STARTED.

## Safety and acceptance
Never overwrite inputs. Do not silently drop pages or label a failed OCR as successful. Test source and output page count/order, dimensions, visible content, existing text, searchable text, time/memory, quality and error handling. Ensure temporary documents are private and removed. Use masked test files, never upload case documents to an external service without authorization. No guarantees of perfect OCR; court documents require review.
