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

import random
import re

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

SOLID_INTERIOR_RULE = (
    "SOLID INTERIOR LOCK — NO HOLES, NO OPEN GAPS: the printed subject is ONE complete "
    "solid shape whose interior is fully filled by the subject itself. NO hollow cut-outs, "
    "NO open rings, NO see-through holes, NO negative-space windows or gaps inside the body, "
    "and no background showing through any part of the subject. Handles, straps, loops, "
    "ears, horns, tails and legs must be FUSED into the body: the area under a handle, or "
    "between a limb and the body, is filled with the same printed fabric as one padded "
    "mass, never an open arch or bridge with background visible underneath. Eyes, patterns "
    "and inner details are printed colour and shading on one continuous filled surface, "
    "never real openings through the pillow."
)

# Style locks used when the theme picks one of the global "playful" profiles
# (exaggerated / comedic / bold-colour). They keep the product photoreal and
# production-safe while allowing the fun look the normal locks forbid.
PLAYFUL_ANIMAL_LOCK = (
    "PLAYFUL PRINT STYLE LOCK: a bold, funny print for a fun home-decor product. Keep the animal's "
    "species (or both halves of a deliberate animal or food fusion) clearly recognizable, but "
    "exaggerate it on purpose: extra-large bright expressive eyes, a wide open-mouth grin or laughing "
    "face, lively comedic body language and a vivid high-saturation colour palette. Crisp thick "
    "shapes, clean flat printed colour areas and confident contrast, still printed on one closed "
    "fabric pillow. Never a licensed character, mascot costume, text, logo or watermark."
)

PLAYFUL_OBJECT_LOCK = (
    "BOLD PLAYFUL PRINT STYLE LOCK: photoreal printed artwork for a shaped home-decor product with "
    "deliberately exaggerated, comedic proportions and a vivid, high-saturation colourway. Keep the "
    "object clearly readable as the real product with believable materials, crisp thick silhouette "
    "shapes and clean flat printed colour blocks. Big friendly expressions are welcome where the "
    "subject has a face. No licensed characters, no readable text, no brand marks."
)

# Cosmetic-only micro variations appended to the standard prompt so that two
# takes with the same theme never come back pixel-identical. Pose / light /
# mood phrases are shared; colour and print-style phrases are split by subject
# kind because the object lock forbids illustration, storybook and poster
# treatments that the animal (natural-history) lock allows.
_SALT_POSE = (
    "head turned about four degrees to the left, eyes looking slightly toward the camera",
    "head turned about four degrees to the right with a calmer, more neutral expression",
    "a touch more fill light from the front-right, softening the shadow under the chin",
    "a marginally deeper contact shadow directly beneath the pillow",
    "about two percent more white margin above the head, the subject sitting a hair lower",
    "a slightly finer twill weave with a softer matte sheen",
    "a marginally warmer white balance while the studio background stays neutral white",
    "the seam stitch one shade deeper than the adjacent print colour",
    "ear tips rounded a little further for a softer silhouette",
    "eyes slightly larger and rounder with a gentle pleased expression",
    "a slightly longer, softer faux-fur pile that still follows the same print",
    "the subject framed about two percent smaller inside the same square canvas",
    "a marginally cooler, cleaner white background from the same seamless studio",
    "one extra soft highlight along the upper contour, as if from the same key light",
    "a subtly stronger fabric compression where the pillow meets the floor",
    "the muzzle a touch softer and the cheek fur a little fluffier",
)

_SALT_MOOD = (
    "an overall calmer, cosier mood with the same product framing",
    "a brighter, airier studio mood while the background stays seamless white",
    "a soft morning-light mood without changing the studio setup",
    "a crisper catalogue mood with slightly firmer shadows",
    "a slightly dreamier mood with softer highlight roll-off",
    "a quiet, premium boutique-shop mood with restrained styling",
)

_SALT_COLOUR_ANIMAL = (
    "the print palette nudged slightly warmer, like sun-warmed clay, keeping the same hues",
    "a marginally cooler print palette with a trace more blue in the shaded fur",
    "print colours slightly more saturated while the studio background stays neutral white",
    "print colours a little softer and more muted, with gentler contrast between tones",
    "one accent tone in the print deepened toward rich terracotta",
    "one accent tone in the print shifted toward deeper teal-green",
    "the print highlights kept creamy rather than pure white, all shadows still clean",
    "a slightly wider tonal range in the print, from soft warm highlights to cool shadows",
)

_SALT_PRINT_ANIMAL = (
    "crisper, finer fur strokes in the print for a more detailed natural-history plate feel",
    "a slightly softer watercolour-like print texture while every species detail stays readable",
    "a gently vintage natural-history plate feel with subtle paper-like grain inside the artwork",
    "a slightly more painterly print with soft brush-like shading, the pillow itself still a real photograph",
    "a slightly bolder ink line around the eyes and nose, like a classic field-guide plate",
)

_SALT_PRINT_OBJECT = (
    "a crisper, more finely detailed print with clean colour separations",
    "a slightly more embossed, tactile print surface with visible ink depth",
    "slightly richer ink coverage with a deeper, velvety print surface",
    "a subtly linen-textured print where the ink follows the weave",
)

_SALT_LIGHT_OBJECT = (
    "a marginally warmer colour temperature under the same neutral studio light",
    "a slightly cooler, crisper studio light while the background stays neutral white",
    "a hair more contrast in the contact shadow without changing the framing",
)

STANDARD_VARIATION_SALT = _SALT_POSE + _SALT_MOOD


def variation_pool(kind=None):
    """Salt phrases valid for a subject kind ('animal' / 'object_shape' / 'seasonal')."""
    if kind == "animal":
        return STANDARD_VARIATION_SALT + _SALT_COLOUR_ANIMAL + _SALT_PRINT_ANIMAL
    if kind:
        return STANDARD_VARIATION_SALT + _SALT_PRINT_OBJECT + _SALT_LIGHT_OBJECT
    return STANDARD_VARIATION_SALT


def pick_variation(kind=None, rng=None):
    """Return one micro-variation phrase for a fresh standard-image take."""
    picker = rng.choice if rng is not None else random.choice
    return picker(variation_pool(kind))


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


class StandardOptions:
    """GUI 可自定义的标准图拍摄参数，留空即使用模板默认值。"""

    def __init__(self, backdrop="", light="", lens="", scale=0, extra=""):
        self.backdrop = str(backdrop or "").strip()
        self.light = str(light or "").strip()
        self.lens = str(lens or "").strip()
        try:
            self.scale = int(scale or 0)
        except (TypeError, ValueError):
            self.scale = 0
        self.scale = self.scale if 10 <= self.scale <= 95 else 0
        self.extra = str(extra or "").strip()

    @classmethod
    def from_mapping(cls, data):
        data = data or {}
        return cls(
            backdrop=data.get("backdrop"),
            light=data.get("light"),
            lens=data.get("lens"),
            scale=data.get("scale"),
            extra=data.get("extra"),
        )

    @property
    def any(self):
        return bool(self.backdrop or self.light or self.lens or self.scale or self.extra)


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

# 用户「禁止出现的内容」里常见的祈使前缀：剥掉后统一并入否定列表，
# 这样填「仿刺绣」或「避免仿刺绣」都能得到同一个含义。
_AVOID_PREFIXES = ("避免出现", "避免", "不要出现", "不要", "不得出现", "不得",
                   "杜绝", "禁止出现", "禁止", "防止", "勿出现", "勿", "不可",
                   "avoid ", "no ", "never ", "without ", "don't ", "do not ")


def _avoid_terms(text):
    """把用户填写的禁止项拆成条目，并剥掉祈使前缀。"""
    terms = []
    for raw in re.split(r"[,，、;；\n]+", str(text or "")):
        term = raw.strip().strip("。.！!；;").strip()
        low = term.lower()
        for prefix in _AVOID_PREFIXES:
            if low.startswith(prefix):
                term = term[len(prefix):].strip()
                low = term.lower()
        if term:
            terms.append(term)
    return terms


def _avoid_clause(theme):
    """禁止段的提示词片段，没有填写时返回空串。"""
    terms = _avoid_terms(theme.get("avoid"))
    if not terms:
        return ""
    return (" STRICTLY FORBIDDEN, never render any of these: "
            + ", ".join(terms) + ".")


def standard_prompt(theme, upgrades=None, variation="", options=None):
    """Build the standard (white background) product prompt.

    Port of pillow_gen.py:1540-1549. ``variation`` is an optional cosmetic
    phrase (see STANDARD_VARIATION_SALT) that makes each take different while
    keeping every product lock intact. ``options`` (StandardOptions) lets the
    GUI override the backdrop / light / lens / subject scale and append extra
    requirements; every default keeps the original text byte-identical.
    """
    upgrades = upgrades or Upgrades()
    options = options or StandardOptions()
    kind = subject_kind(theme)
    subject = theme.get("subject") or theme.get("animal") or ""
    pose = theme.get("pose") or ""
    creative_hint = str(theme.get("creative_hint") or "").strip()

    if kind == "animal":
        prompt = D.FAST_STANDARD_TEXT_ONLY_TMPL.format(animal=subject, pose=pose)
    else:
        prompt = D.FAST_STANDARD_OBJECT_TEXT_ONLY_TMPL.format(subject=subject, pose=pose)

    if options.backdrop:
        prompt = prompt.replace(
            "Use a pure white seamless studio backdrop with no gradient or shadow.",
            "Use %s." % options.backdrop.rstrip(". "))
    if options.light:
        prompt = prompt.replace(
            "soft even 45-degree light from upper left", options.light.rstrip(". "))
    if options.lens:
        prompt = prompt.replace(
            "50mm commercial product photo", options.lens.rstrip(". "))
    if options.scale:
        prompt = prompt.replace(
            "centered at about 72 percent of the frame",
            "centered at about %d percent of the frame" % options.scale)
    if options.extra:
        prompt += " ADDITIONAL REQUIREMENTS: " + options.extra.rstrip(". ") + "."

    if upgrades.full_bleed:
        prompt += " " + FULL_BLEED_ARTWORK_RULE

    prompt += " " + outline_description(theme)
    # 主体内部必须实心：不允许镂空、环形或背景从主体中间透出来。
    prompt += " " + SOLID_INTERIOR_RULE

    if theme.get("playful"):
        style_lock = PLAYFUL_ANIMAL_LOCK if kind == "animal" else PLAYFUL_OBJECT_LOCK
    elif kind == "animal":
        style_lock = style_lock_for_hint(creative_hint)
    else:
        style_lock = D.FAST_OBJECT_STYLE_LOCK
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
    if variation:
        prompt += (
            " MICRO VARIATION FOR THIS TAKE (cosmetic only, every lock above still applies): "
            + str(variation).strip() + "."
        )

    avoid = _avoid_clause(theme)
    if avoid:
        prompt += avoid

    return prompt


# ---------------------------------------------------------------------------
# Stage 2 — scene prompts
# ---------------------------------------------------------------------------

def _size_label(size_cm=40):
    """'40 cm / 16 inch' 形式的尺寸描述，跟随设置页的最长边。"""
    size_cm = int(size_cm)
    return "%d cm / %d inch" % (size_cm, int(round(size_cm / 2.54)))


# Stage-2 scale language depends on the product size band: a 40 cm accent
# cushion and a 100 cm body cushion cannot share the same "small in her arms"
# wording, otherwise the prompt contradicts itself (small + 100 cm).
_SCALE_SMALL_MAX_CM = 50
_SCALE_LARGE_MIN_CM = 80


def scale_band(size_cm=40):
    """典型尺寸档位：small(<=50) / medium(51-79) / large(>=80)。"""
    size = int(size_cm)
    if size <= _SCALE_SMALL_MAX_CM:
        return "small"
    if size < _SCALE_LARGE_MIN_CM:
        return "medium"
    return "large"


def _scale_rule(size_cm=40):
    """TRUE-TO-SCALE 段：按尺寸档位给出不同的家具参照。"""
    label = _size_label(size_cm)
    band = scale_band(size_cm)
    if band == "small":
        return (
            "TRUE-TO-SCALE SIZE IS CRITICAL: a real %s accent cushion must look small against "
            "furniture, about one third of a sofa seat width, never a large back cushion and "
            "never inflated to fill the frame. " % label
        )
    if band == "medium":
        return (
            "TRUE-TO-SCALE SIZE IS CRITICAL: a real %s cushion is a mid-size cushion, about half "
            "of a sofa seat width, clearly smaller than a large back cushion and never inflated "
            "to fill the frame. " % label
        )
    return (
        "TRUE-TO-SCALE SIZE IS CRITICAL: a real %s cushion is a large cushion, roughly one full "
        "sofa seat width or more, comparable to a large back cushion, and must still read as a "
        "real sewn product rather than an inflated prop. " % label
    )


_REAL_SCALE_HEAD = (
    "REAL-WORLD SCALE LOCK: this is a real sewn product whose longest side measures {label}. "
    "Keep the whole scene at true physical scale and never rescale the world to flatter the "
    "product. "
)
_REAL_SCALE_BODY = {
    "small": (
        "The cushion must read as a small accent cushion in an adult room: clearly smaller than a "
        "sofa back cushion, occupying only a modest part of a sofa or armchair seat, sitting as one "
        "small pillow among larger bedding pillows, and small in the woman's arms rather than a "
        "body pillow. "
    ),
    "medium": (
        "The cushion must read as a mid-size accent cushion: roughly half a sofa seat width, "
        "clearly smaller than a large back cushion, carried with both arms rather than one hand, "
        "and never inflated to fill the frame. "
    ),
    "large": (
        "The cushion must read as a genuinely large cushion: roughly one full sofa seat width or "
        "more, comparable to a large back cushion, spanning the woman's torso from chest to waist "
        "when she holds it with both arms, and still a real sewn product rather than an oversized "
        "prop or body pillow. "
    ),
}
_REAL_SCALE_TAIL = (
    "Never enlarge the pillow to fill the frame; never shrink, crop or push back the furniture, "
    "room or person to make the pillow look bigger; and never use forced perspective, miniature "
    "sets, oversized props, extreme wide angle or fisheye distortion. Place the cushion on the "
    "same floor or seat plane as the furniture it touches, with a believable contact shadow, "
    "correct occlusion and a consistent horizon, as if shot at a normal seated or standing eye "
    "height with a 35-50 mm lens look. Its thickness, seams and filling must read like a {cm} cm "
    "sewn pillow, never like a flat printed board. "
)


def _scale_lock(size_cm=40):
    return (
        _REAL_SCALE_HEAD.format(label=_size_label(size_cm))
        + _REAL_SCALE_BODY[scale_band(size_cm)]
        + _REAL_SCALE_TAIL.format(cm=int(size_cm))
    )


# The woman template ships with a fixed "must appear SMALL ... roughly the
# width of her chest" sentence, valid only for accent-size cushions.
_OLD_WOMAN_SCALE = (
    "TRUE-TO-SCALE SIZE IS CRITICAL: this is a real 40 cm / 16 inch product - it must appear "
    "SMALL relative to her adult torso, roughly the width of her chest, NOT oversized, NOT a "
    "giant body pillow, NOT exaggerated; do not make the product look bigger than it is. "
)


def _apply_woman_scale(text, size_cm=40):
    """按尺寸档位替换人物模板里的定尺寸句子，避免“100cm 却必须显小”的矛盾。"""
    label = _size_label(size_cm)
    band = scale_band(size_cm)
    if band == "small":
        new = _OLD_WOMAN_SCALE.replace("40 cm / 16 inch", label)
    elif band == "medium":
        new = (
            "TRUE-TO-SCALE SIZE IS CRITICAL: this is a real %s product - it must appear "
            "MEDIUM-SIZED against her adult torso, roughly the width of her shoulders, clearly "
            "smaller than a body pillow, NOT exaggerated; do not make the product look bigger "
            "than it is. " % label
        )
    else:
        new = (
            "TRUE-TO-SCALE SIZE IS CRITICAL: this is a real %s product - it is LARGE and must "
            "span her torso from chest to waist when held in both arms, roughly as wide as her "
            "shoulders or wider, comparable to a large back cushion, never shrunk into a small "
            "hand pillow. " % label
        )
    return str(text).replace(_OLD_WOMAN_SCALE, new)


def _fast_scene_text(slot, text, size_cm=40):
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

    label = _size_label(size_cm)
    band = scale_band(size_cm)
    if band == "large":
        hold = ("She holds the printed shaped pillow with both arms wrapped around it against her "
                "fully covered torso, naturally and modestly. ")
        size_tail = ("The real " + label + " cushion is large and must span her torso from chest "
                     "to waist in both arms, never shrunk into a small hand pillow.")
    elif band == "medium":
        hold = ("She holds the printed shaped pillow in both arms against her fully covered chest, "
                "naturally and modestly. ")
        size_tail = ("The real " + label + " cushion is mid-sized against her adult torso and "
                     "needs both arms, never a body pillow.")
    else:
        hold = ("She holds the printed shaped pillow in both forearms against her fully covered "
                "chest, naturally and modestly. ")
        size_tail = ("The real " + label + " cushion must look small relative to her adult torso, "
                     "never a giant body pillow.")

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
        + " " + hold
        + "Keep the whole printed face visible, sharp and unobstructed. "
        + size_tail
    )


def shots_for(theme, size_cm=40):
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
        "04_woman": _apply_woman_scale(tmpl.format(woman=w1, place=p1, face=f1), size_cm),
        "05_woman": _apply_woman_scale(tmpl.format(woman=w2, place=p2, face=f2), size_cm),
        "06_multiview": None,
        "07_scene": scenes[2] if len(scenes) > 2 else D.SCENE_LAYOUTS[2],
        "08_scene": scenes[3] if len(scenes) > 3 else D.SCENE_LAYOUTS[3],
    }


def scene_prompts(theme, count=9, use_scene_layouts=True, upgrades=None, size_cm=40):
    """Build scene prompts. Port of pillow_gen.py:1735-1757.

    ``size_cm`` is the longest side configured on the settings page; it is
    written into the scale rule and the woman prompts so the model renders the
    cushion at the real product size instead of a fixed 40 cm.

    Returns (slots, {slot: prompt}).
    """
    upgrades = upgrades or Upgrades()
    if count < 7 or count > 10:
        raise ValueError("每组张数只能是 7-10 张")
    slots = (D.SLOT_ORDER + D.EXTRA_SLOT_ORDER)[: count - 1]
    shots = shots_for(theme, size_cm=size_cm)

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
    scale_rule = _scale_rule(size_cm)
    scale_lock = _scale_lock(size_cm)
    avoid = _avoid_clause(theme)

    out = {}
    for slot in slots:
        if slot in ("03_size", "06_multiview"):
            continue
        text = shots.get(slot)
        if text is None:
            continue
        prompt = (
            prefix
            + scale_rule
            + scale_lock
            + _fast_scene_text(slot, text, size_cm=size_cm)
            + " "
            + D.FAST_GROUP_SILHOUETTE_SCENE_RULE
            + " SILHOUETTE ID: " + outline_key + "."
            + " " + D.FAST_SINGLE_PRODUCT_SCENE_RULE
        )
        if upgrades.subject_is_pillow:
            prompt += " " + SUBJECT_IS_THE_SILHOUETTE_RULE
        if upgrades.smooth_contour:
            prompt += " " + SMOOTH_CONTOUR_RULE
        if avoid:
            prompt += avoid
        out[slot] = prompt
    return slots, out
