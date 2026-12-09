# Mixed-Quality Manifest Warning & Part-Size Trade-Off (Stage 1b item 5)

## What was added

`court_ocr.pipeline.PipelineReport.to_manifest()` now appends two lawyer-visible warnings to the manifest (LawDesk reads `warnings` unchanged — no LawDesk code changed):

1. **Across parts** — when any part falls below the top ladder level:
   `"Mixed output quality: parts use jpeg_150_65, jpeg_200_75; top-level jpeg_200_75 was not achievable within the size cap"`
2. **Within a part** — when G4 and JPEG 120/50 coexist in one file:
   `"Parts mix G4 and JPEG 120/50 within one file: <part names>"`

Both are also carried in `report.csv` per-part warnings and the summary `compression_level` column, and LawDesk's existing review UI already renders soft warnings for lawyer acknowledgement.

## Trade-off note: more, smaller parts at higher quality

Splitting into **more, smaller parts at a higher ladder level** (e.g. 12 parts of ~14 pages at jpeg_200_75 instead of 7 parts of 42 pages stepping down to jpeg_150_65) buys quality but costs real operational overhead:

- **Quality:** 200 DPI/q75 keeps fine print, faint signatures, and thin table rules legible after portal-side re-compression; 150/65 measurably softens 1-px strokes (spike OCR similarity 0.9646 vs 0.9472 on synthetic pages). G4 keeps bilevel text razor-sharp but destroys colour stamps entirely.
- **Cost per part:** each part carries PDF structure overhead (~2–8 KB) plus one upload, one signed URL, one gate run, and one row in the lawyer's download table. 12 parts instead of 7 is ~70% more objects to track, download, and re-upload to the portal.
- **Portal friction:** many e-filing portals upload one part at a time with per-file naming rules; more parts = more manual steps and more chances for an out-of-order or misnamed upload.
- **Review coherence:** a lawyer reviewing seven continuous parts sees the document as one narrative; twelve fragments increase the chance of reviewing a page out of context, especially across document boundaries that no longer share a part.
- **Failure surface:** if one 42-page part fails its gate, you re-run 42 pages; if you had 20-page parts, the same bad page costs a smaller re-run but you also have twice as many gates that can fail.

**Current default is the right starting point:** maximise pages per part (42) at the highest level that fits, and only step down when the cap forces it — with the fallback made loudly visible (warnings above) so a reviewer can consciously choose "split more / step less" as a recovery action. Changing the default packing strategy needs lawyer sign-off, exactly like a court-profile change.

## Calibration note (G4 thresholds)

`is_g4_eligible()` and the fixed `<175` 1-bit threshold were calibrated **on synthetic pages only** (`spike_b_v2.py` fixtures: clean lines, controlled noise tiles, controlled stamps). Representative real court scans (real paper tint, real halftones, real pen pressure) have **not run** through the eligibility check, so:

- `compress.allow_bilevel_g4` defaults to **false**;
- filing mode must never enable it unless a court profile explicitly opts in (and the profile confirmation is the lawyer's job, per the standing rule that engine thresholds are not changed silently);
- any real-scan trial must include a legibility + OCR-similarity check before the flag is turned on anywhere.
