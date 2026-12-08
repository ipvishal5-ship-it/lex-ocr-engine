"""Local integration check using generated PDFs and the installed Tesseract."""
from contextlib import closing
from pathlib import Path
import tempfile
import subprocess
from threading import Event
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
import pypdfium2 as pdfium
from reportlab.pdfgen import canvas
from ocr_prototype import convert

TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

with tempfile.TemporaryDirectory() as name:
    root = Path(name)
    digital = root / "digital.pdf"
    document = canvas.Canvas(str(digital), pagesize=(612, 792))
    document.drawString(72, 720, "Original digital text stays available and must not be rasterized.")
    document.save()
    image = Image.new("RGB", (1275, 1650), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 60)
    draw.text((100, 150), "SEARCHABLE COURT DOCUMENT", font=font, fill="black")
    scanned = root / "scan.pdf"
    image.save(scanned, resolution=150)
    source = root / "mixed.pdf"
    writer = PdfWriter()
    writer.append(digital)
    writer.append(scanned)
    with source.open("wb") as stream:
        writer.write(stream)
    before = source.read_bytes()
    result = root / "result.pdf"
    events = []
    convert(source, result, TESSERACT, dpi=150, progress=lambda *event: events.append(event))
    assert any(done == 1 and total == 2 for done, total, _ in events)
    assert any(done == 2 and total == 2 for done, total, _ in events)
    pages = PdfReader(result).pages
    assert len(pages) == 2
    assert "Original digital text" in pages[0].extract_text()
    assert "SEARCHABLE COURT DOCUMENT" in pages[1].extract_text().upper()
    assert abs(float(pages[1].mediabox.width) - 612) < 1
    assert source.read_bytes() == before
    with pdfium.PdfDocument(source) as original_doc, pdfium.PdfDocument(result) as result_doc:
        original_pixels = original_doc[1].render(scale=1).to_pil().tobytes()
        result_pixels = result_doc[1].render(scale=1).to_pil().tobytes()
        assert original_pixels == result_pixels, "OCR changed the rendered scan"
    try:
        convert(source, result, TESSERACT)
        raise AssertionError("Existing output was not rejected")
    except ValueError:
        pass
    try:
        convert(source, root / "failed.pdf", "missing-tesseract")
        raise AssertionError("Missing executable was not rejected")
    except FileNotFoundError:
        assert not (root / "failed.pdf").exists()
    try:
        convert(source, root / "missing-language.pdf", TESSERACT, language="eng+missing_language")
        raise AssertionError("Missing language was not rejected")
    except ValueError:
        assert not (root / "missing-language.pdf").exists()
    original_run = subprocess.run
    def time_out_scan(command, **kwargs):
        if '--list-langs' in command:
            return original_run(command, **kwargs)
        assert kwargs['timeout'] == 42
        raise subprocess.TimeoutExpired(command, 42)
    with patch('ocr_prototype.subprocess.run', side_effect=time_out_scan):
        try:
            convert(scanned, root / 'timeout.pdf', TESSERACT, dpi=150, page_timeout=42)
            raise AssertionError('Page timeout was ignored')
        except TimeoutError as error:
            assert 'page 1 of 1' in str(error) and '42 seconds' in str(error)
            assert not (root / 'timeout.pdf').exists()
    print("PASS: 2 pages, digital text, searchable scan, identical rendered scan, size, input intact, overwrite and failure handling")

    # Create upright text as seen in the viewer for each PDF rotation.
    geometry = root / "geometry.pdf"
    writer = PdfWriter()
    labels = ["11", "22", "33", "44"]
    for angle, label in zip((0, 90, 180, 270), labels, strict=True):
        square = Image.new("RGB", (900, 900), "white")
        ImageDraw.Draw(square).text((140, 180), f"COURT RECORD {label}", font=font, fill="black")
        scan = root / f"scan-{angle}.pdf"
        square.rotate(angle).save(scan, resolution=150)
        page = writer.add_page(PdfReader(scan).pages[0])
        page.cropbox = RectangleObject((30, 30, 402, 402))
        page.rotate(angle)
    writer.write(geometry)
    searchable = root / "geometry-searchable.pdf"
    second_recognized = Event()
    counts = []

    def recognize_out_of_order(command, **kwargs):
        if '--list-langs' not in command:
            assert kwargs['env']['OMP_THREAD_LIMIT'] == '1'
            if Path(command[1]).stem == 'page-0':
                assert second_recognized.wait(15), 'The second page was not processed concurrently'
        return original_run(command, **kwargs)

    def track_pages(done, total, message):
        counts.append(done)
        if message == 'Recognized page 2 of 4':
            second_recognized.set()

    with patch('ocr_prototype.subprocess.run', side_effect=recognize_out_of_order):
        convert(geometry, searchable, TESSERACT, dpi=150, workers=2, progress=track_pages)
    assert second_recognized.is_set()
    assert counts == sorted(counts) and counts[-1] == len(labels)
    with pdfium.PdfDocument(geometry) as original_doc, pdfium.PdfDocument(searchable) as result_doc:
        for index in range(4):
            with closing(original_doc[index]) as original_page, closing(result_doc[index]) as result_page:
                with closing(original_page.render()) as original_bitmap, closing(result_page.render()) as result_bitmap:
                    assert original_bitmap.to_pil().tobytes() == result_bitmap.to_pil().tobytes()
                    with closing(result_page.get_textpage()) as layer:
                        recognized = layer.get_text_range().strip()
                        assert recognized == f"COURT RECORD {labels[index]}", (index, recognized)
                        left, bottom, right, top = layer.get_charbox(0)
                        converter = result_bitmap.get_posconv(result_page)
                        x, y = converter.to_bitmap((left + right) / 2, (bottom + top) / 2)
                        assert 35 <= x <= 55 and 52 <= y <= 86, (index, x, y)
    print("PASS: concurrent OCR preserves order, progress, rendered pixels and positioned text on rotated crops")
