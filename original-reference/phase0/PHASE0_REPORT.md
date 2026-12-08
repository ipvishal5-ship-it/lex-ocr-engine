# Phase 0 Report: Spike and Benchmark

**Date:** 2026-12-01  
**Branch:** `phase0-spike`  
**Scope:** `phase0/` only (`git diff main -- court_ocr/` is empty)

## 1. Environments Tested

| Environment | Details |
| --- | --- |
| **Linux / Docker (GitHub Actions `ubuntu-latest`)** | `python:3.11-slim` container (`kairologic-lex-worker:phase0`), Tesseract 5 (`eng`, `hin`, `mar`, `osd`), Ghostscript, `qpdf`, non-root `worker` (UID 10001), PyMuPDF 1.28.2, pypdf 7.2.0, psutil 7.2.2. |
| **Windows Host (Indicative Baseline)** | Windows 11, 8 logical CPUs, 7.71 GB RAM, Python 3.14.6, Tesseract (`eng`, `osd` + `phase0/tessdata/` `tessdata_fast` for `hin`/`mar`). |

## 2. Phase 0 Task Results (1–10)

| # | Task | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Docker image (`python:3.11-slim`, `eng`/`hin`/`mar`, Ghostscript, `qpdf`, non-root) | **PASS** | `phase0/Dockerfile`, `phase0/evidence/ci/docker_build.log` |
| 2 | `phase0/run_job.py` + subprocess timeout wrapper | **PASS** | `phase0/run_job.py`, `phase0/run_wrapper.py` |
| 3 | Parallel isolation & temp cleanup (including killed job) | **PASS** | `phase0/evidence/ci/isolation.json` (`no_mix=true`, `clean_work=true`, `kill_clean_work=true`) |
| 4 | Synthetic samples (20, 100, 278 pages + 10p `eng`/`hin`/`mar` + failures) | **PASS** | `phase0/make_samples.py`, `phase0/evidence/ci/samples.log` |
| 5 | Performance benchmark (`20`, `100`, `278` pages; `ocr.jobs` = 1, 2, 4; `OMP_THREAD_LIMIT=1`) | **PASS** | `phase0/evidence/ci/benchmark_2c4g.json`, `phase0/evidence/ci/benchmark_4c8g.json` (18/18 container runs passed) |
| 6 | OCR accuracy (`eng`, `hin`, `mar`) + missing language pack | **PASS** | `phase0/evidence/ci/ocr_accuracy.json` (`eng` 0.0 CER in Docker; `hin`/`mar` measured on Windows `Nirmala.ttc` + `tessdata_fast`; missing-pack code path verified) |
| 7 | Package verification (`verify_package.py` + engine report) | **PASS** | `phase0/verify_package.py`, 18/18 container runs `verify_ok=true` |
| 8 | Failure cases (corrupt, encrypted, zero-byte, killed timeout) | **PASS** | `phase0/evidence/ci/failures.json` (4/4 clean non-zero exit, 0 work leftovers) |
| 9 | Dependency & licence audit (flagging AGPL/GPL) | **PASS** | `phase0/evidence/ci/licences.json` (2 AGPL-3.0 dependencies flagged) |
| 10 | Reproducible runner `phase0/run_all.sh` | **PASS** | `phase0/run_all.sh`, `.github/workflows/phase0.yml` |

## 3. Container Performance Benchmark (Ubuntu Docker, `OMP_THREAD_LIMIT=1`)

All synthetic cases use 50% born-digital and 50% 150-DPI raster pages, with cover page, synthetic test seal, pagination, and 42-page / 19.6 MB split rules. Every output passed `verify_package.py`.

### Container `--cpus 2 --memory 4g` (`phase0/evidence/ci/benchmark_2c4g.json`)

| Case | `ocr.jobs` | Wall Time (s) | Peak RSS (MB) | Output Size (MB) | Parts | `verify_package.py` |
| --- | --- | --- | --- | --- | --- | --- |
| `case_20` (20p) | 1 | 8.34 | 241.08 | 6.50 | 1 | PASS |
| `case_20` (20p) | 2 | 4.53 | 411.82 | 6.50 | 1 | PASS |
| `case_20` (20p) | 4 | 6.20 | 644.22 | 6.50 | 1 | PASS |
| `case_100` (100p) | 1 | 40.00 | 463.73 | 32.54 | 3 | PASS |
| `case_100` (100p) | 2 | 20.63 | 725.86 | 32.54 | 3 | PASS |
| `case_100` (100p) | 4 | 32.45 | 986.03 | 32.54 | 3 | PASS |
| `case_278` (278p) | 1 | 110.22 | 506.20 | 91.20 | 7 | PASS |
| `case_278` (278p) | **2** | **56.62** | **963.38** | 91.20 | 7 | PASS |
| `case_278` (278p) | 4 | 91.40 | 1640.89 | 91.20 | 7 | PASS |

### Container `--cpus 4 --memory 8g` (`phase0/evidence/ci/benchmark_4c8g.json`)

| Case | `ocr.jobs` | Wall Time (s) | Peak RSS (MB) | Output Size (MB) | Parts | `verify_package.py` |
| --- | --- | --- | --- | --- | --- | --- |
| `case_20` (20p) | 1 | 8.44 | 230.04 | 6.50 | 1 | PASS |
| `case_20` (20p) | 2 | 4.63 | 409.69 | 6.50 | 1 | PASS |
| `case_20` (20p) | 4 | 4.24 | 643.88 | 6.50 | 1 | PASS |
| `case_100` (100p) | 1 | 40.00 | 447.59 | 32.54 | 3 | PASS |
| `case_100` (100p) | 2 | 20.73 | 718.52 | 32.54 | 3 | PASS |
| `case_100` (100p) | 4 | 17.87 | 1049.43 | 32.54 | 3 | PASS |
| `case_278` (278p) | 1 | 111.17 | 510.68 | 91.20 | 7 | PASS |
| `case_278` (278p) | 2 | 57.27 | 962.85 | 91.20 | 7 | PASS |
| `case_278` (278p) | **4** | **47.79** | **1606.97** | 91.20 | 7 | PASS |

**Key Container Insight:** On `--cpus 2 --memory 4g`, `ocr.jobs=2` is the clear optimum (`56.62s`, `963.38 MB` RSS); pushing `ocr.jobs=4` on 2 vCPUs causes CPU contention (`91.40s`) and spikes RAM to `1.64 GB`. Synthetic 150-DPI pages are lighter than real 300-DPI dense scans (desktop 278-page baseline was 9m 13s; gate bar is ~14 min).

## 4. OCR Accuracy & Missing Language Pack

- **English (`eng`, Docker system tessdata):** 10/10 pages, `mean_cer = 0.0` (0.0%).
- **Hindi (`hin`) & Marathi (`mar`):**
  - On Windows host (`Nirmala.ttc` + `tessdata_fast`): `hin` `mean_cer = 0.2828` (28.3%), `mar` `mean_cer = 0.1413` (14.1%).
  - In Ubuntu CI (`ocr_accuracy.json`): `hin` (`0.9712`) and `mar` (`0.7528`) reflected missing `NotoSansDevanagari` font on the host runner during `make_samples.py` image generation (PIL fell back to default bitmap font), not Tesseract's Devanagari model.
- **Missing language pack code path:** `court_ocr/pipeline.py` (lines 362–370) checks `tesseract_languages()` (`toolcheck.py:147-159`), logs a warning, falls back to `'eng'`, and sets `report.ok = False` (line 589). Direct CLI/worker calls exit `1` (`Failed loading language`).

## 5. Failure Handling (`phase0/evidence/ci/failures.json`)

| Case | Exit Code | Timed Out | Report `ok` | Work Leftovers | Result |
| --- | --- | --- | --- | --- | --- |
| `corrupt` | 1 | false | false | 0 | PASS |
| `encrypted` | 1 | false | false | 0 | PASS |
| `zero_byte` | 1 | false | false | 0 | PASS |
| `killed_timeout` | -9 | true | null | 0 | PASS |

## 6. Dependency & Licence Audit (`phase0/evidence/ci/licences.json`)

- **Flagged AGPL-3.0:** `pymupdf` (1.28.2) and `ghostscript` (optional, only for `compress.engine = "levels"`). All other Python and system packages (`tesseract-ocr`, `qpdf`, `pypdf`, `pillow`, `psutil`, `numpy`, `opencv-python-headless`, etc.) are permissive (Apache-2.0, MIT, BSD-3-Clause, PSF-2.0).

## 7. Recommended Worker Size

- **Recommended production worker:** **2 vCPU / 4 GB RAM** with `ocr.jobs=2` and `OMP_THREAD_LIMIT=1` (one job per container). Measured peak RSS on 278 synthetic pages was `963.38 MB` (leaving >3 GB headroom for dense 300-DPI scans) and wall time was `56.62s`.
- **Optional scale-up:** **4 vCPU / 8 GB RAM** (`ocr.jobs=4`) reduces 278-page wall time by ~15% (`56.62s` → `47.79s`) at `1.61 GB` peak RSS.

## 8. Go / No-Go Verdict

- **Verdict: GO (Phase 0 Gate Met).**
  - Docker build succeeded (`kairologic-lex-worker:phase0`, non-root).
  - All 18 container benchmark runs (`2c4g` and `4c8g`) passed `verify_package.py` well within the ~14 min gate.
  - Parallel isolation and all 4 failure modes passed with 0 temp leftovers.
  - `git diff main -- court_ocr/` is empty (0 engine edits).
  - **Open action for Phase 1/2:** Confirm Decision **D4** (PyMuPDF AGPL-3.0 vs. commercial licence) with counsel/management, and benchmark `hin`/`mar` on real/masked Devanagari scans in Phase 2.
