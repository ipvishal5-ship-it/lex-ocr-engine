from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from court_ocr.pdf_ops import merge_files, split_pdf


def load_legacy_pdf_ops():
    package = Path(__file__).resolve().parents[1] / "original-reference" / "court_ocr"
    name = "legacy_court_ocr"
    spec = importlib.util.spec_from_file_location(
        name,
        package / "__init__.py",
        submodule_search_locations=[str(package)],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return importlib.import_module(f"{name}.pdf_ops")


def digital_pdf(path: Path, labels: list[str]) -> None:
    pdf = Canvas(str(path), pagesize=(612, 792))
    for label in labels:
        pdf.drawString(50, 700, label)
        pdf.showPage()
    pdf.save()


class LegacyParityTests(unittest.TestCase):
    def test_page_counts_ranges_and_source_numbering_match(self) -> None:
        legacy = load_legacy_pdf_ops()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "दस्तावेज़-2.pdf"
            second = root / "दस्तावेज़-10.pdf"
            digital_pdf(first, ["PAGE 001", "PAGE 002", "PAGE 003"])
            digital_pdf(second, ["PAGE 004", "PAGE 005"])
            inputs = [first, second]

            legacy_merged = legacy.merge_files(
                inputs,
                root / "legacy-merged.pdf",
                create_bookmarks=True,
                on_error="abort",
            )
            legacy_split = legacy.split_pdf(
                legacy_merged.path,
                root / "legacy-parts",
                mode="pages",
                max_pages=2,
                max_size_mb=19.6,
                keep_bookmark_boundaries=False,
                name_template="{case}_Part{index:02d}.pdf",
                case="Case",
            )
            rebuilt_merged = merge_files(inputs, root / "rebuilt-merged.pdf")
            rebuilt_split = split_pdf(
                rebuilt_merged.path,
                root / "rebuilt-parts",
                mode="pages",
                max_pages=2,
                max_size_mb=19.6,
                name_template="{case}_Part{index:02d}.pdf",
                case="Case",
                compress=False,
            )

            self.assertEqual(legacy_merged.pages, rebuilt_merged.pages)
            self.assertEqual(legacy_merged.entries, rebuilt_merged.entries)
            legacy_counts = [len(PdfReader(path).pages) for path in legacy_split.files]
            rebuilt_counts = [len(PdfReader(path).pages) for path in rebuilt_split.files]
            self.assertEqual(legacy_counts, rebuilt_counts)
            legacy_ranges = []
            cursor = 1
            for count in legacy_counts:
                legacy_ranges.append((cursor, cursor + count - 1))
                cursor += count
            self.assertEqual(legacy_ranges, [(part.first, part.last) for part in rebuilt_split.parts])

            def numbering(paths: list[Path]) -> list[int]:
                return [
                    int(page.extract_text().split("PAGE ")[1][:3])
                    for path in paths
                    for page in PdfReader(path).pages
                ]

            self.assertEqual(numbering(legacy_split.files), list(range(1, 6)))
            self.assertEqual(numbering(rebuilt_split.files), list(range(1, 6)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
