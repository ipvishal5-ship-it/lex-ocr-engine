"""Experimental PDF operations for the replacement court-document workflow."""
from __future__ import annotations

import io
import os
from pathlib import Path
import tempfile
from typing import Iterable

from PIL import Image, ImageSequence
import pikepdf
import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader


def _reader(path: Path) -> PdfReader:
    reader = PdfReader(path, strict=True)
    if reader.is_encrypted:
        raise ValueError(f"Encrypted PDF is not supported: {path.name}")
    if not reader.pages:
        raise ValueError(f"PDF has no pages: {path.name}")
    return reader


def _save(writer: PdfWriter, destination: Path) -> Path:
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite {destination}")
    fd, staging = tempfile.mkstemp(prefix=".pdf-", suffix=".tmp", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            writer.write(stream)
        if os.name == "nt":
            os.rename(staging, destination)
        else:
            os.link(staging, destination)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)
    return destination


def merge(inputs: Iterable[Path], destination: Path) -> Path:
    """Combine PDFs and image frames in the supplied order; fail on any bad input."""
    paths = [Path(path) for path in inputs]
    if not paths:
        raise ValueError("At least one input is required")
    if destination.resolve() in {path.resolve() for path in paths}:
        raise ValueError("Output must differ from every input")
    writer = PdfWriter()
    buffers: list[io.BytesIO] = []
    for path in paths:
        if path.suffix.lower() == ".pdf":
            reader = _reader(path)
        else:
            with Image.open(path) as image:
                frames = [frame.convert("RGB") for frame in ImageSequence.Iterator(image)]
                if not frames:
                    raise ValueError(f"Image contains no frames: {path.name}")
                data = io.BytesIO()
                frames[0].save(data, "PDF", save_all=True, append_images=frames[1:])
                data.seek(0)
                buffers.append(data)
                reader = PdfReader(data)
        start = len(writer.pages)
        writer.append(reader, import_outline=False)
        writer.add_outline_item(path.stem, start)
    return _save(writer, destination)


def split(source: Path, output_dir: Path, pages_per_part: int) -> list[Path]:
    """Split by page count. Preflight all filenames and never overwrite files."""
    if pages_per_part < 1:
        raise ValueError("pages_per_part must be positive")
    reader = _reader(source)
    destinations = [output_dir / f"{source.stem}_part_{n + 1:03d}.pdf" for n in range((len(reader.pages) + pages_per_part - 1) // pages_per_part)]
    if any(path.exists() or path.resolve() == source.resolve() for path in destinations):
        raise FileExistsError("A split destination already exists")
    saved: list[Path] = []
    for index, destination in enumerate(destinations):
        writer = PdfWriter()
        start = index * pages_per_part
        for page in reader.pages[start:start + pages_per_part]:
            writer.add_page(page)
        saved.append(_save(writer, destination))
    return saved


def split_to_limit(source: Path, output_dir: Path, pages_per_part: int, max_bytes: int, progress=None) -> list[Path]:
    """Split by measured file size and page count, without changing page images."""
    if pages_per_part < 1 or max_bytes < 1:
        raise ValueError('Page and byte limits must be positive')
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []
    with pikepdf.open(source) as source_pdf:
        start = 0
        while start < len(source_pdf.pages):
            low, high = 1, min(pages_per_part, len(source_pdf.pages) - start)
            best = 0
            with tempfile.NamedTemporaryFile(prefix='.size-candidate-', suffix='.pdf', dir=output_dir, delete=False) as file:
                candidate = Path(file.name)
            with tempfile.NamedTemporaryFile(prefix='.size-best-', suffix='.pdf', dir=output_dir, delete=False) as file:
                best_path = Path(file.name)
            try:
                while low <= high:
                    count = (low + high) // 2
                    with pikepdf.Pdf.new() as part:
                        part.pages.extend(source_pdf.pages[start:start + count])
                        part.remove_unreferenced_resources()
                        part.save(candidate, compress_streams=True,
                                  recompress_flate=True,
                                  object_stream_mode=pikepdf.ObjectStreamMode.generate)
                    if candidate.stat().st_size <= max_bytes:
                        best = count
                        os.replace(candidate, best_path)
                        low = count + 1
                    else:
                        candidate.unlink()
                        high = count - 1
                if not best:
                    raise ValueError(f'Page {start + 1} alone exceeds the size limit. Increase the limit or compress that page separately.')
                destination = output_dir / f'{source.stem}_part_{len(results) + 1:03d}.pdf'
                if destination.exists():
                    raise FileExistsError(f'Refusing to overwrite {destination}')
                if os.name == 'nt':
                    os.rename(best_path, destination)
                else:
                    os.link(best_path, destination)
                    best_path.unlink()
                results.append(destination)
                start += best
                if progress:
                    progress(start, len(source_pdf.pages), f'Created {len(results)} part(s); {start} of {len(source_pdf.pages)} pages assigned')
            finally:
                candidate.unlink(missing_ok=True)
                best_path.unlink(missing_ok=True)
    return results


def check_stamp_clear(source: Path, image_path: Path, page_numbers: list[int], width_percent: float = 20, progress=None) -> None:
    """Reject seal placements over visible dark marks; conservative by design."""
    with Image.open(image_path) as image:
        aspect = image.height / image.width
    conflicts = []
    with pdfium.PdfDocument(source) as document:
        selected = sorted(set(page_numbers))
        for index, number in enumerate(selected, 1):
            page = document[number - 1]
            try:
                width, height = page.get_size()
                stamp_width = width * width_percent / 100
                stamp_height = stamp_width * aspect
                if stamp_height > height - 36:
                    raise ValueError('Stamp image is too tall for the page')
                bitmap = page.render(scale=1, draw_annots=True)
                try:
                    with bitmap.to_pil() as rendered:
                        # PDF coordinates start at the lower-left; images start at the top.
                        box = (max(0, int(width - stamp_width - 18)),
                               max(0, int(height - 18 - stamp_height)),
                               min(rendered.width, int(width - 18) + 1),
                               min(rendered.height, int(height - 18) + 1))
                        with rendered.crop(box).convert('L') as region:
                            if region.point(lambda pixel: 255 if pixel < 200 else 0).getbbox():
                                conflicts.append(number)
                finally:
                    bitmap.close()
            finally:
                page.close()
            if progress:
                progress(index, len(selected), f'Checking seal position on page {number}')
    if conflicts:
        sample = ', '.join(map(str, conflicts[:20]))
        suffix = ' ...' if len(conflicts) > 20 else ''
        raise ValueError(f'Seal may cover existing content on page(s): {sample}{suffix}. Turn off the seal and review placement manually.')


def compress(source: Path, destination: Path) -> Path:
    """Losslessly compress content streams; size reduction is not guaranteed."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    reader = _reader(source)
    writer = PdfWriter()
    writer.append(reader)
    for page in writer.pages:
        page.compress_content_streams()
    return _save(writer, destination)


def compact(source: Path, destination: Path) -> Path:
    """Remove unused PDF resources without resampling page images."""
    source, destination = source.resolve(), destination.resolve()
    if source == destination or destination.exists():
        raise FileExistsError("Output must be a new file, different from the input")
    # A rewritten PDF invalidates an existing digital signature.
    with source.open("rb") as stream:
        previous = b""
        while block := stream.read(1024 * 1024):
            if b"/ByteRange" in previous + block:
                raise ValueError("Signed PDF requires a separate signature-preserving workflow")
            previous = block[-16:]
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix=".compact-", suffix=".pdf", dir=destination.parent)
    os.close(fd)
    try:
        with pikepdf.open(source) as pdf:
            if pdf.is_encrypted:
                raise ValueError("Encrypted PDFs are not supported")
            pdf.remove_unreferenced_resources()
            pdf.save(staging, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
        if os.name == "nt":
            os.rename(staging, destination)
        else:
            os.link(staging, destination)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)
    return destination


def _page_size(page) -> tuple[float, float]:
    box = page.mediabox
    if int(page.get("/Rotate", 0)) % 360 or float(box.left) != 0 or float(box.bottom) != 0 or page.cropbox != box:
        raise ValueError("Rotated or cropped pages need manual review; overlay is not supported")
    return float(box.width), float(box.height)


def paginate(source: Path, destination: Path, start: int = 1, progress=None) -> Path:
    """Add a centered bottom page number to each unrotated, uncropped page."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    reader = _reader(source)
    writer = PdfWriter()
    writer.append(reader)
    for index, page in enumerate(writer.pages):
        width, height = _page_size(page)
        data = io.BytesIO()
        overlay = canvas.Canvas(data, pagesize=(width, height))
        overlay.setFont("Helvetica", 10)
        overlay.drawCentredString(width / 2, 18, str(start + index))
        overlay.save()
        data.seek(0)
        page.merge_page(PdfReader(data).pages[0])
        if progress:
            progress(index + 1, len(writer.pages), f'Numbered page {index + 1} of {len(writer.pages)}')
    return _save(writer, destination)


def cover(source: Path, destination: Path, title: str) -> Path:
    """Prepend a plain cover page using the first page's dimensions."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    if not title.strip() or not title.isascii() or len(title) > 60 or "\n" in title:
        raise ValueError("Cover title must be a single line of 1–60 ASCII characters")
    reader = _reader(source)
    width, height = _page_size(reader.pages[0])
    data = io.BytesIO()
    sheet = canvas.Canvas(data, pagesize=(width, height))
    sheet.setFont("Helvetica-Bold", 18)
    if sheet.stringWidth(title, "Helvetica-Bold", 18) > width - 72:
        raise ValueError("Cover title is too wide for the page")
    sheet.drawCentredString(width / 2, height - 100, title)
    sheet.save()
    data.seek(0)
    writer = PdfWriter()
    writer.add_page(PdfReader(data).pages[0])
    writer.append(reader)
    return _save(writer, destination)


def stamp(source: Path, destination: Path, image_path: Path, page_numbers: list[int], width_percent: float = 20, progress=None) -> Path:
    """Stamp selected one-based page numbers in the bottom-right corner."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    if not 0 < width_percent <= 50:
        raise ValueError("Stamp width must be greater than zero and at most 50 percent")
    reader = _reader(source)
    if not page_numbers or any(number < 1 or number > len(reader.pages) for number in page_numbers):
        raise ValueError("Stamp page selection is empty or out of range")
    for number in sorted(set(page_numbers)):
        _page_size(reader.pages[number - 1])
    check_stamp_clear(source, image_path, page_numbers, width_percent, progress=progress)
    with Image.open(image_path) as image:
        aspect = image.height / image.width
    writer = PdfWriter()
    writer.append(reader)
    selected = sorted(set(page_numbers))
    for index, number in enumerate(selected, 1):
        page = writer.pages[number - 1]
        width, height = _page_size(page)
        stamp_width = width * width_percent / 100
        stamp_height = stamp_width * aspect
        if stamp_height > height - 36:
            raise ValueError("Stamp image is too tall for the page")
        data = io.BytesIO()
        overlay = canvas.Canvas(data, pagesize=(width, height))
        overlay.drawImage(ImageReader(str(image_path)), width - stamp_width - 18, 18, stamp_width, stamp_height, mask="auto")
        overlay.save()
        data.seek(0)
        page.merge_page(PdfReader(data).pages[0])
        if progress:
            progress(index, len(selected), f'Sealed page {number}')
    return _save(writer, destination)
