#!/usr/bin/env python3
"""Phase 0 Task 9: Audit Python and system dependency licences, flagging AGPL/GPL."""
from __future__ import annotations

import importlib.metadata as meta
import json
import sys
from pathlib import Path

SYSTEM_DEPS = [
    {"name": "tesseract-ocr", "licence": "Apache-2.0", "scope": "Runtime OCR binary", "flag": "OK"},
    {"name": "tesseract-ocr-eng / hin / mar", "licence": "Apache-2.0", "scope": "OCR traineddata packs", "flag": "OK"},
    {"name": "ghostscript", "licence": "AGPL-3.0", "scope": "Optional legacy compression (compress.engine=levels)", "flag": "FLAG_AGPL"},
    {"name": "qpdf", "licence": "Apache-2.0", "scope": "PDF structure & signature preflight", "flag": "OK"},
]

KNOWN_LICENCE_FLAGS = {
    "pymupdf": ("AGPL-3.0 (or commercial licence)", "FLAG_AGPL"),
    "pymupdf4llm": ("AGPL-3.0", "FLAG_AGPL"),
    "fitz": ("AGPL-3.0", "FLAG_AGPL"),
}


def classify_licence(name: str, raw_lic: str) -> tuple[str, str]:
    low_name = name.lower()
    if low_name in KNOWN_LICENCE_FLAGS:
        return KNOWN_LICENCE_FLAGS[low_name]
    low = (raw_lic or "").lower()
    if "agpl" in low:
        return raw_lic, "FLAG_AGPL"
    if "gpl" in low and "lgpl" not in low:
        return raw_lic, "FLAG_GPL"
    if "lgpl" in low:
        return raw_lic, "NOTE_LGPL"
    return raw_lic or "UNKNOWN", "OK"


def main() -> int:
    rows = []
    for dist in sorted(meta.distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        version = dist.version
        lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        if not lic or lic == "UNKNOWN":
            classifiers = dist.metadata.get_all("Classifier") or []
            lic_cls = [c.split(" :: ")[-1] for c in classifiers if c.startswith("License ::")]
            lic = "; ".join(lic_cls) if lic_cls else "UNKNOWN"
        lic_clean, flag = classify_licence(name, lic.splitlines()[0][:80])
        rows.append({"type": "python", "name": name, "version": version, "licence": lic_clean, "flag": flag})

    for s in SYSTEM_DEPS:
        rows.append({"type": "system", "name": s["name"], "version": "apt", "licence": s["licence"], "flag": s["flag"]})

    flagged = [r for r in rows if r["flag"].startswith("FLAG_")]
    out = Path(__file__).resolve().parent / "evidence" / "licences.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"dependencies": rows, "flagged_count": len(flagged)}, indent=2), encoding="utf-8")

    print(f"{'TYPE':<7} {'NAME':<28} {'VERSION':<12} {'FLAG':<11} LICENCE")
    print("-" * 85)
    for r in rows:
        print(f"{r['type']:<7} {r['name']:<28} {r['version']:<12} {r['flag']:<11} {r['licence']}")
    print(f"\nFlagged AGPL/GPL dependencies: {len(flagged)}")
    for r in flagged:
        print(f"  ! {r['name']} ({r['type']}): {r['licence']} [{r['flag']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
