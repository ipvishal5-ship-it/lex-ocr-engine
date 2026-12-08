#!/usr/bin/env python3
"""Phase 0 Task 4 & 8: Generate synthetic test seal, 20/100/278-page cases, OCR accuracy images, and failure PDFs."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = Path(os.environ.get("SAMPLES_DIR") or (BASE_DIR / "samples")).resolve()


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_test_seal(path: Path) -> None:
    if path.exists():
        return
    img = Image.new("RGBA", (300, 300), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((10, 10, 290, 290), outline=(25, 65, 140, 230), width=8)
    draw.ellipse((24, 24, 276, 276), outline=(25, 65, 140, 200), width=3)
    font = _load_font(["C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"], 24)
    draw.text((55, 115), "SYNTHETIC", fill=(25, 65, 140, 230), font=font)
    draw.text((68, 150), "TEST SEAL", fill=(25, 65, 140, 230), font=font)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


def render_scan_page_bytes(lines: list[str], dpi_w: int = 1240, dpi_h: int = 1754) -> bytes:
    """Render a realistic 150-DPI A4 scanned-looking page as JPEG bytes."""
    img = Image.new("RGB", (dpi_w, dpi_h), (248, 247, 242))
    draw = ImageDraw.Draw(img)
    font = _load_font(["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"], 26)
    y = 110
    for line in lines:
        draw.text((90, y), line, fill=(25, 25, 25), font=font)
        y += 44
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def make_mixed_case(case_dir: Path, total_pages: int) -> None:
    """Create a multi-PDF synthetic SARFAESI filing with 50% digital and 50% scanned pages."""
    if case_dir.exists() and len(list(case_dir.glob("*.pdf"))) >= 3:
        return
    case_dir.mkdir(parents=True, exist_ok=True)
    # Split into 3 exhibits so merge + natural sort + bookmarks are exercised
    exhibit_counts = [
        max(1, total_pages // 4),
        max(1, total_pages // 4),
        total_pages - 2 * max(1, total_pages // 4),
    ]
    page_num = 1
    for idx, count in enumerate(exhibit_counts, start=1):
        pdf_path = case_dir / f"0{idx}_Synthetic_Exhibit_{idx}.pdf"
        doc = pymupdf.open()
        for _ in range(count):
            page = doc.new_page(width=595, height=842)
            lines = [
                f"SYNTHETIC SARFAESI FILING - EXHIBIT {idx} - SOURCE PAGE {page_num}",
                "BEFORE THE HON'BLE DEBT RECOVERY TRIBUNAL / CMM (TEST DATA ONLY)",
                f"Matter Ref: SYN-2026-{total_pages:03d} | Document Page {page_num} of {total_pages}",
                "Notice under Section 13(2) and Application under Section 14 of SARFAESI Act 2002.",
                "Borrower: Synthetic Test Entity Pvt. Ltd. | Account No: XXXX-0000-1234.",
                "Possession notice, demand notice, statement of account, and security interest.",
            ]
            if page_num % 2 == 1:
                # Born-digital page (vector text)
                y = 72
                for line in lines:
                    page.insert_text((50, y), line, fontsize=11, fontname="helv")
                    y += 22
            else:
                # Scanned-looking raster page (image only, no text layer)
                img_bytes = render_scan_page_bytes(lines)
                page.insert_image(page.rect, stream=img_bytes)
            page_num += 1
        doc.save(pdf_path)
        doc.close()


def make_ocr_accuracy_samples(acc_dir: Path) -> None:
    """Create 10 PNG pages + ground-truth TXT for eng, hin, mar."""
    samples = {
        "eng": [
            "Demand Notice under Section 13(2) of the SARFAESI Act 2002.",
            "The borrower failed to repay the outstanding dues within sixty days.",
            "Symbolic possession of the secured asset was taken on 15 October 2026.",
            "Exhibit A-1: Sanction letter, loan agreement, and mortgage deed.",
            "Total claim amount Rupees Forty Five Lakhs Only with interest.",
        ],
        "hin": [
            "सरफेसी अधिनियम 2002 की धारा 13(2) के अंतर्गत मांग सूचना।",
            "ऋणदाता बैंक द्वारा बकाया राशि के भुगतान हेतु साठ दिन का समय दिया गया।",
            "संपत्ति का सांकेतिक कब्जा 15 अक्टूबर 2026 को लिया गया।",
            "प्रदर्श अ-1: स्वीकृति पत्र, ऋण अनुबंध एवं बंधक विलेख।",
            "कुल दावा राशि पैंतालीस लाख रुपये मात्र ब्याज सहित।",
        ],
        "mar": [
            "सरफेसी कायदा 2002 च्या कलम 13(2) अंतर्गत मागणी नोटीस.",
            "कर्जदाराने साठ दिवसांत थकीत रक्कम परतफेड केलेली नाही.",
            "तारण मालमत्तेचा सांकेतिक ताबा 15 ऑक्टोबर 2026 रोजी घेण्यात आला.",
            "निशाणी अ-1: मंजुरी पत्र, कर्ज करार आणि गहाणखत दस्तऐवज.",
            "एकूण दावा रक्कम पंचेचाळीस लाख रुपये फक्त व्याजासह.",
        ],
    }
    font_map = {
        "eng": ["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
        "hin": ["C:/Windows/Fonts/Nirmala.ttc", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"],
        "mar": ["C:/Windows/Fonts/Nirmala.ttc", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"],
    }
    for lang, base_lines in samples.items():
        ldir = acc_dir / lang
        ldir.mkdir(parents=True, exist_ok=True)
        font = _load_font(font_map[lang], 32)
        for i in range(1, 11):
            img_path = ldir / f"page_{i:02d}.png"
            txt_path = ldir / f"page_{i:02d}.txt"
            if img_path.exists() and txt_path.exists():
                continue
            page_lines = [f"[{lang.upper()} SAMPLE {i:02d}]"] + base_lines
            img = Image.new("RGB", (1400, 900), (255, 255, 255))
            draw = ImageDraw.Draw(img)
            y = 80
            for line in page_lines:
                draw.text((70, y), line, fill=(0, 0, 0), font=font)
                y += 75
            img.save(img_path, "PNG")
            txt_path.write_text("\n".join(page_lines), encoding="utf-8")


def make_failure_cases(fail_dir: Path) -> None:
    fail_dir.mkdir(parents=True, exist_ok=True)
    # 1. Zero-byte PDF
    (fail_dir / "zero_byte" ).mkdir(exist_ok=True)
    (fail_dir / "zero_byte" / "empty.pdf").write_bytes(b"")

    # 2. Corrupt PDF
    (fail_dir / "corrupt").mkdir(exist_ok=True)
    (fail_dir / "corrupt" / "corrupt.pdf").write_bytes(b"%PDF-1.4\n%%%CORRUPT_GARBAGE_DATA_NO_XREF")

    # 3. Password-protected PDF
    (fail_dir / "encrypted").mkdir(exist_ok=True)
    enc_path = fail_dir / "encrypted" / "encrypted.pdf"
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 72), "Encrypted synthetic PDF", fontsize=12)
    doc.save(
        enc_path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="user123",
    )
    doc.close()


def main() -> int:
    make_test_seal(SAMPLES_DIR / "test_seal.png")
    make_mixed_case(SAMPLES_DIR / "case_20", 20)
    make_mixed_case(SAMPLES_DIR / "case_100", 100)
    make_mixed_case(SAMPLES_DIR / "case_278", 278)
    make_ocr_accuracy_samples(SAMPLES_DIR / "ocr_accuracy")
    make_failure_cases(SAMPLES_DIR / "failure_cases")
    print(f"Samples ready in {SAMPLES_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
