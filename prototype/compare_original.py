"""Compare both engines on a user-provided synthetic PDF (no source changes)."""
from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import sys
import tempfile
import time

from pypdf import PdfReader
import pypdfium2 as pdfium
from ocr_prototype import convert


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("original_project", type=Path)
    parser.add_argument("--tesseract", required=True)
    parser.add_argument("--dpi", type=int, default=200)
    args = parser.parse_args()
    sys.path.insert(0, str(args.original_project))
    from court_ocr.ocr_engine import run_ocr
    with tempfile.TemporaryDirectory(prefix="ocr-compare-") as name:
        root = Path(name)
        old, new = root / "old.pdf", root / "new.pdf"
        started = time.perf_counter()
        old_result = run_ocr(args.sample, old, jobs=1, dpi=args.dpi, language="eng", recheck=False)
        old_seconds = time.perf_counter() - started
        if not old_result.ok:
            raise RuntimeError(f"Original OCR failed: {old_result.detail}")
        started = time.perf_counter()
        convert(args.sample, new, args.tesseract, dpi=args.dpi)
        new_seconds = time.perf_counter() - started
        source_pages = PdfReader(args.sample).pages
        old_pages, new_pages = PdfReader(old).pages, PdfReader(new).pages
        if len(source_pages) != len(old_pages) or len(source_pages) != len(new_pages):
            raise AssertionError("Page count changed")
        observations = []
        with pdfium.PdfDocument(args.sample) as src, pdfium.PdfDocument(new) as result:
            for index, (source, original, replacement) in enumerate(zip(source_pages, old_pages, new_pages)):
                old_text = " ".join((original.extract_text() or "").split())
                new_text = " ".join((replacement.extract_text() or "").split())
                source_text = " ".join((source.extract_text() or "").split())
                before = src[index].render(scale=1).to_pil().tobytes()
                after = result[index].render(scale=1).to_pil().tobytes()
                observations.append({"page": index + 1, "source_text_chars": len(source_text), "original_text_chars": len(old_text), "replacement_text_chars": len(new_text), "text_similarity_to_original": round(SequenceMatcher(None, old_text, new_text).ratio(), 3), "replacement_render_matches_input": before == after})
        print(json.dumps({"pages": len(source_pages), "original_seconds": round(old_seconds, 2), "replacement_seconds": round(new_seconds, 2), "original_output_bytes": old.stat().st_size, "replacement_output_bytes": new.stat().st_size, "observations": observations}, indent=2))


if __name__ == "__main__":
    main()
