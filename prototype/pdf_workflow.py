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
from pypdf import PdfReader, PdfWriter, Transformation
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
    """Split by measured pypdf output size and page count, without changing page images."""
    if pages_per_part < 1 or max_bytes < 1:
        raise ValueError('Page and byte limits must be positive')
    reader = _reader(source)
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []
    start = 0
    while start < len(reader.pages):
        low, high = 1, min(pages_per_part, len(reader.pages) - start)
        best = 0
        with tempfile.NamedTemporaryFile(prefix='.size-candidate-', suffix='.pdf', dir=output_dir, delete=False) as file:
            candidate = Path(file.name)
        with tempfile.NamedTemporaryFile(prefix='.size-best-', suffix='.pdf', dir=output_dir, delete=False) as file:
            best_path = Path(file.name)
        try:
            while low <= high:
                count = (low + high) // 2
                writer = PdfWriter()
                for page in reader.pages[start:start + count]:
                    writer.add_page(page)
                with candidate.open('wb') as stream:
                    writer.write(stream)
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
                progress(start, len(reader.pages), f'Created {len(results)} part(s); {start} of {len(reader.pages)} pages assigned')
        finally:
            candidate.unlink(missing_ok=True)
            best_path.unlink(missing_ok=True)
    return results


def check_stamp_clear(source: Path, image_path: Path, page_numbers: list[int], width_percent: float = 20, progress=None, at=None) -> None:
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
                # Render only the seal box (crop = points cut from left, bottom, right, top): ~10x faster.
                left, bottom = _stamp_origin(width, height, stamp_width, stamp_height, at)
                crop = (max(0.0, left), max(0.0, bottom),
                        max(0.0, width - left - stamp_width - 1), max(0.0, height - bottom - stamp_height - 1))
                bitmap = page.render(scale=1, draw_annots=True, crop=crop)
                try:
                    with bitmap.to_pil() as rendered, rendered.convert('L') as region:
                        if region.point(lambda pixel: 255 if pixel < 200 else 0).getbbox():
                            conflicts.append(number)
                finally:
                    bitmap.close()
            finally:
                page.close()
            if progress:
                progress(index, len(selected), f'Checking seal position on page {number}')
            if len(conflicts) > 20:  # enough to refuse and to show the lawyer where
                break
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


MARGIN = 18  # points kept clear at every page edge


def _place(width: float, height: float, w: float, h: float, at) -> tuple[float, float]:
    """Lower-left corner for a w x h box centred at `at` = (% from left, % from top), kept inside the margin."""
    cx, cy = width * at[0] / 100, height * (1 - at[1] / 100)
    left = min(max(cx - w / 2, MARGIN), width - w - MARGIN)
    bottom = min(max(cy - h / 2, MARGIN), height - h - MARGIN)
    return left, bottom


def label_box(width: float, height: float, label: str, font: str, size: float, at) -> tuple[float, float, float]:
    """(left, bottom, text width) of a page-number label; at=None = bottom-centre."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    text_w = stringWidth(label, font, size)
    if at is None:
        return width / 2 - text_w / 2, MARGIN, text_w
    left, bottom = _place(width, height, text_w, size, at)
    return left, bottom, text_w


def paginate(source: Path, destination: Path, start: int = 1, progress=None, fmt: str = "{page}",
             at=None, size: float = 10, bold: bool = False, skip: int = 0) -> Path:
    """Add a page number to each unrotated, uncropped page.

    fmt supports {page} and {total} (the last page number); plain replace, not str.format.
    at = (% from left, % from top) of the label centre; None keeps the original bottom-centre spot.
    The first `skip` pages get no number; numbering of the rest begins at `start`.
    """
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    if not 6 <= size <= 24:
        raise ValueError("Page-number size must be between 6 and 24 points")
    reader = _reader(source)
    writer = PdfWriter()
    writer.append(reader)
    font = "Helvetica-Bold" if bold else "Helvetica"
    last = start + len(writer.pages) - skip - 1
    for index, page in enumerate(writer.pages):
        if index < skip:
            continue
        width, height = _page_size(page)
        data = io.BytesIO()
        overlay = canvas.Canvas(data, pagesize=(width, height))
        overlay.setFont(font, size)
        label = fmt.replace("{page}", str(start + index - skip)).replace("{total}", str(last))
        left, bottom, _ = label_box(width, height, label, font, size, at)
        overlay.drawString(left, bottom, label)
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


def _stamp_origin(width: float, height: float, stamp_width: float, stamp_height: float, at) -> tuple[float, float]:
    if at is None:  # original bottom-right corner
        return width - stamp_width - MARGIN, MARGIN
    return _place(width, height, stamp_width, stamp_height, at)


def stamp(source: Path, destination: Path, image_path: Path, page_numbers: list[int], width_percent: float = 20, progress=None, at=None) -> Path:
    """Stamp selected one-based page numbers; at = (% from left, % from top) of the seal centre, None = bottom-right."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    if not 0 < width_percent <= 50:
        raise ValueError("Stamp width must be greater than zero and at most 50 percent")
    reader = _reader(source)
    if not page_numbers or any(number < 1 or number > len(reader.pages) for number in page_numbers):
        raise ValueError("Stamp page selection is empty or out of range")
    for number in sorted(set(page_numbers)):
        _page_size(reader.pages[number - 1])
    check_stamp_clear(source, image_path, page_numbers, width_percent, progress=progress, at=at)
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
        left, bottom = _stamp_origin(width, height, stamp_width, stamp_height, at)
        overlay.drawImage(ImageReader(str(image_path)), left, bottom, stamp_width, stamp_height, mask="auto")
        overlay.save()
        data.seek(0)
        page.merge_page(PdfReader(data).pages[0])
        if progress:
            progress(index, len(selected), f'Sealed page {number}')
    return _save(writer, destination)


# --- Page clean-up: upright + A4 (Level 1a step 3) ---------------------------------------------
A4_PT = (595.28, 841.89)
SCAN_TEXT_CHARS = 30  # pages with less extractable text than this are treated as scans for OSD


def detect_rotation(image_path: Path, tesseract: str, tessdata: Path | None = None, min_confidence: float = 2.0) -> int:
    """Clockwise degrees (0/90/180/270) that make a scanned page upright, from Tesseract OSD.

    ponytail: min_confidence is a calibration knob; OSD gave 3-6 on real case scans. Blank or
    picture-only pages fail OSD and stay as they are.
    """
    import re
    import subprocess
    cmd = [tesseract, str(image_path), "-", "--psm", "0", "--dpi", "150"]
    if tessdata:
        cmd += ["--tessdata-dir", str(tessdata)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    rotate = re.search(r"Rotate:\s*(\d+)", out)
    confidence = re.search(r"Orientation confidence:\s*([\d.]+)", out)
    if not rotate or not confidence or float(confidence.group(1)) < min_confidence:
        return 0
    return int(rotate.group(1)) % 360


MAX_SKEW = 5.0   # ponytail: calibration knobs; scans skewed more than 5 degrees are left for a re-scan
MIN_SKEW = 0.4   # below this the eye cannot see it and resampling is not worth it


def _row_score(ink: Image.Image, angle: float) -> float:
    """Sharpness of the horizontal ink profile after rotating by angle; straight text lines score highest."""
    # angle 0 still resamples (Pillow copies on exact 0), so every angle is blurred alike and compared fairly
    turned = ink.rotate(angle or 1e-6, resample=Image.Resampling.BILINEAR, fillcolor=0)
    rows = list(turned.resize((1, ink.height), Image.Resampling.BOX).getdata())
    return sum((a - b) ** 2 for a, b in zip(rows, rows[1:]))


def detect_skew(image: Image.Image) -> float:
    """Counter-clockwise degrees that straighten the text lines of an upright page (projection profile, Pillow only)."""
    gray = image.convert("L")
    gray.thumbnail((700, 700))
    w, h = gray.size  # inner 76% only: dark photocopy edges and shadows at the border fake a strong line
    ink = gray.crop((w * 12 // 100, h * 12 // 100, w * 88 // 100, h * 88 // 100)).point(lambda v: 255 if v < 140 else 0)
    if not ink.getbbox():
        return 0.0
    coarse = max((a / 2 for a in range(int(-MAX_SKEW * 2), int(MAX_SKEW * 2) + 1)), key=lambda a: _row_score(ink, a))
    best = max((coarse + d / 10 for d in range(-4, 5)), key=lambda a: _row_score(ink, a))
    flat = _row_score(ink, 0.0)
    # Only trust a clear win: photos and blank pages give flat profiles at every angle.
    if abs(best) < MIN_SKEW or abs(best) > MAX_SKEW or _row_score(ink, best) < flat * 1.15:
        return 0.0
    return round(best, 1)


def _fit_to_a4(page) -> bool:
    """Flatten /Rotate, then scale the visible (crop) box onto an A4 page of the same orientation.

    Content outside the crop box stays hidden (clip). Returns False if the page was already A4.
    ponytail: link annotations are not moved; scans rarely have any.
    """
    from pypdf.generic import ContentStream, FloatObject, NameObject, RectangleObject
    rotated = page.rotation % 360 != 0
    if rotated:
        page.transfer_rotation_to_content()
    box = page.cropbox
    left, bottom, w, h = float(box.left), float(box.bottom), float(box.width), float(box.height)
    tw, th = A4_PT if h >= w else A4_PT[::-1]
    same_box = page.cropbox == page.mediabox and left == 0 and bottom == 0
    if not rotated and same_box and abs(w - tw) <= 2 and abs(h - th) <= 2:
        return False
    s = min(tw / w, th / h)
    dx, dy = (tw - w * s) / 2, (th - h * s) / 2
    f = lambda *v: [FloatObject(round(x, 4)) for x in v]
    contents = page.get_contents()
    ops = ContentStream(contents, page.indirect_reference.pdf).operations if contents is not None else []
    stream = ContentStream(None, page.indirect_reference.pdf)
    stream.operations = ([([], b"q"), (f(dx, dy, w * s, h * s), b"re"), ([], b"W"), ([], b"n"),
                          (f(s, 0, 0, s, dx - left * s, dy - bottom * s), b"cm")] + ops + [([], b"Q")])
    page.replace_contents(stream)
    a4 = RectangleObject([0, 0, tw, th])
    page.mediabox = a4
    page.cropbox = a4
    for name in ("/TrimBox", "/BleedBox", "/ArtBox"):
        if name in page:
            page[NameObject(name)] = a4
    return True


def normalize_pages(source: Path, destination: Path, a4: bool = True, auto_rotate: bool = True,
                    tesseract: str | None = None, tessdata: Path | None = None, workers: int = 1, progress=None,
                    deskew: bool = False) -> dict:
    """Turn sideways/upside-down scans upright (OSD), straighten slightly tilted ones (deskew) and fit
    every page to A4. Never drops or reorders pages."""
    from concurrent.futures import ThreadPoolExecutor
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    reader = _reader(source)
    total = len(reader.pages)
    turns: dict[int, int] = {}
    tilts: dict[int, float] = {}
    if (auto_rotate and tesseract) or deskew:
        scans = [i for i, p in enumerate(reader.pages) if len((p.extract_text() or "").strip()) < SCAN_TEXT_CHARS]
        with tempfile.TemporaryDirectory(prefix="osd_") as tmp, pdfium.PdfDocument(source) as doc:
            images = []
            for i in scans:  # render serially (pdfium is not thread-safe), detect in parallel
                page = doc[i]
                try:
                    path = Path(tmp) / f"{i}.png"
                    page.render(scale=150 / 72).to_pil().convert("L").save(path)
                    images.append((i, path))
                finally:
                    page.close()
            def inspect(item):
                deg = detect_rotation(item[1], tesseract, tessdata) if auto_rotate and tesseract else 0
                if not deskew:
                    return deg, 0.0
                with Image.open(item[1]) as image:
                    return deg, detect_skew(image.rotate(-deg, expand=True) if deg else image)

            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                for (i, _), (deg, tilt) in zip(images, pool.map(inspect, images)):
                    if deg:
                        turns[i] = deg
                    if tilt:
                        tilts[i] = tilt
    writer = PdfWriter()
    writer.append(reader)
    resized = 0
    for i, page in enumerate(writer.pages):
        if i in turns:
            page.rotate(turns[i])
        if a4:
            resized += _fit_to_a4(page)
        elif page.rotation % 360:
            page.transfer_rotation_to_content()  # numbers/seal need unrotated pages
        if i in tilts:  # rotate the content about the page centre; the page itself stays put
            box = page.mediabox
            cx, cy = float(box.left) + float(box.width) / 2, float(box.bottom) + float(box.height) / 2
            page.add_transformation(Transformation().translate(-cx, -cy).rotate(tilts[i]).translate(cx, cy))
        if progress:
            progress(i + 1, total, f"Cleaned page {i + 1} of {total}")
    _save(writer, destination)
    return {"pages": total, "rotated": sorted(p + 1 for p in turns), "resized": resized,
            "straightened": {p + 1: t for p, t in sorted(tilts.items())}}


# --- Bookmarks per index item in every final part (Level 1a step 5) ----------------------------
def bookmark_part(source: Path, destination: Path, entries: list[tuple[str, int]], first: int, last: int) -> int:
    """Replace a part's bookmarks with the index entries that fall on its bundle pages [first, last].

    entries = [(title, first bundle page)] in bundle order. If the part opens in the middle of an
    item, that item is bookmarked on the part's first page as "(continued)". Returns bookmarks added.
    """
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    reader = _reader(source)
    if len(reader.pages) != last - first + 1:
        raise ValueError("Part page count does not match its bundle page range")
    writer = PdfWriter()
    writer.append(reader, import_outline=False)
    marks: list[tuple[str, int]] = []
    before = [title for title, page in entries if page < first]
    if before and not any(page == first for _, page in entries):
        marks.append((f"{before[-1]} (continued)", 0))
    marks += [(title, page - first) for title, page in entries if first <= page <= last]
    for title, index in marks:
        writer.add_outline_item(title[:120], index)
    writer.page_mode = "/UseOutlines"  # open with the bookmark panel showing
    _save(writer, destination)
    return len(marks)
