#!/usr/bin/env python3
"""Phase 0 Task 8: Failure handling tests (corrupt, encrypted, zero-byte, killed process)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SAMPLES = BASE_DIR / "samples"
RUN_WRAPPER = BASE_DIR / "run_wrapper.py"
SEAL = SAMPLES / "test_seal.png"


def run_case(name: str, input_dir: Path, timeout_s: float) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"kairologic_fail_{name}_"))
    try:
        for sub in ("output", "work", "logs"):
            (tmp / sub).mkdir(parents=True, exist_ok=True)
        rep_path = tmp / "report.json"
        met_path = tmp / "metrics.json"
        cmd = [
            sys.executable,
            str(RUN_WRAPPER),
            "--timeout-s", str(timeout_s),
            "--work-dir", str(tmp / "work"),
            "--clean-work-on-kill",
            "--metrics-json", str(met_path),
            "--",
            "--job-id", f"fail_{name}",
            "--case-name", f"Fail_{name}",
            "--input-dir", str(input_dir),
            "--output-dir", str(tmp / "output"),
            "--work-dir", str(tmp / "work"),
            "--logs-dir", str(tmp / "logs"),
            "--stamp-image", str(SEAL),
            "--ocr-jobs", "1",
            "--report-json", str(rep_path),
        ]
        subprocess.run(cmd, capture_output=True, text=True)
        metrics = json.loads(met_path.read_text(encoding="utf-8")) if met_path.exists() else {}
        report = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else {}
        work_leftovers = [p.name for p in (tmp / "work").rglob("*") if p.is_file()] if (tmp / "work").exists() else []
        return {
            "case": name,
            "returncode": metrics.get("returncode"),
            "timed_out": metrics.get("timed_out"),
            "wall_s": metrics.get("wall_s"),
            "report_ok": report.get("ok"),
            "error": report.get("error"),
            "warnings": report.get("warnings", []),
            "work_leftovers": len(work_leftovers),
            "clean_exit": (metrics.get("returncode") != 0 and len(work_leftovers) == 0),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    cases = [
        run_case("corrupt", SAMPLES / "failure_cases" / "corrupt", 60.0),
        run_case("encrypted", SAMPLES / "failure_cases" / "encrypted", 60.0),
        run_case("zero_byte", SAMPLES / "failure_cases" / "zero_byte", 60.0),
        run_case("killed_timeout", SAMPLES / "case_100", 1.5),
    ]
    all_clean = all(c["clean_exit"] for c in cases)
    out = {"cases": cases, "pass": all_clean}
    ev = BASE_DIR / "evidence" / "failures.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0 if all_clean else 1


if __name__ == "__main__":
    sys.exit(main())
