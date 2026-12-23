"""Run experimental operations independently; not for production use."""
import argparse
from pathlib import Path
from ocr_prototype import MAX_OCR_WORKERS, convert
from pdf_workflow import compact, compress, cover, merge, paginate, split, stamp
from photo_scan import photos_to_pdf

parser = argparse.ArgumentParser(description=__doc__)
commands = parser.add_subparsers(dest="command", required=True)
p = commands.add_parser("merge")
p.add_argument("output", type=Path)
p.add_argument("inputs", nargs="+", type=Path)
p = commands.add_parser("photos", help="Phone photos -> one PDF, one cleaned A4 page per photo, in the order given")
p.add_argument("output", type=Path)
p.add_argument("inputs", nargs="+", type=Path)
p = commands.add_parser("split")
p.add_argument("source", type=Path)
p.add_argument("output_dir", type=Path)
p.add_argument("--pages", type=int, required=True)
for name in ("compact", "compress", "paginate", "cover", "stamp", "ocr"):
    p = commands.add_parser(name)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    if name == "paginate":
        p.add_argument("--start", type=int, default=1)
    elif name == "cover":
        p.add_argument("--title", required=True)
    elif name == "stamp":
        p.add_argument("--image", type=Path, required=True)
        p.add_argument("--pages", type=int, nargs="+", required=True)
    elif name == "ocr":
        p.add_argument("--tesseract", default="tesseract")
        p.add_argument("--language", default="eng")
        p.add_argument("--dpi", type=int, default=300)
        p.add_argument("--tessdata", type=Path)
        p.add_argument("--workers", type=int, choices=range(1, MAX_OCR_WORKERS + 1), default=1)
        p.add_argument("--page-timeout", type=int, default=600, help="Maximum seconds per scanned page")

args = parser.parse_args()
if args.command == "merge":
    print(merge(args.inputs, args.output))
elif args.command == "photos":
    for r in photos_to_pdf(args.inputs, args.output):
        hints = [name for name in ("blurry", "glare", "dark") if r["checks"][name]]
        print(f"page {r['page']}: {r['photo']}: " + ("page edges found" if r["found"] else "edges not sure, whole photo kept")
              + (f"; retake? {', '.join(hints)}" if hints else ""))
    print(args.output)
elif args.command == "split":
    for path in split(args.source, args.output_dir, args.pages):
        print(path)
elif args.command == "compress":
    print(compress(args.source, args.output))
elif args.command == "compact":
    print(compact(args.source, args.output))
elif args.command == "paginate":
    print(paginate(args.source, args.output, args.start))
elif args.command == "cover":
    print(cover(args.source, args.output, args.title))
elif args.command == "stamp":
    print(stamp(args.source, args.output, args.image, args.pages))
elif args.command == "ocr":
    convert(args.source, args.output, args.tesseract, args.language, args.dpi, args.tessdata,
            workers=args.workers, page_timeout=args.page_timeout)
    print(args.output)
