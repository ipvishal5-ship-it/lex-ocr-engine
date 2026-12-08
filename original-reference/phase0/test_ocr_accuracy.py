#!/usr/bin/env python3
"""Phase 0 Task 6: Measure OCR character error rate (CER) for eng, hin, mar and test missing language pack."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from difflib import SequenceMatcher
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ACC_DIR = BASE_DIR / "samples" / "ocr_accuracy"
LOCAL_TESSDATA = BASE_DIR / "tessdata"
REPO_ROOT = BASE_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from court_ocr.config import Config  # noqa: E402
from court_ocr.toolcheck import diagnose, languages as tesseract_languages  # noqa: E402


def cer(gt: str, hyp: str) -> float:
    gt_n = " ".join(gt.split())
    hyp_n = " ".join(hyp.split())
    if not gt_n:
        return 0.0 if not hyp_n else 1.0
    return round(1.0 - SequenceMatcher(None, gt_n, hyp_n).ratio(), 4)


def run_tesseract_img(tess_exe: str, img: Path, lang: str, tessdata_dir: Path | None = None) -> tuple[int, str, str]:
    cmd = [tess_exe, str(img), "stdout", "-l", lang, "--psm", "6"]
    env = os.environ.copy()
    if tessdata_dir and tessdata_dir.is_dir():
        cmd.extend(["--tessdata-dir", str(tessdata_dir)])
        env["TESSDATA_PREFIX"] = str(tessdata_dir)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def main() -> int:
    cfg = Config({})
    diag = diagnose(cfg)
    tess_info = diag["tesseract"]
    tess_exe = tess_info.path or "tesseract"

    use_local = LOCAL_TESSDATA.is_dir() and all((LOCAL_TESSDATA / f"{l}.traineddata").is_file() for l in ("eng", "hin", "mar"))
    tessdata_dir = LOCAL_TESSDATA if use_local else None
    if tessdata_dir:
        proc = subprocess.run([tess_exe, "--list-langs", "--tessdata-dir", str(tessdata_dir)], capture_output=True, text=True)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        installed = {ln for ln in lines if " " not in ln and len(ln) <= 8}
    else:
        installed = set(tesseract_languages(tess_info))

    results = {}
    for lang in ("eng", "hin", "mar"):
        ldir = ACC_DIR / lang
        imgs = sorted(ldir.glob("page_*.png"))
        if lang not in installed:
            rc, out, err = run_tesseract_img(tess_exe, imgs[0], lang, tessdata_dir)
            results[lang] = {
                "status": "BLOCKED_MISSING_LANG_PACK",
                "installed": False,
                "pages_tested": 0,
                "mean_cer": None,
                "missing_pack_returncode": rc,
                "missing_pack_stderr": err.strip().splitlines()[:4],
            }
            continue

        cers = []
        for img in imgs:
            gt = img.with_suffix(".txt").read_text(encoding="utf-8")
            rc, out, err = run_tesseract_img(tess_exe, img, lang, tessdata_dir)
            cers.append(cer(gt, out))
        results[lang] = {
            "status": "PASS",
            "installed": True,
            "tessdata_source": str(tessdata_dir) if tessdata_dir else "system",
            "pages_tested": len(imgs),
            "mean_cer": round(sum(cers) / len(cers), 4),
            "min_cer": min(cers),
            "max_cer": max(cers),
        }

    # Probe missing language pack behaviour directly
    rc_xyz, _, err_xyz = run_tesseract_img(tess_exe, (ACC_DIR / "eng" / "page_01.png"), "xyz_missing", tessdata_dir)
    payload = {
        "tesseract_exe": tess_exe,
        "installed_languages": sorted(installed),
        "languages": results,
        "missing_pack_probe": {"lang": "xyz_missing", "returncode": rc_xyz, "stderr": err_xyz.strip().splitlines()[:3]},
    }
    ev = BASE_DIR / "evidence" / "ocr_accuracy.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0 if all(v["status"] == "PASS" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
