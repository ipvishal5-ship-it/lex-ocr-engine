# Court PDF workflow prototype

## Stage 1 `court_ocr` package

The `court_ocr` package implements offline merge, adaptive compression/split, and deterministic document/part reporting. It preserves user order and Unicode filenames, enforces 42 pages and 19.6 MiB per part, steps through JPEG 200/75, 150/65, 120/50, then eligible-page-only G4, and fails without publishing partial results when nothing fits. Digital-text pages are not rasterized. `report.csv` records document and part ranges, bytes, SHA-256, compression level, and OCR coverage when available; OCR is blank in Stage 1 because OCR is not run.

From this folder, a Stage 1 CLI run is:

```bash
python -m court_ocr.cli /path/to/documents -o /path/to/results -c "Case" --no-ocr --set paths.work=/path/to/work
```

Cover/index, OCR, pagination, seal, and filing approval are not implemented in Stage 1; enabling them raises an explicit error. See `../STAGE1-REPORT.md` for interface differences and test evidence. The legacy `pdf_workflow.split_to_limit` now uses `pypdf`; `pikepdf` remains only for `compact` because `pypdf` cannot reproduce its resource cleanup and object streams.

## Desktop test app on this computer

Double-click `Start OCR Rebuild.bat` in the parent folder. Select a tool, choose input files, set its options, and choose a new output PDF or split folder. For merge, reorder the inputs with the buttons. After processing, use **Open result** to view the PDF or the split-output folder. Keep the window open until the background job finishes. The elapsed timer shows total running time. Page percentages show how much of the current step has finished, including pages that already have text.

**OCR workers** controls how many scanned pages Tesseract can read at once. Set it in **Prepare a case** or **PDF tools → OCR**. The desktop defaults to four workers on computers with at least four logical CPUs, and you can choose one to six. The result keeps the original page order even when pages finish in a different order. The command-line equivalent is `--workers 4`.

The OCR timeout is per scanned page, not a limit on the whole document. It defaults to 600 seconds and can be changed in **Prepare a case** or the OCR tool. If a page exceeds the limit, the job stops and names the page; it does not silently skip it or publish an incomplete output. A long timeout does not guarantee a difficult page will succeed.

The desktop layout follows the original KattyVision workspace. **Prepare a case** collects PDFs and images recursively in natural filename order, joins them, and runs the selected title page, OCR, page-numbering, seal, split and compact steps. Choose a results folder outside the documents folder; each run creates a new `<case>_prepared` folder and refuses to replace an existing one. The seal image must be outside the documents folder. If enabled, the title page is a simple title, not an indexed contents page. With Split enabled and a nonzero MB limit (one MB is 1,000,000 bytes), each part is measured and kept under both the page and size limits without resampling page images. If a single page cannot fit, the job stops without publishing. With Split disabled, an oversized result also stops without publishing. The seal check rejects placements where the target rectangle contains dark marks; it can flag harmless marks and cannot guarantee that every overlap is detected. The workflow rejects PDFs containing a signature byte-range marker because rewriting them would invalidate signatures. OCR uses the shared worker count, language and DPI settings. Inspect pages, OCR text, seals and portal limits before use.

Compared with the original automation, batch processing, cancellation, the indexed contents page, page-map splitting, target-size image compression, weak-page OCR retries, advanced positioning and per-step progress are not yet implemented. Page numbering and sealing reject rotated or cropped pages. In-app preview, saved settings and PDF-to-Word conversion are also not implemented. Size-based split PDFs do not preserve document-level bookmarks or forms; review document structure before relying on them.

The launcher uses the existing Python environment and language data on this computer plus the rebuild's local `work/deps` directory. It is not an installer or a portable release. To set up another computer, install the requirements into its own Python environment and Tesseract plus language data, then run `python desktop_app.py`. No source documents are uploaded by this app.

This experimental command-line workflow renders pages for Tesseract and adds invisible text to the original PDF pages. PDFium maps text coordinates back to the original page, accounting for its rotation and visible crop. See the sample comparison for test coverage and release blockers.

Install Python dependencies from requirements.txt in a separate virtual environment and install Tesseract with the required language data. Example:

```
python ocr_prototype.py input.pdf new-output.pdf --tesseract tesseract --language eng --dpi 300
python cli.py ocr input.pdf searchable-hindi.pdf --language eng+hin+mar --tessdata /path/to/tessdata
python cli.py ocr input.pdf searchable-marathi.pdf --language eng+hin+mar --tessdata /path/to/tessdata
python cli.py --help
python cli.py compact searchable.pdf searchable-compact.pdf
python cli.py photos bundle.pdf photo1.jpg photo2.jpg photo3.jpg
```

It passes through pages with at least 30 extractable characters and OCRs the others, fails on encrypted files, and refuses to overwrite output. OCR failure stops the job rather than silently dropping pages. It creates a temporary PDF in the output folder and publishes it with a non-overwriting rename on Windows or a hard link elsewhere. It does not modify the input. Run `python test_prototype.py` to check rendered pixels and text placement on generated scans.

Use `eng+hin+mar` for any document that may hold Hindi or Marathi, with English first. In the synthetic benchmark it was best or level for all three languages. Hindi alone, or Hindi before English, read only about a quarter of ordinary digits correctly, because Tesseract takes them for Hindi letters. The order you give is used as it is. All the language packs must be in the selected folder. **Prepare a case** and the desktop app now start with all three when the packs are there.

Each page is slightly smoothed before OCR, which joins the broken strokes of photocopies. Only the temporary picture Tesseract reads is smoothed; the page in the PDF never changes.

**Numbers need care.** On synthetic photocopies about a third of dates, amounts and case numbers were still wrong in the search text, and some looked perfectly normal. The filing check notes the numbers OCR was unsure of, but not every wrong one. Always copy a number from the page, not from the search text. To repeat the measurement or compare settings:

```
python ocr_benchmark.py --settings eng+mar eng+hin+mar
```

`photos` turns phone photos into one PDF with one A4 page per photo, in the order given: it finds each page in its photo, undoes the camera angle and evens out the light (`photo_scan.py`). When a page's edges are not found with confidence, that photo is kept whole. It prints retake hints (blurry, glare, dark) for each page, refuses to overwrite a file and writes nothing if any photo cannot be read. Run `ocr` on the result to make it searchable. Thresholds are tuned on synthetic photos and still need checking on real phone photos.

**Prepare a case** also writes `Check before filing.html` beside the finished files. It lists only the pages a person should open, with links: weak OCR, no searchable text, blurry, too dark, blank, or the same page twice. It also lists what must be fixed: a page count that differs from the originals, a file over the size or page limit, and index page numbers that do not match where the documents are. Checks that could not run are named. To check any finished files:

```
python cli.py check report.html part1.pdf part2.pdf --originals 1.pdf 2.pdf --max-mb 20
```

It only reads the PDFs, and exits with 1 when something must be fixed. OCR confidence is available only from **Prepare a case**, which has the scores from its own OCR step. The confidence limit (90) and the other thresholds in `filing_check.py` come from synthetic English, Hindi and Marathi pages and need checking on real scans. It cannot detect swapped pages, or a sheet scanned twice unless both copies are identical. Court limits differ and change, so confirm the limit for each filing.

To check the scanner on real phone photos, put them in a folder outside this repository and run:

```
python photo_report.py path/to/photos path/to/new-report-folder --hide-names
```

It writes `report.csv`, one row per photo with numbers only: whether the page was found, the seconds taken, how sure it was, why a page was missed, and the retake hints. With `--hide-names` the CSV holds no file names and no picture content, so it can be shared to tune the scanner. Add `--overlays` to also save a small copy of each photo with the page found drawn in green (red frame: whole photo kept); those show the paper, so keep them to yourself. The report folder must be new and outside both the photo folder and any git checkout. Photos are only read.

The CLI also offers merge, split, compress, cover, paginate and stamp commands. Cover titles are ASCII only. Pagination and stamping still reject rotated or cropped pages. Split uses page counts and may leave already-written parts if a later part fails. Compression is limited to content streams. The 30-character heuristic can skip pages containing both digital text and scanned content. Existing PDF bookmarks, metadata, signatures, annotations and form behavior still need verification. See [sample comparison](../SAMPLE-COMPARISON.md) for test results and language limitations.

`compact` uses pikepdf to remove unreferenced resources and rewrite the PDF without resampling its images. It rejects files containing a PDF signature byte-range marker and refuses to overwrite a file. Its effect depends on the PDF. Review pikepdf's MPL-2.0 license and the licenses of its bundled libraries before distribution.
