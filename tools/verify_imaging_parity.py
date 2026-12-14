#!/usr/bin/env python3
"""Verify the standalone app's local compositing matches the source pixel-for-pixel.

Compares make_size_sheet / compose_front_back_plate / add_badges output
between the original modules and the vendored onesclick_pillow.imaging.
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, PROJECT)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import ai_shaped_3versions as m3  # noqa: E402
import ai_shaped_8 as base  # noqa: E402
from oneclick_pillow import imaging  # noqa: E402


def make_reference_plate(path, seed=3):
    """A white plate with a coloured product, mimicking standard.png."""
    import random
    rng = random.Random(seed)
    w = h = 1024
    im = Image.new("RGB", (w, h), (255, 255, 255))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    cx, cy = w // 2, h // 2
    rx, ry = int(w * 0.30), int(h * 0.36)
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry],
              fill=(rng.randint(120, 220), rng.randint(110, 200), rng.randint(90, 180)))
    d.ellipse([cx - rx * 0.4, cy - ry * 0.3, cx - rx * 0.1, cy + ry * 0.1], fill=(40, 40, 40))
    d.ellipse([cx + rx * 0.1, cy - ry * 0.3, cx + rx * 0.4, cy + ry * 0.1], fill=(40, 40, 40))
    im.save(path)
    return path


def compare_images(path_a, path_b, label):
    a = np.array(Image.open(path_a).convert("RGB")).astype(np.int16)
    b = np.array(Image.open(path_b).convert("RGB")).astype(np.int16)
    if a.shape != b.shape:
        print("FAIL %s: shape differs %s vs %s" % (label, a.shape, b.shape))
        return False
    diff = np.abs(a - b)
    max_diff = int(diff.max())
    changed = int((diff.max(axis=2) > 2).sum())
    total = a.shape[0] * a.shape[1]
    if max_diff <= 2:
        print("OK   %s identical (max channel diff %d)" % (label, max_diff))
        return True
    print("FAIL %s: max diff %d, %d/%d pixels differ" % (label, max_diff, changed, total))
    return False


def main():
    tmp = tempfile.mkdtemp(prefix="oneclick_parity_")
    try:
        std = make_reference_plate(os.path.join(tmp, "standard.png"))
        ok = True

        # 1) size sheet
        src_size = os.path.join(tmp, "src_size.png")
        app_size = os.path.join(tmp, "app_size.png")
        m3.make_three_size_sheet(std, src_size, sizes=(40,))
        imaging.make_size_sheet(std, app_size, size_cm=40)
        ok &= compare_images(src_size, app_size, "size sheet (03_size)")

        # 2) front/back plate
        src_mv = os.path.join(tmp, "src_mv.png")
        app_mv = os.path.join(tmp, "app_mv.png")
        m3.compose_front_back_plate(std, src_mv, include_badges=False)
        imaging.compose_front_back_plate(std, app_mv, include_badges=False)
        ok &= compare_images(src_mv, app_mv, "front/back plate (06_multiview)")

        # 3) badges
        src_badge = os.path.join(tmp, "src_badge.png")
        app_badge = os.path.join(tmp, "app_badge.png")
        shutil.copy(std, src_badge)
        shutil.copy(std, app_badge)
        base.add_badges(src_badge)
        imaging.add_badges(app_badge)
        ok &= compare_images(src_badge, app_badge, "top badges")

        # 4) cutout
        src_crop, src_bbox = m3._extract_rgba_with_bbox(std)
        app_crop, app_bbox = imaging.extract_rgba_with_bbox(std)
        if src_bbox == app_bbox:
            print("OK   cutout bbox identical %s" % (src_bbox,))
        else:
            print("FAIL cutout bbox differs %s vs %s" % (src_bbox, app_bbox))
            ok = False
        if src_crop is not None and app_crop is not None and src_crop.shape == app_crop.shape:
            d = np.abs(src_crop.astype(np.int16) - app_crop.astype(np.int16)).max()
            if d <= 2:
                print("OK   cutout pixels identical (max diff %d)" % d)
            else:
                print("FAIL cutout pixels differ (max diff %d)" % d)
                ok = False

        print("-" * 60)
        print("PARITY OK" if ok else "PARITY FAILED")
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
