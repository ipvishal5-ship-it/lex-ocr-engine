"""End-to-end checks for the experimental case workflow."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from case_workflow import CaseOptions, collect_inputs, prepare_case


def pdf(path: Path, text: str):
    page = canvas.Canvas(str(path), pagesize=(612, 792))
    page.drawString(50, 700, text)
    page.save()


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        inputs, output = root / 'inputs', root / 'output'
        inputs.mkdir()
        output.mkdir()
        pdf(inputs / 'document10.pdf', 'Tenth document with searchable digital text')
        pdf(inputs / 'document2.pdf', 'Second document with searchable digital text')
        assert [p.name for p in collect_inputs(inputs)] == ['document2.pdf', 'document10.pdf']
        opts = CaseOptions('Test case', inputs, output, ocr=False, paginate=True,
                           stamp=False, split=True, pages_per_part=1, max_mb=0.1)
        with patch('case_workflow.TemporaryDirectory', side_effect=PermissionError('denied')):
            try:
                prepare_case(opts)
                raise AssertionError('Inaccessible output folder was accepted')
            except PermissionError as error:
                assert 'Cannot write in the results folder' in str(error)
                assert 'Start OCR Rebuild.bat' in str(error)
        stages = []
        paths, warnings = prepare_case(opts, stages.append)
        assert len(paths) == 2 and not warnings
        assert all(path.stat().st_size <= 0.1 * 1000 * 1000 for path in paths)
        assert all(path.is_file() for path in paths)
        assert 'Second document' in PdfReader(paths[0]).pages[0].extract_text()
        assert 'Tenth document' in PdfReader(paths[1]).pages[0].extract_text()
        assert any('Adding page numbers' in stage for stage in stages)
        before = [path.read_bytes() for path in paths]
        try:
            prepare_case(opts)
            raise AssertionError('Existing results were overwritten')
        except FileExistsError:
            assert [path.read_bytes() for path in paths] == before
        try:
            prepare_case(replace(opts, name='Bad', stamp=True, seal=None))
            raise AssertionError('Missing seal was accepted')
        except ValueError:
            assert not (output / 'Bad_prepared').exists()
        try:
            prepare_case(replace(opts, name='Tiny', max_mb=0.000001))
            raise AssertionError('Impossible size limit was accepted')
        except ValueError as error:
            assert 'exceeds the size limit' in str(error)
            assert not (output / 'Tiny_prepared').exists()
        with patch('case_workflow.convert', side_effect=RuntimeError('OCR failed')):
            try:
                prepare_case(replace(opts, name='Fail', ocr=True))
                raise AssertionError('OCR failure was ignored')
            except RuntimeError:
                assert not (output / 'Fail_prepared').exists()
        rotated_dir = root / 'rotated'
        rotated_dir.mkdir()
        rotated = PdfWriter()
        rotated.add_page(PdfReader(inputs / 'document2.pdf').pages[0]).rotate(90)
        rotated.write(rotated_dir / 'rotated.pdf')
        with patch('case_workflow.convert') as mocked_ocr:
            try:
                prepare_case(replace(opts, name='Rotated', input_dir=rotated_dir, ocr=True))
                raise AssertionError('Rotated pagination was accepted')
            except ValueError as error:
                assert 'rotated.pdf, page 1' in str(error)
                mocked_ocr.assert_not_called()
                assert not (output / 'Rotated_prepared').exists()
        image = Image.new('RGB', (1275, 1650), 'white')
        ImageDraw.Draw(image).text((100, 150), 'SEARCHABLE COURT DOCUMENT',
                                   fill='black', font=ImageFont.truetype('arial.ttf', 60))
        scan = root / 'scans'
        scan.mkdir()
        image.save(scan / 'scan.pdf', resolution=150)
        seal = root / 'seal.png'
        Image.new('RGB', (80, 30), 'red').save(seal)
        real = CaseOptions('OCR case', scan, output, ocr=True, paginate=True, stamp=True,
                           split=False, max_mb=0, seal=seal, language='eng', dpi=150,
                           tesseract=r'C:\Program Files\Tesseract-OCR\tesseract.exe')
        result, _ = prepare_case(real)
        assert 'SEARCHABLE COURT DOCUMENT' in PdfReader(result[0]).pages[0].extract_text().upper()
        assert (output / 'OCR case_prepared').is_dir()
    print('PASS: case order, OCR, seal, page numbers, size limits, errors and overwrite protection')


if __name__ == '__main__':
    main()
