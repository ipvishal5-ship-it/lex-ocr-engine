#!/usr/bin/env python3
"""Phase 0 Tasks 5 & 7: Benchmark 20/100/278-page cases across ocr.jobs=1,2,4 and verify outputs."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SAMPLES = BASE_DIR / "samples"
RUN_WRAPPER = BASE_DIR / "run_wrapper.py"
VERIFY_PY = BASE_DIR / "verify_package.py"
SEAL = SAMPLES / "test_seal.png"


def run_one(case_label: str, input_dir: Path, ocr_jobs: int, extra_pages: int = 1) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"kairologic_bench_{case_label}_j{ocr_jobs}_"))
    try:
        for sub in ("output", "work", "logs"):
            (tmp / sub).mkdir(parents=True, exist_ok=True)
        rep_path = tmp / "report.json"
        met_path = tmp / "metrics.json"
        cmd = [
            sys.executable,
            str(RUN_WRAPPER),
            "--timeout-s", "1200",
            "--work-dir", str(tmp / "work"),
            "--clean-work-on-kill",
            "--metrics-json", str(met_path),
            "--",
            "--job-id", f"{case_label}_j{ocr_jobs}",
            "--case-name", f"Bench_{case_label}_j{ocr_jobs}",
            "--input-dir", str(input_dir),
            "--output-dir", str(tmp / "output"),
            "--work-dir", str(tmp / "work"),
            "--logs-dir", str(tmp / "logs"),
            "--stamp-image", str(SEAL),
            "--ocr-jobs", str(ocr_jobs),
            "--report-json", str(rep_path),
        ]
        subprocess.run(cmd, capture_output=True, text=True)
        metrics = json.loads(met_path.read_text(encoding="utf-8")) if met_path.exists() else {}
        report = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else {}
        outputs = report.get("outputs", [])
        part_paths = [o["path"] for o in outputs]
        csv_reports = list((tmp / "output").rglob("*_report.csv"))
        verify_json = tmp / "verify.json"
        verify_rc = 2
        if part_paths:
            vcmd = [
                sys.executable,
                str(VERIFY_PY),
                "--parts", *part_paths,
                "--sources", str(input_dir),
                "--max-size-mb", "19.6",
                "--max-pages", "42",
                "--extra-pages", str(extra_pages),
                "--json", str(verify_json),
            ]
            if csv_reports:
                vcmd.extend(["--report", str(csv_reports[0])])
            vproc = subprocess.run(vcmd, capture_output=True, text=True)
            verify_rc = vproc.returncode
        verify_data = json.loads(verify_json.read_text(encoding="utf-8")) if verify_json.exists() else {}
        total_mb = round(sum(o.get("size_mb", 0.0) for o in outputs), 3)
        return {
            "case": case_label,
            "ocr_jobs": ocr_jobs,
            "ok": bool(report.get("ok")) and (verify_rc == 0),
            "engine_ok": bool(report.get("ok")),
            "verify_ok": (verify_rc == 0),
            "wall_s": metrics.get("wall_s"),
            "peak_rss_mb": metrics.get("peak_rss_mb"),
            "output_size_mb": total_mb,
            "part_count": len(outputs),
            "warnings": report.get("warnings", []),
            "steps": report.get("steps", []),
            "verify_results": verify_data.get("results", []),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", nargs="+", default=["case_20", "case_100", "case_278"])
    ap.add_argument("--jobs", nargs="+", type=int, default=[1, 2, 4])
    args = ap.parse_args()

    rows = []
    for c in args.cases:
        cdir = SAMPLES / c
        for j in args.jobs:
            print(f"Running {c} with ocr.jobs={j}...", flush=True)
            res = run_one(c, cdir, j, extra_pages=1)
            print(
                f"  -> ok={res['ok']} wall={res['wall_s']}s peak_rss={res['peak_rss_mb']}MB "
                f"size={res['output_size_mb']}MB parts={res['part_count']}",
                flush=True,
            )
            rows.append(res)

    ev = BASE_DIR / "evidence" / "benchmark.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps({"runs": rows}, indent=2), encoding="utf-8")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
