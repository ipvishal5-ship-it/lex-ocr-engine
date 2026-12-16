"""Integration checks with generated documents; no case data required."""
from pathlib import Path
import tempfile

from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from pdf_workflow import compact, compress, cover, merge, paginate, split, stamp


def make_pdf(path: Path, texts: list[str]) -> None:
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    for text in texts:
        pdf.drawString(72, 720, text)
        pdf.showPage()
    pdf.save()


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    first, second = root / "first.pdf", root / "second.pdf"
    make_pdf(first, ["FIRST PAGE", "SECOND PAGE"])
    make_pdf(second, ["THIRD PAGE"])
    before = first.read_bytes()
    combined = merge([first, second], root / "combined.pdf")
    assert [p.extract_text().strip() for p in PdfReader(combined).pages] == ["FIRST PAGE", "SECOND PAGE", "THIRD PAGE"]
    assert len(PdfReader(combined).outline) == 2
    parts = split(combined, root / "parts", 2)
    assert [len(PdfReader(part).pages) for part in parts] == [2, 1]
    assert "THIRD PAGE" in PdfReader(parts[1]).pages[0].extract_text()
    compressed = compress(combined, root / "compressed.pdf")
    assert len(PdfReader(compressed).pages) == 3
    compacted = compact(combined, root / "compacted.pdf")
    assert [p.extract_text() for p in PdfReader(compacted).pages] == [p.extract_text() for p in PdfReader(combined).pages]
    try:
        compact(combined, compacted)
        raise AssertionError("Existing output was not rejected")
    except FileExistsError:
        pass
    signed = root / "signed.pdf"
    signed.write_bytes(b"%PDF-1.7\n/ByteRange [0 1 2 3]\n")
    try:
        compact(signed, root / "signed-compact.pdf")
        raise AssertionError("Signature marker was not rejected")
    except ValueError:
        assert not (root / "signed-compact.pdf").exists()
    covered = cover(combined, root / "covered.pdf", "CASE FILE")
    assert len(PdfReader(covered).pages) == 4
    assert "CASE FILE" in PdfReader(covered).pages[0].extract_text()
    numbered = paginate(combined, root / "numbered.pdf", 5)
    assert "5" in PdfReader(numbered).pages[0].extract_text()
    assert "7" in PdfReader(numbered).pages[2].extract_text()
    seal = root / "seal.png"
    Image.new("RGB", (100, 40), "red").save(seal)
    stamped = stamp(numbered, root / "stamped.pdf", seal, [2])
    assert len(PdfReader(stamped).pages) == 3
    occupied = root / 'occupied.pdf'
    page = canvas.Canvas(str(occupied), pagesize=(612, 792))
    page.drawString(500, 30, 'EXISTING FOOTER')
    page.save()
    try:
        stamp(occupied, root / 'overlap.pdf', seal, [1])
        raise AssertionError('Seal overlap was accepted')
    except ValueError as error:
        assert 'page(s): 1' in str(error)
        assert not (root / 'overlap.pdf').exists()
    assert first.read_bytes() == before
    try:
        merge([first, root / "missing.pdf"], root / "failed.pdf")
        raise AssertionError("Missing input was not rejected")
    except FileNotFoundError:
        assert not (root / "failed.pdf").exists()
    try:
        split(combined, root / "parts", 2)
        raise AssertionError("Existing split outputs were not rejected")
    except FileExistsError:
        pass
    print("PASS: merge/order/bookmarks, split, compression, cover, pagination, stamp, input and failure safety")

# Page clean-up: tilted scans are straightened, straight ones left alone; short typed pages keep their text.
from PIL import ImageDraw
import pypdfium2 as pdfium
from pdf_workflow import detect_skew, normalize_pages
from court_ocr.pdf_ops import _has_digital_text
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    sheet = Image.new("L", (1240, 1754), 255)
    for y in range(150, 1600, 48):
        ImageDraw.Draw(sheet).rectangle((120, y, 1100, y + 14), fill=0)  # text-line stand-ins
    for tilt in (3, 0):
        sheet.rotate(tilt, fillcolor=255).save(root / f"in{tilt}.pdf", resolution=150)
        result = normalize_pages(root / f"in{tilt}.pdf", root / f"out{tilt}.pdf", deskew=True, auto_rotate=False)
        assert list(result["straightened"].values()) == ([-3.0] if tilt else []), result
        with pdfium.PdfDocument(root / f"out{tilt}.pdf") as doc:
            assert detect_skew(doc[0].render(scale=150 / 72).to_pil()) == 0.0
    short = root / "short.pdf"
    page = canvas.Canvas(str(short))
    page.drawString(72, 700, "Place: Pune")
    page.save()
    assert _has_digital_text(PdfReader(short).pages[0])
    assert not _has_digital_text(PdfReader(root / "in3.pdf").pages[0])
    print("PASS: deskew, short typed pages keep text")
