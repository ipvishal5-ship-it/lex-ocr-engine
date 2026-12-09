from __future__ import annotations

import os
from pathlib import Path

MAX_OCR_JOBS = 4


def cpu_limit(cgroup_root: Path = Path("/sys/fs/cgroup")) -> int:
    process_count = getattr(os, "process_cpu_count", os.cpu_count)
    limit = max(1, process_count() or 1)
    try:
        quota, period = (cgroup_root / "cpu.max").read_text(encoding="ascii").split()
        if quota == "max":
            return limit
    except FileNotFoundError:
        for controller in ("cpu", "cpu,cpuacct"):
            try:
                quota = (cgroup_root / controller / "cpu.cfs_quota_us").read_text(encoding="ascii")
                period = (cgroup_root / controller / "cpu.cfs_period_us").read_text(encoding="ascii")
                break
            except OSError:
                continue
        else:
            return limit
    except (OSError, ValueError):
        return limit
    try:
        quota_us, period_us = int(quota), int(period)
    except ValueError:
        return limit
    if quota_us > 0 and period_us > 0:
        limit = min(limit, max(1, quota_us // period_us))
    return limit


def effective_ocr_jobs(requested: int, cgroup_root: Path = Path("/sys/fs/cgroup")) -> int:
    if requested < 0:
        raise ValueError("ocr.jobs cannot be negative")
    available = min(cpu_limit(cgroup_root), MAX_OCR_JOBS)
    return available if requested == 0 else min(requested, available)
