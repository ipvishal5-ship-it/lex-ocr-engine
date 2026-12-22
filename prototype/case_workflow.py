"""Experimental local case preparation, using the rebuild's PDF tools."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import math
import shutil
from tempfile import TemporaryDirectory
from typing import Callable

from pypdf import PdfReader
from filing_check import check_bundle, summary, write_html
from ocr_prototype import MAX_OCR_WORKERS, convert
from pdf_workflow import _page_size, check_stamp_clear, compact, cover, merge, paginate, split, split_to_limit, stamp

EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'}


@dataclass(frozen=True)
class CaseOptions:
    name: str
    input_dir: Path
    output_dir: Path
    ocr: bool = True
    cover: bool = False
    paginate: bool = True
    stamp: bool = False
    split: bool = True
    compact: bool = True
    pages_per_part: int = 42
    max_mb: float = 4.5
    seal: Path | None = None
    language: str = 'eng+hin+mar'
    dpi: int = 300
    tesseract: str = 'tesseract'
    tessdata: Path | None = None
    page_timeout: int = 600
    workers: int = 1
    check: bool = True


def collect_inputs(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise ValueError('Choose an existing documents folder.')
    files = [path for path in folder.rglob('*') if path.is_file() and path.suffix.lower() in EXTENSIONS]
    def natural(path: Path):
        return [int(part) if part.isdigit() else part.casefold()
                for part in re.split(r'(\d+)', str(path.relative_to(folder)))]
    return sorted(files, key=natural)


def prepare_case(options: CaseOptions, progress: Callable[[str], None] = lambda _: None, page_progress: Callable[[int, int, str], None] | None = None) -> tuple[list[Path], list[str]]:
    """Prepare one case in a private staging folder and publish without overwrites."""
    name = options.name.strip()
    if not name or name in {'.', '..'} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith(('.', ' ')):
        raise ValueError('Enter a valid case name without filename characters such as / or :.')
    input_dir, output_dir = options.input_dir.resolve(), options.output_dir.resolve()
    if not output_dir.is_dir():
        raise ValueError('Choose an existing results folder.')
    if output_dir == input_dir or input_dir in output_dir.parents:
        raise ValueError('Choose a results folder outside the documents folder.')
    if options.pages_per_part < 1 or not math.isfinite(options.max_mb) or options.max_mb < 0:
        raise ValueError('Pages per part must be positive and the size limit cannot be negative.')
    if options.page_timeout < 1:
        raise ValueError('OCR page timeout must be at least one second.')
    if options.ocr and not 1 <= options.workers <= MAX_OCR_WORKERS:
        raise ValueError(f'OCR workers must be between 1 and {MAX_OCR_WORKERS}.')
    if options.stamp and (options.seal is None or not options.seal.is_file()):
        raise ValueError('Choose a real seal image or turn off the seal step.')
    if options.cover and (not name.isascii() or len(name) > 60):
        raise ValueError('The simple cover requires a case name of at most 60 ASCII characters.')
    try:
        with TemporaryDirectory(prefix='.case-access-', dir=output_dir):
            pass
    except PermissionError as error:
        raise PermissionError(
            f'Cannot write in the results folder: {output_dir}. Choose a writable folder, '
            'or close this window and start the app yourself using Start OCR Rebuild.bat.'
        ) from error
    files = collect_inputs(input_dir)
    if not files:
        raise ValueError('No PDF or image documents were found in that folder.')
    for path in files:
        if path.suffix.lower() == '.pdf':
            with path.open('rb') as stream:
                tail = b''
                while block := stream.read(1024 * 1024):
                    if b'/ByteRange' in tail + block:
                        raise ValueError(f'{path.name} may be digitally signed; rewriting it would invalidate the signature.')
                    tail = block[-16:]
            if options.paginate or options.stamp or (options.cover and path == files[0]):
                reader = PdfReader(path)
                pages = reader.pages if options.paginate or options.stamp else reader.pages[:1]
                for index, page in enumerate(pages, 1):
                    try:
                        _page_size(page)
                    except ValueError as error:
                        raise ValueError(f'{path.name}, page {index}: {error}. Turn off the selected title page, page numbers or seal, or use another file.') from error
    if options.seal is not None and options.seal.resolve() in {path.resolve() for path in files}:
        raise ValueError('Keep the seal image outside the documents folder so it is not merged as a case page.')
    final_dir = output_dir / f'{name}_prepared'
    if final_dir.exists():
        raise FileExistsError(f'Results already exist: {final_dir}. Choose another case name or folder.')
    warnings: list[str] = []
    with TemporaryDirectory(prefix='.case-work-', dir=output_dir) as temporary:
        work = Path(temporary)
        progress(f'Joining {len(files)} document(s)')
        current = merge(files, work / '01-merged.pdf')
        if options.stamp:
            progress('Checking that the seal will not cover existing content')
            check_stamp_clear(current, options.seal, list(range(1, len(PdfReader(current).pages) + 1)), progress=page_progress)
        if options.cover:
            progress('Adding a simple title page')
            current = cover(current, work / '02-cover.pdf', name)
            warnings.append('The cover is a simple title page, not the original indexed contents page.')
        confidence, weak_numbers = None, {}
        if options.ocr:
            progress('Making scans searchable (OCR)')
            target = work / '03-ocr.pdf'
            confidence = convert(current, target, options.tesseract, options.language, options.dpi, options.tessdata,
                    page_timeout=options.page_timeout, progress=page_progress, workers=options.workers,
                    weak_numbers=weak_numbers)
            current = target
        content = current          # before numbers and seal, which would hide a blank page
        if options.paginate:
            progress('Adding page numbers')
            current = paginate(current, work / '04-numbered.pdf', progress=page_progress)
        if options.stamp:
            progress('Adding the seal')
            pages = list(range(1, len(PdfReader(current).pages) + 1))
            current = stamp(current, work / '05-sealed.pdf', options.seal, pages, progress=page_progress)
        if options.split:
            if options.max_mb:
                progress('Splitting by page count and measured file size')
                parts = split_to_limit(current, work / 'parts', options.pages_per_part, int(options.max_mb * 1000 * 1000), progress=page_progress)
            else:
                progress('Splitting by page count')
                parts = split(current, work / 'parts', options.pages_per_part)
        else:
            parts = [current]
        staged = []
        for index, part in enumerate(parts, 1):
            target = work / f'{name}_part_{index:03d}.pdf' if options.split else work / f'{name}_Final.pdf'
            if options.compact and not (options.split and options.max_mb):
                progress(f'Compacting part {index} of {len(parts)}')
                compact(part, target)
            else:
                shutil.copyfile(part, target)
            if options.max_mb and target.stat().st_size > options.max_mb * 1000 * 1000:
                raise ValueError(f'{target.name} exceeds the {options.max_mb:g} MB limit. Enable splitting or increase the limit.')
            staged.append(target)
        report = None
        if options.check:
            progress('Checking the finished files')
            try:
                result = check_bundle(staged, originals=files, cover_pages=int(options.cover), confidence=confidence,
                                      weak_numbers=weak_numbers,
                                      content=content, max_mb=options.max_mb,
                                      max_pages=options.pages_per_part if options.split else 0, progress=page_progress)
                report = write_html(result, work / 'Check before filing.html', f'Check before filing: {name}')
                if result['fix'] or result['look_pages']:
                    warnings.append(f'{summary(result)}. Open "{report.name}" in the results folder.')
            except Exception as error:  # the bundle itself is finished: publish it and say the check is missing
                report = None
                warnings.append(f'The check before filing could not run ({error}). Check every page yourself.')
        # Reserve the result directory exclusively; only our own paths are written.
        final_dir.mkdir()
        written: list[Path] = []
        try:
            for part in staged + ([report] if report else []):
                destination = final_dir / part.name
                with part.open('rb') as source, destination.open('xb') as target:
                    written.append(destination)
                    shutil.copyfileobj(source, target)
        except Exception:
            for path in written:
                path.unlink(missing_ok=True)
            final_dir.rmdir()
            raise
    return [path for path in written if path.suffix == '.pdf'], warnings
