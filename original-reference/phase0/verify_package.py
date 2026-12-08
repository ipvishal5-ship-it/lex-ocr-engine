#!/usr/bin/env python3
"""Verify a court filing package (the PDF parts produced by the engine).

Checks:
  1. every part opens and is not encrypted
  2. every part is within the size limit (and page limit if given)
  3. total pages equal source pages plus extra (index) pages
  4. text-layer coverage per part meets a minimum ratio
  5. optional engine report contains no 'placeholder' warning
Also prints the SHA-256 of every part.

Usage:
  python verify_package.py --parts out/*.pdf --sources in_dir_or_files \
      --max-size-mb 19.6 --extra-pages 2 --report out/report.csv

Exit code 0 = all checks passed, 1 = at least one FAIL, 2 = bad usage.
Needs: pip install pypdf
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    print("pypdf is required: pip install pypdf", file=sys.stderr)
    sys.exit(2)

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
MB = 1024 * 1024


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def expand(items: list[str]) -> list[Path]:
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            out.extend(sorted(x for x in p.iterdir() if x.is_file()))
        else:
            out.append(p)
    return out


def count_source_pages(files: list[Path]) -> tuple[int, list[str]]:
    total, notes = 0, []
    for f in files:
        ext = f.suffix.lower()
        if ext == ".pdf":
            try:
                r = PdfReader(str(f))
                if r.is_encrypted:
                    notes.append(f"{f.name}: encrypted source (engine skips it)")
                    continue
                total += len(r.pages)
            except Exception as e:  # noqa: BLE001
                notes.append(f"{f.name}: unreadable source ({type(e).__name__})")
        elif ext in IMAGE_EXT:
            total += 1
    return total, notes


def text_ratio(reader: PdfReader, min_chars: int) -> tuple[float, list[int]]:
    """Share of pages that have at least min_chars of extractable text."""
    n = len(reader.pages)
    if n == 0:
        return 0.0, []
    empty = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001
            text = ""
        if len(text) < min_chars:
            empty.append(i)
    return (n - len(empty)) / n, empty


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", nargs="+", required=True, help="output PDF parts (files or a folder)")
    ap.add_argument("--sources", nargs="*", default=[], help="source files or folder (enables page-count check)")
    ap.add_argument("--max-size-mb", type=float, default=0, help="size limit per part in MB (0 = skip)")
    ap.add_argument("--max-pages", type=int, default=0, help="page limit per part (0 = skip)")
    ap.add_argument("--extra-pages", type=int, default=0, help="pages added by the engine (cover or index)")
    ap.add_argument("--min-text-ratio", type=float, default=0.95, help="minimum share of pages with a text layer")
    ap.add_argument("--min-chars", type=int, default=20, help="characters that count as a text layer on a page")
    ap.add_argument("--report", help="engine report file to scan for placeholder-seal warnings")
    ap.add_argument("--json", dest="json_out", help="write results to this JSON file")
    args = ap.parse_args()

    parts = [p for p in expand(args.parts) if p.suffix.lower() == ".pdf"]
    if not parts:
        print("No PDF parts found.", file=sys.stderr)
        return 2

    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "status": "PASS" if ok else "FAIL", "detail": detail})

    total_pages = 0
    part_info = []
    for p in parts:
        size_bytes = p.stat().st_size
        info = {"part": p.name, "size_mb": round(size_bytes / MB, 3), "sha256": sha256(p)}
        try:
            r = PdfReader(str(p))
            if r.is_encrypted:
                add(f"opens: {p.name}", False, "part is encrypted")
                part_info.append(info)
                continue
            n = len(r.pages)
            info["pages"] = n
            total_pages += n
            add(f"opens: {p.name}", True, f"{n} pages")
            if args.max_size_mb:
                # compare exact bytes, not the rounded display value
                add(f"size: {p.name}", size_bytes <= args.max_size_mb * MB,
                    f"{info['size_mb']} MB (limit {args.max_size_mb})")
            if args.max_pages:
                add(f"pages: {p.name}", n <= args.max_pages, f"{n} pages (limit {args.max_pages})")
            ratio, empty = text_ratio(r, args.min_chars)
            shown = ", ".join(map(str, empty[:10])) + (" ..." if len(empty) > 10 else "")
            add(f"text layer: {p.name}", ratio >= args.min_text_ratio,
                f"{ratio:.0%} of pages" + (f"; no text on pages {shown}" if empty else ""))
        except Exception as e:  # noqa: BLE001
            add(f"opens: {p.name}", False, f"{type(e).__name__}: {e}")
        part_info.append(info)

    if args.sources:
        src_files = expand(args.sources)
        src_total, notes = count_source_pages(src_files)
        expected = src_total + args.extra_pages
        detail = f"parts {total_pages} vs sources {src_total} + extra {args.extra_pages} = {expected}"
        if notes:
            detail += "; " + "; ".join(notes)
        add("total pages", total_pages == expected, detail)

    if args.report:
        rp = Path(args.report)
        if rp.exists():
            text = rp.read_text(encoding="utf-8", errors="ignore").lower()
            add("seal", "placeholder" not in text, "no placeholder-seal warning" if "placeholder" not in text
                else "report mentions a placeholder seal")
        else:
            add("seal", False, f"report not found: {rp}")

    width = max(len(r["check"]) for r in results)
    for r in results:
        print(f"{r['status']:<5} {r['check']:<{width}}  {r['detail']}")
    print()
    for i in part_info:
        print(f"sha256 {i['sha256']}  {i['part']}  ({i['size_mb']} MB)")

    failed = [r for r in results if r["status"] == "FAIL"]
    print(f"\n{'ALL CHECKS PASSED' if not failed else str(len(failed)) + ' CHECK(S) FAILED'}")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps({"results": results, "parts": part_info}, indent=2), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
