#!/usr/bin/env python3
"""Phase 0 Task 2: Per-job runner for KattyVision (court_ocr) without editing court_ocr/ or config.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback
from pathlib import Path

os.environ.setdefault("OMP_THREAD_LIMIT", "1")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pymupdf  # noqa: E402
from court_ocr.config import Config  # noqa: E402
from court_ocr.pipeline import Pipeline  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def page_count(path: Path) -> int:
    try:
        with pymupdf.open(path) as doc:
            return doc.page_count
    except Exception:
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--output-dir", required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--logs-dir", required=True)
    ap.add_argument("--case-name", default="")
    ap.add_argument("--language", default="eng")
    ap.add_argument("--ocr-jobs", type=int, default=1)
    ap.add_argument("--preset", default="balanced")
    ap.add_argument("--stamp-image", default="")
    ap.add_argument("--no-stamp", action="store_true")
    ap.add_argument("--no-cover", action="store_true")
    ap.add_argument("--max-pages", type=int, default=42)
    ap.add_argument("--target-size-mb", type=float, default=19.6)
    ap.add_argument("--report-json", required=True)
    args = ap.parse_args()

    in_dir = Path(args.input_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    work_dir = Path(args.work_dir).resolve()
    logs_dir = Path(args.logs_dir).resolve()
    report_path = Path(args.report_json).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)

    case_name = args.case_name or args.job_id

    cfg_dict = {
        "case": {
            "name": case_name,
            "court": "DRT / CMM Phase 0 Test",
        },
        "paths": {
            "input": str(in_dir),
            "output": str(out_dir),
            "work": str(work_dir),
            "logs": str(logs_dir),
            "stamp_image": str(Path(args.stamp_image).resolve()) if args.stamp_image else "",
        },
        "cover_page": {
            "enabled": not args.no_cover,
            "show_document_index": True,
            "show_page_numbers_in_index": True,
        },
        "ocr": {
            "enabled": True,
            "language": args.language,
            "mode": "skip_text",
            "jobs": args.ocr_jobs,
            "timeout_minutes": 30,
        },
        "compress": {
            "enabled": True,
            "engine": "adaptive",
            "target_size_mb": args.target_size_mb,
        },
        "quality": {
            "preset": args.preset,
            "scrub_metadata": True,
        },
        "pagination": {
            "enabled": True,
        },
        "stamp": {
            "enabled": not args.no_stamp,
            "image": str(Path(args.stamp_image).resolve()) if args.stamp_image else "",
            "pages": "all",
        },
        "split": {
            "enabled": True,
            "mode": "pages",
            "max_pages_per_file": args.max_pages,
            "max_size_mb": args.target_size_mb,
        },
        "output": {
            "keep_intermediate_files": False,
            "open_output_folder": False,
            "write_report": True,
        },
    }

    payload: dict = {
        "job_id": args.job_id,
        "case": case_name,
        "ok": False,
        "elapsed_s": 0.0,
        "steps": [],
        "outputs": [],
        "warnings": [],
        "error": None,
    }

    try:
        cfg = Config(cfg_dict)
        pipe = Pipeline(cfg)
        rep = pipe.run(input_dir=in_dir, output_dir=out_dir, case_name=case_name)
        payload["ok"] = bool(rep.ok)
        payload["elapsed_s"] = round(rep.elapsed, 3)
        payload["warnings"] = list(rep.warnings)
        payload["steps"] = [
            {
                "step": s.step,
                "ok": s.ok,
                "seconds": round(s.seconds, 3),
                "pages": s.pages,
                "before_mb": round(s.before_mb, 3),
                "after_mb": round(s.after_mb, 3),
                "detail": s.detail,
            }
            for s in rep.steps
        ]
        payload["outputs"] = [
            {
                "name": p.name,
                "path": str(p),
                "size_bytes": p.stat().st_size,
                "size_mb": round(p.stat().st_size / (1024 * 1024), 3),
                "pages": page_count(p),
                "sha256": sha256_file(p),
            }
            for p in rep.outputs
            if p.exists()
        ]
    except Exception as exc:
        payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["traceback"] = traceback.format_exc(limit=5)
        report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return 1

    report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0 if (payload["ok"] and payload["outputs"]) else 1


if __name__ == "__main__":
    sys.exit(main())
