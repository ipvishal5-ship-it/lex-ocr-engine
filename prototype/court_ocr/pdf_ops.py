from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
import io
import math
import os
from pathlib import Path
import tempfile
from typing import Callable, Sequence
import zlib

from PIL import Image, ImageChops, ImageFilter, ImageSequence
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    EncodedStreamObject,
    NameObject,
    NumberObject,
)
import pypdfium2 as pdfium

from .util import MB, apply_template, safe_filename, sha256_file, sorted_naturally, unit_bytes

ProgressFn = Callable[[str], None]
A4 = (595.2756, 841.8898)


@dataclass
class StepResult:
    step: str
    ok: bool = True
    path: Path | None = None
    before_mb: float = 0.0
    after_mb: float = 0.0
    pages: int = 0
    seconds: float = 0.0
    detail: str = ""

    @property
    def saving_pct(self) -> float:
        return 0.0 if self.before_mb <= 0 else (self.before_mb - self.after_mb) / self.before_mb * 100


@dataclass
class DocumentRecord:
    title: str
    source_name: str
    first: int
    last: int
    byte_size: int
    sha256: str


@dataclass
class MergeResult:
    path: Path
    pages: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    entries: list[tuple[str, int, int]] = field(default_factory=list)
    documents: list[DocumentRecord] = field(default_factory=list)

    @property
    def included(self) -> int:
        return len(self.entries)


@dataclass
class PartRecord:
    path: Path
    first: int
    last: int
    compression_level: str
    warnings: list[str] = field(default_factory=list)
    g4_pages: list[int] = field(default_factory=list)
    jpeg_pages: list[int] = field(default_factory=list)
    digital_pages: list[int] = field(default_factory=list)
    size_unit: str = "MB"
    max_bytes: int = 0


@dataclass
class SplitResult:
    files: list[Path] = field(default_factory=list)
    total_pages: int = 0
    skipped: list[str] = field(default_factory=list)
    over_size: list[str] = field(default_factory=list)
    detail: str = ""
    parts: list[PartRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.files)


@dataclass(frozen=True)
class QualityLevel:
    name: str
    dpi: int
    quality: int
    g4_only: bool = False


@dataclass
class EncodedPart:
    data: bytes
    level: str
    g4_pages: list[int]
    jpeg_pages: list[int]
    digital_pages: list[int]


class CompressionLimitError(ValueError):
    pass


QUALITY_LADDER = (
    QualityLevel("jpeg_200_75", 200, 75),
    QualityLevel("jpeg_150_65", 150, 65),
    QualityLevel("jpeg_120_50", 120, 50),
    QualityLevel("g4_200", 200, 0, g4_only=True),
)


def collect_inputs(folder: str | Path, extensions: Sequence[str], *, natural: bool = True,
                   recursive: bool = True) -> list[Path]:
    root = Path(folder)
    if not root.is_dir():
        return []
    normalized = {item.lower() if item.startswith(".") else f".{item.lower()}" for item in extensions}
    found: list[Path] = []

    def scan(directory: Path) -> None:
        children = list(directory.iterdir())
        files = [
            child for child in children
            if child.is_file() and child.suffix.lower() in normalized and not child.name.startswith(("~$", "."))
        ]
        found.extend(sorted_naturally(files, natural))
        if recursive:
            for child in sorted_naturally([item for item in children if item.is_dir()], natural):
                scan(child)

    scan(root)
    return found


def _reader(path: Path) -> PdfReader:
    try:
        reader = PdfReader(str(path), strict=True)
        if reader.is_encrypted:
            raise ValueError(
                f"Cannot read '{path.name}': the PDF is password-protected (encrypted) and must be unlocked first."
            )
        if not reader.pages:
            raise ValueError(f"Cannot read '{path.name}': the PDF contains 0 pages.")
        return reader
    except ValueError as error:
        if str(error).startswith(f"Cannot read '{path.name}':"):
            raise
        raise ValueError(f"Cannot read '{path.name}': the PDF is corrupt or unreadable ({error}).") from error
    except Exception as error:
        raise ValueError(f"Cannot read '{path.name}': the PDF is corrupt or unreadable ({error}).") from error


def is_readable_pdf(path: str | Path) -> tuple[bool, str]:
    try:
        _reader(Path(path))
        return True, ""
    except ValueError as error:
        return False, str(error)


def _save_writer(writer: PdfWriter, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite {destination}")
    fd, staging = tempfile.mkstemp(prefix=".stage1-", suffix=".tmp", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            writer.write(stream)
        if os.name == "nt":
            os.rename(staging, destination)
        else:
            os.link(staging, destination)
            os.unlink(staging)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)
    return destination


def _content_stream(writer: PdfWriter, width: float, height: float,
                    image_width: float, image_height: float) -> object:
    scale = min(width / image_width, height / image_height)
    drawn_width, drawn_height = image_width * scale, image_height * scale
    x, y = (width - drawn_width) / 2, (height - drawn_height) / 2
    content = DecodedStreamObject()
    content.set_data(
        f"q {drawn_width:.6f} 0 0 {drawn_height:.6f} {x:.6f} {y:.6f} cm /Im0 Do Q".encode("ascii")
    )
    return writer._add_object(content)


def _append_lossless_image(writer: PdfWriter, image: Image.Image) -> None:
    rgb = image.convert("RGB")
    width, height = A4
    page = writer.add_blank_page(width=width, height=height)
    xobject = EncodedStreamObject()
    xobject.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(rgb.width),
        NameObject("/Height"): NumberObject(rgb.height),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
        NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/Filter"): NameObject("/FlateDecode"),
    })
    xobject._data = zlib.compress(rgb.tobytes(), 9)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(xobject)})
    })
    page[NameObject("/Contents")] = _content_stream(writer, width, height, rgb.width, rgb.height)


def merge_files(files: Sequence[Path], out_path: str | Path, *, create_bookmarks: bool = True,
                blank_separator: bool = False, flatten_rotation: bool = False,
                progress: ProgressFn | None = None, on_error: str = "abort") -> MergeResult:
    if on_error != "abort":
        raise ValueError("Stage 1 does not skip unreadable inputs; use on_error='abort'")
    paths = [Path(path) for path in files]
    if not paths:
        raise ValueError("At least one input document is required")
    destination = Path(out_path)
    writer = PdfWriter()
    result = MergeResult(path=destination)
    for position, source in enumerate(paths, 1):
        if progress:
            progress(f"[merge] {position}/{len(paths)} {source.name}")
        first = len(writer.pages) + 1
        title = safe_filename(source.stem, f"Document {position}")
        if source.suffix.lower() == ".pdf":
            reader = _reader(source)
            writer.append(reader, import_outline=False)
        else:
            try:
                with Image.open(source) as image:
                    frames = [frame.copy() for frame in ImageSequence.Iterator(image)]
                if not frames:
                    raise ValueError("image contains no frames")
                for frame in frames:
                    _append_lossless_image(writer, frame)
            except Exception as error:
                raise ValueError(f"{source.name}: corrupt or unsupported image: {error}") from error
        last = len(writer.pages)
        if last < first:
            raise ValueError(f"{source.name}: no pages produced")
        result.entries.append((title, first, last))
        result.documents.append(DocumentRecord(
            title=title,
            source_name=source.name,
            first=first,
            last=last,
            byte_size=source.stat().st_size,
            sha256=sha256_file(source),
        ))
        if create_bookmarks:
            writer.add_outline_item(title, first - 1)
        if blank_separator and position < len(paths):
            writer.add_blank_page(width=A4[0], height=A4[1])
    writer.add_metadata({"/Producer": "ocr-rebuild-stage1"})
    _save_writer(writer, destination)
    result.pages = len(writer.pages)
    return result


def _has_digital_text(page: object) -> bool:
    text = page.extract_text() or ""
    return len(text.strip()) >= 30


def _has_significant_colour(image: Image.Image) -> bool:
    if image.mode not in ("RGB", "RGBA"):
        return False
    rgb = image.convert("RGB")
    rgb.thumbnail((240, 340), Image.Resampling.NEAREST)
    coloured = 0
    pixels = rgb.tobytes()
    for offset in range(0, len(pixels), 3):
        red, green, blue = pixels[offset], pixels[offset + 1], pixels[offset + 2]
        if max(red, green, blue) - min(red, green, blue) > 12:
            coloured += 1
            if coloured >= 10:
                return True
    return False


def is_g4_eligible(image: Image.Image) -> bool:
    """Strict bilevel-text G4 eligibility rule.

    Rejects:
      1. Any colour page (stamp/signature/highlight): >= 10 pixels with max(R,G,B)-min(R,G,B) > 12 on 240x340 NEAREST.
      2. Grey tables / halftones / shading: > 3.5% pixels in [86..205] on 480x680 NEAREST, or > 12% after BoxBlur(1).
      3. Isolated faint strokes (pencil marks, faint signatures, light gray stamps): > 0.10% pixels in [86..205]
         after MinFilter(3) (which absorbs 1px anti-aliasing around black text into dark ink, leaving standalone
         faint strokes exposed).
      4. Low-contrast or blank/inverted pages: dark [0..85] outside [0.05%, 40%], bright [206..255] < 50%, or p95-p05 < 140.
    """
    if _has_significant_colour(image):
        return False
    gray = image.convert("L")
    gray.thumbnail((480, 680), Image.Resampling.NEAREST)
    histogram = gray.histogram()
    total = max(1, gray.width * gray.height)
    dark = sum(histogram[:86]) / total
    mid_gray = sum(histogram[86:206]) / total
    bright = sum(histogram[206:]) / total
    if dark < 0.0005 or dark > 0.40 or bright < 0.50 or mid_gray > 0.035:
        return False

    # Absorb 2px edge anti-aliasing around dark ink; standalone pencil/faint-sig/grey-table pixels remain in [86..205]
    dark_far = gray.point(lambda p: 0 if p <= 85 else 255).filter(ImageFilter.MinFilter(5))
    mid_mask = gray.point(lambda p: 255 if 86 <= p <= 205 else 0)
    isolated_mid = ImageChops.darker(mid_mask, dark_far).histogram()[255] / total
    if isolated_mid > 0.0010:
        return False

    blurred = gray.filter(ImageFilter.BoxBlur(1))
    b_hist = blurred.histogram()
    if sum(b_hist[86:206]) / total > 0.12:
        return False

    def percentile(fraction: float) -> int:
        target = total * fraction
        running = 0
        for value, count in enumerate(histogram):
            running += count
            if running >= target:
                return value
        return 255

    return percentile(0.95) - percentile(0.05) >= 140


def _encode_g4(image: Image.Image) -> bytes:
    gray = image.convert("L")
    bilevel = gray.point(lambda pixel: 0 if pixel < 175 else 255, mode="1")
    buffer = io.BytesIO()
    bilevel.save(buffer, format="TIFF", compression="group4", tiffinfo={278: bilevel.height})
    buffer.seek(0)
    with Image.open(buffer) as tiff:
        offset = tiff.tag_v2[273][0]
        count = tiff.tag_v2[279][0]
    return buffer.getvalue()[offset:offset + count]


def _append_compressed_page(writer: PdfWriter, image: Image.Image, width_pt: float, height_pt: float,
                            quality: QualityLevel, use_g4: bool) -> None:
    page = writer.add_blank_page(width=width_pt, height=height_pt)
    if use_g4:
        data = _encode_g4(image)
        filter_name = "/CCITTFaxDecode"
        is_rgb = False
        bits = 1
    else:
        converted = image if image.mode in ("RGB", "L") else image.convert("RGB")
        buffer = io.BytesIO()
        converted.save(buffer, format="JPEG", quality=50 if quality.g4_only else quality.quality, optimize=True)
        data = buffer.getvalue()
        filter_name = "/DCTDecode"
        is_rgb = converted.mode == "RGB"
        bits = 8
    xobject = EncodedStreamObject()
    xobject.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(image.width),
        NameObject("/Height"): NumberObject(image.height),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB" if is_rgb else "/DeviceGray"),
        NameObject("/BitsPerComponent"): NumberObject(bits),
        NameObject("/Filter"): NameObject(filter_name),
    })
    if use_g4:
        xobject[NameObject("/DecodeParms")] = DictionaryObject({
            NameObject("/K"): NumberObject(-1),
            NameObject("/Columns"): NumberObject(image.width),
            NameObject("/Rows"): NumberObject(image.height),
            NameObject("/BlackIs1"): BooleanObject(True),
        })
    xobject._data = data
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(xobject)})
    })
    content = DecodedStreamObject()
    content.set_data(f"q {width_pt:.6f} 0 0 {height_pt:.6f} 0 0 cm /Im0 Do Q".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(content)


def _encode_part(reader: PdfReader, first: int, count: int, level: QualityLevel | None) -> EncodedPart:
    writer = PdfWriter()
    g4_pages: list[int] = []
    jpeg_pages: list[int] = []
    digital_pages: list[int] = []
    with pdfium.PdfDocument(reader.stream) as document:
        for index in range(first - 1, first - 1 + count):
            page_number = index + 1
            page = reader.pages[index]
            if level is None or _has_digital_text(page):
                writer.add_page(page)
                digital_pages.append(page_number)
                continue
            with closing(document[index]) as source_page, closing(source_page.render(scale=level.dpi / 72)) as bitmap:
                image = bitmap.to_pil()
                width_pt, height_pt = source_page.get_size()
            use_g4 = level.g4_only and is_g4_eligible(image)
            encoding_level = level
            if level.g4_only and not use_g4:
                encoding_level = QUALITY_LADDER[2]
                with closing(document[index]) as source_page, closing(source_page.render(scale=encoding_level.dpi / 72)) as bitmap:
                    image = bitmap.to_pil()
                    width_pt, height_pt = source_page.get_size()
            _append_compressed_page(writer, image, width_pt, height_pt, encoding_level, use_g4)
            if use_g4:
                g4_pages.append(page_number)
            else:
                jpeg_pages.append(page_number)
    writer.add_metadata({"/Producer": "ocr-rebuild-stage1"})
    buffer = io.BytesIO()
    writer.write(buffer)
    if level is None:
        name = "source_lossless"
    elif not level.g4_only:
        name = level.name
    elif digital_pages or jpeg_pages:
        name = "mixed_g4_200_jpeg_120_50"
    else:
        name = "g4_200"
    return EncodedPart(buffer.getvalue(), name, g4_pages, jpeg_pages, digital_pages)


def _first_fit(reader: PdfReader, first: int, count: int, max_bytes: int,
               compress: bool) -> tuple[EncodedPart | None, list[tuple[str, int]]]:
    attempts: list[tuple[str, int]] = []
    levels = QUALITY_LADDER if compress else (None,)
    for level in levels:
        encoded = _encode_part(reader, first, count, level)
        name = level.name if level else "source_lossless"
        attempts.append((name, len(encoded.data)))
        if len(encoded.data) <= max_bytes:
            return encoded, attempts
    return None, attempts


def split_pdf(doc_path: str | Path, out_dir: str | Path, *, mode: str = "both", max_pages: int = 42,
              max_size_mb: float = 19.6, size_unit: str = "MB", keep_bookmark_boundaries: bool = False,
              name_template: str = "{case}_Part{index:02d}.pdf", case: str = "Case", court: str = "",
              bank: str = "", number: str = "", start_index: int = 1, part_of_total: bool = False,
              progress: ProgressFn | None = None, compress: bool = True) -> SplitResult:
    source, output = Path(doc_path), Path(out_dir)
    if not 1 <= max_pages <= 42:
        raise ValueError("Stage 1 max_pages must be between 1 and 42")
    if not math.isfinite(max_size_mb) or max_size_mb <= 0:
        raise ValueError("A positive, finite max_size_mb is required")
    unit = str(size_unit or "MB").strip()
    max_bytes = int(max_size_mb * unit_bytes(unit))
    reader = _reader(source)
    output.mkdir(parents=True, exist_ok=True)
    result = SplitResult(total_pages=len(reader.pages))
    if keep_bookmark_boundaries:
        result.warnings.append("Stage 1 does not preserve bookmark boundaries when splitting")
    cache: dict[tuple[int, int], tuple[EncodedPart | None, list[tuple[str, int]]]] = {}
    created: list[Path] = []
    first = 1
    index = start_index
    try:
        while first <= result.total_pages:
            maximum = min(max_pages, result.total_pages - first + 1)
            low, high = 1, maximum
            best: tuple[int, EncodedPart] | None = None
            while low <= high:
                count = (low + high) // 2
                key = (first, count)
                if key not in cache:
                    cache[key] = _first_fit(reader, first, count, max_bytes, compress)
                encoded, _ = cache[key]
                if encoded is None:
                    high = count - 1
                else:
                    best = count, encoded
                    low = count + 1
            if best is None:
                _, attempts = cache[(first, 1)]
                detail = ", ".join(f"{name}={size} bytes" for name, size in attempts)
                raise CompressionLimitError(
                    f"No compression level fits page {first} within {max_bytes} bytes; attempted: {detail}"
                )
            count, encoded = best
            last = first + count - 1
            filename = safe_filename(apply_template(
                name_template, case=case, court=court, bank=bank, number=number,
                index=index, pages=count, start=first, end=last, total=result.total_pages,
                part=index, parts="" if not part_of_total else 0,
            ))
            destination = output / filename
            if destination.exists():
                raise FileExistsError(f"Refusing to overwrite {destination}")
            warnings: list[str] = []
            if encoded.level not in ("jpeg_200_75", "source_lossless"):
                warnings.append(
                    f"Part {index} pages {first}-{last} fell back to {encoded.level}; "
                    f"higher-quality levels exceeded {max_bytes} bytes"
                )
            if encoded.level == "mixed_g4_200_jpeg_120_50":
                warnings.append(
                    f"Part {index} kept colour, low-contrast, continuously toned, or digital pages out of G4"
                )
            with destination.open("xb") as stream:
                stream.write(encoded.data)
            created.append(destination)
            record = PartRecord(
                destination,
                first,
                last,
                encoded.level,
                warnings,
                g4_pages=encoded.g4_pages,
                jpeg_pages=encoded.jpeg_pages,
                digital_pages=encoded.digital_pages,
                size_unit=unit,
                max_bytes=max_bytes,
            )
            result.parts.append(record)
            result.files.append(destination)
            result.warnings.extend(warnings)
            if progress:
                progress(f"[split] part {index}: pages {first}-{last}, {encoded.level}, {len(encoded.data)} bytes")
            first = last + 1
            index += 1
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    result.detail = f"{len(result.files)} part(s); {result.total_pages} pages; cap {max_size_mb:g} {unit} ({max_bytes} bytes)"
    return result
