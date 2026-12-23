"""Phone-photo scanner on synthetic photos: a made-up page, tilted by a pinhole camera onto a desk.

Run: python -m pytest -q test_photo_scan.py   (no real papers anywhere: this repo is public)
"""
import csv
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pypdf import PdfReader

import photo_report
import photo_scan as ps

A4 = 1 / math.sqrt(2)


def page(w=1240, h=1754, dark_block=False):
    """An A4 page at 150 dpi: heading, 36 lines of text, a ruled table, a blue stamp."""
    im = Image.new("RGB", (w, h), (246, 244, 238))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default(size=24)
    except TypeError:
        font = ImageFont.load_default()
    d.text((110, 90), "BEFORE THE DEBTS RECOVERY TRIBUNAL - SECURITISATION APPLICATION", fill=(20, 20, 24), font=font)
    for i in range(36):
        d.text((110, 160 + i * 34), f"{i + 1}. The applicant states that the notice dated 01.02.2025 was served as below {i}",
               fill=(28, 28, 34), font=font)
    d.rectangle((110, 1430, w - 110, 1600), outline=(15, 15, 15), width=3)
    d.line((110, 1515, w - 110, 1515), fill=(15, 15, 15), width=2)
    d.ellipse((w - 330, 1620, w - 150, 1720), outline=(40, 60, 170), width=6)
    if dark_block:
        d.rectangle((140, 200, 460, 600), fill=(55, 50, 48))
    return im


def camera(pw, ph, size=(2000, 1500), rx=16.0, ry=-9.0, rz=6.0, fill=0.62, f_mul=1.05):
    """Where the page corners land in a photo taken by a pinhole camera (TL, TR, BR, BL, pixels)."""
    W, H = size
    f = f_mul * max(W, H)
    a, b, c = (math.radians(x) for x in (rx, ry, rz))
    R = (np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
         @ np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
         @ np.array([[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]]))
    pts3 = np.array([[-pw / 2, -ph / 2, 0], [pw / 2, -ph / 2, 0], [pw / 2, ph / 2, 0], [-pw / 2, ph / 2, 0]]) @ R.T
    dist = f * ph / (fill * H)          # page height fills about `fill` of the frame
    pts3[:, 2] += dist
    return np.stack([f * pts3[:, 0] / pts3[:, 2] + W / 2, f * pts3[:, 1] / pts3[:, 2] + H / 2], axis=1)


def background(kind, size, seed=1):
    W, H = size
    rng = np.random.default_rng(seed)
    if kind == "wood":
        y = np.arange(H)[:, None]
        grain = 18 * np.sin(y / 9.0 + 3 * np.sin(np.arange(W)[None, :] / 140.0))
        base = np.stack([142 + grain, 96 + grain * 0.7, 60 + grain * 0.4], axis=-1)
    elif kind == "cloth":
        base = np.full((H, W, 3), (42, 46, 62), dtype=float)
    else:  # white bedsheet: almost as bright as the paper
        base = np.full((H, W, 3), (222, 222, 226), dtype=float)
    base += rng.normal(0, 6, (H, W, 1))
    return Image.fromarray(base.clip(0, 255).astype(np.uint8))


def photo(kind="wood", size=(2000, 1500), shade=True, seed=1, src=None, **cam):
    src = src or page()
    corners = camera(*src.size, size=size, **cam)
    coeffs = ps._coeffs(corners, [(0, 0), (src.width, 0), (src.width, src.height), (0, src.height)])
    warped = src.transform(size, Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    mask = Image.new("L", src.size, 255).transform(size, Image.PERSPECTIVE, coeffs, Image.BILINEAR, fillcolor=0)
    out = background(kind, size, seed)
    out.paste(warped, (0, 0), mask)
    a = np.asarray(out, dtype=float)
    if shade:   # light falls off to one side, plus a soft phone shadow
        W, H = size
        xx, yy = np.meshgrid(np.linspace(0, 1, W), np.linspace(0, 1, H))
        light = 1.05 - 0.35 * xx
        light -= 0.25 * np.exp(-(((xx - 0.55) / 0.18) ** 2 + ((yy - 0.75) / 0.12) ** 2))
        a *= light[..., None]
    a += np.random.default_rng(seed).normal(0, 3, a.shape)
    img = Image.fromarray(a.clip(0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))
    W, H = size
    return img, [(x / (W - 1), y / (H - 1)) for x, y in corners]


def error(found, truth):
    return max(abs(a - b) for p, q in zip(found, truth) for a, b in zip(p, q))


@pytest.mark.parametrize("kind", ["wood", "cloth", "sheet"])
def test_finds_the_page_on_any_desk(kind):
    img, truth = photo(kind)
    found = ps.find_page(img)
    assert found is not None, kind
    assert error(found, truth) < 0.015, (kind, found, truth)


def test_finds_a_page_lying_sideways_and_upside_down():
    for rz in (88.0, 176.0):
        img, truth = photo("wood", rz=rz, fill=0.75)
        found = ps.find_page(img)
        assert found is not None and error(found, ps.order_corners(truth).tolist()) < 0.015, rz


def test_page_filling_the_frame_is_never_cut():
    """No desk in sight: the ruled table must not be mistaken for the page."""
    crop = page().crop((60, 60, 1180, 1694)).resize((1125, 1500))
    assert ps.find_page(crop) is None


def test_page_partly_out_of_frame_is_left_whole():
    img, _ = photo("wood", fill=1.2)
    assert ps.find_page(img) is None


def test_flatten_restores_the_a4_shape():
    img, _ = photo("cloth", rx=28.0, ry=-14.0, rz=4.0, fill=0.7)
    found = ps.find_page(img)
    flat = ps.flatten(img, found)
    assert abs(flat.width / flat.height - A4) / A4 < 0.04, flat.size


def test_flatten_whole_photo_is_identity():
    img = page()
    assert ps.flatten(img, ps.WHOLE).size == img.size


def test_even_light_whitens_shadows_but_keeps_printed_blocks():
    src = page(dark_block=True)
    a = np.asarray(src, dtype=float)
    xx = np.linspace(0, 1, src.width)[None, :, None]
    shaded = Image.fromarray((a * (1.0 - 0.45 * xx)).clip(0, 255).astype(np.uint8))   # right side 45 % darker
    out = np.asarray(ps.even_light(shaded).convert("L"), dtype=float)
    margin_left, margin_right = out[1650:1740, 30:90], out[1650:1740, src.width - 90:src.width - 30]
    assert margin_left.mean() > 240 and margin_right.mean() > 240          # paper is white on both sides
    assert out[250:550, 180:420].mean() < 150                               # the printed photo is not washed out
    assert out[160:190, 110:900].min() < 80                                 # text stays dark


def test_even_light_keeps_colour_only_when_there_is_some():
    assert ps.even_light(page()).mode == "RGB"                             # blue stamp
    plain = page().convert("L").convert("RGB")
    assert ps.even_light(plain).mode == "L"


def test_checks_flag_blur_dark_and_glare():
    sharp = page()
    assert ps.photo_checks(sharp) == {**ps.photo_checks(sharp), "blurry": False, "dark": False, "glare": False}
    assert ps.photo_checks(sharp.filter(ImageFilter.GaussianBlur(3)))["blurry"]
    dim = Image.fromarray((np.asarray(sharp, dtype=float) * 0.3).astype(np.uint8))
    assert ps.photo_checks(dim)["dark"]
    grey = Image.fromarray((np.asarray(sharp, dtype=float) * 0.8).astype(np.uint8))
    ImageDraw.Draw(grey).ellipse((400, 500, 800, 800), fill=(255, 255, 255))
    assert ps.photo_checks(grey)["glare"]


def test_scan_end_to_end():
    img, truth = photo("wood")
    out, info = ps.scan(img)
    assert info["found"] and not info["manual"] and error(info["corners"], truth) < 0.015
    assert abs(out.width / out.height - A4) / A4 < 0.05
    assert info["checks"]["blurry"] is False

    manual = [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)]
    _, info = ps.scan(img, manual)
    assert info["manual"] and info["corners"] == [list(c) for c in manual] and info["auto"] is not None

    out, info = ps.scan(page())        # already a clean page: kept whole
    assert not info["found"] and info["corners"] == [list(c) for c in ps.WHOLE] and out.size == (1240, 1754)


def test_corner_order():
    pts = [(9, 1), (1, 9), (1, 1), (9, 9)]
    assert ps.order_corners(pts).tolist() == [[1, 1], [9, 1], [9, 9], [1, 9]]


def test_random_photos_never_cut_the_page():
    """Six random shots (tilt, turn, distance, desk): the page is found and never cut into."""
    rng = np.random.default_rng(11)
    found = 0
    for i in range(6):
        args = dict(rx=float(rng.uniform(-25, 25)), ry=float(rng.uniform(-20, 20)),
                    rz=float(rng.uniform(-20, 20)), fill=float(rng.uniform(0.55, 0.85)))
        img, truth = photo(["wood", "cloth", "sheet"][i % 3], seed=100 + i, **args)
        corners = ps.find_page(img)
        if corners is not None:
            assert error(corners, ps.order_corners(truth).tolist()) < 0.015, args
            found += 1
    assert found >= 5


@pytest.mark.parametrize("seed, args", [
    (61020, dict(rx=-20.6, ry=10.4, rz=91.9, fill=0.46)),
    (61037, dict(rx=-15.2, ry=0.6, rz=97.7, fill=0.51)),
    (61047, dict(rx=-7.8, ry=-12.1, rz=92.4, fill=0.47)),
])
def test_wood_grain_along_a_sideways_page_never_wins(seed, args):
    """Small page turned sideways: its long sides run with the grain, and a grain line beside one used to win."""
    img, truth = photo("wood", seed=seed, **args)
    found = ps.find_page(img)
    assert found is not None and error(found, ps.order_corners(truth).tolist()) < 0.015, (found, truth)


@pytest.mark.parametrize("seed, args", [
    (7002, dict(rx=-2.7, ry=11.7, rz=-12.0, fill=0.6)),
    (7011, dict(rx=2.3, ry=-7.4, rz=0.2, fill=0.6)),
    (7107, dict(rx=-3.4, ry=-4.2, rz=-12.9, fill=0.6)),
])
def test_border_in_shadow_on_a_white_sheet_is_found(seed, args):
    """Bottom border in the phone's shadow on a white bedsheet: faint all along, but still the page."""
    img, truth = photo("sheet", seed=seed, **args)
    found = ps.find_page(img)
    assert found is not None and error(found, ps.order_corners(truth).tolist()) < 0.015, (found, truth)


def test_a_shadow_does_not_hide_writing_beyond_a_side():
    """A quad stopping halfway down the page is refused, even where a hard shadow darkens that half."""
    img, truth = photo("cloth", shade=False, rx=0.0, ry=0.0, rz=0.0, fill=0.8)
    a = np.asarray(img, dtype=float)
    a[int(0.4 * a.shape[0]):] *= 0.55
    small = Image.fromarray(a.astype(np.uint8)).resize((480, 360), Image.BILINEAR)
    *_, grey, closed, sat = ps._edges(small)
    tl, tr, br, bl = (np.array(c) * [479, 359] for c in truth)
    half = np.array([tl, tr, tr + 0.6 * (br - tr), tl + 0.6 * (bl - tl)])
    assert ps._cuts_text(half, grey, closed, sat)
    assert not ps._cuts_text(np.array([tl, tr, br, bl]), grey, closed, sat)


def test_photos_to_pdf_one_a4_page_per_photo_in_the_given_order(tmp_path):
    """Names sort differently from the order given: the order given wins. A landscape photo with no page
    in it is kept whole on a landscape sheet."""
    shots = [photo("wood")[0], background("cloth", (1200, 800)), photo("cloth", rz=4.0, seed=3)[0]]
    names = ["c_first", "a_second", "b_third"]
    paths = []
    for name, shot in zip(names, shots):
        paths.append(tmp_path / f"{name}.jpg")
        shot.save(paths[-1], quality=92)
    out = tmp_path / "bundle.pdf"
    reports = ps.photos_to_pdf(paths, out)
    reader = PdfReader(out)
    assert len(reader.pages) == 3
    assert [item.title for item in reader.outline] == names
    assert [(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in reader.pages] == \
        [(595, 842), (842, 595), (595, 842)]
    assert [r["photo"] for r in reports] == [f"{n}.jpg" for n in names]
    assert [r["page"] for r in reports] == [1, 2, 3]
    assert [r["found"] for r in reports] == [True, False, True]


def test_photos_to_pdf_follows_the_phones_exif_turn(tmp_path):
    upright = page().resize((620, 877))
    ImageDraw.Draw(upright).rectangle((10, 10, 90, 90), fill=(0, 0, 0))     # mark the top-left corner
    exif = Image.Exif()
    exif[0x0112] = 6                       # stored on its side: turn 90 degrees clockwise to view
    shot = tmp_path / "turned.jpg"
    upright.transpose(Image.Transpose.ROTATE_90).save(shot, exif=exif)
    out = tmp_path / "out.pdf"
    ps.photos_to_pdf([shot], out)
    pdf = pdfium.PdfDocument(out)
    rendered = np.asarray(pdf[0].render(scale=0.5).to_pil().convert("L"), dtype=float)
    pdf.close()
    h, w = rendered.shape
    assert h > w                                             # portrait
    assert rendered[: h // 12, : w // 8].mean() < rendered[-h // 12:, -w // 8:].mean() - 40   # mark at top-left


def test_photos_to_pdf_writes_nothing_on_a_bad_photo_and_never_overwrites(tmp_path):
    good = tmp_path / "good.jpg"
    page().resize((620, 877)).save(good)
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a photo")
    out = tmp_path / "out.pdf"
    with pytest.raises(ValueError, match="bad.jpg"):
        ps.photos_to_pdf([good, bad], out)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.jpg", "good.jpg"]     # no PDF, no temp file
    with pytest.raises(ValueError):
        ps.photos_to_pdf([good], tmp_path / "out.png")
    with pytest.raises(ValueError):
        ps.photos_to_pdf([good], out, corners=[None, None])
    ps.photos_to_pdf([good], out)
    before = out.read_bytes()
    with pytest.raises(FileExistsError):
        ps.photos_to_pdf([good], out)
    assert out.read_bytes() == before


def test_cli_photos(tmp_path):
    shot = tmp_path / "shot.jpg"
    photo("cloth")[0].save(shot, quality=92)
    out = tmp_path / "out.pdf"
    result = subprocess.run([sys.executable, "cli.py", "photos", str(out), str(shot)], cwd=Path(ps.__file__).parent,
                            capture_output=True, text=True, check=True)
    assert "page 1: shot.jpg: page edges found" in result.stdout
    assert len(PdfReader(out).pages) == 1


def test_find_page_explains_its_answer():
    why = {}
    assert ps.find_page(photo("wood")[0], why) is not None
    assert why["found_by"] == "strong" and why["reason"] == "found"
    assert why["side_support"] >= ps.MIN_SIDE_SUPPORT and why["contrast"] >= ps.MIN_SIDE_CONTRAST
    assert why["lines_faint"] is None                       # the faint pass was not needed
    why = {}
    assert ps.find_page(photo("sheet", seed=7002, rx=-2.7, ry=11.7, rz=-12.0, fill=0.6)[0], why) is not None
    assert why["found_by"] == "faint"
    why = {}
    assert ps.find_page(photo("wood", fill=1.2)[0], why) is None
    assert why["found_by"] == "" and why["reason"] in (
        "no straight edges", "no page-shaped quad", "every quad would cut writing", "sides not on clear edges")


def test_photo_report(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    background("wood", (800, 600)).save(photos / "a_desk.png")
    photo("cloth")[0].save(photos / "b_page.jpg", quality=92)
    (photos / "c_broken.jpg").write_bytes(b"not a photo")
    (photos / "notes.txt").write_text("not a photo either")
    out = tmp_path / "report"
    assert photo_report.main([str(photos), str(out), "--overlays", "--hide-names"]) == 0
    with open(out / "report.csv", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert [r["no"] for r in rows] == ["1", "2", "3"] and all(r["file"] == "" for r in rows)
    assert [r["found"] for r in rows] == ["False", "True", ""]
    assert rows[0]["reason"] and rows[1]["reason"] == "found" and rows[2]["reason"] == "unreadable"
    assert sorted(p.name for p in out.iterdir()) == ["001_overlay.jpg", "002_overlay.jpg", "report.csv"]
    assert sorted(p.name for p in photos.iterdir()) == ["a_desk.png", "b_page.jpg", "c_broken.jpg", "notes.txt"]
    assert photo_report.main([str(photos), str(out)]) == 2                        # never reuses a report folder
    assert photo_report.main([str(photos), str(photos / "report")]) == 2          # never inside the photos
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert photo_report.main([str(photos), str(tmp_path / "repo" / "report")]) == 2   # never in a git checkout
