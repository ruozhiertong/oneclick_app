#!/usr/bin/env python3
"""Verify the standalone app reproduces the original source's prompts exactly.

Runs the ORIGINAL pillow_gen functions and the standalone app's functions on
the same theme and compares the assembled prompts byte for byte.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..")
PROJECT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APP)
sys.path.insert(0, PROJECT)

import pillow_gen as src  # noqa: E402
from oneclick_pillow import prompts as app  # noqa: E402

THEMES = [
    {
        "key": "T1", "kind": "animal", "variety_group": "",
        "subject": "a photorealistic lifelike wildlife print of a single recognizable donkey, warm grey coat",
        "pose": "sitting upright, leaning toward the foreground",
        "ambience": "a warm contemporary home interior with soft diffused daylight",
        "scenes": ["s1", "s2", "s3", "s4"],
        "women": [
            ("a fair-skinned adult woman aged 24", "near a window", "an oval face"),
            ("a fair-skinned adult woman aged 26", "by a wall", "a heart-shaped face"),
        ],
        "outline_indices": [18, 2, 17],
        "outline_key": "outline-18-02-17",
        "creative_serial": 33412,
        "creative_hint": "",
    },
    {
        "key": "T2", "kind": "animal", "variety_group": "",
        "subject": "a THREE-TOED SLOTH: a shaggy brown-grey sloth with a pale cream face",
        "pose": "a relaxed CLINGING pose lying horizontally",
        "ambience": "a bright tropical sunroom with monstera leaves",
        "scenes": ["s1", "s2", "s3", "s4"],
        "women": [
            ("a fair-skinned adult woman aged 25", "on a bench", "an oval face"),
            ("a fair-skinned adult woman aged 27", "by a window", "a square face"),
        ],
        "outline_indices": [1, 3, 4],
        "outline_key": "outline-01-03-04",
        "creative_serial": 777,
        "creative_hint": "cute and lovable baby animal",
    },
    {
        "key": "T3", "kind": "object_shape", "variety_group": "object_shape",
        "subject": "a single recognizable lighthouse, tall and white with a red roof",
        "pose": "standing upright against a bright sky",
        "ambience": "a coastal living room with pale wood",
        "scenes": ["s1", "s2", "s3", "s4"],
        "women": [
            ("a fair-skinned adult woman aged 24", "on a bench", "an oval face"),
            ("a fair-skinned adult woman aged 26", "by a wall", "a round face"),
        ],
        "outline_indices": [5, 6, 7],
        "outline_key": "outline-05-06-07",
        "creative_serial": 20261201,
        "creative_hint": "",
    },
]


def source_standard_prompt(theme):
    """Reproduce pillow_gen.py:1540-1549 exactly."""
    subject = theme.get("subject") or theme.get("animal")
    if src._subject_kind(theme) == "animal":
        prompt = src.FAST_STANDARD_TEXT_ONLY_TMPL.format(animal=subject, pose=theme["pose"])
    else:
        prompt = src.FAST_STANDARD_OBJECT_TEXT_ONLY_TMPL.format(subject=subject, pose=theme["pose"])
    prompt += " " + src._fast_outline_description(theme)
    creative_hint = str(theme.get("creative_hint") or "").strip()
    style_lock = (
        src._style_lock_for_hint(creative_hint)
        if src._subject_kind(theme) == "animal"
        else src.FAST_OBJECT_STYLE_LOCK
    )
    if creative_hint:
        prompt += (
            " USER CREATIVE DIRECTION for the printed motif and overall look: " + creative_hint
            + ". Follow this direction while keeping exactly one shaped fabric pillow, "
              "a clean unbroken outline, and no added text, logo, watermark or badge."
        )
    if style_lock:
        prompt += " " + style_lock
    return prompt


def source_scene_prompts(theme, count=9):
    """Reproduce pillow_gen.py:1735-1757 exactly."""
    import ai_shaped_3versions as m3

    shots = m3.shots_for(theme)
    scene_layouts = (
        'The pillow rests naturally on the main surface in this same single setting, with only the props and details already described.',
        'The pillow stands upright against a simple backrest in this same single setting, with only the props and details already described.',
        'The pillow lies at a relaxed angle on a low surface in this same single setting, beside a soft folded textile.',
        'A closer three-quarter view of the pillow in this same single setting, with the background softly out of focus.',
        'The pillow is seen from a slightly elevated angle in this same single setting, with a clear contact shadow.',
    )
    scene_slots = [slot for slot in shots if slot.endswith("_scene")]
    scene_slots.extend((s for s in src.EXTRA_SLOT_ORDER if s.endswith("_scene") if s not in shots))
    for scene_index, slot in enumerate(scene_slots):
        shots[slot] = scene_layouts[scene_index % len(scene_layouts)]

    prefix = src.FAST_SCENE_PREFIX_TMPL.format(ambience=theme["ambience"])
    slot_order = (src.SLOT_ORDER + src.EXTRA_SLOT_ORDER)[: count - 1]
    out = {}
    for slot, text in shots.items():
        if slot not in slot_order:
            continue
        if text is None or slot in ("03_size", "06_multiview"):
            continue
        guard = src.FAST_SINGLE_PRODUCT_SCENE_RULE
        shape_lock = src.FAST_GROUP_SILHOUETTE_SCENE_RULE + " SILHOUETTE ID: " + str(theme.get("outline_key") or "group-lock") + "."
        scale = src.FAST_SCALE_RULE
        prompt = prefix + scale + src._fast_scene_text(slot, text) + " " + shape_lock + " " + guard
        out[slot] = prompt
    return out


def main():
    failures = 0
    checks = 0

    for theme in THEMES:
        label = theme["key"]

        a = source_standard_prompt(theme)
        b = app.standard_prompt(theme)
        checks += 1
        if a == b:
            print("OK   %s standard prompt identical (%d chars)" % (label, len(a)))
        else:
            failures += 1
            print("FAIL %s standard prompt differs" % label)
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    print("     first diff at %d:\n     src: %r\n     app: %r" % (i, a[i:i+90], b[i:i+90]))
                    break
            else:
                print("     length differs: src=%d app=%d" % (len(a), len(b)))

        sa = source_scene_prompts(theme)
        _slots, sb = app.scene_prompts(theme, count=9)
        for slot in sorted(set(sa) | set(sb)):
            checks += 1
            if sa.get(slot) == sb.get(slot):
                print("OK   %s scene %-9s identical (%d chars)" % (label, slot, len(sa.get(slot) or "")))
            else:
                failures += 1
                print("FAIL %s scene %s differs" % (label, slot))
                x, y = sa.get(slot) or "", sb.get(slot) or ""
                for i, (cx, cy) in enumerate(zip(x, y)):
                    if cx != cy:
                        print("     first diff at %d:\n     src: %r\n     app: %r" % (i, x[i:i+90], y[i:i+90]))
                        break
                else:
                    print("     length differs: src=%d app=%d" % (len(x), len(y)))

    print("-" * 66)
    print("checks: %d   failures: %d" % (checks, failures))
    if failures:
        raise SystemExit(1)
    print("ALL PROMPTS BYTE-IDENTICAL TO SOURCE")


if __name__ == "__main__":
    main()
