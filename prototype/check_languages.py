"""Measure character error rate for OCR text and searchable PDF extraction."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from unicodedata import normalize

from pypdf import PdfReader
import pypdfium2 as pdfium
from PIL import Image
from ocr_prototype import convert


def edit_distance(reference: str, actual: str) -> int:
    row = list(range(len(actual) + 1))
    for i, expected in enumerate(reference, 1):
        previous, row = row, [i]
        for j, found in enumerate(actual, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (expected != found)))
    return row[-1]


def canonical(text: str) -> str:
    return " ".join(normalize("NFC", text).split())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("tessdata", type=Path)
    parser.add_argument("--tesseract", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--psm", type=int, nargs="+", help="Tesseract page segmentation modes to compare")
    mode.add_argument("--pipeline", action="store_true", help="Score OCR through the full PDF workflow")
    parser.add_argument("--english-first", action="store_true", help="Use eng+hin and eng+mar for the multilingual fixtures")
    args = parser.parse_args()
    results = []
    with tempfile.TemporaryDirectory(prefix="language-check-") as directory:
        base = Path(directory) / "ocr"
        for language in ("eng", "hin", "mar"):
            recognition_language = f"eng+{language}" if args.english_first and language != "eng" else language
            fixtures = sorted((args.fixtures / language).glob("page_*.png"))
            if not fixtures:
                raise ValueError(f"No fixtures found for {language}")
            if args.pipeline:
                source = Path(directory) / "input.pdf"
                target = Path(directory) / "searchable.pdf"
                images = []
                try:
                    for fixture in fixtures:
                        with Image.open(fixture) as image:
                            images.append(image.convert("RGB"))
                    images[0].save(source, resolution=300, save_all=True, append_images=images[1:], quality=98)
                finally:
                    for image in images:
                        image.close()
                convert(source, target, args.tesseract, recognition_language, 300, args.tessdata)
                pages = PdfReader(target).pages
                if len(pages) != len(fixtures):
                    raise AssertionError("Pipeline changed the fixture page count")
                references = [canonical(path.with_suffix(".txt").read_text(encoding="utf-8")) for path in fixtures]
                edits = sum(edit_distance(reference, canonical(page.extract_text() or ""))
                            for reference, page in zip(references, pages, strict=True))
                results.append({
                    "language": recognition_language, "pages": len(pages),
                    "pipeline_character_error_rate": round(edits / sum(map(len, references)), 4),
                })
                target.unlink()
                continue
            for psm in args.psm or [3, 6]:
                chars = 0
                edits = {name: 0 for name in ("raw", "pypdf", "pdfium")}
                for image in fixtures:
                    reference = canonical(image.with_suffix(".txt").read_text(encoding="utf-8"))
                    chars += len(reference)
                    subprocess.run([
                        args.tesseract, str(image), str(base), "-l", recognition_language,
                        "--dpi", "300", "--psm", str(psm), "--tessdata-dir", str(args.tessdata),
                        "-c", "tessedit_create_txt=1", "-c", "tessedit_create_pdf=1",
                        "-c", "textonly_pdf=1",
                    ], check=True, capture_output=True, timeout=180)
                    path = base.with_suffix(".pdf")
                    with pdfium.PdfDocument(path) as document:
                        text_page = document[0].get_textpage()
                        try:
                            pdfium_text = text_page.get_text_range()
                        finally:
                            text_page.close()
                    samples = {
                        "raw": base.with_suffix(".txt").read_text(encoding="utf-8"),
                        "pypdf": PdfReader(path).pages[0].extract_text(),
                        "pdfium": pdfium_text,
                    }
                    for name, text in samples.items():
                        edits[name] += edit_distance(reference, canonical(text))
                results.append({
                    "language": recognition_language, "psm": psm, "pages": len(fixtures),
                    "character_error_rate": {name: round(total / chars, 4) for name, total in edits.items()},
                })
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
