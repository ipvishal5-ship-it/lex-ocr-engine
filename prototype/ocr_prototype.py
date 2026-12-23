"""Experimental searchable PDF conversion; not a production replacement."""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import perf_counter
from typing import Callable

from PIL import ImageFilter
import pypdfium2 as pdfium
from pypdf import PageObject, PdfReader, PdfWriter, Transformation

MAX_OCR_WORKERS = 6
DEFAULT_DESKTOP_WORKERS = min(4, os.cpu_count() or 1)
# Measured with ocr_benchmark.py on synthetic Hindi, Marathi and English pages; re-check on real scans.
SMOOTHING = 1.0 / 300        # blur of the picture OCR reads, in inches: joins the broken strokes of photocopies
WEAK_NUMBER = 80             # a word holding digits that scores below this may be a different number on the paper
PageProgress = Callable[[int, int, str], None]
Point = tuple[float, float]
BitmapAxes = tuple[Point, Point, Point]


def _render_scan(document: pdfium.PdfDocument, index: int, image_path: Path, dpi: int) -> BitmapAxes:
    with closing(document[index]) as page, closing(page.render(scale=dpi / 72)) as bitmap:
        with bitmap.to_pil() as image:
            # Only this temporary picture is smoothed. The page in the output PDF is never touched.
            image.filter(ImageFilter.GaussianBlur(SMOOTHING * dpi)).save(image_path, dpi=(dpi, dpi))
        # Map the OCR bitmap's axes back through the original crop and rotation.
        coordinates = bitmap.get_posconv(page)
        return (
            coordinates.to_page(0, bitmap.height),
            coordinates.to_page(bitmap.width, bitmap.height),
            coordinates.to_page(0, 0),
        )


def _recognize_scan(command: list[str], environment: dict[str, str], timeout: int, page: int, total: int) -> float:
    started = perf_counter()
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=timeout, env=environment)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError(
            f"OCR page {page} of {total} exceeded {timeout} seconds. "
            "Increase the per-page timeout and retry; no output was published."
        ) from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"OCR failed on page {page} of {total} (exit code {error.returncode}).") from error
    return perf_counter() - started


def _read_words(tsv_path: Path) -> list[tuple[str, float]]:
    """(word, confidence 0-100) for every word Tesseract scored on one page."""
    words = []
    for line in tsv_path.read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
        cells = line.split("\t")
        if len(cells) == 12 and cells[0] == "5" and cells[11].strip():
            try:
                words.append((cells[11].strip(), float(cells[10])))
            except ValueError:
                pass
    return [(text, score) for text, score in words if score >= 0]


def _confidence(words: list[tuple[str, float]]) -> float | None:
    """Mean word confidence for one page; None when no words were found (blank or picture page)."""
    return round(sum(score for _, score in words) / len(words), 1) if words else None


def _weak_numbers(words: list[tuple[str, float]]) -> list[str]:
    return [text for text, score in words if score < WEAK_NUMBER and re.search(r"\d", text)]


def _add_text_layer(target: PageObject, layer_path: Path, corners: BitmapAxes, page: int) -> None:
    layer = PdfReader(layer_path)
    if len(layer.pages) != 1:
        raise ValueError(f"OCR returned unexpected page count for page {page}")
    text_page = layer.pages[0]
    width, height = float(text_page.mediabox.width), float(text_page.mediabox.height)
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid OCR page dimensions for page {page}")
    (x, y), (right_x, right_y), (top_x, top_y) = corners
    target.merge_transformed_page(text_page, Transformation((
        (right_x - x) / width, (right_y - y) / width,
        (top_x - x) / height, (top_y - y) / height,
        x, y,
    )))


def convert(
    source: Path,
    output: Path,
    executable: str,
    language: str = "eng",
    dpi: int = 300,
    tessdata: Path | None = None,
    *,
    timings: dict | None = None,
    weak_numbers: dict[int, list[str]] | None = None,
    page_timeout: int = 600,
    progress: PageProgress | None = None,
    workers: int = 1,
) -> dict[int, float | None]:
    """Publish OCR in source order. Recognition timings sum the workers' durations.

    Returns {1-based page: mean word confidence} for every page that was OCR'd.
    weak_numbers, when given, is filled with {1-based page: numbers OCR was unsure of}.
    """
    source, output = source.resolve(), output.resolve()
    if source == output or output.exists():
        raise ValueError("Output must be a new file, different from the input")
    if dpi < 72 or dpi > 600:
        raise ValueError("DPI must be between 72 and 600")
    if page_timeout < 1:
        raise ValueError("OCR page timeout must be at least one second")
    if not 1 <= workers <= MAX_OCR_WORKERS:
        raise ValueError(f"OCR workers must be between 1 and {MAX_OCR_WORKERS}")
    requested = language.split("+")
    if not all(part and part.replace("_", "").isalnum() for part in requested):
        raise ValueError("Invalid Tesseract language selection")
    list_command = [executable, "--list-langs"]
    if tessdata is not None:
        list_command.extend(["--tessdata-dir", str(tessdata)])
    available = subprocess.run(list_command, check=True, capture_output=True, text=True, timeout=30)
    installed = set(available.stdout.splitlines()[1:])
    missing = [part for part in requested if part not in installed]
    if missing:
        raise ValueError("Missing Tesseract language pack(s): " + ", ".join(missing))
    reader = PdfReader(source)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported")
    writer = PdfWriter()
    writer.append(reader)  # copies pages and keeps bookmarks
    phase = {"render_seconds": 0.0, "recognition_seconds": 0.0, "overlay_seconds": 0.0, "save_seconds": 0.0, "ocr_pages": 0}
    total = len(reader.pages)
    arguments = ["-l", language, "--dpi", str(dpi)]
    if tessdata is not None:
        arguments.extend(["--tessdata-dir", str(tessdata)])
    arguments.extend(["-c", "tessedit_create_pdf=1", "-c", "textonly_pdf=1", "-c", "tessedit_create_tsv=1"])
    environment = os.environ.copy()
    if workers > 1:
        # Prevent each Tesseract process from competing for several CPU cores.
        environment["OMP_THREAD_LIMIT"] = "1"
    with pdfium.PdfDocument(str(source)) as document, tempfile.TemporaryDirectory(prefix="ocr-prototype-") as temporary:
        if len(document) != total:
            raise ValueError("PDF readers disagree about the number of pages")
        temp = Path(temporary)
        pending: dict[Future[float], tuple[int, Path, BitmapAxes]] = {}
        completed = 0
        confidence: dict[int, float | None] = {}

        def collect_finished() -> None:
            nonlocal completed
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                index, layer_path, corners = pending.pop(future)
                phase["recognition_seconds"] += future.result()
                (temp / f"page-{index}.png").unlink()
                started = perf_counter()
                _add_text_layer(writer.pages[index], layer_path, corners, index + 1)
                layer_path.unlink()
                tsv = layer_path.with_suffix(".tsv")
                if tsv.exists():
                    words = _read_words(tsv)
                    confidence[index + 1] = _confidence(words)
                    if weak_numbers is not None and _weak_numbers(words):
                        weak_numbers[index + 1] = _weak_numbers(words)
                    tsv.unlink()
                phase["overlay_seconds"] += perf_counter() - started
                phase["ocr_pages"] += 1
                completed += 1
                if progress:
                    progress(completed, total, f"Recognized page {index + 1} of {total}")

        # PDFium rendering and PDF assembly stay on one thread. Only the
        # external OCR processes run concurrently, with bounded temporary files.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for index, original in enumerate(reader.pages):
                if any(future.done() for future in pending):
                    collect_finished()
                if progress:
                    progress(completed, total, f"Checking page {index + 1} of {total}")
                if len((original.extract_text() or "").strip()) >= 30:
                    completed += 1
                    if progress:
                        progress(completed, total, f"Page {index + 1} of {total} already has text")
                    continue
                if len(pending) >= workers:
                    collect_finished()
                image_path = temp / f"page-{index}.png"
                base = temp / f"ocr-{index}"
                started = perf_counter()
                corners = _render_scan(document, index, image_path, dpi)
                phase["render_seconds"] += perf_counter() - started
                command = [executable, str(image_path), str(base), *arguments]
                future = pool.submit(_recognize_scan, command, environment, page_timeout, index + 1, total)
                pending[future] = (index, base.with_suffix(".pdf"), corners)
                if progress:
                    progress(completed, total, f"Submitted page {index + 1} for OCR ({len(pending)} in progress)")
            while pending:
                collect_finished()
    if completed != total or len(writer.pages) != total:
        raise ValueError("Output page count does not match input")
    started = perf_counter()
    if progress:
        progress(total, total, "Saving searchable PDF")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix=".ocr-", suffix=".pdf", dir=output.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            writer.write(stream)
        # Fail rather than overwrite a file created during the run.
        if os.name == "nt":
            os.rename(staging, output)
        else:
            os.link(staging, output)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)
    phase["save_seconds"] += perf_counter() - started
    if timings is not None:
        timings.update(phase)
    return confidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tesseract", default="tesseract")
    parser.add_argument("--language", default="eng")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--tessdata", type=Path)
    parser.add_argument("--page-timeout", type=int, default=600, help="Maximum seconds per scanned page")
    parser.add_argument("--workers", type=int, choices=range(1, MAX_OCR_WORKERS + 1), default=1)
    args = parser.parse_args()
    convert(args.source, args.output, args.tesseract, args.language, args.dpi, args.tessdata,
            page_timeout=args.page_timeout, workers=args.workers)
