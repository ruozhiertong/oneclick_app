"""Local image processing — no model calls, no cost.

Ports of:
  ai_shaped_3versions._extract_rgba_with_bbox   flood-fill cutout from a white plate
  ai_shaped_3versions._three_view_tile           fit a crop into a transparent tile
  ai_shaped_3versions.compose_front_back_plate   front + mirrored back plate
  ai_shaped_3versions.make_three_size_sheet      40cm measurement sheet
  ai_shaped_8.add_badges                         top capsule badges
  ai_shaped_8.product_bbox / draw_size_sheet     measurement arrows + SIZE NOTE
"""

import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .prompt_data import BADGE_L, BADGE_R, GREY, INK

# The constants are stored as JSON arrays; PIL needs real tuples.
INK = tuple(int(v) for v in INK)
GREY = tuple(int(v) for v in GREY)

ARIALBD = "C:\\Windows\\Fonts\\arialbd.ttf"
ARIAL = "C:\\Windows\\Fonts\\arial.ttf"

# Pillow compatibility: Image.Transpose arrived in 9.1 and Image.Resampling in
# 9.1 as well, while Image.LANCZOS/Image.BICUBIC are the pre-9.1 spellings.
_FLIP_LEFT_RIGHT = getattr(
    getattr(Image, "Transpose", Image), "FLIP_LEFT_RIGHT", 0
)
_RESAMPLE = getattr(Image, "Resampling", Image)
LANCZOS = getattr(_RESAMPLE, "LANCZOS", Image.LANCZOS)
BICUBIC = getattr(_RESAMPLE, "BICUBIC", Image.BICUBIC)

# The original project hardcodes the Windows font paths, so on macOS/Linux the
# badges and the SIZE NOTE silently fall back to a tiny bitmap font.  These
# are the usual system locations; the first existing file wins.
FONT_BOLD_CANDIDATES = (
    ARIALBD,
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)
FONT_REGULAR_CANDIDATES = (
    ARIAL,
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)

TWO_VIEW_CANVAS = (1200, 1200)
TWO_VIEW_ART_BOX = (560, 430)
TWO_VIEW_ROW_HEIGHT = 600
TWO_VIEW_ART_TOP = 64
TWO_VIEW_BASELINE = 506
TWO_VIEW_LABEL_GAP = 52
VIEW_LABELS = ("Front View", "Back View")


# ---------------------------------------------------------------------------
# Unicode-safe image IO (cv2.imread fails silently on Chinese paths)
# ---------------------------------------------------------------------------

def imread(path, flag=cv2.IMREAD_COLOR):
    try:
        buf = np.fromfile(str(path), dtype=np.uint8)
        if buf.size == 0:
            return None
        return cv2.imdecode(buf, flag)
    except Exception:
        return None


def imwrite(path, img, ext=None):
    try:
        ext = ext or str(path).rsplit(".", 1)[-1] or "png"
        if not ext.startswith("."):
            ext = "." + ext
        ok, buf = cv2.imencode(ext, img)
        if not ok:
            return False
        with open(str(path), "wb") as fh:
            fh.write(buf.tobytes())
        return True
    except Exception:
        return False


def _first_existing(paths):
    for path in paths:
        try:
            if os.path.isfile(path):
                return path
        except Exception:
            continue
    return ""


def load_font(path, px, scale=1.0):
    """Load a truetype font, falling back across platforms.

    On Windows the original path is used, so output stays pixel-identical to
    the source project.  Elsewhere a system Arial/DejaVu/Liberation is used;
    only if no font file exists at all do we fall back to Pillow's bundled
    default, which is scaled to the requested size when supported.
    """
    size = max(10, int(px * scale))
    candidates = [path]
    if path == ARIALBD:
        candidates += list(FONT_BOLD_CANDIDATES[1:])
    elif path == ARIAL:
        candidates += list(FONT_REGULAR_CANDIDATES[1:])
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    try:
        # Pillow >= 10.1 can scale the bundled default font.
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Cutout
# ---------------------------------------------------------------------------

def extract_rgba_with_bbox(std_path):
    """Pure-white plate -> cropped BGRA plus the crop box.

    Flood fill is colour-agnostic: white enclosed by the printed outline
    stays opaque, only edge-connected background turns transparent.
    """
    im = imread(std_path)
    if im is None:
        return (None, None)
    h, w = im.shape[:2]
    near_white = (im.min(axis=2) >= 238).astype(np.uint8)
    fg = np.where(near_white, 0, 255).astype(np.uint8)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    for seed in (0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1):
        if fg[seed[1], seed[0]] == 0:
            cv2.floodFill(fg, mask, seed, 128)
    a = np.where(fg == 128, 0, 255).astype(np.uint8)
    a = cv2.morphologyEx(a, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    a = cv2.GaussianBlur(a, (0, 0), 0.6)
    rgba = cv2.merge([im[(..., 0)], im[(..., 1)], im[(..., 2)], a])
    ys, xs = np.where(a > 20)
    if not len(xs):
        return (None, None)
    bbox = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    x0, y0, x1, y1 = bbox
    return rgba[y0:y1, x0:x1], bbox


def extract_rgba(std_path):
    crop, _bbox = extract_rgba_with_bbox(std_path)
    return crop


# ---------------------------------------------------------------------------
# Three-view / multiview plate
# ---------------------------------------------------------------------------

def _three_view_tile(crop, box=TWO_VIEW_ART_BOX):
    if crop is None or crop.ndim != 3:
        return None
    if crop.shape[2] == 4:
        rgba = cv2.cvtColor(crop, cv2.COLOR_BGRA2RGBA)
    else:
        rgba = cv2.cvtColor(crop, cv2.COLOR_BGR2GBA)
    pil = Image.fromarray(rgba, "RGBA")
    box_w, box_h = box
    scale = min(box_w / max(1, pil.width), box_h / max(1, pil.height))
    size = max(1, round(pil.width * scale)), max(1, round(pil.height * scale))
    fitted = pil.resize(size, LANCZOS)
    tile = Image.new("RGBA", box, (0, 0, 0, 0))
    tile.alpha_composite(fitted, ((box_w - size[0]) // 2, box_h - size[1]))
    return tile


def build_front_back_panels(std_path):
    front_crop = extract_rgba(std_path)
    if front_crop is None:
        raise RuntimeError("正反面图缺少可识别的参考图产品")
    front = _three_view_tile(front_crop, box=TWO_VIEW_ART_BOX)
    if front is None:
        raise RuntimeError("正反面图产品面板合成失败")
    back = front.transpose(_FLIP_LEFT_RIGHT)
    return front, back


def compose_front_back_plate(std_path, out_path, include_badges=False):
    """Front and its exact mirrored back, stacked, each captioned.

    The plate explains itself instead of leaving two silent pictures: the
    top row is labelled "Front View", the mirrored bottom row "Back View",
    and (optionally) the two product badges sit in the header.
    """
    front, back = build_front_back_panels(std_path)
    width, height = TWO_VIEW_CANVAS
    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    for index, tile in enumerate((front, back)):
        row_top = index * TWO_VIEW_ROW_HEIGHT
        center_x = width / 2.0
        x = int(round(center_x - tile.width / 2.0))
        y = row_top + TWO_VIEW_ART_TOP + TWO_VIEW_ART_BOX[1] - tile.height
        alpha_box = tile.getchannel("A").getbbox()
        art_width = alpha_box[2] - alpha_box[0] if alpha_box else TWO_VIEW_ART_BOX[0]
        shadow_half = max(90, min(180, art_width * 0.34))
        baseline = row_top + TWO_VIEW_BASELINE
        draw.ellipse([center_x - shadow_half, baseline - 8, center_x + shadow_half, baseline + 16],
                     fill=(246, 246, 246))
        canvas.paste(tile, (x, y), tile)

    scale = width / 1024.0
    if include_badges:
        title = load_font(ARIALBD, 34, scale)
        draw.text((30 * scale, 14 * scale), BADGE_L, font=title, fill=INK)
        right_w = draw.textlength(BADGE_R, font=title)
        draw.text((width - 30 * scale - right_w, 14 * scale), BADGE_R, font=title, fill=INK)

    # 正反面说明文字：与图片一一对应，避免看图时无从判断哪张是背面。
    caption = load_font(ARIALBD, 30, scale)
    for index, label in enumerate(VIEW_LABELS):
        center_y = index * TWO_VIEW_ROW_HEIGHT + TWO_VIEW_BASELINE + TWO_VIEW_LABEL_GAP
        draw.text((width / 2.0, center_y), label, font=caption, fill=INK, anchor="mm")
    canvas.save(out_path)
    return True


# ---------------------------------------------------------------------------
# Size sheet (measurement arrows + SIZE NOTE)
# ---------------------------------------------------------------------------

def _dimension_label(label, cap_w, cap_h, font):
    pad = 4
    tile = Image.new("RGBA", (int(cap_w) + pad * 2, int(cap_h) + pad * 2), (0, 0, 0, 0))
    td = ImageDraw.Draw(tile)
    outline = tuple(INK) + (255,)
    td.rounded_rectangle([pad, pad, pad + cap_w, pad + cap_h],
                         radius=int(cap_h // 2), fill=(255, 255, 255, 255),
                         outline=outline, width=2)
    td.text((pad + cap_w / 2, pad + cap_h / 2), label, font=font, fill=outline, anchor="mm")
    return tile


def measurement_orientation(width, height):
    return "vertical" if height > width else "horizontal"


def make_size_sheet(std_path, out_path, size_cm=40):
    """One product with one longest-edge measurement (port of make_three_size_sheet)."""
    crop = extract_rgba(std_path)
    if crop is None:
        return False
    size = 1024
    rgba = Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGRA2RGBA))
    cw, ch = rgba.size
    orientation = measurement_orientation(cw, ch)
    canvas = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(canvas)
    f_title = load_font(ARIALBD, 34, 1.0)
    f_cap = load_font(ARIAL, 24, 1.0)
    f_note = load_font(ARIALBD, 23, 1.0)
    f_small = load_font(ARIAL, 19, 1.0)
    d.text((30, 34), BADGE_L, font=f_title, fill=INK)
    tw = d.textlength(BADGE_R, font=f_title)
    d.text((size - 30 - tw, 34), BADGE_R, font=f_title, fill=INK)

    longest = 430
    cx = size / 2
    bottom = 650
    sc = longest / max(cw, ch)
    nw, nh = max(1, int(cw * sc)), max(1, int(ch * sc))
    tile = rgba.resize((nw, nh), LANCZOS)
    d.ellipse([cx - nw * 0.36, bottom - 8, cx + nw * 0.36, bottom + 12], fill=(238, 238, 238))
    canvas.paste(tile, (int(cx - nw / 2), bottom - nh), tile)

    label = "%din/%dcm" % (round(size_cm / 2.54), size_cm)
    cap_w = d.textlength(label, font=f_cap) + 34
    cap_h = 44
    label_tile = _dimension_label(label, cap_w, cap_h, f_cap)
    if orientation == "vertical":
        top = bottom - nh
        line_x = min(size - cap_h / 2 - 18, cx + nw / 2 + cap_h / 2 + 22)
        d.line([(line_x, top), (line_x, bottom)], fill=INK, width=2)
        d.polygon([(line_x, top), (line_x - 8, top + 15), (line_x + 8, top + 15)], fill=INK)
        d.polygon([(line_x, bottom), (line_x - 8, bottom - 15), (line_x + 8, bottom - 15)], fill=INK)
        vertical_tile = label_tile.rotate(90, expand=True, resample=BICUBIC)
        mid_y = (top + bottom) / 2
        canvas.paste(vertical_tile,
                     (int(line_x - vertical_tile.width / 2), int(mid_y - vertical_tile.height / 2)),
                     vertical_tile)
    else:
        ly = 720
        half = cap_w / 2 + 42
        d.line([(cx - half, ly), (cx + half, ly)], fill=INK, width=2)
        d.polygon([(cx - half, ly), (cx - half + 15, ly - 8), (cx - half + 15, ly + 8)], fill=INK)
        d.polygon([(cx + half, ly), (cx + half - 15, ly - 8), (cx + half - 15, ly + 8)], fill=INK)
        canvas.paste(label_tile,
                     (int(cx - label_tile.width / 2), int(ly - label_tile.height / 2)),
                     label_tile)

    note_y = 814
    d.text((size / 2, note_y), "SIZE NOTE", font=f_note, fill=GREY, anchor="mm")
    nw_ = d.textlength("SIZE NOTE", font=f_note)
    for sign in (-1, 1):
        a = size / 2 + sign * (nw_ / 2 + 24)
        b = size / 2 + sign * (nw_ / 2 + 112)
        d.line([(a, note_y + 14), (b, note_y + 14)], fill=GREY, width=1)
    for i, text in enumerate((
        "Due to manual measurement and the elasticity of the pillow,",
        "please allow a size deviation of 1-5 cm (0.4-2 in).",
    )):
        d.text((size / 2, note_y + 52 + i * 28), text, font=f_small, fill=GREY, anchor="mm")
    canvas.save(out_path)
    return orientation


# ---------------------------------------------------------------------------
# Badges
# ---------------------------------------------------------------------------

def add_badges(path):
    """Two white capsule badges at the top of a finished product shot."""
    im = Image.open(path).convert("RGB")
    width, height = im.size
    d = ImageDraw.Draw(im)
    scale = width / 1024.0
    font = load_font(ARIALBD, 29, scale)
    ink = (24, 54, 105)

    def pill(text, left_align):
        bbox = d.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        px, py = int(20 * scale), int(13 * scale)
        w, h = tw + 2 * px, th + 2 * py
        x = int(22 * scale) if left_align else width - w - int(22 * scale)
        y = int(20 * scale)
        d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=(255, 255, 255))
        d.text((x + px, y + py - bbox[1]), text, font=font, fill=ink)

    pill(BADGE_L, True)
    pill(BADGE_R, False)
    im.save(path)
    return True
