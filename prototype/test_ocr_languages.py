"""Hindi, Marathi and English OCR. Run: python -m pytest -q test_ocr_languages.py   (synthetic pages only)
The reading tests are skipped where Tesseract, its hin and mar packs or a Devanagari font is missing."""
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import features
from pypdf import PdfReader

import filing_check as fc
import ocr_benchmark as bench
import ocr_prototype as ocr
from pdf_workflow import merge

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
ALL = "eng+hin+mar"


@lru_cache
def ready():
    if not shutil.which("tesseract") or not features.check("raqm"):
        return False
    packs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split()
    return {"eng", "hin", "mar"} <= set(packs) and bool(bench.find_fonts(bench.DEVANAGARI_FONTS) and bench.find_fonts(bench.LATIN_FONTS))


reads = pytest.mark.skipif("not ready()", reason="needs Tesseract with eng, hin, mar and a Devanagari font")


def tsv(path, *words):
    row = "5\t1\t1\t1\t1\t1\t0\t0\t9\t9\t{}\t{}\n"
    path.write_text(HEADER + "1\t1\t0\t0\t0\t0\t0\t0\t9\t9\t-1\t\n" + "".join(row.format(c, w) for w, c in words), encoding="utf-8")
    return ocr._read_words(path)


def test_words_mean_confidence_and_weak_numbers(tmp_path):
    words = tsv(tmp_path / "a.tsv", ("Rs.", 95.0), ("14,92,697", 61.5), ("१४/०३/२०२४", 70.0), ("250", 96.0), ("weak", 20.0))
    assert ocr._confidence(words) == 68.5
    assert ocr._weak_numbers(words) == ["14,92,697", "१४/०३/२०२४"]          # Devanagari digits count, plain words do not
    assert ocr._confidence(tsv(tmp_path / "b.tsv")) is None


def test_score_counts_numbers_by_value():
    assert bench.score("राशि १४,९२,६९७", "राशि 14,92,697")[2:] == (1, 1)
    assert bench.score("राशि १४,९२,६९७", "राशि 98,82,680")[2:] == (0, 1)      # a real misreading by eng+hin


def test_weak_numbers_are_a_note_not_a_page_to_look_at(tmp_path):
    from test_filing_check import text_pdf
    out = text_pdf(tmp_path / "a.pdf", "Doc", 2)
    result = fc.check_bundle([out], confidence={}, weak_numbers={2: [str(n) for n in range(10)]})
    assert [(f["level"], f["check"], f["page"]) for f in result["findings"]] == [("note", "numbers", 2)]
    assert result["look_pages"] == 0 and "and 2 more" in result["findings"][0]["message"]


def scan_pdf(path, language, seed, quality):
    lines = bench.page_text(language, seed)
    fonts = bench.find_fonts(bench.DEVANAGARI_FONTS)
    image = bench.page_image(lines, fonts[seed % len(fonts)], bench.find_fonts(bench.LATIN_FONTS)[0], quality, seed)
    image.save(path, resolution=300 * image.width / 2480)
    return "\n".join(lines)


@reads
@pytest.mark.parametrize("language", ["hin", "mar", "eng"])
@pytest.mark.parametrize("seed", [0, 1])
def test_clean_pages_read_well_with_all_three_languages(tmp_path, language, seed):
    want = scan_pdf(tmp_path / "in.pdf", language, seed, "clean")
    ocr.convert(tmp_path / "in.pdf", tmp_path / "out.pdf", "tesseract", ALL)
    edits, chars, right, numbers = bench.score(want, PdfReader(tmp_path / "out.pdf").pages[0].extract_text())
    assert edits / chars < 0.03 and right >= numbers - 1


@reads
def test_smoothing_helps_photocopies_and_never_changes_the_page(tmp_path, monkeypatch):
    wrong = {}
    pages = [(lang, seed) for lang in ("hin", "mar") for seed in (0, 1)]
    wants = [scan_pdf(tmp_path / f"{lang}{seed}.pdf", lang, seed, "photocopy") for lang, seed in pages]
    source = merge([tmp_path / f"{lang}{seed}.pdf" for lang, seed in pages], tmp_path / "in.pdf")
    for name, smoothing in (("on", ocr.SMOOTHING), ("off", 0)):
        monkeypatch.setattr(ocr, "SMOOTHING", smoothing)
        weak = {}
        ocr.convert(source, tmp_path / f"{name}.pdf", "tesseract", ALL, weak_numbers=weak, workers=4)
        found = [page.extract_text() for page in PdfReader(tmp_path / f"{name}.pdf").pages]
        wrong[name] = sum(bench.score(want, text)[0] for want, text in zip(wants, found, strict=True))
        assert weak and set(weak) <= {1, 2, 3, 4} and all(weak.values())
    assert wrong["on"] < 0.7 * wrong["off"], wrong
    with pdfium.PdfDocument(source) as before, pdfium.PdfDocument(tmp_path / "on.pdf") as after:
        for index in range(4):
            assert np.array_equal(*(np.asarray(doc[index].render(scale=1).to_pil()) for doc in (before, after)))


def test_desktop_uses_the_language_packs_it_finds(tmp_path):
    desktop = pytest.importorskip("desktop_app")
    assert desktop.default_language(tmp_path) == "eng"
    for lang in ("eng", "hin", "mar"):
        (tmp_path / f"{lang}.traineddata").touch()
    assert desktop.default_language(tmp_path) == ALL
