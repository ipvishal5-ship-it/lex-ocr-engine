# Sample comparison: OCR replacement

These are development observations, not a production approval or an accuracy guarantee. Original application files were read without modification. Temporary test PDFs were deleted after each run.

## Mixed synthetic PDFs

On the original project's `phase0/samples/case_20` exhibit 1 (five pages, two scanned), at 200 DPI and one original worker, the original took 1.97 seconds and the replacement 2.19 seconds. On exhibit 3 (ten pages, five scanned), they took 3.12 and 6.23 seconds respectively. Timings are single runs on this computer, not a benchmark of expected production performance.

All 15 replacement output pages had the same rendered pixels as their input at the tested 72 DPI rendering scale. Extracted text compared with the original had sequence similarity of 1.000 for digital pages and 0.997–0.998 for scanned pages. Similarity to the old engine is not comparison against ground truth. File sizes and timings may vary with documents and hardware.

## Language fixture check

One synthetic image fixture per language from the original project's `phase0/samples/ocr_accuracy` was converted to a PDF and processed at 300 DPI using the project's local Tesseract language packs. Sequence similarity to its supplied reference text was English 1.000, Hindi 0.716, and Marathi 0.914. Sequence similarity is not a character error rate or a guarantee of accuracy; differences may include Unicode normalization and recognition errors. These results require inspection and a larger representative set, particularly for Hindi and Marathi.

The test environment has Tesseract 5.4.0.20240606. The system installation only lists English and orientation data, so the test used the project's separate `phase0/tessdata` folder. The prototype accepts `--tessdata` and checks all requested language packs before processing.

## Expanded Hindi and Marathi benchmark

The expanded benchmark used ten fixtures per language and measured character error rate (insertions, deletions and substitutions divided by reference characters). It normalized Unicode to NFC and collapsed whitespace. The fixtures repeat the same five body lines for each language with different page headers, so this is a controlled regression suite.

On the original PNG fixtures in automatic segmentation mode, character error rates were 14.97% for Hindi and 12.18% for Marathi. Tesseract's raw text and the output from both PDF readers gave the same aggregate error rates. The errors were present in recognition, including missed digits and misplaced vowel signs.

The original fixture generator uses Pillow and the local Pillow build lacks RAQM complex-script shaping. The Windows fixture generator renders the same references with Windows text shaping and Nirmala UI for Devanagari. The shaped PNGs gave 4.04% Hindi and 3.99% Marathi character error with the existing packs. Passing the shaped pages through the complete searchable-PDF workflow with those packs gave 4.04% and 4.23%, respectively. English gave zero errors in these runs.

Across the same shaped PDFs, changing to `eng+hin` and `eng+mar` reduced full-pipeline character error to 0.00% and 0.68% with the existing packs. With the upstream [tessdata_best 4.1.0 packs](https://github.com/tesseract-ocr/tessdata_best/releases/tag/4.1.0), the bilingual results were 0.00% and 0.34%. The bilingual setting made the larger difference. Keep it selectable per document and validate it on varied masked scans, especially dates, case numbers, amounts and names.

To reproduce, run `make_shaped_fixtures.ps1 -ReferenceRoot <ocr_accuracy folder> -OutputRoot <new folder>` with Windows PowerShell, then run `python check_languages.py <new folder> <tessdata folder> --tesseract <executable> --pipeline`. Omit `--pipeline` to compare Tesseract raw output and both PDF readers. Use `--english-first` to test English alongside each Devanagari model.

## Synthetic court pages, scanned at different qualities

`prototype/ocr_benchmark.py` makes Hindi, Marathi and English pages with random dates, amounts and case numbers, in several fonts and with Latin or Devanagari digits. It then worsens them like real scans and runs the full OCR step. The table compares the earlier behaviour (`eng+mar`, no smoothing) with the current one (`eng+hin+mar`, light smoothing), on 12 pages per language that were not used to choose the settings. Each cell is character error rate / share of numbers read exactly right.

| Page | Earlier, all scans | Now, all scans | Earlier, photocopies | Now, photocopies |
|---|---|---|---|---|
| Hindi | 4.7% / 78% | 1.3% / 86% | 9.2% / 39% | 2.7% / 65% |
| Marathi | 4.2% / 83% | 1.7% / 92% | 14.1% / 45% | 6.3% / 76% |
| English | 0.8% / 86% | 0.6% / 89% | 2.1% / 59% | 1.7% / 67% |

OCR took about 15% longer per page. The larger "best" language packs gave no overall gain once smoothing was on. Reproduce the current column with `python ocr_benchmark.py --settings eng+hin+mar --first 100 --pages 3`. These are typed synthetic pages, so real scans, old legal fonts, tables, stamps and handwriting will do worse.

## Remaining release blockers

The OCR regression test now covers synthetic cropped scans with 0°, 90°, 180°, and 270° page rotations. It checks identical rendered pixels at 72 DPI and verifies the position of the first recognized character against the visible scan. Pagination and stamping still require separate geometry support.

Representative masked real documents, Unicode extraction and normalization, pages containing both image and digital text, broader text positioning, signatures, forms, bookmarks, full workflow parity, throughput under load, and the license inventory remain release blockers.
