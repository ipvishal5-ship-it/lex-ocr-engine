"""Run an OCR-only preview using LawDesk's subprocess JSON protocol."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from pypdf import PdfReader

from ocr_prototype import DEFAULT_DESKTOP_WORKERS, MAX_OCR_WORKERS, convert


def effective_workers(requested: int, cgroup_root: Path = Path("/sys/fs/cgroup")) -> int:
    """Limit OCR concurrency by process CPU availability and Docker CPU quota."""
    if requested < 1:
        raise ValueError("OCR_WORKERS must be at least one.")
    cpu_count = getattr(os, "process_cpu_count", os.cpu_count)
    limit = min(requested, MAX_OCR_WORKERS, cpu_count() or 1)
    try:
        quota, period = (cgroup_root / "cpu.max").read_text(encoding="ascii").split()
        if quota == "max":
            return limit
    except FileNotFoundError:
        for name in ("cpu", "cpu,cpuacct"):
            controller = cgroup_root / name
            try:
                quota = (controller / "cpu.cfs_quota_us").read_text(encoding="ascii")
                period = (controller / "cpu.cfs_period_us").read_text(encoding="ascii")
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


def write_json(path: Path, payload: dict) -> None:
    with TemporaryDirectory(prefix=".ocr-status-", dir=path.parent) as folder:
        staged = Path(folder) / "status.json"
        staged.write_text(json.dumps(payload), encoding="utf-8")
        for attempt in range(4):
            try:
                staged.replace(path)
                return
            except OSError as error:
                # Windows readers and scanners can briefly lock the destination.
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 3:
                    raise
                sleep(0.02 * 2**attempt)


def preflight(source: Path, work_dir: Path) -> None:
    if shutil.disk_usage(work_dir).free < max(50 * 1024**2, 4 * source.stat().st_size):
        raise ValueError("Insufficient disk space for OCR.")
    with source.open("rb") as stream:
        tail = b""
        while block := stream.read(1024**2):
            if b"/ByteRange" in tail + block:
                raise ValueError("Signed PDFs are not supported for OCR preview.")
            tail = block[-16:]
    with source.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted or not reader.pages:
            raise ValueError("OCR preview requires an unencrypted PDF with pages.")


def run(spec: dict) -> None:
    if spec.get("mode") != "ocr_preview":
        raise ValueError("The rebuild adapter requires an explicit ocr_preview job.")
    if spec.get("seal_required") or spec.get("index_enabled"):
        raise ValueError("OCR preview does not create a filing index or apply a seal.")

    in_dir, out_dir, work_dir = (Path(spec[key]).resolve() for key in ("in_dir", "out_dir", "work_dir"))
    progress_file = Path(spec["progress_file"]).resolve()
    result_file = Path(spec["result_file"]).resolve()
    output = out_dir / "searchable.pdf"
    if output.exists() or result_file.exists():
        raise FileExistsError("OCR preview requires a new job workspace.")
    inputs = [path for path in in_dir.iterdir() if path.is_file()]
    if len(inputs) != 1 or inputs[0].suffix.lower() != ".pdf":
        raise ValueError("OCR preview requires exactly one PDF.")
    if inputs[0].is_symlink():
        raise ValueError("OCR preview requires a staged PDF file.")
    languages = spec.get("languages", ["eng"])
    if not isinstance(languages, list) or not languages or not all(
        isinstance(lang, str) and re.fullmatch(r"[a-zA-Z0-9_]+", lang) for lang in languages
    ):
        raise ValueError("Use a list of OCR language codes.")
    write_json(progress_file, {"stage": "preflight", "percent": 10, "message": "Checking the PDF"})
    preflight(inputs[0], work_dir)

    started = monotonic()
    last_update = started - 1

    def progress(done: int, total: int, message: str) -> None:
        nonlocal last_update
        now = monotonic()
        if done < total and now - last_update < 0.5:
            return
        write_json(progress_file, {
            "stage": "ocr",
            "percent": 15 + (80 * done // max(1, total)),
            "message": f"{message} ({done}/{total} pages checked)",
        })
        last_update = now

    tessdata = os.environ.get("OCR_TESSDATA")
    timings: dict = {}
    convert(inputs[0], output, os.environ.get("OCR_TESSERACT", "tesseract"),
            "+".join(languages), tessdata=Path(tessdata) if tessdata else None,
            workers=effective_workers(int(os.environ.get("OCR_WORKERS", DEFAULT_DESKTOP_WORKERS))),
            timings=timings, progress=progress)
    write_json(progress_file, {"stage": "verifying", "percent": 98, "message": "Saving OCR preview results"})
    write_json(result_file, {
        "ok": True, "engine_version": "ocr-rebuild", "mode": "ocr_preview",
        "index_pages": 0, "warnings": [], "outputs": [str(output)], "csv_report_path": "",
        "steps": [{"step": "ocr", "ok": True, "pages": timings["ocr_pages"],
                   "seconds": round(monotonic() - started, 3), "detail": "Scanned pages processed"}],
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-json", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(json.loads(args.job_json.read_text(encoding="utf-8")))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"OCR preview failed: {error}\n")


if __name__ == "__main__":
    main()
