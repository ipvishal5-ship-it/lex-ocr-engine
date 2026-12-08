# Full case OCR verification

This local run uses the separate OCR rebuild with Tesseract at 300 DPI and the `eng+mar` language setting. The source contains 278 pages. The rebuild attempts OCR on pages with fewer than 30 extractable characters. It uses the original PDF pages for the visible content and adds invisible text for search.

The verification compares the input and output page counts, rendered pixels at 72 DPI, and extractable text. Low text counts flag pages for review. Some flagged pages may contain only diagrams, signatures, or stamps. Searchable text is useful for navigation, and legal or financial fields should be checked against the visible page.

## Results

- **Page fidelity.** All 278 output pages rendered pixel-for-pixel identically to their source pages at 72 DPI, including pages 271 and 272. The SHA-256 fingerprint of the source matched before and after the run.
- **Text.** Of the 195 pages selected for OCR, 190 gained extractable text. All 83 pages above the original text threshold retained identical extracted text. In total, 273 output pages contain extractable text.
- **Runtime.** Preparation and OCR took 7 minutes 24 seconds with six workers and one Tesseract thread per worker. The full run, including assembly and verification, took 12 minutes 14 seconds.
- **File size.** The searchable copy is 186.3 MB (186,290,597 bytes), up from 96.6 MB (96,586,344 bytes). The batch assembly imports OCR content and resources into a clone of the source. Resource deduplication needs testing before adopting this assembly for web jobs.
- **Document structure.** The PDF retained its AcroForm entry. Form behavior was outside the verification. Neither file had outline entries.

## Pages to review

- **No extractable text:** 132, 134, 142, 144, and 180.
- **Fewer than 30 extractable characters:** 89, 146, 176, 178, 182, 187, 212, and 250.
- **Field spot checks:** Page 23 matched three of four fields and missed the exact reference. Page 271 matched three of four and missed the exact amount. Page 272 matched all four checked Marathi fields.

The [searchable PDF](case-searchable.pdf) is for lookup and review. Use the source pages to confirm references, dates, amounts, and names before relying on the extracted text.

## Size and timing investigation

The [compacted searchable PDF](case-searchable-compact.pdf) is 97,429,461 bytes (97.4 MB). Using pikepdf to remove unused resources and rewrite object streams reduced the earlier 186,290,597-byte output in 7.14 seconds. All 278 pages rendered identically at 72 DPI and had identical extracted text compared with the earlier OCR output. This does not independently verify form behavior or OCR accuracy. The earlier flagged pages and field misses still need review.

On a separate 13-page sample, a single worker spent 16.0 seconds rendering and saving the OCR images, 209.3 seconds running Tesseract, 2.4 seconds overlaying text, and 0.5 seconds saving. Total conversion wall time was 230.6 seconds. Another verification was running concurrently, so these are diagnostic figures rather than an isolated performance benchmark. They show that recognition is the main cost on this sample. The full-case six-worker timing above remains the measured full-run result; no full-document OCR speedup has been verified.

## Worker and resolution comparison

The same 13 sample pages were processed using one Tesseract thread per worker. At 300 DPI, one worker took 147.95 seconds, four took 54.53 seconds, and six took 57.14 seconds. Extracted text was identical for all 13 pages across those three runs. At 200 DPI, four workers took 60.19 seconds and extracted text differed on every page. Text similarity is not an accuracy measurement; the sample has no complete independently transcribed ground truth. The runs were performed once, sequentially, and timings can vary with machine load.

The full document was then run again at 300 DPI with four workers. Preparation and OCR took 552.1 seconds, versus 443.8 seconds in the earlier six-worker run. Total time including assembly and verification was 798.1 seconds. All 278 pages rendered identically to the source at 72 DPI; 190 of 195 selected pages gained text, 83 digital pages retained their extracted text, and the source fingerprint was unchanged. These full runs were conducted at different times, so the timing difference is indicative rather than a controlled repeated benchmark. Six workers remain the starting setting for this machine; reducing resolution or claiming a speedup is not supported by this test.

An exact comparison of extracted text from the two full OCR outputs found no differences across all 278 pages. This confirms consistency between the two runs, not correctness against the source document.
