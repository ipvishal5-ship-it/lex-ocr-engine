"""Exercise the preview runner as a separate process, as LawDesk would."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from lawdesk_ocr_runner import effective_workers, write_json


def check_worker_limits_and_json_retry(root: Path) -> None:
    cpu_max = root / "cpu.max"
    cpu_max.write_text("200000 100000", encoding="ascii")
    with patch("lawdesk_ocr_runner.os.process_cpu_count", return_value=8, create=True):
        assert effective_workers(6, root) == 2
        cpu_max.write_text("max 100000", encoding="ascii")
        assert effective_workers(12, root) == 6
        cpu_max.unlink()
        controller = root / "cpu,cpuacct"
        controller.mkdir()
        (controller / "cpu.cfs_quota_us").write_text("100000", encoding="ascii")
        (controller / "cpu.cfs_period_us").write_text("100000", encoding="ascii")
        assert effective_workers(6, root) == 1

    replace = Path.replace
    sharing_violation = PermissionError("destination busy")
    sharing_violation.winerror = 32
    destination = root / "update.json"
    destination.write_text('{"percent": 20}', encoding="utf-8")

    def replace_after_lock(source, target):
        if retry.call_count == 1:
            raise sharing_violation
        return replace(source, target)

    with patch.object(Path, "replace", autospec=True, side_effect=replace_after_lock) as retry:
        write_json(destination, {"percent": 30})
        assert retry.call_count == 2
    assert json.loads(destination.read_text()) == {"percent": 30}


def main() -> None:
    with TemporaryDirectory() as folder:
        root = Path(folder)
        check_worker_limits_and_json_retry(root)
        for name in ("in", "out", "work"):
            (root / name).mkdir()
        source = root / "in" / "scan.pdf"
        with Image.new("RGB", (1100, 800), "white") as image:
            font = ImageFont.truetype("arial.ttf", 60)
            ImageDraw.Draw(image).text((100, 200), "COURT RECORD PREVIEW", fill="black", font=font)
            image.save(source, resolution=150)
        original = source.read_bytes()
        spec = {
            "mode": "ocr_preview", "languages": ["eng"],
            "in_dir": str(source.parent), "out_dir": str(root / "out"),
            "work_dir": str(root / "work"), "result_file": str(root / "result.json"),
            "progress_file": str(root / "progress.json"),
        }
        job = root / "job.json"
        runner = Path(__file__).with_name("lawdesk_ocr_runner.py")

        def run(**overrides):
            job.write_text(json.dumps(spec | overrides), encoding="utf-8")
            return subprocess.run([sys.executable, "-B", str(runner), "--job-json", str(job)],
                                  capture_output=True, text=True, timeout=60)

        assert "filing index" in run(index_enabled=True).stderr
        source.write_bytes(original + b"\n/ByteRange [0 1 2 3]\n")
        assert "Signed PDFs" in run().stderr
        assert not (root / "result.json").exists() and not list((root / "out").iterdir())

        source.write_bytes(original)
        completed = run()
        assert completed.returncode == 0, completed.stderr
        result = json.loads((root / "result.json").read_text())
        progress = json.loads((root / "progress.json").read_text())
        assert result["ok"] and result["mode"] == "ocr_preview"
        output, = result["outputs"]
        assert "COURT RECORD PREVIEW" in PdfReader(output).pages[0].extract_text()
        assert progress["stage"] == "verifying" and progress["percent"] == 98
        assert source.read_bytes() == original
        assert run().returncode == 1
    print("PASS: OCR preview subprocess, searchable PDF, progress/result JSON and rejected inputs")


if __name__ == "__main__":
    windows_tesseract = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if windows_tesseract.is_file():
        os.environ.setdefault("OCR_TESSERACT", str(windows_tesseract))
    main()
