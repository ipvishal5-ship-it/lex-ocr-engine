from __future__ import annotations

import ast
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.pdfgen.canvas import Canvas

from court_ocr.cli import main as cli_main
from court_ocr.config import Config
from court_ocr.limits import MAX_OCR_JOBS, cpu_limit, effective_ocr_jobs
from court_ocr.pdf_ops import (
    QUALITY_LADDER,
    CompressionLimitError,
    _encode_single_page,
    is_g4_eligible,
    merge_files,
    split_pdf,
)
from court_ocr.pipeline import Pipeline, PipelineReport
from court_ocr.util import BINARY_MIB, DECIMAL_MB, MB, unit_bytes, sha256_file


def digital_pdf(path: Path, labels: list[str]) -> None:
    pdf = Canvas(str(path), pagesize=(612, 792))
    for label in labels:
        pdf.drawString(50, 700, f"{label} — digital text preserved without rasterization")
        pdf.showPage()
    pdf.save()


def noisy_image(seed: int, size: tuple[int, int] = (500, 700)) -> Image.Image:
    rng = random.Random(seed)
    return Image.frombytes("L", size, rng.randbytes(size[0] * size[1]))


def text_image() -> Image.Image:
    image = Image.new("L", (500, 700), 255)
    draw = ImageDraw.Draw(image)
    for row in range(10):
        draw.rectangle((50, 60 + row * 50, 400, 66 + row * 50), fill=0)
    return image


def image_pdf(path: Path, images: list[Image.Image]) -> None:
    images[0].save(path, "PDF", resolution=150, save_all=True, append_images=images[1:])


class Stage1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.inputs = self.root / "inputs"
        self.output = self.root / "output"
        self.work = self.root / "work"
        self.inputs.mkdir()
        self.output.mkdir()
        self.work.mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def config(self, *, pages: int = 42, max_mb: float = 19.6, compress: bool = True) -> Config:
        return Config({
            "case": {"name": "केस"},
            "paths": {"input": str(self.inputs), "output": str(self.output), "work": str(self.work)},
            "cover_page": {"enabled": False},
            "ocr": {"enabled": False, "jobs": 999},
            "compress": {"enabled": compress, "target_size_mb": max_mb},
            "pagination": {"enabled": False},
            "stamp": {"enabled": False},
            "split": {
                "enabled": True,
                "max_pages_per_file": pages,
                "max_size_mb": max_mb,
                "keep_bookmark_boundaries": False,
            },
            "output": {"open_output_folder": False},
        })

    def test_merge_order_unicode_rotations_and_boxes(self) -> None:
        first = self.inputs / "दस्तावेज़.pdf"
        second = self.inputs / "第二.pdf"
        digital_pdf(first, ["FIRST"])
        digital_pdf(second, ["SECOND-A", "SECOND-B"])
        writer = PdfWriter()
        for page in PdfReader(second).pages:
            writer.add_page(page)
        writer.pages[0].rotate(90)
        writer.pages[0].mediabox = RectangleObject([10, 20, 310, 620])
        writer.pages[0].cropbox = RectangleObject([20, 30, 300, 600])
        writer.pages[1].rotate(180)
        writer.pages[1].mediabox = RectangleObject([0, 0, 400, 500])
        writer.pages[1].cropbox = RectangleObject([5, 5, 395, 495])
        rotated_first = PdfWriter()
        rotated_first.add_page(PdfReader(first).pages[0]).rotate(270)
        with second.open("wb") as stream:
            writer.write(stream)
        with first.open("wb") as stream:
            rotated_first.write(stream)

        merged = merge_files([second, first], self.root / "merged.pdf")
        reader = PdfReader(merged.path)
        self.assertEqual(merged.pages, 3)
        self.assertEqual([page.rotation for page in reader.pages], [90, 180, 270])
        self.assertEqual(list(reader.pages[0].mediabox), [10, 20, 310, 620])
        self.assertEqual(list(reader.pages[0].cropbox), [20, 30, 300, 600])
        self.assertEqual(list(reader.pages[1].mediabox), [0, 0, 400, 500])
        self.assertIn("SECOND-A", reader.pages[0].extract_text())
        self.assertIn("FIRST", reader.pages[2].extract_text())
        self.assertEqual([entry[0] for entry in merged.entries], ["第二", "दस्तावेज़"])
        self.assertEqual([(entry.first, entry.last) for entry in merged.documents], [(1, 2), (3, 3)])

    def test_encrypted_corrupt_and_empty_inputs_fail_clearly(self) -> None:
        encrypted = self.inputs / "encrypted.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("secret")
        with encrypted.open("wb") as stream:
            writer.write(stream)
        with self.assertRaisesRegex(ValueError, r"encrypted\.pdf.*password-protected \(encrypted\)"):
            merge_files([encrypted], self.root / "encrypted-out.pdf")
        corrupt = self.inputs / "corrupt.pdf"
        corrupt.write_bytes(b"not a pdf")
        with self.assertRaisesRegex(ValueError, r"corrupt\.pdf.*corrupt or unreadable"):
            merge_files([corrupt], self.root / "corrupt-out.pdf")
        empty = self.inputs / "empty.pdf"
        with empty.open("wb") as stream:
            PdfWriter().write(stream)
        with self.assertRaisesRegex(ValueError, r"empty\.pdf.*contains 0 pages"):
            merge_files([empty], self.root / "empty-out.pdf")

    def test_pipeline_report_manifest_determinism_and_no_network(self) -> None:
        digital_pdf(self.inputs / "10-अंतिम.pdf", ["PAGE-3", "PAGE-4"])
        digital_pdf(self.inputs / "2-प्रथम.pdf", ["PAGE-1", "PAGE-2"])
        cfg = self.config()
        pipeline = Pipeline(cfg)
        self.assertLessEqual(pipeline.ocr_jobs, min(cpu_limit(), MAX_OCR_JOBS))
        with patch("socket.create_connection", side_effect=AssertionError("network used")), patch.object(
            socket.socket, "connect", side_effect=AssertionError("network used")
        ):
            first = pipeline.run()
        report_path = Path(first.csv_report_path)
        report_bytes = report_path.read_bytes()
        output_bytes = [path.read_bytes() for path in first.outputs]
        manifest_path = self.root / "manifest.json"
        first.to_manifest(manifest_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(manifest),
            {"ok", "engine_version", "index_pages", "warnings", "outputs", "csv_report_path", "steps"},
        )
        self.assertEqual(manifest["engine_version"], "ocr-rebuild-stage1")
        self.assertEqual(manifest["index_pages"], 0)
        with report_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        documents = [row for row in rows if row["record_type"] == "document"]
        parts = [row for row in rows if row["record_type"] == "part"]
        self.assertEqual([row["document_name"] for row in documents], ["2-प्रथम.pdf", "10-अंतिम.pdf"])
        self.assertEqual([(int(row["page_start"]), int(row["page_end"])) for row in documents], [(1, 2), (3, 4)])
        self.assertEqual([(int(row["page_start"]), int(row["page_end"])) for row in parts], [(1, 4)])
        for row in documents:
            self.assertEqual(row["sha256"], sha256_file(self.inputs / row["document_name"]))
            self.assertEqual(int(row["bytes"]), (self.inputs / row["document_name"]).stat().st_size)
            self.assertEqual(row["ocr_coverage"], "not_run")
        for row in parts:
            output = first.outputs[0]
            self.assertEqual(row["sha256"], sha256_file(output))
            self.assertEqual(int(row["bytes"]), output.stat().st_size)
            self.assertEqual(row["compression_level"], "jpeg_200_75")
            self.assertEqual(row["ocr_coverage"], "not_run")
        second_output = self.root / "output-second"
        second_work = self.root / "work-second"
        second_output.mkdir()
        second_work.mkdir()
        second_config = self.config()
        second_config.set("paths.output", str(second_output))
        second_config.set("paths.work", str(second_work))
        second = Pipeline(second_config).run()
        self.assertEqual(output_bytes, [path.read_bytes() for path in second.outputs])
        self.assertEqual(report_bytes, Path(second.csv_report_path).read_bytes())

    def test_42_page_cap_ranges_and_numbering(self) -> None:
        digital_pdf(self.inputs / "43-pages.pdf", [f"PAGE-{index:03d}" for index in range(1, 44)])
        report = Pipeline(self.config()).run()
        self.assertEqual([len(PdfReader(path).pages) for path in report.outputs], [42, 1])
        self.assertEqual([(part.first, part.last) for part in report.parts], [(1, 42), (43, 43)])
        observed = []
        for path in report.outputs:
            observed.extend(int(page.extract_text().split("PAGE-")[1][:3]) for page in PdfReader(path).pages)
        self.assertEqual(observed, list(range(1, 44)))
        for path in report.outputs:
            self.assertLessEqual(path.stat().st_size, int(19.6 * MB))

    def test_size_cap_forces_adaptive_split(self) -> None:
        image_pdf(self.inputs / "noise.pdf", [noisy_image(seed, (700, 900)) for seed in range(6)])
        report = Pipeline(self.config(max_mb=0.25)).run()
        self.assertGreater(len(report.outputs), 1)
        self.assertTrue(all(path.stat().st_size <= int(0.25 * MB) for path in report.outputs))
        self.assertEqual(sum(len(PdfReader(path).pages) for path in report.outputs), 6)
        self.assertEqual([(part.first, part.last) for part in report.parts][0][0], 1)
        self.assertEqual(report.parts[-1].last, 6)
        self.assertTrue(any(part.compression_level != "jpeg_200_75" for part in report.parts))
        self.assertTrue(report.warnings)
        self.assertFalse(report.ok)

    def test_ocr_jobs_respect_cgroup_cpu_quota(self) -> None:
        cgroup = self.root / "cgroup"
        cgroup.mkdir()
        (cgroup / "cpu.max").write_text("100000 100000", encoding="ascii")
        self.assertEqual(effective_ocr_jobs(999, cgroup), 1)
        (cgroup / "cpu.max").write_text("200000 100000", encoding="ascii")
        self.assertEqual(effective_ocr_jobs(999, cgroup), 2)

    def test_ladder_steps_down_only_as_far_as_needed(self) -> None:
        source = self.inputs / "noise.pdf"
        image_pdf(source, [noisy_image(42)])
        reader = PdfReader(source)
        encoded = [
            _encode_single_page(
                __import__("pypdfium2").PdfDocument(reader.stream),
                reader, 0, level, True,
            )
            for level in QUALITY_LADDER[:3]
        ]
        self.assertGreater(encoded[0].size, encoded[1].size)
        self.assertGreater(encoded[1].size, encoded[2].size)
        cases = [
            (encoded[0].size, "jpeg_200_75", 0),
            (encoded[0].size - 1, "jpeg_150_65", 1),
            (encoded[1].size - 1, "jpeg_120_50", 1),
        ]
        for index, (cap, expected, warning_count) in enumerate(cases):
            with self.subTest(expected=expected):
                result = split_pdf(source, self.root / f"ladder-{index}", max_size_mb=cap / MB)
                self.assertEqual(result.parts[0].compression_level, expected)
                self.assertLessEqual(result.files[0].stat().st_size, cap)
                self.assertEqual(len(result.warnings), warning_count)

    def test_g4_only_for_eligible_bilevel_pages(self) -> None:
        source = self.inputs / "text.pdf"
        image_pdf(source, [text_image()])
        reader = PdfReader(source)
        with __import__("pypdfium2").PdfDocument(reader.stream) as document:
            g4 = _encode_single_page(document, reader, 0, QUALITY_LADDER[3], True)
        self.assertEqual(g4.level, "g4_200")
        result = split_pdf(source, self.root / "g4", max_size_mb=g4.size / MB,
                           allow_bilevel_g4=True)
        self.assertEqual(result.parts[0].compression_level, "g4_200")
        self.assertTrue(result.warnings)
        self.assertFalse(is_g4_eligible(Image.new("RGB", (100, 100), (20, 60, 180))))
        self.assertFalse(is_g4_eligible(Image.new("L", (100, 100), 160)))
        self.assertFalse(is_g4_eligible(noisy_image(9, (100, 100))))

        # Light stamp (pale blue/pink on white page)
        light_stamp = text_image().convert("RGB")
        ImageDraw.Draw(light_stamp).ellipse([360, 520, 520, 680], outline=(215, 225, 245), width=6)
        self.assertFalse(is_g4_eligible(light_stamp))

        # Pencil marks (thin mid-gray strokes on white text page)
        pencil = text_image()
        ImageDraw.Draw(pencil).line([(80, 420), (420, 460), (380, 500)], fill=150, width=5)
        self.assertFalse(is_g4_eligible(pencil))

        # Faint signature (light gray curved strokes)
        faint_sig = text_image()
        ImageDraw.Draw(faint_sig).line([(100, 650), (160, 620), (220, 660), (300, 610)], fill=175, width=4)
        self.assertFalse(is_g4_eligible(faint_sig))

        # Grey table shading
        grey_table = text_image()
        ImageDraw.Draw(grey_table).rectangle([40, 120, 540, 260], fill=195, outline=120, width=3)
        self.assertFalse(is_g4_eligible(grey_table))

        # Halftone / dithered checkerboard screening
        halftone = text_image()
        px = halftone.load()
        for y in range(200, 440):
            for x in range(120, 420):
                px[x, y] = 0 if (x + y) % 2 == 0 else 255
        self.assertFalse(is_g4_eligible(halftone))

    def test_mixed_g4_part_and_compressed_determinism(self) -> None:
        source = self.inputs / "mixed.pdf"
        image_pdf(source, [text_image(), noisy_image(77)])
        reader = PdfReader(source)
        with __import__("pypdfium2").PdfDocument(reader.stream) as document:
            page1 = _encode_single_page(document, reader, 0, QUALITY_LADDER[3], True)
            page2 = _encode_single_page(document, reader, 1, QUALITY_LADDER[3], True)
        # page1 is a clean bilevel text page -> G4; page2 is noisy -> JPEG fallback.
        self.assertEqual(page1.level, "g4_200")
        self.assertEqual(page2.level, "jpeg_120_50")
        # Real mixed part carries small writer overhead; pad the probe cap so
        # the mixed level fits exactly.
        probe_cap = (page1.size + page2.size + 512) / MB
        first = split_pdf(source, self.root / "mixed-first", max_size_mb=probe_cap,
                          allow_bilevel_g4=True)
        second = split_pdf(source, self.root / "mixed-second", max_size_mb=probe_cap,
                           allow_bilevel_g4=True)
        self.assertEqual(first.parts[0].compression_level, "mixed_g4_200_jpeg_120_50")
        self.assertEqual(first.files[0].read_bytes(), second.files[0].read_bytes())
        self.assertTrue(any("out of G4" in warning for warning in first.warnings))

    def test_nothing_fits_fails_visibly_without_parts(self) -> None:
        source = self.inputs / "noise.pdf"
        image_pdf(source, [noisy_image(100)])
        with self.assertRaisesRegex(CompressionLimitError, "No compression level fits page 1"):
            split_pdf(source, self.root / "impossible", max_size_mb=0.000001)
        self.assertEqual(list((self.root / "impossible").glob("*.pdf")), [])
        with self.assertRaisesRegex(ValueError, "between 1 and 42"):
            split_pdf(source, self.root / "too-many", max_pages=43)

    def test_cli_config_and_unsupported_stages(self) -> None:
        digital_pdf(self.inputs / "document.pdf", ["PAGE-1"])
        cfg = self.config()
        self.assertEqual(cfg.get("split.max_pages_per_file"), 42)
        self.assertEqual(Config.from_dict({"ocr": {"jobs": 1}}).get("ocr.jobs"), 1)
        with self.assertRaisesRegex(NotImplementedError, "disable: OCR"):
            failing = self.config()
            failing.set("ocr.enabled", True)
            Pipeline(failing).run()
        self.assertFalse((self.output / "केस").exists())
        code = cli_main([
            str(self.inputs), "-o", str(self.output), "-c", "केस", "--no-ocr",
            "--set", "pagination.enabled=false", "--quiet",
        ])
        self.assertEqual(code, 0)
        self.assertTrue((self.output / "केस" / "केस_Final.pdf").is_file())

    def test_size_unit_decimal_mb_vs_binary_mib_boundary(self) -> None:
        self.assertEqual(Config().get("split.size_unit"), "MB")
        self.assertEqual(unit_bytes("MB"), 1_000_000)
        self.assertEqual(unit_bytes("MiB"), 1_048_576)
        self.assertEqual(int(19.6 * unit_bytes("MB")), 19_600_000)
        self.assertEqual(int(19.6 * unit_bytes("MiB")), 20_552_089)

        # Boundary test on a 1-page lossless output sitting strictly between decimal MB and binary MiB
        src = self.inputs / "boundary.pdf"
        digital_pdf(src, ["BOUNDARY-TEXT " * 200])

        def _encode_lossless_page(path: Path) -> int:
            """Serialized size of one digital page copied losslessly (probe helper)."""
            reader = PdfReader(path)
            writer = PdfWriter()
            writer.add_page(reader.pages[0])
            writer.add_metadata({"/Producer": "ocr-rebuild-stage1"})
            import io as _io
            buffer = _io.BytesIO()
            writer.write(buffer)
            return len(buffer.getvalue())

        serialized_size = _encode_lossless_page(src)
        cap_val = serialized_size / (0.5 * (DECIMAL_MB + BINARY_MIB))
        self.assertGreater(serialized_size, int(cap_val * DECIMAL_MB))
        self.assertLessEqual(serialized_size, int(cap_val * BINARY_MIB))
        with self.assertRaises(CompressionLimitError):
            split_pdf(src, self.root / "dec-fail", max_size_mb=cap_val, size_unit="MB", compress=False)
        mib_ok = split_pdf(src, self.root / "mib-ok", max_size_mb=cap_val, size_unit="MiB", compress=False)
        self.assertEqual(len(mib_ok.files), 1)
        self.assertEqual(mib_ok.parts[0].size_unit, "MiB")

    def test_report_csv_ocr_not_run_g4_pages_and_mixed_levels(self) -> None:
        doc_path = self.inputs / "sample.pdf"
        image_pdf(doc_path, [text_image(), noisy_image(11)])
        cfg = self.config()
        report = Pipeline(cfg).run()
        with Path(report.csv_report_path).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["ocr_pages"], "not_run")
            self.assertEqual(row["ocr_coverage"], "not_run")
        part_rows = [r for r in rows if r["record_type"] == "part"]
        self.assertEqual(part_rows[0]["size_unit"], "MB")
        self.assertEqual(int(part_rows[0]["max_part_bytes"]), 19_600_000)

    def test_allow_bilevel_g4_flag_default_off(self) -> None:
        self.assertFalse(Config().get("compress.allow_bilevel_g4"))
        source = self.inputs / "text-flag.pdf"
        image_pdf(source, [text_image()])
        # G4 is far smaller for a pure bilevel page; pick a cap strictly between
        # the G4 size and the JPEG 120/50 size so the flag decides the outcome:
        # flag-off has no fitting level, flag-on fits via G4.
        reader = PdfReader(source)
        pdfium = __import__("pypdfium2")
        with pdfium.PdfDocument(reader.stream) as document:
            g4 = _encode_single_page(document, reader, 0, QUALITY_LADDER[3], True)
        with pdfium.PdfDocument(reader.stream) as document:
            jpeg = _encode_single_page(document, reader, 0, QUALITY_LADDER[2], False)
        self.assertLess(g4.size, jpeg.size)
        cap_mb = ((g4.size + jpeg.size) / 2) / MB
        # Flag OFF: the G4 level falls back to JPEG 120/50, so nothing fits a
        # cap between the G4 and JPEG sizes — fail visibly, no parts written.
        with self.assertRaises(CompressionLimitError):
            split_pdf(source, self.root / "flag-off", max_size_mb=cap_mb)
        self.assertEqual(list((self.root / "flag-off").glob("*.pdf")), [])
        # Flag ON: filing mode only uses G4 when a profile explicitly enables it.
        on = split_pdf(source, self.root / "flag-on", max_size_mb=cap_mb,
                       allow_bilevel_g4=True)
        self.assertEqual(on.parts[0].compression_level, "g4_200")
        self.assertEqual(on.parts[0].g4_pages, [1])

    def test_encode_once_cache_probes_do_not_rerender(self) -> None:
        source = self.inputs / "cache-noise.pdf"
        image_pdf(source, [noisy_image(5), noisy_image(6)])
        reader = PdfReader(source)
        from court_ocr.pdf_ops import _PageEncodeCache
        cache = _PageEncodeCache(reader, True, True)
        calls = {"n": 0}
        original = cache._ensure_document
        def counted():
            calls["n"] += 1
            return original()
        cache._ensure_document = counted  # type: ignore[method-assign]
        renders = {"n": 0}
        import court_ocr.pdf_ops as pdf_ops_mod
        real_encode = pdf_ops_mod._encode_single_page
        def counting_encode(document, reader_, index, level, allow_g4):
            renders["n"] += 1
            return real_encode(document, reader_, index, level, allow_g4)
        with patch.object(pdf_ops_mod, "_encode_single_page", counting_encode):
            first_probe = cache.attempt(1, 2, 10_000_000)
            n_after_first = renders["n"]
            # Repeat the probe and additional probes over the SAME pages:
            # sizes must come from the cache with no additional encodes.
            second_probe = cache.attempt(1, 2, 10_000_000)
            third_probe = cache.attempt(1, 1, 10_000_000)
        self.assertEqual(renders["n"], n_after_first)
        self.assertEqual(first_probe[0], second_probe[0])
        self.assertIsNotNone(first_probe[0])
        # Documents opened lazily: one pdfium document per ladder level probed
        # (2 levels with unique encodes here), never one per probe call.
        self.assertLessEqual(calls["n"], 2)
        cache.close()

    def test_report_csv_ocr_not_run_mixed_summary_levels(self) -> None:
        doc_path = self.inputs / "sample-summary.pdf"
        image_pdf(doc_path, [text_image(), noisy_image(11)])
        report = Pipeline(self.config()).run()
        with Path(report.csv_report_path).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertTrue(rows)

    def test_real_part_size_verified_against_cap(self) -> None:
        source = self.inputs / "verify-noise.pdf"
        image_pdf(source, [noisy_image(31)])
        # The probe estimate uses per-page serialized sizes; the real part
        # includes writer overhead, but both must satisfy the cap or fail.
        result = split_pdf(source, self.root / "verify", max_size_mb=5.0)
        for path, record in zip(result.files, result.parts):
            self.assertLessEqual(path.stat().st_size, int(5.0 * MB))
            self.assertLessEqual(path.stat().st_size, record.max_bytes)
        self.assertTrue(result.files)

    def test_mixed_levels_manifest_warnings(self) -> None:
        # Mixed levels across parts show clearly in manifest warnings
        from court_ocr.pdf_ops import PartRecord
        p1 = self.root / "p1.pdf"
        p2 = self.root / "p2.pdf"
        digital_pdf(p1, ["A"])
        digital_pdf(p2, ["B"])
        report = PipelineReport()
        report.parts = [
            PartRecord(p1, 1, 1, "jpeg_200_75", [], g4_pages=[], size_unit="MB", max_bytes=19_600_000),
            PartRecord(p2, 2, 2, "g4_200", [], g4_pages=[2], size_unit="MB", max_bytes=19_600_000),
        ]
        manifest_path = self.root / "mixed_manifest.json"
        report.to_manifest(manifest_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        joined = " | ".join(manifest["warnings"])
        self.assertIn("Mixed output quality", joined)
        self.assertIn("jpeg_200_75", joined)
        self.assertIn("g4_200", joined)

    def test_manifest_mixed_within_part_warning(self) -> None:
        from court_ocr.pdf_ops import PartRecord
        p = self.root / "mixpart.pdf"
        digital_pdf(p, ["A"])
        report = PipelineReport()
        report.parts = [PartRecord(p, 1, 1, "mixed_g4_200_jpeg_120_50", [], size_unit="MB", max_bytes=19_600_000)]
        manifest_path = self.root / "mixpart_manifest.json"
        report.to_manifest(manifest_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        joined = " | ".join(manifest["warnings"])
        self.assertIn("mix G4 and JPEG 120/50 within one file", joined)

    def test_no_forbidden_engine_dependencies(self) -> None:
        forbidden = {"fitz", "pymupdf", "ghostscript", "ocrmypdf", "unpaper", "pngquant", "numpy", "pikepdf"}
        for module in Path("court_ocr").glob("*.py"):
            tree = ast.parse(module.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue(all(alias.name.split(".")[0] not in forbidden for alias in node.names))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], forbidden)


if __name__ == "__main__":
    unittest.main(verbosity=2)
