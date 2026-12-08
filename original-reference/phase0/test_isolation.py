#!/usr/bin/env python3
"""Phase 0 Task 3: Verify two parallel jobs stay isolated and temp/work folders are cleaned."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SAMPLES = BASE_DIR / "samples"
RUN_JOB = BASE_DIR / "run_job.py"
RUN_WRAPPER = BASE_DIR / "run_wrapper.py"
SEAL = SAMPLES / "test_seal.png"


def main() -> int:
    tmp_root = Path(tempfile.mkdtemp(prefix="kairologic_iso_"))
    try:
        jobs = {}
        for tag in ("iso_A", "iso_B"):
            jdir = tmp_root / tag
            for sub in ("output", "work", "logs"):
                (jdir / sub).mkdir(parents=True, exist_ok=True)
            rep = jdir / "report.json"
            met = jdir / "metrics.json"
            cmd = [
                sys.executable,
                str(RUN_WRAPPER),
                "--timeout-s", "300",
                "--work-dir", str(jdir / "work"),
                "--clean-work-on-kill",
                "--metrics-json", str(met),
                "--",
                "--job-id", tag,
                "--case-name", f"Case_{tag}",
                "--input-dir", str(SAMPLES / "case_20"),
                "--output-dir", str(jdir / "output"),
                "--work-dir", str(jdir / "work"),
                "--logs-dir", str(jdir / "logs"),
                "--stamp-image", str(SEAL),
                "--ocr-jobs", "1",
                "--report-json", str(rep),
            ]
            jobs[tag] = (jdir, subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

        rcs = {tag: proc.wait() for tag, (_, proc) in jobs.items()}
        reports = {}
        leftover_work = {}
        for tag, (jdir, _) in jobs.items():
            rep_path = jdir / "report.json"
            reports[tag] = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else {}
            work_files = [str(p) for p in (jdir / "work").rglob("*") if p.is_file()]
            leftover_work[tag] = work_files

        # Check outputs did not mix (Case_iso_A only in iso_A/output, Case_iso_B only in iso_B/output)
        out_a = [p.name for p in (tmp_root / "iso_A" / "output").rglob("*.pdf")]
        out_b = [p.name for p in (tmp_root / "iso_B" / "output").rglob("*.pdf")]
        no_mix = (
            all("Case_iso_A" in n and "Case_iso_B" not in n for n in out_a)
            and all("Case_iso_B" in n and "Case_iso_A" not in n for n in out_b)
        )
        clean_work = (len(leftover_work["iso_A"]) == 0) and (len(leftover_work["iso_B"]) == 0)

        # Also verify killed job cleanup
        kdir = tmp_root / "iso_kill"
        for sub in ("output", "work", "logs"):
            (kdir / sub).mkdir(parents=True, exist_ok=True)
        kmet = kdir / "metrics.json"
        kcmd = [
            sys.executable,
            str(RUN_WRAPPER),
            "--timeout-s", "1.5",
            "--work-dir", str(kdir / "work"),
            "--clean-work-on-kill",
            "--metrics-json", str(kmet),
            "--",
            "--job-id", "iso_kill",
            "--case-name", "Case_iso_kill",
            "--input-dir", str(SAMPLES / "case_100"),
            "--output-dir", str(kdir / "output"),
            "--work-dir", str(kdir / "work"),
            "--logs-dir", str(kdir / "logs"),
            "--stamp-image", str(SEAL),
            "--ocr-jobs", "1",
            "--report-json", str(kdir / "report.json"),
        ]
        kproc = subprocess.run(kcmd, capture_output=True, text=True)
        kmetrics = json.loads(kmet.read_text(encoding="utf-8"))
        kill_clean = not (kdir / "work").exists()

        summary = {
            "parallel_rcs": rcs,
            "parallel_ok": {k: v.get("ok") for k, v in reports.items()},
            "outputs_a": out_a,
            "outputs_b": out_b,
            "no_mix": no_mix,
            "clean_work": clean_work,
            "leftover_work": leftover_work,
            "kill_timed_out": kmetrics.get("timed_out"),
            "kill_clean_work": kill_clean,
            "pass": (rcs["iso_A"] == 0 and rcs["iso_B"] == 0 and no_mix and clean_work and kmetrics.get("timed_out") and kill_clean),
        }
        ev = BASE_DIR / "evidence" / "isolation.json"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
        return 0 if summary["pass"] else 1
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
