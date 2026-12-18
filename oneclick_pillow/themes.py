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


def build_theme(group_key, base_index, recipe_index, seed=0, outline_indices=None):
    """Compose one complete theme row.

    Mirrors pillow_theme_million._base_spec + _recipe_spec, then attaches the
    scene/woman/ambience fields the source normally pulls from versions_v4.
    """
    group = GROUP_BY_KEY.get(group_key)
    if not group:
        raise ValueError("未知主题分组: %s" % group_key)

    pairs = subject_pairs(group_key)
    profiles = profiles_for(group_key)
    if not pairs or not profiles:
        raise ValueError("主题分组缺少素材: %s" % group_key)

    profile_index = int(base_index) % len(profiles)
    subject_index = int(base_index) // len(profiles) % len(pairs)
    label_zh, subject_en = pairs[subject_index]
    profile = profiles[profile_index]
    profile_zh, profile_text = profile[0], profile[1]
    playful = bool(group.get("playful")) or (
        len(profile) > 2 and str(profile[2]) == "playful")

    subject = "a single recognizable %s, %s. %s %s" % (
        subject_en, profile_text, group.get("safety", ""), SAFE_SUBJECT_RULE
    )

    palette = PALETTES[int(recipe_index) % len(PALETTES)]
    composition = COMPOSITIONS[(int(recipe_index) // len(PALETTES)) % len(COMPOSITIONS)]
    surface = SURFACES[(int(recipe_index) // (len(PALETTES) * len(COMPOSITIONS))) % len(SURFACES)]
    recipe = "%s; %s; %s. %s" % (palette, composition, surface, SAFE_RECIPE_RULE)

    rng = random.Random(seed)
    ambience = rng.choice(AMBIENCES)
    women = [dict(rng.choice(WOMAN_PROFILES)) for _ in range(2)]

    base_id = "%s-b%04d" % (group_key, int(base_index) + 1)
    combo_id = "%s-r%03d" % (group_key, int(recipe_index))

    theme = {
        "key": "%s-%s" % (base_id, combo_id),
        "label": "%s·%s" % (label_zh, profile_zh),
        "group_key": group_key,
        "group_label": group.get("label", ""),
        "kind": group.get("kind", "animal"),
        "playful": playful,
        "variety_group": group.get("kind", "") if group.get("kind") in ("object_shape", "seasonal") else "",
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


def legacy_theme(index=0):
    """Return one of the original hand-written version rows."""
    row = LEGACY_VERSIONS[int(index) % len(LEGACY_VERSIONS)]
    theme = dict(row)
    theme.setdefault("women", [dict(p) for p in WOMAN_PROFILES[:2]])
    return ensure_outline(theme)
