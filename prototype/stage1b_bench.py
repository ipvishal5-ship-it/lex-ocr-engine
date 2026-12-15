"""Stage 1b benchmark: encode-once ladder packing + streaming split on the 278-page sets.

Runs the new court_ocr Stage 1 pipeline against the synthetic gray and colour
278-page PDFs (built by LawDesk-main/docs/spikes/scripts/spike_b_v2.py), twice
per set, and reports per-stage times and full-process-tree peak RSS.

Optional: --cpus 2 restricts the process AND its children to 2 CPUs via
psutil.Process.cpu_affinity (Linux/Windows) so the run matches a 2-vCPU box.

Usage (from ocr-rebuild/prototype, with the apps/api .venv python):
    python stage1b_bench.py --gray  PATH --colour PATH
    python stage1b_bench.py --gray  PATH --colour PATH --cpus 2
Output JSON is written to ../STAGE1B_BENCH_RESULTS.json and printed to stdout.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter

WORKER = str(Path(__file__).resolve())  # self re-invocation for affinity


def _set_affinity(cpus: int) -> None:
    try:
        import psutil

        proc = psutil.Process()
        available = proc.cpu_affinity()
        proc.cpu_affinity(available[:cpus])
        print(f"[affinity] restricted to CPUs {proc.cpu_affinity()}", file=sys.stderr)
    except Exception as error:  # pragma: no cover - platform dependent
        print(f"[affinity] not applied: {error}", file=sys.stderr)


def _proc_tree_rss_mb(root_pid: int) -> float:
    """Full-process-tree peak RSS in MB (MiB) sampled from /proc (Linux) or psutil."""
    try:
        import psutil

        proc = psutil.Process(root_pid)
        procs = [proc, *proc.children(recursive=True)]
        return round(sum(p.memory_info().rss for p in procs) / (1024 * 1024), 2)
    except Exception:
        return 0.0


def _run_worker(source: Path, out_dir: Path, work_dir: Path, cpus: int | None, results_root: Path) -> dict:
    cmd = [sys.executable, WORKER, "--worker", str(source), str(out_dir), str(work_dir),
           "--results-root", str(results_root)]
    if cpus:
        cmd += ["--cpus", str(cpus)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    peak_rss = 0.0
    import time
    while proc.poll() is None:
        peak_rss = max(peak_rss, _proc_tree_rss_mb(proc.pid))
        time.sleep(0.05)
    stdout, stderr = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"Stage1b worker failed: {stderr[-2000:]}")
    result = json.loads(stdout)
    result["peak_tree_rss_mb"] = round(peak_rss, 2)
    return result


def _worker_main(source: Path, out_dir: Path, work_dir: Path, results_root: Path) -> dict:
    from court_ocr.config import Config
    from court_ocr.pipeline import Pipeline

    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case = source.stem.replace("valid_278p_", "").replace("_300dpi", "")
    # Isolated input staging (outside work/output so overlap validation passes):
    # only the benchmark source PDF is visible to the pipeline.
    staging_root = results_root / f"{case}-staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    staged = staging_root / source.name
    if not staged.exists():
        staged.write_bytes(source.read_bytes())  # single sequential read of the source
    cfg = Config({
        "case": {"name": case},
        "paths": {"input": str(staging_root), "output": str(out_dir), "work": str(work_dir)},
        "cover_page": {"enabled": False},
        "ocr": {"enabled": False, "jobs": 0},
        "compress": {"enabled": True, "target_size_mb": 19.6, "size_unit": "MB"},
        "pagination": {"enabled": False},
        "stamp": {"enabled": False},
        "split": {"enabled": True, "max_pages_per_file": 42, "max_size_mb": 19.6, "size_unit": "MB"},
        "output": {"write_report": True, "open_output_folder": False},
    })
    started = perf_counter()
    report = Pipeline(cfg).run(input_dir=staging_root, output_dir=out_dir, case_name=case)
    elapsed = perf_counter() - started
    stages = {step.step: round(step.seconds, 3) for step in report.steps}
    part_sizes = [part.path.stat().st_size for part in report.parts]
    return {
        "case": case,
        "elapsed_s": round(elapsed, 3),
        "stage_seconds": stages,
        "parts": len(report.parts),
        "total_pages": report.parts[-1].last if report.parts else 0,
        "max_part_mb": round(max(part_sizes) / 1_000_000, 3) if part_sizes else 0.0,
        "all_parts_under_cap": all(size <= int(19.6 * 1_000_000) for size in part_sizes),
        "levels": sorted({part.compression_level for part in report.parts}),
        "warnings": report.warnings[:6],
        "ok": report.ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gray", type=Path)
    parser.add_argument("--colour", type=Path)
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--cpus", type=int, help="restrict to N CPUs (affinity)")
    parser.add_argument("--results-root", type=Path, help="staging root (worker mode)")
    parser.add_argument("--worker", nargs=3, metavar=("SRC", "OUT", "WORK"))
    args = parser.parse_args()
    if args.worker:
        if args.cpus:
            _set_affinity(args.cpus)
        staging_root = (args.results_root or Path(args.worker[1]).parent) / "staging"
        print(json.dumps(_worker_main(Path(args.worker[0]), Path(args.worker[1]), Path(args.worker[2]), staging_root)))
        return 0
    if not (args.gray and args.colour):
        parser.error("--gray and --colour are required (or use --worker)")

    results_dir = Path(__file__).resolve().parents[1] / ".stage1b-bench"
    results_dir.mkdir(exist_ok=True)
    runs = []
    for label, source in (("gray", args.gray), ("colour", args.colour)):
        for run_no in range(1, args.runs + 1):
            out_dir = results_dir / f"{label}-run{run_no}"
            work_dir = results_dir / f"{label}-run{run_no}-work"
            # Re-runs must start clean: Stage 1 refuses to merge into an
            # existing results folder.
            import shutil
            shutil.rmtree(out_dir, ignore_errors=True)
            shutil.rmtree(work_dir, ignore_errors=True)
            print(f"RUN {label} #{run_no} on {source.name}", file=sys.stderr, flush=True)
            result = _run_worker(source, out_dir, work_dir, args.cpus, results_dir)
            result.update({"set": label, "run": run_no})
            runs.append(result)
            print(json.dumps(result, indent=2), file=sys.stderr, flush=True)

    payload = {
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
            "affinity_cpus": args.cpus,
        },
        "runs": runs,
    }
    out_path = Path(__file__).resolve().parents[1] / "STAGE1B_BENCH_RESULTS.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
