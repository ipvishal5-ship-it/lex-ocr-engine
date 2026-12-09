# OCR Rebuild — Stage 1 Report

Status: COMPLETE locally on branch `stage1-document-engine`; Windows evidence below. Linux CI: **not run**. Stage 2 and the full filing build: **not started**.

## Pre-coding dependency decision

Inspected with `pypdf 6.21.4` on Windows:

- `split_to_limit`: **`pypdf` can perform the required operation.** `PdfWriter` can copy a candidate page range, serialize it to a new file, and measure the exact bytes; binary search can select the largest range satisfying page and byte limits. The old pikepdf calls `remove_unreferenced_resources()` and writes object streams, which `pypdf` does not reproduce. Those are size optimizations, not requirements for correct page-range splitting. Stage 1 therefore uses `pypdf` for splitting and measures every final part instead of assuming equivalent compression.
- `compact`: **`pypdf` cannot reproduce the current contract exactly.** `PdfWriter` has no `remove_unreferenced_resources()` equivalent and its `write()` API has no `object_stream_mode` / object-stream generation option. Replacing it with `compress_content_streams()` would silently change `compact` into a weaker operation. `pikepdf` therefore remains only for `compact`; removing the dependency and its MPL exception is **not proposed**.

## Public interface audit

The LawDesk worker's `apps/api/app/engine_runner.py` uses this interface:

- `Config(cfg_dict)` with nested defaults, `get`, `set`, dotted-path `resolve`, `Config.load`, and case/template helpers.
- `Pipeline(cfg, progress=...).run(input_dir=..., output_dir=..., case_name=...)`.
- `PipelineReport` fields `case`, `steps`, `outputs`, `warnings`, `ok`, `elapsed`, `finished`, plus `row()` and `to_csv()`.
- Step results with `step`, `ok`, `pages`, `seconds`, `detail`, and size fields.
- CLI `python -m court_ocr.cli` with input/output/case/config, `--set`, `--steps`, `--no-ocr`, `--no-compress`, `--no-split`, `--no-stamp`, `--cover`, `--max-pages`, `--max-mb`, `--jobs`, `--dpi`, `--quality`, `--stamp-image`, `--quiet`, `--doctor`, `--make-seal`, and `--version`.
- LawDesk result manifest keys: `ok`, `engine_version`, `index_pages`, `warnings`, `outputs`, `csv_report_path`, and `steps` (`step`, `ok`, `pages`, `seconds`, `detail`).

## Stage 1 compatibility and proposed differences

The new `prototype/court_ocr` package exposes the same configuration, pipeline, CLI, report, and manifest shapes for the Stage 1 subset. Differences are explicit:

1. Stage 1 implements merge, adaptive compression/split, and detailed `report.csv`. Cover/index, OCR, pagination, seal, and final filing approval are **not implemented**. Requesting an enabled unimplemented step raises a clear error rather than skipping it. A full LawDesk filing-worker swap is therefore **not run**; a Stage 1 worker configuration must disable unsupported steps.
2. Invalid, encrypted, empty, or corrupt inputs abort the run. The legacy default of skipping bad inputs is not used because it can silently omit evidence.
3. Both 42 pages and 19.6 MB are hard gates whenever a size limit is configured. No over-size part is returned with a warning. `MB` means `1,048,576` bytes to match `court_ocr` and LawDesk `quality_gates.py`.
4. The ladder is `jpeg_200_75 -> jpeg_150_65 -> jpeg_120_50 -> g4_200` for eligible bilevel pages. Mixed G4 parts retain ineligible pages as JPEG 120/50. A fallback adds a report warning; no fit raises `CompressionLimitError` and publishes no partial results.
5. Digital-text pages are copied without rasterization. Scanned pages are normalized to their displayed appearance when recompressed; merge itself preserves rotation, MediaBox, CropBox, page order, and non-ASCII bookmark titles.
6. `report.csv` is a deterministic long-format document/part ledger with page ranges, bytes, SHA-256, compression level, and OCR coverage when available. This extends the legacy step-summary report rather than reproducing its row schema.
7. Output filenames retain Unicode. Existing result directories are rejected rather than creating timestamped run folders or overwriting files.
8. `engine_version` is `ocr-rebuild-stage1`. `index_pages` is zero in Stage 1. The manifest otherwise uses the existing worker keys.
9. `ocr.jobs` is capped by process CPU availability, cgroup quota, and the existing maximum of four. OCR execution itself is **not implemented / not run** in Stage 1.
10. Linux CI, real-case validation, and full filing-worker parity are **not run**. The original `original-reference/court_ocr` is used only as a local comparison oracle; no original-reference file is modified.

## Evidence

Pre-Stage-1 local commits:

- `LawDesk-main 45bb2ac` (`docs: record accepted OCR spike follow-ups`) includes the accepted spike evidence and the full Pillow libtiff/LZW notices in `NOTICE`.
- `ocr-rebuild 16221fa` (`docs: record Pillow codec licence audit`) preserves the pre-Stage-1 dependency audit. Stage 1 changes remain local on `stage1-document-engine`; nothing was pushed.

Implemented and exercised on Windows 10.0.26300 / Python 3.11.9:

- Merge respects explicit user order, natural folder order in `Pipeline`, non-ASCII names/bookmarks, 90/180/270-degree rotations, and non-default MediaBox/CropBox. Encrypted, corrupt, and empty inputs fail with clear errors.
- Adaptive split enforces exact serialized byte size (`19.6 * 1,048,576` bytes by default) and at most 42 pages. The 200/75, 150/65, 120/50, eligible-G4 ladder stops at the first fit. Mixed G4 output was verified to contain G4 only for the eligible page and JPEG 120/50 for the ineligible page. Colour, low-contrast, and continuously toned pages fail the G4 eligibility check.
- Fallback writes warnings and makes the run `ok=False` for review. No-fit raises `CompressionLimitError` and leaves no PDF parts. Digital-text pages remain digital.
- `report.csv` contains deterministic document and part rows with page ranges, exact bytes, SHA-256, compression level, and blank OCR coverage because OCR was not run. PDF and detailed-report bytes matched across repeated digital runs; compressed mixed-scan PDF bytes also matched across repeated runs.
- Config-from-dict, dotted config access, CLI, pipeline/report objects, and the seven existing manifest keys are exposed. `ocr.jobs` respects process availability, cgroup v2 quota fixtures, and the maximum of four; no OCR process was started.
- The new engine has no imports of PyMuPDF, Ghostscript, ocrmypdf, unpaper, pngquant, numpy, or pikepdf. Network calls were blocked during an end-to-end pipeline test and no network was used.

Commands and observed results:

```text
cd ocr-rebuild/prototype
python -m unittest -v test_stage1 test_stage1_parity
Ran 13 tests in 10.142s — OK
```

The 13 tests cover all required Stage 1 behaviors plus deterministic mixed G4 output and cgroup limiting. The parity test ran the same two Unicode-named documents through unmodified `original-reference/court_ocr` and the rebuild: merge entries, page counts, ranges, and source-page numbering matched. Burned-in pagination parity: **not run** because pagination is outside Stage 1.

```text
python test_workflow.py             PASS
python test_case_workflow.py        PASS
python test_prototype.py            PASS
python test_desktop_app.py          PASS
python test_case_desktop.py         PASS
python test_lawdesk_ocr_runner.py   PASS
python -m court_ocr.cli --doctor    READY: Stage 1 local/offline operations
```

All six existing regression scripts passed after replacing `split_to_limit` with `pypdf`.

```text
cd LawDesk-main
python scripts/check_licences.py
RESULT: FAIL
```

The full existing repository licence gate reported two disallowed global dependencies: `pymupdf==2.2` (AGPL/commercial) in `apps/api` and `@pdftron/webviewer==12.2.1` (commercial) in `apps/web`. These pre-existing LawDesk items were not introduced or changed by Stage 1. The script found `ocr-rebuild` requirements and reported only the expected provisional `pikepdf==10.18.3` exception. A direct scoped `check_ocr_rebuild()` call returned `violations: []` and `provisional: [('pikepdf', '10.18.3')]`.

Not run / not implemented:

- Linux CI: **not run**.
- OCR execution and OCR coverage measurement: **not run**; report fields are blank.
- Full LawDesk filing-worker swap with cover/index, OCR, pagination, and seal: **not run**; unsupported enabled steps fail explicitly.
- Burned-in pagination parity, filing approval, real-case validation, and production deployment: **not run**.
- Full filing build / Stage 2: **not started**.

Stage 1 stops here pending review.
