"""Check a finished bundle before filing: list only the pages a person needs to look at.

    python cli.py check report.html part1.pdf part2.pdf --originals 1.pdf 2.jpg --max-mb 20

Reads the finished PDFs and changes nothing. Each finding has a level:
    fix   the bundle is wrong or would be refused (page missing, file too big, wrong page number in the index)
    look  a person should open this page (weak OCR, no searchable text, blurry, dark, blank, repeated)
    note  usually harmless (paper that is not A4, numbers the search text may have wrong)
Checks that could not run are listed as "not checked", never passed silently. A clean report means these
checks found nothing, not that the bundle is right: it cannot tell whether two pages were swapped.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Callable, Sequence
from urllib.parse import quote

import numpy as np
import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader

from index_fill import _segments, page_labels, propose_map, read_index
from photo_scan import photo_checks

# ponytail: calibration knobs, tuned on synthetic pages; re-tune on real filings.
MIN_CONFIDENCE = 90        # mean OCR word confidence. Synthetic eng/hin/mar pages: 93+ had >= 97 % of words right
MIN_TEXT = 30              # characters; the OCR step uses the same limit for "already has text"
DPI = 120                  # pages are looked at in this resolution (A4 is about 1000 px wide, as photo_checks expects)
MARGIN = 0.07              # outer share of the page ignored: page numbers, scanner edges, punch holes
BLANK_INK = 0.0001         # share of dark pixels (at 60 dpi, so specks fade) below this = blank
SAME_BLOCK = 6             # grey levels: two pages with no 4x4 block (at 40 dpi) further apart are the same page
LEVELS = {"fix": "Fix before filing", "look": "Look at these pages", "note": "Notes"}
CHECKS = {
    "file": "File cannot be opened", "size": "File too big", "length": "Too many pages in one file",
    "count": "Page count does not match the originals", "index": "Index page numbers", "text": "Not searchable",
    "confidence": "Text may be misread", "blurry": "Blurry", "dark": "Too dark", "blank": "Blank page",
    "repeat": "Same page twice", "numbers": "Copy these numbers from the page, not from the search text", "paper": "Not A4",
}


def _count_pages(path: Path) -> int:
    if path.suffix.lower() == ".pdf":
        return len(PdfReader(path).pages)
    with Image.open(path) as image:
        return getattr(image, "n_frames", 1)


def _look(page) -> dict:
    """What one page looks like: ink, a small copy for comparing, its text, paper size, scan quality."""
    image = page.render(scale=DPI / 72, grayscale=True).to_pil().convert("L")
    mx, my = round(image.width * MARGIN), round(image.height * MARGIN)
    core = image.crop((mx, my, image.width - mx, image.height - my))
    grey = np.asarray(core.resize((max(4, core.width // 2), max(4, core.height // 2)), Image.BOX), dtype=np.int16)   # specks fade
    ink = float((grey < np.median(grey) - 40).mean())
    textpage = page.get_textpage()
    try:
        text = textpage.get_text_bounded()
    finally:
        textpage.close()
    scanned = any(True for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=3))
    small = core.resize((max(4, core.width // 3), max(4, core.height // 3)), Image.BOX)
    return {"ink": ink, "small": np.asarray(small, dtype=np.uint8), "text": text, "size": page.get_size(),
            "quality": photo_checks(image) if scanned and ink >= BLANK_INK else None}


def _words(text: str) -> list[str]:
    """Words without a page number standing first or last, so numbering does not make copies look different."""
    words = text.split()
    while words and words[-1].isdigit():
        words.pop()
    while words and words[0].isdigit():
        words.pop(0)
    return words


def _same_page(a: dict, b: dict) -> bool:
    if a["small"].shape != b["small"].shape or _words(a["text"]) != _words(b["text"]):
        return False
    diff = a["small"].astype(np.float32) - b["small"]
    h, w = (n // 4 * 4 for n in diff.shape)
    return float(np.abs(diff[:h, :w].reshape(h // 4, 4, w // 4, 4).mean(axis=(1, 3))).max()) < SAME_BLOCK


def _index_numbers(path: Path, info: dict) -> dict[int, tuple[int, int | None]]:
    """Row no -> (first, last or None) as written in the Page No. column."""
    with pdfium.PdfDocument(path) as doc:
        page = doc[info["page"] - 1]
        try:
            segs = _segments(page)
        finally:
            page.close()
    out = {}
    for row in info["rows"]:
        cell = [s for s in segs if abs((s["x0"] + s["x1"]) / 2 - info["col_x"]) < 40 and abs(s["y0"] - row["y"]) < 7]
        found = re.search(r"(\d+)(?:\s*(?:-|\u2013|to)\s*(\d+))?", " ".join(s["text"] for s in sorted(cell, key=lambda s: s["x0"])))
        if found:
            out[row["no"]] = (int(found[1]), int(found[2]) if found[2] else None)
    return out


def check_bundle(parts: Sequence[Path], *, originals: Sequence[Path] | None = None, cover_pages: int = 0,
                 confidence: dict[int, float | None] | None = None, weak_numbers: dict[int, list[str]] | None = None,
                 content: Path | None = None,
                 max_mb: float = 0, max_pages: int = 0, first_number: int = 1, unnumbered: int = 0,
                 min_confidence: float = MIN_CONFIDENCE, progress: Callable[[int, int, str], None] | None = None) -> dict:
    """Check the finished files, given in filing order.

    originals     the papers that went in, in order: enables the page count and names the documents for the index
    confidence    what ocr_prototype.convert returned: {bundle page: mean word confidence or None}
    weak_numbers  what convert filled in: {bundle page: numbers OCR was unsure of}
    content       the same bundle before numbers and seal were added; pages are judged from it, because a seal
                  on a blank page would hide that it is blank
    first_number, unnumbered    the start and skip given to paginate
    Pages in the result are bundle pages counted from 1 across all files. Limits of 0 are not checked."""
    parts = [Path(p) for p in parts]
    if not parts:
        raise ValueError("At least one finished PDF is required")
    findings: list[dict] = []
    skipped: list[str] = []

    def add(level: str, check: str, message: str, page: int | None = None, file: Path | None = None) -> None:
        name, file_page = (file.name if file else ""), None
        if page is not None and page <= len(places):
            name, file_page = places[page - 1]
        findings.append({"level": level, "check": check, "message": message, "page": page, "file": name,
                         "file_page": file_page})

    places: list[tuple[str, int]] = []      # bundle page -> (file, page in that file)
    readable = []
    for part in parts:
        size = part.stat().st_size
        if max_mb and size > max_mb * 1_000_000:
            add("fix", "size", f"{part.name} is {size / 1_000_000:.1f} MB; the limit is {max_mb:g} MB", file=part)
        try:
            with pdfium.PdfDocument(part) as doc:
                count = len(doc)
        except pdfium.PdfiumError as error:
            add("fix", "file", f"{part.name} cannot be opened (damaged or locked): {error}", file=part)
            continue
        if max_pages and count > max_pages:
            add("fix", "length", f"{part.name} has {count} pages; the limit is {max_pages}", file=part)
        places += [(part.name, n) for n in range(1, count + 1)]
        readable.append(part)
    total = len(places)
    complete = len(readable) == len(parts)

    documents: list[tuple[str, int]] = []
    if originals:
        start = 1 + cover_pages
        for path in map(Path, originals):
            documents.append((path.stem, start))
            start += _count_pages(path)
        if complete and total != start - 1:
            add("fix", "count", f"{start - 1} pages went in (including {cover_pages} title page(s)) but the finished "
                                f"files have {total}")
        if not complete:
            skipped.append("Page count against the originals: a finished file could not be opened")
    else:
        skipped.append("Page count against the originals: the original papers were not given")
        if complete and len(parts) == 1:
            reader = PdfReader(parts[0])
            documents = [(o.title, reader.get_destination_page_number(o) + 1)
                         for o in reader.outline if not isinstance(o, list)]

    # ---- pages
    source = [content] if content is not None else readable
    looks: list[dict] = []
    for path in source:
        with pdfium.PdfDocument(path) as doc:
            for index in range(len(doc)):
                page = doc[index]
                try:
                    looks.append(_look(page))
                finally:
                    page.close()
                if progress:
                    progress(len(looks), total, f"Checked page {len(looks)} of {total}")
    if len(looks) != total:
        if content is not None and complete:
            add("fix", "count", f"The bundle had {len(looks)} pages before splitting but the finished files have {total}")
        skipped.append("Page by page checks: the finished files do not have the expected pages")
        looks = []
    if confidence is None:
        skipped.append("OCR confidence: no scores were given (they come from the OCR step of the same run)")
    signatures: list[tuple[int, np.ndarray]] = []
    for number, look in enumerate(looks, 1):
        width, height = sorted(look["size"])
        if abs(width - 595.3) > 6 or abs(height - 841.9) > 6:
            add("note", "paper", f"{width / 72 * 25.4:.0f} x {height / 72 * 25.4:.0f} mm", number)
        if look["ink"] < BLANK_INK:
            add("look", "blank", "Nothing visible on this page", number)
            continue
        score = (confidence or {}).get(number)
        if len(look["text"].strip()) < MIN_TEXT:
            add("look", "text", "Little or no searchable text: a picture, a very short page, or OCR could not read it", number)
        elif score is not None and score < min_confidence:
            add("look", "confidence", f"OCR confidence {score:.0f} of 100", number)
        weak = (weak_numbers or {}).get(number)
        if weak:
            more = f" and {len(weak) - 8} more" if len(weak) > 8 else ""
            add("note", "numbers", f"OCR was unsure of: {'; '.join(weak[:8])}{more}", number)
        for flag in ("blurry", "dark"):
            if look["quality"] and look["quality"][flag]:
                add("look", flag, "Scan again if you can", number)
        signature = np.asarray(Image.fromarray(look["small"]).resize((12, 16), Image.BOX), dtype=np.float32)
        for other, theirs in signatures:
            if np.abs(signature - theirs).max() < SAME_BLOCK and _same_page(look, looks[other - 1]):
                add("look", "repeat", f"Looks identical to bundle page {other}", number)
                break
        signatures.append((number, signature))

    # ---- index
    info = read_index(readable[0]) if readable else None
    if info is None:
        skipped.append("Index page numbers: no typed or OCR'd index table was found in the first 3 pages")
    elif not documents:
        skipped.append("Index page numbers: the documents are unknown (give the original papers)")
    else:
        def printed(page: int) -> int | None:
            return page - unnumbered + first_number - 1 if page > unnumbered else None

        written = _index_numbers(readable[0], info)
        starts = propose_map(info["rows"], documents)
        expected = page_labels(info, starts, total, printed)
        for row in info["rows"]:
            no, title = row["no"], f"Row {row['no']} ({row['text'][:60]})"
            if no not in written:
                add("fix", "index", f"{title}: no page number written", info["page"])
            elif no not in expected:
                add("look", "index", f"{title}: says {written[no][0]}; no matching document found, check by hand", info["page"])
            else:
                want = [int(n) for n in expected[no].split("-")]
                first, last = written[no]
                if first != want[0] or (last is not None and len(want) == 2 and last != want[1]):
                    says = f"{first}-{last}" if last is not None else str(first)
                    add("fix", "index", f"{title}: index says {says}, the document is at {expected[no]}", info["page"])

    order = list(LEVELS)
    findings.sort(key=lambda f: (order.index(f["level"]), list(CHECKS).index(f["check"]), f["page"] or 0))
    return {"pages": total, "files": [p.name for p in parts], "findings": findings, "not_checked": skipped,
            "fix": sum(f["level"] == "fix" for f in findings),
            "look_pages": len({f["page"] for f in findings if f["level"] == "look"})}


def summary(result: dict) -> str:
    return (f"{result['pages']} pages in {len(result['files'])} file(s): {result['fix']} thing(s) to fix, "
            f"{result['look_pages']} page(s) to look at, {len(result['not_checked'])} check(s) not run")


def write_html(result: dict, destination: Path, title: str = "Check before filing") -> Path:
    """One plain page for the lawyer. Page links work when it sits in the same folder as the finished files."""
    e = html.escape
    body = [f"<h1>{e(title)}</h1><p><strong>{e(summary(result))}.</strong></p>"]
    for level, heading in LEVELS.items():
        group = [f for f in result["findings"] if f["level"] == level]
        if not group:
            continue
        body.append(f'<section class="{level}"><h2>{heading}</h2>')
        for check, name in CHECKS.items():
            rows = [f for f in group if f["check"] == check]
            if not rows:
                continue
            body.append(f"<h3>{e(name)} ({len(rows)})</h3><ul>")
            for f in rows:
                where = ""
                if f["file_page"]:
                    where = (f'<a href="{e(quote(f["file"]), quote=True)}#page={f["file_page"]}">Bundle page {f["page"]}</a> '
                             f'({e(f["file"])}, page {f["file_page"]}): ')
                body.append(f"<li>{where}{e(f['message'])}</li>")
            body.append("</ul>")
        body.append("</section>")
    if not result["findings"]:
        body.append("<p>These checks found nothing.</p>")
    if result["not_checked"]:
        body.append("<section><h2>Not checked</h2><ul>" + "".join(f"<li>{e(s)}</li>" for s in result["not_checked"]) + "</ul></section>")
    body.append("<p>This list helps you find problems; it does not replace reading the bundle. It cannot tell whether pages "
                "were swapped, or whether a page scanned twice is the same page unless both copies are identical. "
                "Court limits differ and change, so confirm yours.</p>")
    page = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{e(title)}</title><style>body{{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;"
            "padding:0 1rem;color:#1c1c1c;background:#fff;overflow-wrap:anywhere}h2{margin-top:2rem}"
            "h3{margin-bottom:.25rem}.fix h2{color:#a01818}.look h2{color:#7a4b00}</style></head><body>"
            + "".join(body) + "</body></html>")
    with Path(destination).open("x", encoding="utf-8") as stream:      # never replaces a file
        stream.write(page)
    return Path(destination)
