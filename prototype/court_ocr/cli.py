from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT, Config
from .pipeline import STEP_ORDER, Pipeline
from .util import MB


def _coerce(text: str) -> object:
    low = text.strip().lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    for cast in (int, float):
        try:
            return cast(text)
        except ValueError:
            continue
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="court_ocr", description="Offline Stage 1 court PDF preparation")
    parser.add_argument("input", nargs="?", help="folder holding the case documents")
    parser.add_argument("-o", "--output", help="folder for finished files")
    parser.add_argument("-c", "--case", default="", help="case name used in filenames")
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config.json"))
    parser.add_argument("--steps", help="comma separated subset of: " + ", ".join(STEP_ORDER))
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--no-compress", action="store_true")
    parser.add_argument("--no-split", action="store_true")
    parser.add_argument("--no-stamp", action="store_true")
    parser.add_argument("--cover", action="store_true")
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--max-mb", type=float)
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--dpi", type=int)
    parser.add_argument("--quality", choices=("archival", "high", "balanced", "small"))
    parser.add_argument("--stamp-image")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--make-seal", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--version", action="version", version=f"court_ocr {__version__}")
    return parser


def _doctor() -> int:
    import PIL
    import pypdf
    import pypdfium2

    print(f"court_ocr {__version__}   project: {PROJECT_ROOT}")
    print(f"  [OK ] pypdf       {pypdf.__version__}")
    print(f"  [OK ] Pillow      {PIL.__version__}")
    print("  [OK ] pypdfium2   installed")
    print("  [NA ] OCR         not implemented in Stage 1")
    print("READY: Stage 1 merge, compression, split, and report are local and offline.")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = build_parser().parse_args(argv)
    cfg = Config.load(args.config)
    for override in args.set:
        if "=" not in override:
            print(f"ignoring malformed --set value: {override}")
            continue
        key, _, value = override.partition("=")
        cfg.set(key.strip(), _coerce(value))
    if args.input:
        cfg.set("paths.input", args.input)
    if args.output:
        cfg.set("paths.output", args.output)
    if args.case:
        cfg.set("case.name", args.case)
    if args.no_ocr:
        cfg.set("ocr.enabled", False)
    if args.no_compress:
        cfg.set("compress.enabled", False)
    if args.no_split:
        cfg.set("split.enabled", False)
    if args.no_stamp:
        cfg.set("stamp.enabled", False)
    if args.cover:
        cfg.set("cover_page.enabled", True)
    if args.max_pages:
        cfg.set("split.max_pages_per_file", args.max_pages)
    if args.max_mb:
        cfg.set("split.max_size_mb", args.max_mb)
        cfg.set("compress.target_size_mb", args.max_mb)
    if args.jobs is not None:
        cfg.set("ocr.jobs", args.jobs)
    if args.dpi:
        cfg.set("ocr.oversample_dpi", args.dpi)
    if args.quality:
        cfg.set("quality.preset", args.quality)
    if args.stamp_image:
        cfg.set("stamp.image", args.stamp_image)
    if args.quiet:
        cfg.set("runtime.verbose", False)
    if args.doctor:
        return _doctor()
    if args.make_seal:
        print("FAILED: seal generation is not implemented in Stage 1", file=sys.stderr)
        return 2
    if not args.input:
        build_parser().print_help()
        return 2
    steps = [step.strip() for step in args.steps.split(",")] if args.steps else None
    progress = None if args.quiet else lambda message: print(f"   {message}", flush=True)
    try:
        report = Pipeline(cfg, progress=progress).run(
            input_dir=args.input,
            output_dir=args.output,
            case_name=args.case,
            steps=steps,
        )
    except Exception as error:
        print(f"\nFAILED: {error}", file=sys.stderr)
        return 2
    print(f"case      : {report.case}")
    print(f"total time: {report.elapsed:.1f} s")
    for result in report.steps:
        status, detail = report.row(result)
        print(f"  {result.step:<10} {status}")
        if detail:
            print(f"             {detail}")
    for output in report.outputs:
        print(f"  -> {output} ({output.stat().st_size / MB:.2f} MB)")
    for warning in report.warnings:
        print(f"  ! {warning}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
