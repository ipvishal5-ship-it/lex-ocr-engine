"""Phone photo of a paper -> flat, evenly lit page, like a scanner. numpy (BSD) + Pillow (MIT-CMU) only.

    find_page     the four page corners in a photo, or None when not sure (then nothing is cut off)
    flatten       undo the camera angle: the page becomes a true rectangle (aspect from the camera geometry)
    even_light    remove shadows and uneven light; text gets crisp, stamps and seals keep their colour
    photo_checks  blurry / glare / dark flags so the lawyer can retake the photo
    scan          all of the above
    photos_to_pdf phone photos -> one PDF, one A4 page per photo in the given order (adds pypdf, BSD)

Corners are (x, y) fractions of the photo's width and height, in the order top-left, top-right,
bottom-right, bottom-left. Nothing here ever drops content on purpose: when the page edges are not found
with confidence, the whole photo is kept.
"""
from __future__ import annotations

import io
import math
from itertools import combinations
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

Corners = list[tuple[float, float]]
WHOLE: Corners = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]

# ponytail: calibration knobs, tuned on synthetic photos (test_photo_scan.py); re-tune on real phone photos.
WORK = 480                 # long side (px) the page is searched at
MIN_AREA = 0.08            # the page covers at least this share of the photo
MIN_SIDE_SUPPORT = 0.55    # each page side: share of its length that lies on a real edge
MIN_MEAN_SUPPORT = 0.72    # all four sides together
MIN_SIDE_CONTRAST = 0.3    # each side's edge at least this strong relative to the strongest side's
MAX_SIDE = 3508            # output long side cap (A4 at 300 dpi)
SHARP_MIN = 0.55           # blur: Laplacian peak / ink depth below this = blurry
DARK_BELOW = 85            # paper median grey below this = too dark
GLARE_SHARE = 0.012        # share of burnt-out pixels on an otherwise unburnt page = glare
PDF_DPI = 200              # photos_to_pdf: page images kept at up to this resolution on A4
PDF_JPEG_QUALITY = 80
A4_PT = (595.2756, 841.8898)


# ---------------------------------------------------------------- find the page

def _sobel(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gx = np.zeros_like(a)
    gy = np.zeros_like(a)
    gx[1:-1, 1:-1] = (a[:-2, 2:] + 2 * a[1:-1, 2:] + a[2:, 2:]) - (a[:-2, :-2] + 2 * a[1:-1, :-2] + a[2:, :-2])
    gy[1:-1, 1:-1] = (a[2:, :-2] + 2 * a[2:, 1:-1] + a[2:, 2:]) - (a[:-2, :-2] + 2 * a[:-2, 1:-1] + a[:-2, 2:])
    return gx, gy


def _thin(mag: np.ndarray, gx: np.ndarray, gy: np.ndarray) -> np.ndarray:
    """Non-maximum suppression: keep a pixel only where the edge is strongest across it."""
    ang = (np.degrees(np.arctan2(gy, gx)) + 180.0) % 180.0
    q = (((ang + 22.5) // 45).astype(int)) % 4          # 0 = left/right, 1 = diagonal, 2 = up/down, 3 = anti-diagonal
    p = np.pad(mag, 1)
    h, w = mag.shape
    keep = np.zeros(mag.shape, dtype=bool)
    for k, (dy, dx) in enumerate(((0, 1), (1, 1), (1, 0), (1, -1))):
        a = p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
        b = p[1 - dy:1 - dy + h, 1 - dx:1 - dx + w]
        keep |= (q == k) & (mag >= a) & (mag >= b)
    return keep


def _edges(small: Image.Image):
    """Thin edge mask + gradients of the page border. Text and table rulings are closed away first."""
    grey = small.convert("L")
    closed = grey.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))   # dark strokes gone
    sat = small.convert("HSV").getchannel("S")
    opened = sat.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.MaxFilter(7))    # coloured ink gone
    best = None
    for layer, weight in ((closed, 1.0), (opened, 0.8)):  # white paper on a desk of the same brightness: colour tells them apart
        a = np.asarray(layer.filter(ImageFilter.GaussianBlur(1.2)), dtype=np.float32)
        gx, gy = _sobel(a)
        gx, gy = gx * weight, gy * weight
        if best is None:
            best = [gx, gy]
        else:
            stronger = np.hypot(gx, gy) > np.hypot(*best)
            best[0] = np.where(stronger, gx, best[0])
            best[1] = np.where(stronger, gy, best[1])
    gx, gy = best
    mag = np.hypot(gx, gy)
    thr = max(30.0, 0.25 * float(np.percentile(mag, 99.5)))
    thin = _thin(mag, gx, gy)
    edge = (mag > thr) & thin
    faint = (mag > max(15.0, thr / 2)) & thin     # confirms sides; proposes them only when strong edges found no page
    ang = (np.degrees(np.arctan2(gy, gx)) + 180.0) % 180.0
    return edge, faint, ang, gx, gy, mag, np.asarray(grey, dtype=np.float32), np.asarray(closed, dtype=np.float32), np.asarray(sat, dtype=np.float32)


def _lines(edge, gx, gy, mag, keep: int = 14) -> list[tuple[float, float]]:
    """Strongest straight lines (rho, theta in degrees). Each edge pixel votes only near its own direction."""
    h, w = edge.shape
    ys, xs = np.nonzero(edge)
    if len(xs) < 20:
        return []
    diag = int(math.hypot(w, h)) + 1
    base = np.degrees(np.arctan2(gy[ys, xs], gx[ys, xs])) % 180.0
    offsets = np.arange(-8, 9)
    t = np.round(base[:, None] + offsets[None, :]).astype(int) % 180
    rad = np.radians(t)
    rho = np.round(xs[:, None] * np.cos(rad) + ys[:, None] * np.sin(rad)).astype(int) + diag
    weights = np.repeat(mag[ys, xs], len(offsets))
    acc = np.bincount((rho * 180 + t).ravel(), weights=weights, minlength=(2 * diag + 1) * 180).reshape(2 * diag + 1, 180)
    found: list[tuple[float, float]] = []
    top = 0.0
    for _ in range(keep * 4):
        if len(found) >= keep:
            break
        i = int(acc.argmax())
        votes = float(acc.flat[i])
        if votes <= 0 or votes < 0.1 * top:
            break
        top = top or votes
        r, th = divmod(i, 180)
        line = (float(r - diag), float(th))
        if not any(_same_line(line, other, w, h) for other in found):
            found.append(line)
        for dt in range(-7, 8):     # clear the neighbourhood, across the 0/180 degree wrap too (rho flips sign there)
            tt, rr = th + dt, r
            if not 0 <= tt < 180:
                tt, rr = tt % 180, 2 * diag - r
            acc[max(0, rr - 12):rr + 13, tt] = 0
    return found


def _meet(a, b):
    (r1, t1), (r2, t2) = a, b
    c1, s1, c2, s2 = math.cos(math.radians(t1)), math.sin(math.radians(t1)), math.cos(math.radians(t2)), math.sin(math.radians(t2))
    det = c1 * s2 - s1 * c2
    if abs(det) < 1e-6:
        return None
    return ((r1 * s2 - r2 * s1) / det, (c1 * r2 - c2 * r1) / det)


def _angle_gap(t1: float, t2: float) -> float:
    d = abs(t1 - t2) % 180
    return min(d, 180 - d)


def _mean_dir(t1: float, t2: float) -> float:
    """Average of two line directions in degrees, across the 0/180 wrap (173 and 2 average to 177.5, not 87.5)."""
    if abs(t1 - t2) > 90:
        t2 += 180 if t2 < t1 else -180
    return ((t1 + t2) / 2) % 180


def _same_line(a, b, w: int, h: int) -> bool:
    """Two Hough peaks that are really one edge (a slightly turned copy) within the picture."""
    if _angle_gap(a[1], b[1]) > 10:
        return False
    n = np.array([math.cos(math.radians(a[1])), math.sin(math.radians(a[1]))])
    c = np.array([w / 2, h / 2])
    p0 = c + (a[0] - c @ n) * n
    d = np.array([-n[1], n[0]])
    nb = np.array([math.cos(math.radians(b[1])), math.sin(math.radians(b[1]))])
    span = min(w, h) / 2
    return max(abs((p0 + t * d) @ nb - b[0]) for t in (-span, 0, span)) < 0.025 * math.hypot(w, h)


def _refine(p: np.ndarray, edge: np.ndarray, ang: np.ndarray) -> np.ndarray:
    """Fit each side to the edge pixels lying along it (total least squares), then re-meet the sides.
    Hough is good to about a degree; this brings the corners to within a pixel or so."""
    ys, xs = np.nonzero(edge)
    pts = np.stack([xs, ys], axis=1).astype(float)
    pix_ang = ang[ys, xs]
    sides = []
    for i in range(4):
        a, b = p[i], p[(i + 1) % 4]
        d = (b - a) / (np.linalg.norm(b - a) + 1e-9)
        n = np.array([-d[1], d[0]])
        rel = pts - a
        along = rel @ d
        turn = np.abs((pix_ang - _normal_deg(a, b) + 90) % 180 - 90)
        near = ((np.abs(rel @ n) <= 3) & (turn <= 15)
                & (along > 0.05 * np.linalg.norm(b - a)) & (along < 0.95 * np.linalg.norm(b - a)))
        if near.sum() < 10:
            sides.append(None)
            continue
        q = pts[near]
        m = q.mean(axis=0)
        _, _, vt = np.linalg.svd(q - m)
        normal = vt[1]
        theta = math.degrees(math.atan2(normal[1], normal[0])) % 360
        rho = float(m @ normal)
        sides.append((rho, theta))
    if any(s is None for s in sides):
        return p
    out = []
    for i in range(4):        # corner i joins side i-1 and side i
        q = _meet(sides[i - 1], sides[i])
        if q is None:
            return p
        out.append(q)
    out = np.array(out)
    return out if np.abs(out - p).max() < 0.03 * max(edge.shape) else p


def order_corners(points) -> np.ndarray:
    """Top-left, top-right, bottom-right, bottom-left (clockwise on screen, y pointing down)."""
    p = np.asarray(points, dtype=float)
    c = p.mean(axis=0)
    p = p[np.argsort(np.arctan2(p[:, 1] - c[1], p[:, 0] - c[0]))]
    return np.roll(p, -int(np.argmin(p.sum(axis=1))), axis=0)


def _area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _well_shaped(p: np.ndarray) -> bool:
    """Convex, every corner between 40 and 140 degrees."""
    sign = 0
    for i in range(4):
        a, b, c = p[i - 1], p[i], p[(i + 1) % 4]
        u, v = a - b, c - b
        cross = u[0] * v[1] - u[1] * v[0]
        if sign and np.sign(cross) != sign:
            return False
        sign = sign or np.sign(cross)
        cos = float(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-9))
        if not 40 <= math.degrees(math.acos(max(-1.0, min(1.0, cos)))) <= 140:
            return False
    return True


def _dilate(a: np.ndarray, r: int = 2) -> np.ndarray:
    """Largest value within r px in a square: Pillow's MaxFilter(2r + 1) for any array, many times faster."""
    v = a.copy()
    for k in range(1, r + 1):
        np.maximum(v[k:], a[:-k], out=v[k:])
        np.maximum(v[:-k], a[k:], out=v[:-k])
    out = v.copy()
    for k in range(1, r + 1):
        np.maximum(out[:, k:], v[:, :-k], out=out[:, k:])
        np.maximum(out[:, :-k], v[:, k:], out=out[:, :-k])
    return out


def _near_maps(faint: np.ndarray, ang: np.ndarray, mag: np.ndarray) -> list[np.ndarray]:
    """For each 15-degree direction bin: the strongest edge running that way within 2 px (0 where there is none).
    A side is only supported by edges running along it, so wood grain or text across it does not count."""
    bins = (ang // 15).astype(int) % 12
    one = [np.where(faint & (bins == k), mag, 0.0).astype(np.float32) for k in range(12)]
    return [_dilate(np.maximum(np.maximum(one[k - 1], one[k]), one[(k + 1) % 12])) for k in range(12)]


def _normal_deg(a: np.ndarray, b: np.ndarray) -> float:
    d = b - a
    return math.degrees(math.atan2(d[0], -d[1])) % 180      # direction of the side's normal = edge gradient direction


def _support(p: np.ndarray, maps: list[np.ndarray]) -> tuple[list[float], list[float]]:
    """Per side: the share of its length lying on an edge that runs along it, and that edge's typical strength."""
    h, w = maps[0].shape
    share, strength = [], []
    for i in range(4):
        a, b = p[i], p[(i + 1) % 4]
        near = maps[int(_normal_deg(a, b) // 15) % 12]
        n = max(24, int(np.linalg.norm(b - a) / 3))
        t = np.linspace(0.04, 0.96, n)[:, None]
        pts = np.round(a + (b - a) * t).astype(int)
        pts[:, 0] = pts[:, 0].clip(0, w - 1)
        pts[:, 1] = pts[:, 1].clip(0, h - 1)
        vals = near[pts[:, 1], pts[:, 0]]
        share.append(float((vals > 0).mean()))
        strength.append(float(np.median(vals)))
    return share, strength


def _cuts_text(p: np.ndarray, grey, closed, sat) -> bool:
    """True when just outside some side there is still paper with writing on it: we would be inside the page.
    Paper is judged against the paper just inside the same side, so a shadow across the page cannot hide it."""
    h, w = grey.shape
    inside = Image.new("L", (w, h), 0)
    ImageDraw.Draw(inside).polygon([tuple(x) for x in p], fill=1)
    inside_mask = np.asarray(inside, dtype=bool)
    if inside_mask.sum() < 50:
        return True
    band_w = max(6.0, 0.04 * math.hypot(w, h))
    centre = p.mean(axis=0)
    for i in range(4):
        a, b = p[i], p[(i + 1) % 4]
        d = b - a
        normal = np.array([d[1], -d[0]]) / (np.linalg.norm(d) + 1e-9)
        if np.dot(normal, (a + b) / 2 - centre) < 0:
            normal = -normal
        bands = []
        for s in (1, -1):         # just outside, just inside
            band = Image.new("L", (w, h), 0)
            ImageDraw.Draw(band).polygon([tuple(a), tuple(b), tuple(b + s * normal * band_w), tuple(a + s * normal * band_w)], fill=1)
            bands.append(np.asarray(band, dtype=bool))
        m, within = bands[0] & ~inside_mask, bands[1] & inside_mask
        if m.sum() < 30:      # this side runs along the photo's own border
            continue
        paper = float(np.percentile(closed[within if within.sum() >= 30 else inside_mask], 60))
        paperish = float(((closed[m] > paper - 30) & (sat[m] < 50)).mean())
        ink = float(((closed[m] - grey[m]) > 28).mean())
        if paperish > 0.6 and ink > 0.01:
            return True
    return False


def _quads(lines, maps, w: int, h: int, why: dict | None = None) -> list[tuple[float, float, np.ndarray]]:
    """Every well-shaped quad of two roughly parallel line pairs whose sides lie on real edges: (area, support, corners).
    why, if given, gets the count of well-shaped quads and the best one refused for its edges (for tuning)."""
    pairs = [(a, b) for a, b in combinations(lines, 2) if _angle_gap(a[1], b[1]) <= 25]
    tol = 0.01 * max(w, h)
    out = []
    for (a, b), (c, d) in combinations(pairs, 2):
        if _angle_gap(_mean_dir(a[1], b[1]), _mean_dir(c[1], d[1])) < 50 or len({a, b, c, d}) < 4:
            continue
        pts = [_meet(a, c), _meet(c, b), _meet(b, d), _meet(d, a)]
        if any(q is None for q in pts):
            continue
        p = np.array(pts)
        if (p[:, 0] < -tol).any() or (p[:, 0] > w - 1 + tol).any() or (p[:, 1] < -tol).any() or (p[:, 1] > h - 1 + tol).any():
            continue
        p[:, 0] = p[:, 0].clip(0, w - 1)
        p[:, 1] = p[:, 1].clip(0, h - 1)
        p = order_corners(p)
        area = _area(p)
        if area < MIN_AREA * w * h or not _well_shaped(p):
            continue
        sup, strength = _support(p, maps)
        contrast = min(strength) / max(max(strength), 1e-9)
        # The page lies on one desk, so its four borders show much the same contrast: a side far fainter than
        # the others lies on wood grain or a shadow line, not on the border.
        if min(sup) >= MIN_SIDE_SUPPORT and sum(sup) / 4 >= MIN_MEAN_SUPPORT and contrast >= MIN_SIDE_CONTRAST:
            out.append((area, sum(sup), p))
        elif why is not None and min(sup) > why.get("miss_side_support", -1.0):
            why.update(miss_side_support=round(min(sup), 3), miss_mean_support=round(sum(sup) / 4, 3),
                       miss_contrast=round(contrast, 3))
        if why is not None:
            why["shaped_quads"] = why.get("shaped_quads", 0) + 1
    return out


def find_page(image: Image.Image, why: dict | None = None) -> Corners | None:
    """The page's four corners as fractions of the photo, or None when they cannot be found with confidence.

    why, if given, is filled with numbers that explain the answer, for tuning on real photos: lines and quads
    per pass, which pass found the page, the found page's weakest side, or for a miss the reason and the
    best quad refused for its edges. It holds no picture content."""
    image = image.convert("RGB")
    scale = min(1.0, WORK / max(image.size))
    small = image.resize((max(8, round(image.width * scale)), max(8, round(image.height * scale))), Image.BILINEAR)
    w, h = small.size
    edge, faint, ang, gx, gy, mag, grey, closed, sat = _edges(small)
    maps = _near_maps(faint, ang, mag)
    tried: list[np.ndarray] = []
    why = {} if why is None else why
    why.update(found_by="", lines_strong=0, lines_faint=None, quads_strong=0, quads_faint=None, cut_text=0)  # faint pass: None = not run
    # Sides are proposed from strong edges; from faint ones only when that finds no page (a border lying in a
    # shadow on a white bedsheet is faint all along). Every quad passes the same checks either way.
    for name, source in (("strong", edge), ("faint", faint)):
        lines = _lines(source, gx, gy, mag)
        quads = _quads(lines, maps, w, h, why)
        why[f"lines_{name}"], why[f"quads_{name}"] = len(lines), len(quads)
        # Largest first: the outer page border beats a table box printed on it, so nothing printed is cut off.
        for _, _, p in sorted(quads, key=lambda c: (round(c[0] / (w * h), 2), c[1]), reverse=True):
            if any(np.abs(p - q).max() < 0.5 for q in tried):     # the faint pass finds the strong pass's quads again
                continue
            tried.append(p)
            p = _refine(p, faint, ang)
            p[:, 0] = p[:, 0].clip(0, w - 1)
            p[:, 1] = p[:, 1].clip(0, h - 1)
            if not _cuts_text(p, grey, closed, sat):
                sup, strength = _support(p, maps)
                why.update(found_by=name, reason="found", side_support=round(min(sup), 3),
                           mean_support=round(sum(sup) / 4, 3), contrast=round(min(strength) / max(max(strength), 1e-9), 3))
                return [(round(float(x) / (w - 1), 4), round(float(y) / (h - 1), 4)) for x, y in p]
            why["cut_text"] += 1
    why["reason"] = ("no straight edges" if not why["lines_faint"] else
                     "no page-shaped quad" if not why.get("shaped_quads") else
                     "every quad would cut writing" if why["cut_text"] else "sides not on clear edges")
    return None


# ---------------------------------------------------------------- flatten

def _aspect(p: np.ndarray, width: int, height: int) -> float:
    """Real width / height of the page from its photographed corners (Zhang & He, whiteboard scanning, 2004).
    Falls back to the mean side lengths when the photo is near-frontal or the geometry is implausible."""
    tl, tr, br, bl = p
    sides = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr) + 1e-9)
    c = np.array([width / 2, height / 2])
    m1, m2, m3, m4 = (np.append(q - c, 1.0) for q in (tl, tr, bl, br))
    try:
        k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
        k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
    except FloatingPointError:
        return float(sides)
    n2, n3 = k2 * m2 - m1, k3 * m3 - m1
    if abs(n2[2]) < 1e-3 or abs(n3[2]) < 1e-3:
        return float(sides)
    f2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2])
    longest = max(width, height)
    if not (0.4 * longest) ** 2 <= f2 <= (4 * longest) ** 2:
        return float(sides)
    ratio = math.sqrt((n2[0] ** 2 + n2[1] ** 2 + f2 * n2[2] ** 2) / (n3[0] ** 2 + n3[1] ** 2 + f2 * n3[2] ** 2))
    return ratio if 0.2 < ratio < 5 else float(sides)


def _coeffs(out_pts, in_pts) -> list[float]:
    """Pillow PERSPECTIVE coefficients mapping output pixels to input pixels."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(out_pts, in_pts):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    return np.linalg.solve(np.array(rows, dtype=float), np.array(rhs, dtype=float)).tolist()


def flatten(image: Image.Image, corners: Corners) -> Image.Image:
    """Cut the page out along its corners and make it a true rectangle at about the photo's own resolution."""
    w, h = image.size
    p = np.array(corners, dtype=float) * [w - 1, h - 1]
    if np.allclose(np.array(corners), np.array(WHOLE)):
        out = image.copy()
    else:
        ratio = _aspect(p, w, h)
        tall = max(np.linalg.norm(p[3] - p[0]), np.linalg.norm(p[2] - p[1]))
        wide = max(np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[3]))
        oh = max(tall, wide / ratio)
        ow = oh * ratio
        ow, oh = max(8, round(ow)), max(8, round(oh))
        out = image.transform((ow, oh), Image.PERSPECTIVE, _coeffs([(0, 0), (ow, 0), (ow, oh), (0, oh)], p),
                              Image.BICUBIC, fillcolor="white")
    if max(out.size) > MAX_SIDE:
        s = MAX_SIDE / max(out.size)
        out = out.resize((round(out.width * s), round(out.height * s)), Image.LANCZOS)
    return out


# ---------------------------------------------------------------- light and checks

def _has_colour(image: Image.Image) -> bool:
    """Stamps, seals, signatures in blue ink: keep colour only when the page really has some."""
    hsv = np.asarray(image.resize((512, max(1, round(512 * image.height / image.width)))).convert("HSV"), dtype=np.int16)
    s, v = hsv[..., 1], hsv[..., 2]
    return float(((s > 70) & (v > 40) & (v < 235)).mean()) > 0.001


def even_light(image: Image.Image) -> Image.Image:
    """Divide out the paper's own brightness (shadows, a dim corner, yellow bulb light) so paper is white and
    text is dark. Big dark printed areas (a photo on an ID copy) are protected by a floor on the estimate."""
    image = image.convert("RGB")
    mode = "RGB" if _has_colour(image) else "L"
    image = image if mode == "RGB" else image.convert("L")
    w, h = image.size
    s = 256 / max(w, h)
    small = image.resize((max(8, round(w * s)), max(8, round(h * s))), Image.BOX)
    paper = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(4))
    back = paper.resize((w, h), Image.BILINEAR)
    bands = []
    for src, bg, pb in zip(image.split(), back.split(), paper.split()):
        b = np.asarray(bg, dtype=np.float32)
        level = float(np.percentile(np.asarray(pb, dtype=np.float32), 90))
        np.maximum(b, 0.6 * level, out=b)
        x = np.asarray(src, dtype=np.float32) / np.maximum(b, 1.0) / 0.92
        np.clip(x, 0.0, 1.0, out=x)
        bands.append(Image.fromarray((255.0 * x ** 1.4).astype(np.uint8)))
    return bands[0] if mode == "L" else Image.merge("RGB", bands)


def photo_checks(image: Image.Image) -> dict:
    """Retake hints for one page photo: blurry, glare (burnt-out patch), dark. Never blocks anything."""
    grey = image.convert("L")
    if grey.width > 1000:
        grey = grey.resize((1000, max(1, round(1000 * grey.height / grey.width))), Image.BOX)
    g = np.asarray(grey, dtype=np.float32)
    closed = np.asarray(grey.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5)), dtype=np.float32)
    depth = closed - g
    ink = depth > 18          # blurred text loses depth fast; noise stays under ~10
    median = float(np.median(g))
    sharpness = None
    if ink.mean() > 0.004:
        lap = np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
        near_ink = np.asarray(Image.fromarray(ink.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(3)), dtype=bool)[1:-1, 1:-1]
        sharpness = round(float(np.percentile(lap[near_ink], 90)) / max(1.0, float(np.percentile(depth[ink], 90))), 3)
    else:   # no crisp strokes at all: a blank page, or one so blurred the strokes melted into grey bands
        coarse = grey.resize((250, max(1, round(250 * grey.height / grey.width))), Image.BOX)
        bands = np.asarray(coarse.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5)), dtype=np.float32) \
            - np.asarray(coarse, dtype=np.float32)
        if (bands > 10).mean() > 0.01:
            sharpness = 0.0
    burnt = float((g >= 250).mean())
    return {
        "blurry": sharpness is not None and sharpness < SHARP_MIN,
        "glare": burnt > GLARE_SHARE and median < 235,
        "dark": median < DARK_BELOW,
        "sharpness": sharpness,
    }


def scan(image: Image.Image, corners: Corners | None = None) -> tuple[Image.Image, dict]:
    """One photo -> one clean page. corners=None finds the page itself; WHOLE keeps the full photo."""
    image = image.convert("RGB")
    auto = find_page(image)
    used = [tuple(map(float, c)) for c in corners] if corners else (auto or WHOLE)
    flat = flatten(image, used)
    checks = photo_checks(flat)
    return even_light(flat), {
        "found": auto is not None, "auto": auto, "corners": [list(c) for c in used], "manual": corners is not None,
        "checks": checks, "size": list(image.size), "out_size": list(flat.size),
    }


# ---------------------------------------------------------------- photos to PDF

def _add_page(writer, page: Image.Image) -> None:
    """One cleaned page on its own A4 sheet (landscape if the image is), whole, centred, at most PDF_DPI."""
    from pypdf.generic import DecodedStreamObject, DictionaryObject, EncodedStreamObject, NameObject, NumberObject
    width, height = A4_PT if page.height >= page.width else A4_PT[::-1]
    dpi = 72 * max(page.width / width, page.height / height)
    if dpi > PDF_DPI:
        s = PDF_DPI / dpi
        page = page.resize((max(1, round(page.width * s)), max(1, round(page.height * s))), Image.LANCZOS)
    scale = min(width / page.width, height / page.height)
    w, h = page.width * scale, page.height * scale
    data = io.BytesIO()
    page.save(data, "JPEG", quality=PDF_JPEG_QUALITY, optimize=True)
    image = EncodedStreamObject()
    image.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(page.width),
        NameObject("/Height"): NumberObject(page.height),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB" if page.mode == "RGB" else "/DeviceGray"),
        NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/Filter"): NameObject("/DCTDecode"),
    })
    image._data = data.getvalue()
    sheet = writer.add_blank_page(width=width, height=height)
    sheet[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(image)})})
    content = DecodedStreamObject()
    content.set_data(f"q {w:.4f} 0 0 {h:.4f} {(width - w) / 2:.4f} {(height - h) / 2:.4f} cm /Im0 Do Q".encode("ascii"))
    sheet[NameObject("/Contents")] = writer._add_object(content)


def photos_to_pdf(photos: Sequence[str | Path], destination: str | Path,
                  corners: Sequence[Corners | None] | None = None,
                  progress: Callable[[str], None] | None = None) -> list[dict]:
    """Scan each phone photo and put it on its own A4 page of one new PDF, in exactly the given order.

    One page per photo: none is dropped, split or moved. corners[i] (None = find the page) sets photo i's page
    by hand. Nothing is written unless every photo worked, and an existing file is never replaced.
    Returns one report per page: photo name, whether the page edges were found, and retake hints."""
    from pypdf import PdfReader, PdfWriter
    from pdf_workflow import _save
    paths = [Path(p) for p in photos]
    destination = Path(destination)
    if not paths:
        raise ValueError("At least one photo is required")
    if corners is not None and len(corners) != len(paths):
        raise ValueError("Give one corners entry per photo (None to find the page)")
    if destination.suffix.lower() != ".pdf":
        raise ValueError("The output must be a .pdf file")
    if destination.resolve() in {p.resolve() for p in paths}:
        raise ValueError("The output must differ from every photo")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite {destination}")
    writer = PdfWriter()
    reports = []
    for number, path in enumerate(paths, 1):
        if progress:
            progress(f"[photos] {number}/{len(paths)} {path.name}")
        try:
            with Image.open(path) as src:
                photo = ImageOps.exif_transpose(src).convert("RGB")      # phones store the turn in EXIF
        except Exception as error:
            raise ValueError(f"{path.name}: not a readable photo: {error}") from error
        page, info = scan(photo, corners[number - 1] if corners else None)
        _add_page(writer, page)
        writer.add_outline_item(path.stem, number - 1)
        reports.append({"page": number, "photo": path.name, **info})
    _save(writer, destination)
    written = len(PdfReader(destination).pages)
    if written != len(paths):
        destination.unlink()
        raise RuntimeError(f"Expected {len(paths)} pages but wrote {written}; nothing was kept")
    return reports


if __name__ == "__main__":  # python photo_scan.py photo.jpg [out.png]
    import sys
    with Image.open(sys.argv[1]) as src:
        page, info = scan(ImageOps.exif_transpose(src))
    page.save(sys.argv[2] if len(sys.argv) > 2 else "scanned.png")
    print(info)
