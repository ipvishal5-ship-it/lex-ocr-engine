#!/usr/bin/env python3
"""Subprocess wrapper for phase0/run_job.py with timeout, tree kill, and peak RSS tracking."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil


def tree_rss_bytes(root_pid: int) -> int:
    total = 0
    try:
        parent = psutil.Process(root_pid)
        procs = [parent] + parent.children(recursive=True)
        for p in procs:
            try:
                total += p.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return total


def kill_tree(root_pid: int) -> None:
    try:
        parent = psutil.Process(root_pid)
        children = parent.children(recursive=True)
        for c in children:
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        parent.kill()
        psutil.wait_procs(children + [parent], timeout=5)
    except psutil.NoSuchProcess:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--timeout-s", type=float, default=1200.0)
    ap.add_argument("--work-dir", default="")
    ap.add_argument("--clean-work-on-kill", action="store_true")
    ap.add_argument("--metrics-json", required=True)
    ap.add_argument("job_args", nargs=argparse.REMAINDER)
    args = ap.parse_args()

    job_args = list(args.job_args)
    if job_args and job_args[0] == "--":
        job_args = job_args[1:]

    run_job_py = str(Path(__file__).resolve().parent / "run_job.py")
    cmd = [sys.executable, run_job_py] + job_args

    env = os.environ.copy()
    env["OMP_THREAD_LIMIT"] = "1"

    mp = Path(args.metrics_json)
    mp.parent.mkdir(parents=True, exist_ok=True)
    out_log = mp.parent / f"{mp.stem}_stdout.log"
    err_log = mp.parent / f"{mp.stem}_stderr.log"

    t0 = time.perf_counter()
    with out_log.open("w", encoding="utf-8", errors="replace") as fout, \
         err_log.open("w", encoding="utf-8", errors="replace") as ferr:
        proc = subprocess.Popen(cmd, env=env, stdout=fout, stderr=ferr)
        peak_rss = 0
        timed_out = False

        while True:
            rss = tree_rss_bytes(proc.pid)
            if rss > peak_rss:
                peak_rss = rss
            rc = proc.poll()
            if rc is not None:
                break
            if (time.perf_counter() - t0) > args.timeout_s:
                timed_out = True
                kill_tree(proc.pid)
                break
            time.sleep(0.1)

        wall_s = round(time.perf_counter() - t0, 3)
        proc.wait()

    stdout = out_log.read_text(encoding="utf-8", errors="replace") if out_log.exists() else ""
    stderr = err_log.read_text(encoding="utf-8", errors="replace") if err_log.exists() else ""
    if timed_out and args.clean_work_on_kill and args.work_dir:
        wd = Path(args.work_dir)
        if wd.exists():
            shutil.rmtree(wd, ignore_errors=True)

    metrics = {
        "returncode": proc.returncode if not timed_out else -9,
        "timed_out": timed_out,
        "wall_s": wall_s,
        "peak_rss_mb": round(peak_rss / (1024 * 1024), 2),
        "stdout_tail": stdout[-1000:] if stdout else "",
        "stderr_tail": stderr[-1000:] if stderr else "",
    }
    mp = Path(args.metrics_json)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return 0 if (not timed_out and proc.returncode == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
