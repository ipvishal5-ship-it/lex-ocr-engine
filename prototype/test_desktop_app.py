"""Integration checks for desktop operation routing and validation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PdfReader
from reportlab.pdfgen import canvas

from desktop_app import run_operation


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        inputs = []
        for number in (1, 2):
            path = root / f'{number}.pdf'
            document = canvas.Canvas(str(path))
            document.drawString(50, 700, f'Page {number}')
            document.save()
            inputs.append(path)
        merged = root / 'merged.pdf'
        assert run_operation('Merge', inputs, merged, {}) == [merged]
        assert len(PdfReader(merged).pages) == 2
        assert 'Page 1' in PdfReader(merged).pages[0].extract_text()
        parts = run_operation('Split', [merged], root / 'parts', {'pages_per_part': '1'})
        assert len(parts) == 2 and all(len(PdfReader(p).pages) == 1 for p in parts)
        with patch('desktop_app.convert') as convert:
            run_operation('OCR', [inputs[0]], root / 'ocr.pdf', {
                'tesseract': 'tesseract', 'language': 'eng+mar', 'dpi': '300', 'tessdata': '',
                'workers': '4', 'page_timeout': '123'})
            assert convert.call_args.args == (inputs[0], root / 'ocr.pdf', 'tesseract', 'eng+mar', 300, None)
            assert convert.call_args.kwargs['workers'] == 4
            assert convert.call_args.kwargs['page_timeout'] == 123
        try:
            run_operation('Merge', inputs, merged, {})
            raise AssertionError('Existing output was overwritten')
        except FileExistsError:
            pass
        try:
            run_operation('OCR', inputs, root / 'invalid.pdf', {})
            raise AssertionError('Multiple input OCR was accepted')
        except ValueError:
            pass
    print('PASS: desktop routing, merge order, split, OCR settings and overwrite protection')


if __name__ == '__main__':
    main()
