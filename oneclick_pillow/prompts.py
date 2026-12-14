"""Prompt assembly — faithful port of pillow_gen.py's two-stage prompt builder.

Mirrors:
  pillow_gen.py:1534-1550   standard image prompt
  pillow_gen.py:1735-1757   scene prompts
  pillow_gen.py:766-772     outline blueprint text
  pillow_gen.py:369-404     outline description
  pillow_gen.py:61-69       style lock selection

Every English string comes from prompt_data.py, which is extracted verbatim
from the original source by tools/extract_prompt_data.py.
"""

from . import prompt_data as D

# ---------------------------------------------------------------------------
# Optional quality upgrades (off by default = byte-identical to the source).
# ---------------------------------------------------------------------------

FULL_BLEED_ARTWORK_RULE = (
    "FULL-BLEED ARTWORK LOCK — THE PRINT IS THE PRODUCT: the entire front face of the "
    "shaped cushion, all the way to the cut edge, is filled by the printed subject own "
    "artwork (fur, skin, colours, pattern). The outer contour follows the printed subject "
    "itself, so the subject fills the whole pillow with no separate fabric body behind it. "
    "NO blank, cream, ivory, white or unprinted fabric margin, border, frame or piping may "
    "appear between the artwork and the cut edge. The edge colour must continue the adjacent "
    "print colour, never switch to plain fabric. Do not show a stitched fabric flange, a "
    "cloth lip, or a pale raw fabric rim. Any seam is a hairline colour-matched stitch lying "
    "inside the print, never a visible band. A plain white or cream border around the subject "
    "is FORBIDDEN: the artwork reaches the very edge, exactly like the reference product."
)

SUBJECT_IS_THE_SILHOUETTE_RULE = (
    "SUBJECT IS THE PILLOW — ZERO BACKGROUND MARGIN ON THE PRODUCT: the animal subject does "
    "not sit inside the pillow; the animal IS the pillow. The die-cut outer edge coincides "
    "exactly with the animal's own natural body outline: fur, skin and colour run all the way "
    "to the seam at 100 percent of the perimeter. There is no separate blank pillow body, no "
    "pale fabric foundation, and no white halo around the animal. The animal's body fills the "
    "entire cushion from centre to edge, edge to edge, in every direction; nothing of the "
    "cushion is left unprinted. Any white in the image belongs only to the surrounding "
    "background and must never appear as a band, rim or outline on the cushion itself. The cut "
    "edge is the animal's silhouette — where the animal ends, the pillow ends — exactly like "
    "the reference product."
)

SMOOTH_CONTOUR_RULE = (
    "SMOOTH CONTOUR LOCK — ONE FLOWING CURVE, NEVER JAGGED: the die-cut outer perimeter must "
    "be a single smooth, clean, continuously flowing curved line, like a precisely laser-cut "
    "template. The silhouette is made of long gentle arcs and soft rounded transitions only. "
    "ABSOLUTELY NO scalloped, sawtooth, zigzag, serrated, rippled, wavy, bumpy, notched, "
    "crenellated or frayed edge; NO repeated small humps or bumps running along the border; no "
    "pixelated stair-steps; no tufts of fur, feather tips or spikes poking out from the cut "
    "edge. Round every transition with a wide smooth radius. The body mass is one broad smooth "
    "continuously filled shape whose rounded perimeter still follows this specific animal; "
    "ears, paws, tail and snout, where they define the outline, are blended into the smooth "
    "curve with generous rounded joins rather than sharp corners or little bumps. The outline "
    "reads as one unbroken clean smooth curve from every angle, like a precisely laser-cut "
    "template. Keep this exact smooth contour in every image of the product group."
)


class Upgrades:
    """Toggleable prompt upgrades layered on top of the source behaviour."""

    def __init__(self, full_bleed=False, subject_is_pillow=False, smooth_contour=False):
        self.full_bleed = bool(full_bleed)
        self.subject_is_pillow = bool(subject_is_pillow)
        self.smooth_contour = bool(smooth_contour)

    @classmethod
    def from_flags(cls, flags):
        return cls(
            full_bleed="full_bleed" in flags,
            subject_is_pillow="subject_is_pillow" in flags,
            smooth_contour="smooth_contour" in flags,
        )

    @property
    def any(self):
        return self.full_bleed or self.subject_is_pillow or self.smooth_contour


# ---------------------------------------------------------------------------
# Theme helpers
# ---------------------------------------------------------------------------

def subject_kind(theme):
    """pillow_gen._subject_kind"""
    variety_group = str(theme.get("variety_group") or "").strip().lower()
    if variety_group in ("object_shape", "seasonal"):
        return variety_group
    kind = str(theme.get("kind") or "").strip().lower()
    if kind == "seasonal":
        return "seasonal"
    if kind == "shape_catalog":
        return "object_shape"
    return "animal"


def decode_indices(serial, sizes, salt=0):
    """pillow_gen._decode_indices"""
    value = max(0, int(serial)) + int(salt)
    result = []
    for size in sizes:
        size = max(1, int(size))
        result.append(value % size)
        value //= size
    return tuple(result)


def style_lock_for_hint(creative_hint):
    """pillow_gen._style_lock_for_hint — returns '' when cartoon is requested."""
    low = str(creative_hint or "").strip().lower()
    explicitly_avoided = any((term in low for term in D.NO_CARTOON_STYLE_TERMS))
    explicitly_requested = any((term in low for term in D.CARTOON_STYLE_TERMS))
    if explicitly_requested and not explicitly_avoided:
        return ""
    return D.NATURAL_PRINT_STYLE_RULE


def outline_blueprint_text(indices, key="", rule=None):
    """pillow_gen._outline_blueprint_text (pillow_gen.py:766-772)"""
    crown, mass, base = tuple(int(v) for v in indices)
    key = str(key or "outline-%02d-%02d-%02d" % (crown, mass, base))
    rule = str(rule or D.PRODUCTION_SAFE_OUTLINE_RULE)
    return (
        rule + " UNIQUE PHYSICAL DIE-CUT SILHOUETTE [%s]: " % key
        + "SUBJECT-SHAPED DIE-CUT BLUEPRINT: derive the distinctive "
        + "top, side and base perimeter directly from the printed subject; "
        + D.OUTLINE_CROWN_VARIANTS[crown] + ". "
        + "BODY PROPORTION: shape the overall mass as %s. " % D.OUTLINE_MASS_VARIANTS[mass] + ". "
        + D.OUTLINE_BASE_VARIANTS[base] + ". "
        + "The contour must visibly belong to this subject and must not become "
        + "a generic round or dome pillow. Keep this exact outer contour for "
        + "every image of this product group."
    )


def outline_description(row):
    """pillow_gen._fast_outline_description (pillow_gen.py:369-404)"""
    row = row if isinstance(row, dict) else {}
    key = str(row.get("outline_key") or "").strip()
    kind = subject_kind(row)
    outline_rule = (
        D.FAST_OBJECT_PRODUCTION_SAFE_OUTLINE_RULE
        if kind in ("object_shape", "seasonal")
        else D.FAST_PRODUCTION_SAFE_OUTLINE_RULE
    )
    outline_rule += " " + D.TIGHT_EDGE_REALISM_RULE
    indices = row.get("outline_indices")
    if kind == "animal":
        outline_rule += " " + D.ANIMAL_APPENDAGE_FUSION_RULE
    parsed = None
    try:
        candidate = tuple(int(v) for v in indices)
        if len(candidate) == 3:
            if 0 <= candidate[0] < len(D.OUTLINE_CROWN_VARIANTS):
                if 0 <= candidate[1] < len(D.OUTLINE_MASS_VARIANTS):
                    if 0 <= candidate[2] < len(D.OUTLINE_BASE_VARIANTS):
                        parsed = candidate
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        try:
            serial = int(row.get("creative_serial"))
        except (TypeError, ValueError):
            serial = None
        if serial is not None:
            sizes = (
                len(D.OUTLINE_CROWN_VARIANTS),
                len(D.OUTLINE_MASS_VARIANTS),
                len(D.OUTLINE_BASE_VARIANTS),
            )
            parsed = decode_indices(serial, sizes, 271829)
            key = key or "outline-%02d-%02d-%02d" % parsed
    if parsed is None:
        return (
            outline_rule
            + " UNIQUE PHYSICAL DIE-CUT SILHOUETTE [%s]: keep the saved product-group "
              "contour exactly in every image." % (key or "outline-locked")
        )
    return outline_blueprint_text(parsed, key, outline_rule)


# ---------------------------------------------------------------------------
# Stage 1 — standard image prompt
# ---------------------------------------------------------------------------

def standard_prompt(theme, upgrades=None):
    """Build the standard (white background) product prompt.

    Port of pillow_gen.py:1540-1549.
    """
    upgrades = upgrades or Upgrades()
    kind = subject_kind(theme)
    subject = theme.get("subject") or theme.get("animal") or ""
    pose = theme.get("pose") or ""
    creative_hint = str(theme.get("creative_hint") or "").strip()

    if kind == "animal":
        prompt = D.FAST_STANDARD_TEXT_ONLY_TMPL.format(animal=subject, pose=pose)
    else:
        prompt = D.FAST_STANDARD_OBJECT_TEXT_ONLY_TMPL.format(subject=subject, pose=pose)

    if upgrades.full_bleed:
        prompt += " " + FULL_BLEED_ARTWORK_RULE

    prompt += " " + outline_description(theme)

    style_lock = style_lock_for_hint(creative_hint) if kind == "animal" else D.FAST_OBJECT_STYLE_LOCK
    if creative_hint:
        prompt += (
            " USER CREATIVE DIRECTION for the printed motif and overall look: " + creative_hint
            + ". Follow this direction while keeping exactly one shaped fabric pillow, "
              "a clean unbroken outline, and no added text, logo, watermark or badge."
        )
    if style_lock:
        prompt += " " + style_lock

    if upgrades.subject_is_pillow:
        prompt += " " + SUBJECT_IS_THE_SILHOUETTE_RULE
    if upgrades.smooth_contour:
        prompt += " " + SMOOTH_CONTOUR_RULE

    return prompt


# ---------------------------------------------------------------------------
# Stage 2 — scene prompts
# ---------------------------------------------------------------------------

def _fast_scene_text(slot, text):
    """pillow_gen._fast_scene_text (pillow_gen.py:355-367)"""
    text = str(text or "")
    if slot not in ("04_woman", "05_woman"):
        return text
    end = "NO mature-mother styling. "
    if end not in text:
        return text
    person_text = text.split(end, 1)[1]
    pose_at = person_text.find(" She holds the shaped FABRIC PILLOW")
    if pose_at >= 0:
        person_text = person_text[:pose_at]
    return (
        "ONE COMPLETELY DIFFERENT BEAUTIFUL YOUNG ADULT WOMAN (AGE 23-30), never the same face, "
        "hairstyle, body type or outfit as previous shots. HER SKIN TONE IS A HARD REQUIREMENT: "
        "FAIR, PALE, LIGHT-SKINNED WHITE COMPLEXION. She must CLEARLY READ AS A WHITE YOUNG ADULT "
        "WOMAN and never have tan, medium, brown, dark or olive skin. MODEST DRESS CODE IS "
        "MANDATORY: HIGH CLOSED NECKLINE, chest and collarbone fully covered by fabric, no "
        "cleavage, low-cut, exposed skin below the neck, revealing or tight outfit. She must "
        "look clearly young, fresh and beautiful, never middle-aged or elderly, with no grey "
        "hair, deep wrinkles or weathered skin. "
        + person_text.strip()
        + " She holds the printed shaped pillow in both forearms against her fully covered "
          "chest, naturally and modestly. Keep the whole printed face visible, sharp and "
          "unobstructed. The real 40 cm / 16 inch cushion must look small relative to her adult "
          "torso, never a giant body pillow."
    )


def shots_for(theme):
    """ai_shaped_3versions.shots_for (ai_shaped_3versions.py:201-210)

    The source stores `women` as 3-tuples (woman, place, face); dicts with the
    same keys are also accepted here for convenience.
    """
    def unpack(item):
        if isinstance(item, dict):
            return item.get("woman", ""), item.get("place", ""), item.get("face") or "an oval face"
        item = list(item)
        if len(item) == 3:
            return item[0], item[1], item[2]
        return item[0], item[1], "an oval face"

    women = theme.get("women") or []
    w1, p1, f1 = unpack(women[0]) if len(women) > 0 else ("a fair-skinned adult woman", "in a bright living room", "an oval face")
    w2, p2, f2 = unpack(women[1]) if len(women) > 1 else ("a fair-skinned adult woman", "near a window", "an oval face")
    scenes = theme.get("scenes") or []
    tmpl = D.WOMAN_TMPL
    return {
        "01_scene": scenes[0] if len(scenes) > 0 else D.SCENE_LAYOUTS[0],
        "02_scene": scenes[1] if len(scenes) > 1 else D.SCENE_LAYOUTS[1],
        "03_size": None,
        "04_woman": tmpl.format(woman=w1, place=p1, face=f1),
        "05_woman": tmpl.format(woman=w2, place=p2, face=f2),
        "06_multiview": None,
        "07_scene": scenes[2] if len(scenes) > 2 else D.SCENE_LAYOUTS[2],
        "08_scene": scenes[3] if len(scenes) > 3 else D.SCENE_LAYOUTS[3],
    }


def scene_prompts(theme, count=9, use_scene_layouts=True, upgrades=None):
    """Build scene prompts. Port of pillow_gen.py:1735-1757.

    Returns (slots, {slot: prompt}).
    """
    upgrades = upgrades or Upgrades()
    if count < 7 or count > 10:
        raise ValueError("每组张数只能是 7-10 张")
    slots = (D.SLOT_ORDER + D.EXTRA_SLOT_ORDER)[: count - 1]
    shots = shots_for(theme)

    # The source overwrites theme scene texts with generic layouts (pillow_gen.py:1735-1740).
    if use_scene_layouts:
        scene_slots = [s for s in shots if s.endswith("_scene")]
        scene_slots.extend(
            (s for s in D.EXTRA_SLOT_ORDER if s.endswith("_scene") and s not in shots)
        )
        for index, slot in enumerate(scene_slots):
            shots[slot] = D.SCENE_LAYOUTS[index % len(D.SCENE_LAYOUTS)]

    prefix = D.FAST_SCENE_PREFIX_TMPL.format(ambience=theme.get("ambience") or "")
    outline_key = str(theme.get("outline_key") or "group-lock")

    out = {}
    for slot in slots:
        if slot in ("03_size", "06_multiview"):
            continue
        text = shots.get(slot)
        if text is None:
            continue
        prompt = (
            prefix
            + D.FAST_SCALE_RULE
            + _fast_scene_text(slot, text)
            + " "
            + D.FAST_GROUP_SILHOUETTE_SCENE_RULE
            + " SILHOUETTE ID: " + outline_key + "."
            + " " + D.FAST_SINGLE_PRODUCT_SCENE_RULE
        )
        if upgrades.subject_is_pillow:
            prompt += " " + SUBJECT_IS_THE_SILHOUETTE_RULE
        if upgrades.smooth_contour:
            prompt += " " + SMOOTH_CONTOUR_RULE
        out[slot] = prompt
    return slots, out
