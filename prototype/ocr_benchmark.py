"""How well does OCR read Hindi, Marathi and English court pages? Runs the real OCR step on made-up scans.

    python ocr_benchmark.py                                   compare eng+mar with eng+hin+mar
    python ocr_benchmark.py --settings eng+hin+mar --pages 6  one setting, more pages
    python ocr_benchmark.py --tessdata FOLDER                 try other language packs

For each setting and scan quality it prints two figures:
    wrong    character error rate: share of characters wrong, missing or added
    numbers  share of dates, amounts and case numbers read exactly right (14,92,697 and its Devanagari form count as equal)
Every page is synthetic: typed text, random numbers, no real case. Real scans are messier, so use this to
compare settings, not to promise an accuracy. To score real scans, use check_languages.py with your own typed text.
Devanagari needs Pillow with RAQM text shaping; without it the letters are drawn wrongly and the result means nothing.
"""
from __future__ import annotations

import argparse
import io
import os
import random
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features
from pypdf import PdfReader

from check_languages import canonical, edit_distance
from ocr_prototype import convert

SENTENCES = {
    "hin": ["आवेदक बैंक ने दिनांक {date} को धारा 13(2) के अंतर्गत मांग सूचना जारी की।", "प्रतिवादी क्रमांक {no} ने बकाया राशि रु. {sum} का भुगतान नहीं किया।",
            "मूल आवेदन क्रमांक {case} माननीय न्यायाधिकरण के समक्ष लंबित है।", "ऋण खाता संख्या {account} को गैर-निष्पादित परिसंपत्ति घोषित किया गया।",
            "गिरवी संपत्ति सर्वे क्रमांक {no}, ग्राम रामपुर में स्थित है।", "गवाह ने शपथपत्र पर हस्ताक्षर किए और दस्तावेज़ प्रस्तुत किए।",
            "अधिवक्ता ने स्थगन की प्रार्थना की जिसे अस्वीकार कर दिया गया।", "कुल देय राशि ब्याज सहित {sum} रुपये दिनांक {date} तक निर्धारित है।"],
    "mar": ["अर्जदार बँकेने दिनांक {date} रोजी कलम 13(2) अन्वये मागणी नोटीस बजावली.", "प्रतिवादी क्रमांक {no} यांनी थकबाकी रक्कम रु. {sum} भरली नाही.",
            "मूळ अर्ज क्रमांक {case} माननीय न्यायाधिकरणासमोर प्रलंबित आहे.", "कर्ज खाते क्रमांक {account} अनुत्पादक मालमत्ता म्हणून घोषित करण्यात आले.",
            "तारण मालमत्ता गट क्रमांक {no}, मौजे वाडगाव येथे स्थित आहे.", "साक्षीदाराने प्रतिज्ञापत्रावर सही केली व कागदपत्रे सादर केली.",
            "वकिलांनी तहकुबीची विनंती केली ती न्यायालयाने फेटाळली.", "एकूण देय रक्कम व्याजासह {sum} रुपये दिनांक {date} पर्यंत आहे."],
    "eng": ["The applicant bank issued a demand notice dated {date} under section 13(2).", "Defendant No. {no} failed to repay the outstanding sum of Rs. {sum} only.",
            "Original Application No. {case} is pending before this Tribunal.", "Loan account No. {account} was classified as a non-performing asset.",
            "The mortgaged property bears Survey No. {no} at village Rampur.", "The witness signed the affidavit and produced the documents.",
            "The advocate sought an adjournment, which was refused.", "The total due with interest is Rs. {sum} as on {date}."],
}
# (resolution kept, blur, noise, ink, tilt, black and white)
SCANS = {"clean": (1, 0, 3, 1, 0, False), "scan": (.667, .5, 7, .9, .4, False), "photocopy": (.667, 1.0, 22, .85, .6, True),
         "poor": (.42, .8, 14, .7, 1.0, False)}
TO_DEVANAGARI = str.maketrans("0123456789", "०१२३४५६७८९")
TO_LATIN = str.maketrans("०१२३४५६७८९", "0123456789")
NUMBER = re.compile(r"[0-9][0-9,/()]*[0-9]|[0-9]")
FONT_FOLDERS = [Path("/usr/share/fonts"), Path("C:/Windows/Fonts"), Path("/Library/Fonts"), Path("/System/Library/Fonts")]
DEVANAGARI_FONTS = ["Lohit-Devanagari.ttf", "nakula.ttf", "NotoSerifDevanagari-Regular.ttf", "NotoSansDevanagari-Regular.ttf",
                    "mangal.ttf", "Nirmala.ttf", "Nirmala.ttc"]
LATIN_FONTS = ["LiberationSerif-Regular.ttf", "times.ttf", "NotoSerif-Regular.ttf", "DejaVuSerif.ttf"]


def find_fonts(names: list[str]) -> list[str]:
    return [str(hit) for name in names for folder in FONT_FOLDERS if folder.is_dir() for hit in list(folder.rglob(name))[:1]]


def page_text(language: str, seed: int) -> list[str]:
    """Eight or so lines. Hindi and Marathi pages carry two English lines; odd seeds use Devanagari digits."""
    rng = random.Random(f"{language}-{seed}")
    lines = rng.sample(SENTENCES[language], 8 if language == "eng" else 7)
    if language != "eng":
        lines += rng.sample(SENTENCES["eng"], 2)
    rng.shuffle(lines)
    out = []
    for line in lines:
        filled = line.format(date=f"{rng.randint(1, 28):02}/{rng.randint(1, 12):02}/{rng.randint(2009, 2025)}", no=rng.randint(2, 498),
                             sum=f"{rng.randint(1, 98)},{rng.randint(10, 99)},{rng.randint(100, 999)}",
                             case=f"{rng.randint(10, 999)}/{rng.randint(2010, 2025)}", account=rng.randint(10**10, 10**11 - 1))
        out.append(filled.translate(TO_DEVANAGARI) if seed % 2 and line not in SENTENCES["eng"] else filled)
    return out


def page_image(lines: list[str], devanagari: str, latin: str, scan: str = "clean", seed: int = 0, size: int = 44) -> Image.Image:
    """The lines as an A4-wide 300 dpi scan of the given quality."""
    step = int(size * 2.3)
    image = Image.new("L", (2480, 300 + step * len(lines)), 246)
    pen = ImageDraw.Draw(image)
    fonts = ImageFont.truetype(devanagari, size), ImageFont.truetype(latin, size)
    for row, line in enumerate(lines):
        x = 200.0
        for run in re.findall(r"[\u0900-\u097f ]+|[^\u0900-\u097f]+", line):
            font = fonts[0] if re.search(r"[\u0900-\u097f]", run) else fonts[1]
            pen.text((x, 150 + row * step + size), run, font=font, fill=25, anchor="ls")
            x += pen.textlength(run, font=font)
    keep, blur, noise, ink, tilt, bilevel = SCANS[scan]
    if tilt:
        image = image.rotate(tilt if seed % 2 else -tilt, Image.BICUBIC, fillcolor=246)
    small = image.resize((int(image.width * keep), int(image.height * keep)), Image.BOX).filter(ImageFilter.GaussianBlur(blur))
    grey = 246 - (246 - np.asarray(small, dtype=float)) * ink
    grey += np.random.default_rng(seed).normal(0, noise, grey.shape)
    small = Image.fromarray(grey.clip(0, 255).astype("uint8"))
    if bilevel:
        return small.point(lambda value: 0 if value < 150 else 255)
    packed = io.BytesIO()
    small.save(packed, "JPEG", quality=45 if scan != "clean" else 90)
    return Image.open(packed).convert("L")


def score(expected: str, found: str) -> tuple[int, int, int, int]:
    """(character edits, characters, numbers right, numbers)"""
    expected, found = (canonical(t).replace("\u200c", "").replace("\u200d", "") for t in (expected, found))
    want, got = (Counter(NUMBER.findall(t.translate(TO_LATIN))) for t in (expected, found))
    return edit_distance(expected, found), len(expected), sum((want & got).values()), sum(want.values())


def _run(job: tuple) -> tuple:
    setting, language, scan, seed, fonts, latin, tesseract, tessdata = job
    lines = page_text(language, seed)
    image = page_image(lines, fonts[seed % len(fonts)], latin, scan, seed)
    with tempfile.TemporaryDirectory(prefix="ocr-benchmark-") as folder:
        source, target = Path(folder) / "scan.pdf", Path(folder) / "text.pdf"
        image.save(source, resolution=300 * image.width / 2480)
        started = perf_counter()
        convert(source, target, tesseract, setting, tessdata=tessdata)
        seconds = perf_counter() - started
        text = PdfReader(target).pages[0].extract_text() or ""
    return setting, language, scan, score("\n".join(lines), text), seconds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--settings", nargs="+", default=["eng+mar", "eng+hin+mar"], help="Language settings to compare")
    parser.add_argument("--pages", type=int, default=2, help="Pages for each language and scan quality")
    parser.add_argument("--first", type=int, default=0, help="First page number; change it to test on different pages")
    parser.add_argument("--tesseract", default=shutil.which("tesseract") or "tesseract")
    parser.add_argument("--tessdata", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")      # the pages already run side by side
    fonts, latin = find_fonts(DEVANAGARI_FONTS), find_fonts(LATIN_FONTS)
    if not features.check("raqm") or not fonts or not latin:
        parser.error("needs Pillow with RAQM, a Devanagari font (Lohit, Noto, Mangal or Nirmala) and a Latin serif font")
    jobs = [(setting, language, scan, seed, fonts, latin[0], args.tesseract, args.tessdata) for setting in args.settings
            for language in SENTENCES for scan in SCANS for seed in range(args.first, args.first + args.pages)]
    totals: dict[tuple, list[float]] = defaultdict(lambda: [0, 0, 0, 0, 0])
    with ProcessPoolExecutor(args.workers) as pool:
        for setting, language, scan, points, seconds in pool.map(_run, jobs):
            for key in ((setting, language, scan), (setting, language, "all")):
                totals[key] = [a + b for a, b in zip(totals[key], (*points, seconds))]
    print(f"{'setting':14}{'page':6}" + "".join(f"{scan:>18}" for scan in (*SCANS, "all")) + "   seconds/page")
    print(" " * 20 + "    wrong  numbers" * (len(SCANS) + 1))
    for setting in args.settings:
        for language in SENTENCES:
            cells = [totals[setting, language, scan] for scan in (*SCANS, "all")]
            print(f"{setting:14}{language:6}" + "".join(f"{100 * c[0] / c[1]:8.1f}%{100 * c[2] / max(1, c[3]):8.0f}%" for c in cells)
                  + f"{cells[-1][4] / (len(SCANS) * args.pages):10.1f}")


if __name__ == "__main__":
    main()
