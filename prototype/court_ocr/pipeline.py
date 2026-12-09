from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
from pathlib import Path
import shutil
import tempfile
import time
from typing import Callable, Iterable

from pypdf import PdfReader

from . import __version__
from .config import Config
from .limits import effective_ocr_jobs
from .pdf_ops import (
    DocumentRecord,
    MergeResult,
    PartRecord,
    StepResult,
    collect_inputs,
    merge_files,
    split_pdf,
)
from .util import MB, safe_filename, sha256_file, unit_bytes

LOGGER = logging.getLogger("court_ocr")
STEP_ORDER = ("merge", "cover", "ocr", "compress", "paginate", "stamp", "split")
ProgressFn = Callable[[str], None]


@dataclass
class PipelineReport:
    case: str = ""
    started: datetime = field(default_factory=datetime.now)
    finished: datetime | None = None
    steps: list[StepResult] = field(default_factory=list)
    outputs: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ok: bool = True
    documents: list[DocumentRecord] = field(default_factory=list)
    parts: list[PartRecord] = field(default_factory=list)
    csv_report_path: str = ""

    @property
    def elapsed(self) -> float:
        return ((self.finished or datetime.now()) - self.started).total_seconds()

    def add(self, step: str, **kwargs: object) -> StepResult:
        result = StepResult(step=step, **kwargs)
        self.steps.append(result)
        return result

    def row(self, result: StepResult) -> tuple[str, str]:
        size = ""
        if result.before_mb or result.after_mb:
            size = f"{result.before_mb:.2f} -> {result.after_mb:.2f} MB"
        detail = result.detail
        if result.pages:
            detail = f"{result.pages} pages; " + detail
        return result.step, f"{'OK' if result.ok else 'CHECK'} | {size} | {detail}".strip()

    def to_csv(self, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        ocr_status = "not_run"
        part_levels = list(dict.fromkeys(part.compression_level for part in self.parts))
        if not part_levels:
            bundle_level = ""
        elif len(part_levels) == 1:
            bundle_level = part_levels[0]
        else:
            bundle_level = "mixed: " + ", ".join(part_levels)

        with destination.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow([
                "record_type", "document_name", "part_name", "page_start", "page_end", "page_count",
                "bytes", "size_unit", "max_part_bytes", "sha256", "compression_level",
                "g4_pages", "ocr_pages", "ocr_coverage", "warnings",
            ])
            for document in self.documents:
                writer.writerow([
                    "document", document.source_name, "", document.first, document.last,
                    document.last - document.first + 1, document.byte_size, "bytes", "", document.sha256,
                    "source", "", ocr_status, ocr_status, "",
                ])
            for part in self.parts:
                g4_list = ",".join(str(p) for p in part.g4_pages)
                writer.writerow([
                    "part", "", part.path.name, part.first, part.last, part.last - part.first + 1,
                    part.path.stat().st_size, part.size_unit, part.max_bytes, sha256_file(part.path),
                    part.compression_level, g4_list, ocr_status, ocr_status, " | ".join(part.warnings),
                ])
            if self.parts:
                all_g4 = ",".join(str(p) for part in self.parts for p in part.g4_pages)
                writer.writerow([
                    "summary", "", f"{len(self.parts)} part(s)", 1, self.parts[-1].last, self.parts[-1].last,
                    sum(part.path.stat().st_size for part in self.parts), self.parts[0].size_unit,
                    self.parts[0].max_bytes, "", bundle_level, all_g4, ocr_status, ocr_status,
                    " | ".join(self.warnings),
                ])
        self.csv_report_path = str(destination)
        return destination

    def to_manifest(self, path: str | Path) -> Path:
        destination = Path(path)
        warnings = list(self.warnings)
        # Mixed-quality visibility for the lawyer: record both parts that fell
        # back BELOW the top ladder level and parts mixing levels within a part
        # (G4 + JPEG 120/50).
        part_levels = [part.compression_level for part in self.parts]
        top_level = "jpeg_200_75"
        mixed_across = [level for level in dict.fromkeys(part_levels) if level != top_level]
        if mixed_across:
            warnings.append(
                "Mixed output quality: parts use " + ", ".join(sorted(set(part_levels))) +
                "; top-level " + top_level + " was not achievable within the size cap"
            )
        mixed_within = [
            part.path.name for part in self.parts if part.compression_level == "mixed_g4_200_jpeg_120_50"
        ]
        if mixed_within:
            warnings.append(
                "Parts mix G4 and JPEG 120/50 within one file: " + ", ".join(mixed_within)
            )
        payload = {
            "ok": bool(self.ok),
            "engine_version": __version__,
            "index_pages": 0,
            "warnings": warnings,
            "outputs": [str(output) for output in self.outputs if output.exists()],
            "csv_report_path": self.csv_report_path,
            "steps": [
                {
                    "step": step.step,
                    "ok": step.ok,
                    "pages": step.pages,
                    "seconds": round(step.seconds, 3),
                    "detail": step.detail,
                }
                for step in self.steps
            ],
        }
        destination.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return destination


class Pipeline:
    def __init__(self, cfg: Config, progress: ProgressFn | None = None):
        self.cfg = cfg
        self.progress = progress or (lambda message: LOGGER.debug("%s", message))
        self.work = Path(cfg.resolve("paths.work"))
        self.ocr_jobs = effective_ocr_jobs(int(cfg.get("ocr.jobs", 0) or 0))

    @staticmethod
    def _validate_run_paths(input_dir: Path, output_dir: Path, work_dir: Path) -> None:
        paths = {"input": input_dir.resolve(), "output": output_dir.resolve(), "work": work_dir.resolve()}
        names = list(paths)
        for index, left_name in enumerate(names):
            for right_name in names[index + 1:]:
                left, right = paths[left_name], paths[right_name]
                if left == right or left in right.parents or right in left.parents:
                    raise ValueError(
                        f"Unsafe folder configuration: {left_name} ({left}) and {right_name} ({right}) overlap"
                    )

    def _check_supported(self, wanted: set[str]) -> None:
        unsupported = []
        if "cover" in wanted and self.cfg.get("cover_page.enabled"):
            unsupported.append("cover/index")
        if "ocr" in wanted and self.cfg.get("ocr.enabled"):
            unsupported.append("OCR")
        if "paginate" in wanted and self.cfg.get("pagination.enabled"):
            unsupported.append("pagination")
        if "stamp" in wanted and self.cfg.get("stamp.enabled"):
            unsupported.append("stamp")
        if unsupported:
            raise NotImplementedError(
                "Stage 1 supports merge, compression, split, and report only; disable: " + ", ".join(unsupported)
            )

    def run(self, *, input_dir: str | Path | None = None, output_dir: str | Path | None = None,
            case_name: str = "", steps: Iterable[str] | None = None, clean_work: bool = True) -> PipelineReport:
        started = time.perf_counter()
        input_path = Path(input_dir) if input_dir else self.cfg.resolve("paths.input")
        output_path = Path(output_dir) if output_dir else self.cfg.resolve("paths.output")
        if not input_path.is_dir():
            raise ValueError(f"Input folder does not exist or is not a folder: {input_path}")
        self._validate_run_paths(input_path, output_path, self.work)
        wanted = {step.lower() for step in steps} if steps else set(STEP_ORDER)
        self._check_supported(wanted)
        case = safe_filename(case_name or self.cfg.case_name or input_path.name, "Case")
        self.cfg.set("case.name", case)
        files = collect_inputs(
            input_path,
            self.cfg.get("merge.file_extensions") or [".pdf"],
            natural=bool(self.cfg.get("merge.natural_sort", True)),
        )
        if not files:
            raise ValueError(f"No supported documents found in {input_path}")
        output_path.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        final_dir = output_path / case
        if final_dir.exists():
            raise FileExistsError(f"Results already exist: {final_dir}")
        report = PipelineReport(case=case)
        final_dir.mkdir()
        try:
            with tempfile.TemporaryDirectory(prefix=".stage1-merge-", dir=self.work) as temporary:
                merged_path = Path(temporary) / "01_merged.pdf"
                merge_started = time.perf_counter()
                merged: MergeResult = merge_files(
                    files,
                    merged_path,
                    create_bookmarks=bool(self.cfg.get("merge.create_bookmarks", True)),
                    blank_separator=bool(self.cfg.get("merge.separator_blank_page", False)),
                    progress=self.progress,
                    on_error="abort",
                )
                merge_seconds = time.perf_counter() - merge_started
                report.documents = merged.documents
                report.add(
                    "merge",
                    ok=True,
                    path=merged.path,
                    before_mb=sum(path.stat().st_size for path in files) / MB,
                    after_mb=merged.path.stat().st_size / MB,
                    pages=merged.pages,
                    seconds=merge_seconds,
                    detail=f"{merged.included} document(s) -> 1 PDF; input order preserved",
                )
                if not bool(self.cfg.get("split.enabled", True)) and merged.pages > 42:
                    raise ValueError("A single Stage 1 output cannot exceed 42 pages; enable splitting")
                size_unit = str(self.cfg.get("split.size_unit", self.cfg.get("compress.size_unit", "MB")) or "MB")
                unit_mult = unit_bytes(size_unit)
                split_started = time.perf_counter()
                split = split_pdf(
                    merged.path,
                    final_dir,
                    mode=str(self.cfg.get("split.mode", "both") or "both"),
                    max_pages=merged.pages if not self.cfg.get("split.enabled", True) else int(self.cfg.get("split.max_pages_per_file", 42)),
                    max_size_mb=float(self.cfg.get("compress.target_size_mb", 19.6) or self.cfg.get("split.max_size_mb", 19.6)),
                    size_unit=size_unit,
                    keep_bookmark_boundaries=bool(self.cfg.get("split.keep_bookmark_boundaries", False)),
                    name_template=str(self.cfg.get("split.name_template", "{case}_Part{index:02d}.pdf")),
                    case=case,
                    court=str(self.cfg.get("case.court", "") or ""),
                    bank=str(self.cfg.get("case.bank_name", "") or ""),
                    number=str(self.cfg.get("case.case_number", "") or ""),
                    progress=self.progress,
                    compress=bool(self.cfg.get("compress.enabled", True)),
                    allow_bilevel_g4=bool(self.cfg.get("compress.allow_bilevel_g4", False)),
                )
                split_seconds = time.perf_counter() - split_started
                if not bool(self.cfg.get("split.enabled", True)) and len(split.files) != 1:
                    raise RuntimeError("Stage 1 could not produce the requested single output")
                final_name = safe_filename(self.cfg.case_field(str(self.cfg.get("output.final_name_template", "{case}_Final.pdf"))))
                if len(split.files) == 1 and split.files[0].name != final_name:
                    destination = final_dir / final_name
                    if destination.exists():
                        raise FileExistsError(f"Refusing to overwrite {destination}")
                    split.files[0].rename(destination)
                    split.parts[0].path = destination
                    split.files[0] = destination
                report.parts = split.parts
                report.outputs = split.files
                report.warnings.extend(split.warnings)
                report.add(
                    "split",
                    ok=True,
                    path=split.files[0],
                    before_mb=merged.path.stat().st_size / unit_mult,
                    after_mb=sum(path.stat().st_size for path in split.files) / unit_mult,
                    pages=split.total_pages,
                    seconds=split_seconds,
                    detail="; ".join(
                        f"part {index}: pages {part.first}-{part.last}, {part.compression_level}"
                        for index, part in enumerate(split.parts, 1)
                    ),
                )
                report.finished = datetime.now()
                report.ok = all(step.ok for step in report.steps) and not report.warnings
                if bool(self.cfg.get("output.write_report", True)):
                    report.to_csv(final_dir / f"{Path(final_name).stem}_report.csv")
            self.progress(f"[finish] wrote {len(report.outputs)} part(s) in {time.perf_counter() - started:.2f} s")
            return report
        except Exception:
            shutil.rmtree(final_dir, ignore_errors=True)
            raise

    @staticmethod
    def _page_count(path: Path) -> int:
        return len(PdfReader(path).pages)
