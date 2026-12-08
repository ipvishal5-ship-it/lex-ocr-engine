# KattyVision OCR — LawDesk Web Integration: Research Summary & Status Report

**Date:** 28-Nov-2026
**Subject:** Connecting the KattyVision Court Filing Engine (`court_ocr`) with the LawDesk Web Application (`https://lawdesk-web-production.up.railway.app/filings`)

---

## 1. What We Wanted to Achieve

Our OCR application (KattyVision) currently runs as a **standalone desktop tool**: documents are placed in an input folder, a config file is set, and the pipeline (Merge → Cover Page → OCR → Page Numbers → Seal → Split → Compress → Report) runs locally to produce court-ready filing PDFs.

The goal of this research was to make the **same engine available from the LawDesk web application**, so a user could upload case documents in the browser and receive the finished filing packages back from LawDesk — without ever touching the desktop tool.

```
[ LawDesk Web UI ]  (upload documents + pick court options)
        │
        ▼
[ HTTP API / Background Worker ]
        │
        ▼
[ KattyVision Engine (court_ocr) ]
  Merge → OCR → Paginate → Stamp → Split → Compress
        │
        ▼
[ Finished filing packages, ready to download on LawDesk ]
```

---

## 2. Research Completed — Is the Connection Possible?

**Yes. The integration is technically feasible**, and the research confirms it cleanly because our engine is already configuration-driven:

| LawDesk UI Control | KattyVision Parameter | What It Does |
|---|---|---|
| Document uploads | `paths.input` | Engine already accepts mixed PDFs/images (`.pdf`, `.png`, `.jpg`, `.tiff`), naturally sorted (Exhibit 2 before Exhibit 10) |
| Court selection | `case.court` | Formats the cover page / index and metadata for the chosen court |
| Split per upload | `split.max_pages_per_file` (50 pages) | Slices output without cutting an exhibit in half |
| Portal size ceiling | `compress.target_size_mb` (19.6 MB) | Adaptive compression ladder meets the strict Indian e-filing 20 MB limit |
| Apply-seal checkbox | `stamp.enabled`, `stamp.pages` | Places the seal as a vector overlay (never flattens the page) |
| Bates numbering | `pagination.enabled`, `pagination.format` | Burns official page numbers |

**Key finding:** every option a user would click in a web UI maps 1:1 onto an existing config parameter. No engine rewrite is needed — the engine only needs to be *reached* from the web, not *rebuilt*.

Two integration patterns were evaluated:

- **Option A — Headless API wrapper (FastAPI/Flask):** a small Python service wraps `court_ocr.pipeline.Pipeline` and is deployed on Railway next to LawDesk. LawDesk POSTs the documents; the service returns download URLs.
- **Option B — Asynchronous queue (Redis + Celery/RQ):** for heavy 200–500 page matters, LawDesk enqueues the job ID; a background worker processes it and updates the record when done. Recommended for production because real cases take 9–30 minutes to process.

**Practical conclusion: Option A for a first working version, Option B for production volume.** A hybrid (API that immediately queues the job) is the natural final shape.

---

## 3. What Is Already Done and Proven (Current Engine Status)

The engine side of the integration is complete and battle-tested on real production cases:

- **Full pipeline implemented and verified:** merge (mixed PDF/image input, bookmarks, rotation-safe), OCR (searchable text layer, English ≥95% accuracy, Marathi/Hindi keyword-searchable, parallel multi-core processing), Bates pagination, seal stamping (vector overlay, configurable opacity/position), smart splitting (respects exhibit boundaries), and adaptive compression targeting the 19.6 MB portal limit.
- **Real production runs completed:** five real cases processed end-to-end, e.g. 278 pages (92 MB → 64.7 MB in 6 portal-ready parts in 9m13s), 228 pages, 220 pages, etc. — all outputs within portal limits.
- **Correctness verified:** a full selftest suite passes; resource profiling shows ~128 MB peak RAM on a 100-page case, so the engine fits comfortably on a small cloud worker instance.
- **Operational rules are already encoded:** Indian e-filing constraints (19.6–20 MB per upload, 50 pages per PDF, searchable text mandatory) are built into the defaults.

In short: **the hard part — the engine itself — is done. What remains is the "bridge" to LawDesk.**

---

## 4. What Remains (Next Steps)

1. **Receive the LawDesk side:** confirm how LawDesk will call the engine (endpoint spec, authentication, file upload format, where finished files are stored/downloaded). This is the blocker we are waiting on.
2. **Build the API wrapper:** a small FastAPI service exposing `POST /api/generate-bundle` that accepts uploads and returns part URLs, with a job-status endpoint (processing takes minutes, not seconds).
3. **Deployment decision:** run the worker on Railway (same host as LawDesk) or on an internal machine; OCR/compression is CPU-heavy, so sizing matters (a 280-page case ≈ 9–30 min on current hardware).
4. **End-to-end test:** one real case submitted from the LawDesk UI, finished packages downloaded back through the browser.

---

## 5. One-Paragraph Summary (for forwarding)

> We researched connecting our OCR filing engine with the LawDesk web app and confirmed it is fully feasible. Every option in the LawDesk filing UI (uploads, court selection, 50-page split, 19.6 MB compression limit, seal, page numbering) already maps directly onto an existing parameter of our engine — no engine rewrite is needed. The engine itself is complete and proven on five real production cases (up to 278 pages, 92 MB → portal-ready parts). The remaining work is a small API bridge between LawDesk and the engine, for which we need the LawDesk integration details/code to finalize the design.
