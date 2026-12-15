"""Fill the Page No. column of the lawyer's OWN index page (Level 1a step 4).

Lawyers prepare their index (Sr. No | Particulars | Exhibit | Page No.) and leave Page No. empty.
We find that table from the PDF text layer, place each row on a bundle page, and write the printed
page numbers into the empty column. Rows we cannot place are left blank and reported; never guessed.
"""
from __future__ import annotations

import difflib
import io
import re
from pathlib import Path

import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

ROW_NO = re.compile(r"^\(?(\d{1,3})[.)]?$")


def _segments(page) -> list[dict]:
    """Text runs with boxes in PDF points (origin bottom-left)."""
    tp = page.get_textpage()
    try:
        out = []
        for i in range(tp.count_rects()):
            left, bottom, right, top = tp.get_rect(i)
            # Trim the right edge: pdfium rects overlap the next run by ~1pt and would pick up its first letter.
            text = tp.get_text_bounded(left, bottom, max(left + 0.5, right - 1.5), top).strip()
            if text:
                out.append({"text": text, "x0": left, "x1": right, "y0": bottom, "y1": top})
        return out
    finally:
        tp.close()


def _reading_order(words: list[dict], tolerance: float = 5) -> list[dict]:
    """Top-to-bottom lines (words whose centres are within `tolerance` pt share a line), left-to-right in each."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda s: -(s["y0"] + s["y1"]) / 2):
        mid = (w["y0"] + w["y1"]) / 2
        if lines and abs(mid - (lines[-1][0]["y0"] + lines[-1][0]["y1"]) / 2) <= tolerance:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [w for line in lines for w in sorted(line, key=lambda s: s["x0"])]


def _find(segs: list[dict], pattern: str) -> dict | None:
    rx = re.compile(pattern, re.IGNORECASE)
    hits = [s for s in segs if rx.search(s["text"])]
    return max(hits, key=lambda s: s["y1"]) if hits else None  # topmost


def read_index(pdf: Path, max_pages: int = 3) -> dict | None:
    """Locate the lawyer's index table in the first pages. None if there isn't one with a Page No. column.

    ponytail: needs a text layer on the index page (typed or already OCR'd); a pure scan returns None.
    """
    with pdfium.PdfDocument(pdf) as doc:
        for index in range(min(max_pages, len(doc))):
            page = doc[index]
            try:
                segs = _segments(page)
            finally:
                page.close()
            title = _find(segs, r"^i\s*n\s*d\s*e\s*x\b")
            page_hdr = _find(segs, r"^page\b")
            sr_hdr = _find(segs, r"^(sr|s\.?\s*no|sl)\b")
            if not (title and page_hdr and sr_hdr) or page_hdr["y1"] > title["y1"]:
                continue
            header_y = page_hdr["y0"]
            # Page No. column: from "Page" to the end of the "No." that follows it on the header line.
            col = [s for s in segs if abs(s["y0"] - page_hdr["y0"]) < 6 and s["x0"] >= page_hdr["x0"] - 2
                   and s["x0"] < page_hdr["x1"] + 30]
            col_x = (min(s["x0"] for s in col) + max(s["x1"] for s in col)) / 2
            exhibit_hdr = _find(segs, r"^exhibit")
            text_right = (exhibit_hdr["x0"] if exhibit_hdr and abs(exhibit_hdr["y0"] - header_y) < 12
                          and exhibit_hdr["x0"] < page_hdr["x0"] else page_hdr["x0"]) - 4
            numbers = [s for s in segs if s["y1"] < header_y and ROW_NO.match(s["text"])
                       and sr_hdr["x0"] - 20 <= s["x0"] <= sr_hdr["x1"] + 20]
            numbers.sort(key=lambda s: -s["y1"])
            rows = []
            for i, num in enumerate(numbers):
                lower = numbers[i + 1]["y1"] if i + 1 < len(numbers) else 0
                words = [s for s in segs if lower < (s["y0"] + s["y1"]) / 2 <= num["y1"] + 3
                         and num["x1"] < s["x0"] < text_right]
                rows.append({"no": int(ROW_NO.match(num["text"]).group(1)),
                             "text": " ".join(w["text"] for w in _reading_order(words)), "y": num["y0"]})
            if rows:
                return {"page": index + 1, "col_x": col_x, "rows": rows}
    return None


def _norm(text: str) -> str:
    text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^\d{4}_", "", text)              # worker's order prefix
    text = re.sub(r"^\s*\d+[\s._-]+", "", text)        # "2 Notice" -> "Notice"
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def propose_map(rows: list[dict], documents: list[tuple[str, int]], min_ratio: float = 0.55) -> dict[int, int]:
    """Row no -> first bundle page, matching row text to document titles, in order (never backwards).

    documents = [(title, first_page)] in bundle order. ponytail: difflib ratio is a calibration knob.
    """
    out: dict[int, int] = {}
    start = 0
    for row in rows:
        want = _norm(row["text"])
        if len(want) < 4:  # misread stubs like "s" would match any file name
            continue
        best, best_j = 0.0, None
        for j in range(start, len(documents)):
            title = _norm(documents[j][0])
            ratio = difflib.SequenceMatcher(None, want, title).ratio()
            if len(title) >= 4 and (title in want or want in title):
                ratio = max(ratio, 0.9)
            if ratio > best:
                best, best_j = ratio, j
        if best_j is not None and best >= min_ratio:
            out[row["no"]] = documents[best_j][1]
            start = best_j + 1
    return out


def page_labels(info: dict, first_pages: dict[int, int], total: int, printed) -> dict[int, str]:
    """Row no -> label ("12" or "12-19"). A range needs the next row placed; the last row runs to the end."""
    rows = [r["no"] for r in info["rows"]]
    labels = {}
    for i, no in enumerate(rows):
        if no not in first_pages:
            continue
        first = first_pages[no]
        later = [first_pages[n] for n in rows[i + 1:] if n in first_pages]
        if i + 1 == len(rows):
            last = total
        elif i + 1 < len(rows) and rows[i + 1] in first_pages:
            last = first_pages[rows[i + 1]] - 1
        else:
            last = None
        if later and later[0] <= first:
            continue  # out of order: refuse rather than print a wrong number
        a = printed(first)
        b = printed(last) if last else None
        if a is None:
            continue
        labels[no] = f"{a}-{b}" if b is not None and last > first else str(a)
    return labels


def fill_index(source: Path, destination: Path, info: dict, labels: dict[int, str], size: float = 10) -> Path:
    """Write labels into the Page No. column of the index page."""
    if source.resolve() == destination.resolve():
        raise ValueError("Output must differ from input")
    writer = PdfWriter()
    writer.append(PdfReader(source))
    page = writer.pages[info["page"] - 1]
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    data = io.BytesIO()
    overlay = canvas.Canvas(data, pagesize=(width, height))
    overlay.setFont("Helvetica-Bold", size)
    for row in info["rows"]:
        if row["no"] in labels:
            overlay.drawCentredString(info["col_x"], row["y"], labels[row["no"]])
    overlay.save()
    data.seek(0)
    page.merge_page(PdfReader(data).pages[0])
    with destination.open("wb") as fh:
        writer.write(fh)
    return destination
