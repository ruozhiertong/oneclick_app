"""Theme catalog — deterministic subject bank and outline selection.

Vendored from the project's pillow_theme_million.py (subject banks, profiles,
palettes) plus versions_v4.VERSIONS. The SQLite reservation ledger of the
original is intentionally NOT reproduced: it exists to hand out a different
subject to every paying customer, which is meaningless for a single-user
offline tool. Themes are instead selected by a seeded RNG so a given seed
always reproduces the same run.
"""

import json
import logging
import os
import random
from pathlib import Path

log = logging.getLogger("oneclick.themes")

HERE = Path(__file__).resolve().parent
BUNDLED_DATA_PATH = HERE / "theme_data.json"


def resolve_data_path():
    """优先读工作目录下的 theme_data.json，没有则用内置默认数据。

    这样想改主题词库时不必动程序目录：把 theme_data.json 放在启动
    程序的那个目录即可覆盖内置数据。
    """
    local = Path.cwd() / "theme_data.json"
    if local.is_file():
        return local
    return BUNDLED_DATA_PATH


DATA_PATH = resolve_data_path()
log.info("主题数据: %s%s", DATA_PATH,
         "" if DATA_PATH == BUNDLED_DATA_PATH else "（工作目录覆盖内置默认）")

with DATA_PATH.open(encoding="utf-8") as _fh:
    _DATA = json.load(_fh)

GROUPS = _DATA["groups"]
GROUP_BY_KEY = {row["key"]: row for row in GROUPS}
SUBJECT_BANKS = _DATA["subject_banks"]
PROFILE_SETS = _DATA["profile_sets"]
PALETTES = _DATA["palettes"]
COMPOSITIONS = _DATA["compositions"]
SURFACES = _DATA["surfaces"]
SAFE_SUBJECT_RULE = _DATA["safe_subject_rule"]
SAFE_RECIPE_RULE = _DATA["safe_recipe_rule"]
LEGACY_VERSIONS = _DATA["legacy_versions"]

AMBIENCES = _DATA["ambiences"]
WOMAN_PROFILES = _DATA["woman_profiles"]
# Styles shared by every group: exaggerated / comedic / bold-colour variants.
# Projects overriding theme_data.json may omit this key.
PLAYFUL_PROFILES = _DATA.get("playful_profiles") or []
# Palette and surface styles that work fine under the normal strict locks.
EXTRA_PROFILES = _DATA.get("extra_profiles") or []


def profiles_for(group_key):
    """分组自带风格 + 全局搞怪风格 + 全局质感风格。"""
    return (list(PROFILE_SETS.get(group_key) or [])
            + list(PLAYFUL_PROFILES) + list(EXTRA_PROFILES))


def _parse_bank(raw):
    """Turn the '中文|english\\n中文|english' bank string into pairs."""
    rows = []
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        zh, en = line.split("|", 1)
        rows.append((zh.strip(), en.strip()))
    return rows


def subject_pairs(group_key):
    return _parse_bank(SUBJECT_BANKS.get(group_key, ""))


def list_groups():
    return [{"key": g["key"], "no": g["no"], "label": g["label"], "kind": g["kind"]} for g in GROUPS]


# 虚拟分组：只在用户选了「AI 主题策划」且已经拿到 AI 主题时使用。
AI_GROUP_KEY = "ai"
AI_GROUP = {
    "key": AI_GROUP_KEY,
    "no": 0,
    "label": "AI 主题策划",
    "kind": "object_shape",
    "safety": (
        "Keep one readable printed subject fused into a single closed sewn shape, with no brand "
        "marks, readable text, watermarks or copyrighted character likeness."
    ),
}


def resolve_group(group_key):
    if group_key == AI_GROUP_KEY:
        return AI_GROUP
    return GROUP_BY_KEY.get(group_key)


def build_theme(group_key, base_index, recipe_index, seed=0, outline_indices=None,
                custom_subject=None, custom_label=None, custom_style=None,
                custom_style_label=None, custom_ambience=None,
                custom_palette=None, custom_composition=None, custom_surface=None,
                custom_woman=None, custom_woman_place=None, custom_woman_face=None,
                custom_kind=None, custom_avoid=None):
    """Compose one complete theme row.

    Mirrors pillow_theme_million._base_spec + _recipe_spec, then attaches the
    scene/woman/ambience fields the source normally pulls from versions_v4.
    """
    group = resolve_group(group_key)
    if not group:
        raise ValueError("未知主题分组: %s" % group_key)

    is_ai = group_key == AI_GROUP_KEY
    pairs = [] if is_ai else subject_pairs(group_key)
    profiles = profiles_for(group_key)
    if not profiles:
        raise ValueError("主题分组缺少素材: %s" % group_key)
    custom = str(custom_subject or "").strip()
    if not is_ai and not pairs:
        raise ValueError("主题分组缺少素材: %s" % group_key)
    if is_ai and not custom:
        raise ValueError("AI 主题缺少主体描述")

    profile_index = int(base_index) % len(profiles)
    profile = profiles[profile_index]
    profile_zh, profile_text = profile[0], profile[1]
    playful = bool(group.get("playful")) or (
        len(profile) > 2 and str(profile[2]) == "playful")

    if pairs:
        subject_index = int(base_index) // len(profiles) % len(pairs)
        label_zh, subject_en = pairs[subject_index]
    else:
        label_zh, subject_en = custom[:24], custom

    custom_style_text = str(custom_style or "").strip()
    if custom_style_text:
        profile_text = custom_style_text
        profile_zh = (str(custom_style_label or "").strip()
                      or _short_label(custom_style_text, 20))
        # 用户自定义风格时，只按分组级开关决定是否使用宽松风格锁。
        playful = bool(group.get("playful"))

    if custom:
        subject_en = custom
        label_zh = str(custom_label or "").strip() or _short_label(custom)
        head = custom if _has_cjk(custom) else "a single recognizable %s" % custom
    else:
        head = "a single recognizable %s" % subject_en

    subject = "%s, %s. %s %s" % (
        head, profile_text, group.get("safety", ""), SAFE_SUBJECT_RULE
    )

    palette = PALETTES[int(recipe_index) % len(PALETTES)]
    composition = COMPOSITIONS[(int(recipe_index) // len(PALETTES)) % len(COMPOSITIONS)]
    surface = SURFACES[(int(recipe_index) // (len(PALETTES) * len(COMPOSITIONS))) % len(SURFACES)]
    if str(custom_palette or "").strip():
        palette = str(custom_palette).strip()
    if str(custom_composition or "").strip():
        composition = str(custom_composition).strip()
    if str(custom_surface or "").strip():
        surface = str(custom_surface).strip()
    recipe = "%s; %s; %s. %s" % (palette, composition, surface, SAFE_RECIPE_RULE)

    rng = random.Random(seed)
    ambience = rng.choice(AMBIENCES)
    custom_ambience_text = str(custom_ambience or "").strip()
    if custom_ambience_text:
        ambience = custom_ambience_text
    women = [dict(rng.choice(WOMAN_PROFILES)) for _ in range(2)]
    woman_text = str(custom_woman or "").strip()
    place_text = str(custom_woman_place or "").strip()
    face_text = str(custom_woman_face or "").strip()
    if woman_text or place_text or face_text:
        for person in women:
            if woman_text:
                person["woman"] = woman_text
            if place_text:
                person["place"] = place_text
            if face_text:
                person["face"] = face_text

    base_id = "%s-b%04d" % (group_key, int(base_index) + 1)
    combo_id = "%s-r%03d" % (group_key, int(recipe_index))

    theme_kind = str(custom_kind or "").strip()
    if theme_kind not in ("animal", "object_shape", "seasonal"):
        theme_kind = group.get("kind", "animal")

    theme = {
        "key": "%s-%s" % (base_id, combo_id),
        "label": "%s·%s" % (label_zh, profile_zh),
        "group_key": group_key,
        "group_label": group.get("label", ""),
        "kind": theme_kind,
        "playful": playful,
        "variety_group": theme_kind if theme_kind in ("object_shape", "seasonal") else "",
        "subject": "%s %s" % (subject, recipe),
        "pose": composition,
        "ambience": ambience,
        "scenes": [
            "The pillow leans against the back rest of a sofa with a folded linen throw. No people, no hands.",
            "The pillow is propped against two sleeping pillows on a bed with a rumpled linen duvet. No people, no hands.",
            "The pillow lies flat on a wide window seat beside a folded throw, blurred view beyond. No people, no hands.",
            "The pillow is tucked into a hanging rattan chair with a pale cushion, warm light. No people, no hands.",
        ],
        "women": women,
        "outline_indices": list(outline_indices) if outline_indices else None,
        "outline_key": None,
        "avoid": str(custom_avoid or "").strip(),
        "creative_serial": int(seed),
        "creative_hint": "",
    }
    theme = ensure_outline(theme)
    return theme


def ensure_outline(theme):
    """Attach a stable outline_key, mirroring pillow_gen._ensure_outline."""
    from . import prompts

    indices = theme.get("outline_indices")
    if indices:
        crown, mass, base = (int(v) for v in indices)
        theme["outline_indices"] = [crown, mass, base]
        theme["outline_key"] = theme.get("outline_key") or "outline-%02d-%02d-%02d" % (crown, mass, base)
        return theme
    serial = theme.get("creative_serial")
    sizes = (
        len(prompts.D.OUTLINE_CROWN_VARIANTS),
        len(prompts.D.OUTLINE_MASS_VARIANTS),
        len(prompts.D.OUTLINE_BASE_VARIANTS),
    )
    parsed = prompts.decode_indices(int(serial or 0), sizes, 271829)
    theme["outline_indices"] = list(parsed)
    theme["outline_key"] = "outline-%02d-%02d-%02d" % parsed
    return theme


def _has_cjk(text):
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(text))


def _short_label(text, limit=24):
    """自定义主题的短标签：截断时尽量停在单词边界。"""
    text = str(text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if not _has_cjk(text) and " " in cut:
        trimmed = cut.rsplit(" ", 1)[0]
        if len(trimmed) >= 6:
            cut = trimmed
    return cut.rstrip(" ,.;:，、。；：")


def random_theme(group_key=None, seed=None):
    """Pick a random theme. Same seed -> same theme."""
    rng = random.Random(seed if seed is not None else random.randrange(1 << 30))
    if not group_key:
        group_key = rng.choice([g["key"] for g in GROUPS])
    pairs = subject_pairs(group_key)
    profiles = profiles_for(group_key)
    base_index = rng.randrange(len(pairs) * len(profiles))
    recipe_index = rng.randrange(128)
    return build_theme(group_key, base_index, recipe_index, seed=seed if seed is not None else rng.randrange(1 << 30))


def parse_outline(text):
    """把 "10-06-14" 解析成 (crown, mass, base) 并校验范围。"""
    from . import prompts

    parts = [p for p in str(text or "").replace("/", "-").split("-") if p.strip()]
    if len(parts) != 3:
        raise ValueError("轮廓编号格式应为 三段数字，例如 10-06-14")
    try:
        values = tuple(int(p) for p in parts)
    except ValueError:
        raise ValueError("轮廓编号必须是数字，例如 10-06-14")
    sizes = (len(prompts.D.OUTLINE_CROWN_VARIANTS),
             len(prompts.D.OUTLINE_MASS_VARIANTS),
             len(prompts.D.OUTLINE_BASE_VARIANTS))
    for name, value, size in zip(("顶部", "体块", "底部"), values, sizes):
        if not 0 <= value < size:
            raise ValueError("轮廓编号%s段超出范围（0-%d）" % (name, size - 1))
    return values


def custom_theme(group_key, subject="", seed=None, style="", ambience="",
                 palette="", composition="", surface="", outline="",
                 woman="", woman_place="", woman_face="", label="", kind="",
                 avoid=""):
    """User-supplied subject / style / ambience / recipe / outline / person.

    Any combination is allowed (all empty raises). Text may be Chinese or
    English; everything not supplied stays random, so repeat runs still differ.
    """
    subject = str(subject or "").strip()
    style = str(style or "").strip()
    ambience = str(ambience or "").strip()
    palette = str(palette or "").strip()
    composition = str(composition or "").strip()
    surface = str(surface or "").strip()
    outline = str(outline or "").strip()
    woman = str(woman or "").strip()
    woman_place = str(woman_place or "").strip()
    woman_face = str(woman_face or "").strip()
    fields = (subject, style, ambience, palette, composition, surface, outline,
              woman, woman_place, woman_face)
    if not any(fields):
        raise ValueError("自定义主题、风格、氛围、配色、构图、材质、轮廓或人物至少要填一项")
    outline_indices = parse_outline(outline) if outline else None
    rng = random.Random(seed if seed is not None else random.randrange(1 << 30))
    if not group_key:
        group_key = rng.choice([g["key"] for g in GROUPS])
    if group_key != AI_GROUP_KEY and group_key not in GROUP_BY_KEY:
        raise ValueError("未知主题分组: %s" % group_key)
    profiles = profiles_for(group_key)
    base_index = rng.randrange(max(1, len(profiles)))
    recipe_index = rng.randrange(128)
    return build_theme(group_key, base_index, recipe_index,
                       seed=seed if seed is not None else rng.randrange(1 << 30),
                       outline_indices=outline_indices,
                       custom_subject=subject or None,
                       custom_label=str(label or "").strip() or None,
                       custom_style=style or None,
                       custom_ambience=ambience or None,
                       custom_palette=palette or None,
                       custom_composition=composition or None,
                       custom_surface=surface or None,
                       custom_woman=woman or None,
                       custom_woman_place=woman_place or None,
                       custom_woman_face=woman_face or None,
                       custom_kind=str(kind or "").strip() or None,
                       custom_avoid=str(avoid or "").strip() or None)


def legacy_theme(index=0):
    """Return one of the original hand-written version rows."""
    row = LEGACY_VERSIONS[int(index) % len(LEGACY_VERSIONS)]
    theme = dict(row)
    theme.setdefault("women", [dict(p) for p in WOMAN_PROFILES[:2]])
    return ensure_outline(theme)
