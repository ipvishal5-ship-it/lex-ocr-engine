"""Run the phone-photo scanner over a folder of real photos and write a report for tuning it.

    python photo_report.py PHOTO_FOLDER REPORT_FOLDER [--overlays] [--hide-names]

report.csv has one row per photo, numbers only: whether the page was found, how long it took, how sure it
was (side support, contrast), why a page was missed, and the retake hints. With --hide-names the file name
column is left empty, so the CSV holds no names and no picture content and can be shared for tuning.
--overlays also saves a small copy of each photo with the page found drawn on it, for your own review:
those show the paper, so never commit or share them. The report folder must be new, outside the photo
folder and outside any git checkout (this repository is public). Photos are only read, never changed.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

import photo_scan as ps

EXTENSIONS = {".jpg", ".jpeg", ".png"}
FIELDS = ["no", "file", "width", "height", "found", "seconds", "reason", "found_by", "side_support",
          "mean_support", "contrast", "lines_strong", "lines_faint", "quads_strong", "quads_faint", "shaped_quads",
          "cut_text", "miss_side_support", "miss_mean_support", "miss_contrast", "out_aspect", "blurry", "glare",
          "dark", "sharpness", "corners"]


def _in_git_checkout(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in (path, *path.parents))


def _overlay(photo: Image.Image, corners, destination: Path) -> None:
    small = photo.copy()
    small.thumbnail((1000, 1000))
    draw = ImageDraw.Draw(small)
    w, h = small.size
    if corners:
        draw.polygon([(x * (w - 1), y * (h - 1)) for x, y in corners], outline=(0, 220, 0), width=4)
    else:
        draw.rectangle((0, 0, w - 1, h - 1), outline=(230, 0, 0), width=8)    # not sure: whole photo kept
    small.save(destination, quality=85)


def report(folder: Path, out: Path, overlays: bool = False, hide_names: bool = False) -> list[dict]:
    folder, out = folder.resolve(), out.resolve()
    if not folder.is_dir():
        raise ValueError(f"Not a folder: {folder}")
    if out.exists():
        raise FileExistsError(f"Refusing to reuse {out}: give a new report folder")
    if out == folder or folder in out.parents:
        raise ValueError("The report folder must be outside the photo folder")
    if _in_git_checkout(out):
        raise ValueError("The report folder must be outside any git checkout: this repository is public")
    photos = [p for p in sorted(folder.iterdir(), key=lambda p: p.name.lower()) if p.suffix.lower() in EXTENSIONS]
    if not photos:
        raise ValueError(f"No .jpg, .jpeg or .png photos in {folder}")
    out.mkdir(parents=True)
    rows = []
    for number, path in enumerate(photos, 1):
        row = dict.fromkeys(FIELDS, "")
        row.update(no=number, file="" if hide_names else path.name)
        try:
            with Image.open(path) as src:
                photo = ImageOps.exif_transpose(src).convert("RGB")
        except Exception:
            row.update(reason="unreadable")
            rows.append(row)
            continue
        why: dict = {}
        started = time.perf_counter()
        corners = ps.find_page(photo, why)
        seconds = time.perf_counter() - started
        flat = ps.flatten(photo, corners or ps.WHOLE)
        checks = ps.photo_checks(flat)
        row.update({k: ("" if v is None else v) for k, v in why.items() if k in FIELDS})
        row.update(width=photo.width, height=photo.height, found=corners is not None, seconds=round(seconds, 3),
                   out_aspect=round(flat.width / flat.height, 3), blurry=checks["blurry"], glare=checks["glare"],
                   dark=checks["dark"], sharpness="" if checks["sharpness"] is None else checks["sharpness"],
                   corners=";".join(f"{x},{y}" for x, y in corners) if corners else "")
        if overlays:
            _overlay(photo, corners, out / f"{number:03d}_overlay.jpg")
        rows.append(row)
        print(f"{number}/{len(photos)} {row['file'] or f'photo {number}'}: "
              + (f"found ({seconds:.2f}s)" if corners else f"whole photo kept: {row['reason']}"))
    with open(out / "report.csv", "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def summary(rows: list[dict]) -> str:
    read = [r for r in rows if r["reason"] != "unreadable"]
    found = [r for r in read if r["found"]]
    lines = [f"{len(rows)} photos, {len(rows) - len(read)} unreadable, page found in {len(found)} of {len(read)}"]
    if read:
        times = [r["seconds"] for r in read]
        lines.append(f"find_page: median {statistics.median(times):.2f}s, slowest {max(times):.2f}s")
        for flag in ("blurry", "glare", "dark"):
            lines.append(f"{flag}: {sum(bool(r[flag]) for r in read)}")
    misses: dict[str, int] = {}
    for r in read:
        if not r["found"]:
            misses[r["reason"]] = misses.get(r["reason"], 0) + 1
    lines += [f"missed, {reason}: {count}" for reason, count in sorted(misses.items())]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("photos", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--overlays", action="store_true", help="also save a small marked copy of each photo")
    parser.add_argument("--hide-names", action="store_true", help="leave file names out of report.csv")
    args = parser.parse_args(argv)
    try:
        rows = report(args.photos, args.report, args.overlays, args.hide_names)
    except (ValueError, FileExistsError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(summary(rows))
    print(f"report: {args.report.resolve() / 'report.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
