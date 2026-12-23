"""Check-before-filing on made-up bundles. Run: python -m pytest -q test_filing_check.py   (synthetic pages only)"""
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

import case_workflow
import filing_check as fc
from pdf_workflow import merge, paginate, split

DOCS = [("1 Index", 1), ("2 Original Application", 3), ("3 Demand Notice", 2), ("4 Sanction Letter", 2)]


def text_pdf(path, title, count, index=None):
    """Typed A4 pages; index = {row no: Page No. text} draws an index table on the first page."""
    c = canvas.Canvas(str(path), pagesize=A4)
    for n in range(count):
        c.setFont("Helvetica", 11)
        if index is not None:
            c.drawString(270, 780, "INDEX")
            for x, head in ((60, "Sr."), (110, "Particulars"), (480, "Page No.")):
                c.drawString(x, 740, head)
            for i, (name, _) in enumerate(DOCS[1:], 1):
                c.drawString(62, 740 - 30 * i, str(i))
                c.drawString(110, 740 - 30 * i, name[2:])
                c.drawCentredString(502, 740 - 30 * i, index.get(i, ""))
        else:
            for line in range(20):
                c.drawString(72, 760 - 30 * line, f"{title}, sheet {n + 1}, paragraph {line + 1} of the applicant bank.")
        c.showPage()
    c.save()
    return path


def originals(tmp_path, index):
    folder = tmp_path / "in"
    folder.mkdir()
    return [text_pdf(folder / f"{t}.pdf", t, n, index if i == 0 else None) for i, (t, n) in enumerate(DOCS)]


def bundle(tmp_path, papers):
    return paginate(merge(papers, tmp_path / "merged.pdf"), tmp_path / "bundle.pdf")


def found(result, level=None):
    return [(f["check"], f["page"]) for f in result["findings"] if level in (None, f["level"])]


GOOD = {1: "2-4", 2: "5-6", 3: "7-8"}


def test_a_clean_bundle_raises_nothing(tmp_path):
    papers = originals(tmp_path, GOOD)
    parts = split(bundle(tmp_path, papers), tmp_path / "parts", 5)
    result = fc.check_bundle(parts, originals=papers, confidence={}, max_mb=5, max_pages=5)
    assert result["findings"] == [] and result["not_checked"] == [] and result["pages"] == 8


def test_wrong_and_missing_index_numbers(tmp_path):
    papers = originals(tmp_path, {1: "2-4", 2: "6"})             # notice starts at 5; letter left empty
    result = fc.check_bundle([bundle(tmp_path, papers)], originals=papers)
    assert found(result) == [("index", 1), ("index", 1)] and result["fix"] == 2
    assert "says 6, the document is at 5-6" in result["findings"][0]["message"]
    assert "no page number written" in result["findings"][1]["message"]


def test_index_follows_the_printed_numbers(tmp_path):
    """Index page unnumbered, the next page printed 1."""
    papers = originals(tmp_path, {1: "1-3", 2: "4-5", 3: "6-7"})
    out = paginate(merge(papers, tmp_path / "m.pdf"), tmp_path / "b.pdf", skip=1)
    assert found(fc.check_bundle([out], originals=papers, unnumbered=1)) == []
    assert len(found(fc.check_bundle([out], originals=papers), "fix")) == 3


def test_missing_page_and_limits(tmp_path):
    papers = originals(tmp_path, GOOD)
    parts = split(bundle(tmp_path, papers), tmp_path / "parts", 4)
    result = fc.check_bundle(parts[:1], originals=papers, max_mb=0.001, max_pages=3)
    assert {"count", "size", "length"} <= {c for c, _ in found(result, "fix")}


def scan(text, blur=0.0, light=1.0):
    im = Image.new("L", (1654, 2339), 245)
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=34)
    for i in range(30 if text else 0):
        d.text((180, 200 + i * 62), f"{i + 1}. {text} line {i} of the notice", fill=25, font=font)
    return im.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: int(v * light))


def test_pages_a_person_must_look_at(tmp_path):
    shots = {"1_good": scan("First"), "2_blank": scan(""), "3_blurry": scan("Third", blur=6), "4_dark": scan("Fourth", light=0.3),
             "5_again": scan("First"), "6_other": scan("Sixth")}
    papers = []
    for name, image in shots.items():
        papers.append(tmp_path / f"{name}.pdf")
        image.save(papers[-1], resolution=200)
    result = fc.check_bundle([bundle(tmp_path, papers)], originals=papers)
    hits = found(result, "look")
    assert [h for h in hits if h[0] != "text"] == [("blurry", 3), ("dark", 4), ("blank", 2), ("repeat", 5)]
    assert [p for c, p in hits if c == "text"] == [1, 3, 4, 5, 6]      # never went through OCR
    assert not found(result, "fix")


def test_almost_empty_and_nearly_equal_pages_are_not_flagged(tmp_path):
    out = tmp_path / "b.pdf"
    c = canvas.Canvas(str(out), pagesize=A4)
    c.drawCentredString(297, 420, "ANNEXURE A")
    c.showPage()
    for amount in ("4,50,000", "4,60,000"):                              # same form, one digit apart
        c.drawString(72, 700, f"Received from the respondent a sum of Rs. {amount} only by cheque")
        c.showPage()
    c.save()
    assert found(fc.check_bundle([out])) == [("text", 1)]                # a short page, not a blank one


def test_low_confidence_uses_bundle_pages_across_files(tmp_path):
    papers = originals(tmp_path, GOOD)
    parts = split(bundle(tmp_path, papers), tmp_path / "parts", 5)
    result = fc.check_bundle(parts, originals=papers, confidence={6: 71.0, 7: 96.0, 8: None})
    assert found(result) == [("confidence", 6)]
    assert result["findings"][0]["file"] == parts[1].name and result["findings"][0]["file_page"] == 1


def test_damaged_file_and_missing_information_are_said(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 broken")
    result = fc.check_bundle([bad])
    assert found(result, "fix") == [("file", None)]
    assert len(result["not_checked"]) == 3


def test_html_escapes_links_and_never_overwrites(tmp_path):
    out = text_pdf(tmp_path / "A & B <x>.pdf" if sys.platform != "win32" else tmp_path / "A & B.pdf", "Doc", 2)
    result = fc.check_bundle([out], confidence={2: 10.0})
    report = fc.write_html(result, tmp_path / "r.html", "Case <script>")
    page = report.read_text(encoding="utf-8")
    assert "<script>" not in page and "<x>" not in page and "%20%26%20B" in page and "#page=2" in page
    with pytest.raises(FileExistsError):
        fc.write_html(result, report)


def test_prepare_case_writes_the_report_and_survives_a_failed_check(tmp_path):
    papers = originals(tmp_path, {1: "2-4", 2: "5-6", 3: "9"})
    scan("").save(papers[0].parent / "5 Blank.pdf", resolution=200)
    out = tmp_path / "out"
    out.mkdir()
    options = case_workflow.CaseOptions("Demo", papers[0].parent, out, ocr=False)
    paths, warnings = case_workflow.prepare_case(options)
    assert [p.suffix for p in paths] == [".pdf"] and "1 thing(s) to fix, 1 page(s) to look at" in warnings[0]
    page = (out / "Demo_prepared" / "Check before filing.html").read_text(encoding="utf-8")
    assert "index says 9, the document is at 7-" in page and "Blank page" in page      # though page 9 has its number
    before = {p.name for p in papers[0].parent.iterdir()}
    with patch("case_workflow.check_bundle", side_effect=RuntimeError("boom")):
        paths, warnings = case_workflow.prepare_case(case_workflow.CaseOptions("Demo2", papers[0].parent, out, ocr=False))
    assert len(PdfReader(paths[0]).pages) == 9 and "could not run" in warnings[0]
    assert {p.name for p in papers[0].parent.iterdir()} == before


def test_cli(tmp_path):
    papers = originals(tmp_path, {1: "2-4", 2: "5-6", 3: "9"})
    out = bundle(tmp_path, papers)
    done = subprocess.run([sys.executable, "cli.py", "check", str(tmp_path / "r.html"), str(out), "--originals", *map(str, papers)],
                          cwd=Path(fc.__file__).parent, capture_output=True, text=True)
    assert done.returncode == 1 and "1 thing(s) to fix" in done.stdout, done.stderr
