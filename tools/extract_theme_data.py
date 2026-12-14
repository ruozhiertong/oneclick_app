#!/usr/bin/env python3
"""Extract theme data from the source tree into oneclick_pillow/theme_data.json.

Vendors:
  pillow_theme_million.py  groups, subject banks, profiles, palettes, rules
  versions_v4.py           the original hand-written version rows
  ai_shaped_3versions.py   scene ambience / woman pools
"""
import ast
import json
import os
import sys

SRC = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(SRC, "..", ".."))
sys.path.insert(0, PROJECT)

OUT = os.path.join(SRC, "..", "oneclick_pillow", "theme_data.json")

# Extra pools the source keeps in its own theme rows; assembled here so the
# standalone app can build a complete theme without the original files.
AMBIENCES = [
    "a warm contemporary home interior with natural textures and soft diffused daylight",
    "a bright tropical sunroom with monstera leaves and white iron framing",
    "a calm Scandinavian bedroom with pale wood and linen bedding",
    "a cosy reading nook with a woven basket and a knitted throw",
    "a sunlit studio corner with a plain plaster wall and a ceramic vase",
    "a bright modern living room with a linen sofa and a large window",
    "a soft pastel nursery corner with a low wooden shelf",
    "an airy loft with exposed brick, a wool rug and a paper lamp",
]

WOMAN_PROFILES = [
    {
        "woman": "a fair-skinned adult woman aged 25, long straight blonde hair",
        "place": "sits on a pale oak bench near a bright window",
        "face": "an oval face",
    },
    {
        "woman": "a fair-skinned adult woman aged 27, short dark curly hair",
        "place": "stands by a white plaster wall in soft morning light",
        "face": "a heart-shaped face",
    },
    {
        "woman": "a fair-skinned adult woman aged 24, shoulder-length auburn waves",
        "place": "sits on a linen armchair in a sunlit room",
        "face": "a softly square jaw",
    },
    {
        "woman": "a fair-skinned adult woman aged 29, dark hair in a loose low ponytail",
        "place": "stands beside a white-framed window in a bright apartment",
        "face": "a slim angular face",
    },
    {
        "woman": "a fair-skinned adult woman aged 26, honey blonde hair in a low bun",
        "place": "sits on a pale grey sofa in a minimal living room",
        "face": "a gentle oval face with high cheekbones",
    },
    {
        "woman": "a fair-skinned adult woman aged 30, light brown hair worn down",
        "place": "stands against a pale beige wall in soft daylight",
        "face": "a softly rounded face",
    },
]


def harvest(path, names):
    src = open(path, encoding="utf-8", errors="replace").read()
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in names:
                    try:
                        out[t.id] = ast.literal_eval(node.value)
                    except Exception:
                        pass
    return out


def main():
    million = harvest(
        os.path.join(PROJECT, "pillow_theme_million.py"),
        {
            "GROUPS",
            "SUBJECT_BANKS",
            "PET_PROFILES",
            "UNIVERSAL_PROFILES",
            "PALETTES",
            "COMPOSITIONS",
            "SURFACES",
            "SAFE_SUBJECT_RULE",
            "SAFE_RECIPE_RULE",
        },
    )
    if "GROUPS" not in million:
        raise SystemExit("Failed to read pillow_theme_million data")

    # PROFILE_SETS is an alias map (pets -> PET_PROFILES, others -> UNIVERSAL_PROFILES).
    profile_sets = {
        "pets": [list(p) for p in million["PET_PROFILES"]],
        "fantasy": [list(p) for p in million["UNIVERSAL_PROFILES"]],
        "ocean": [list(p) for p in million["UNIVERSAL_PROFILES"]],
        "festive": [list(p) for p in million["UNIVERSAL_PROFILES"]],
        "nature_cosmos": [list(p) for p in million["UNIVERSAL_PROFILES"]],
        "retro_trend": [list(p) for p in million["UNIVERSAL_PROFILES"]],
        "shaped_objects": [list(p) for p in million["UNIVERSAL_PROFILES"]],
    }

    # versions_v4.VERSIONS is produced by a make() helper, so it cannot be
    # literal_eval'd -- import the module instead.
    try:
        import versions_v4
        legacy = list(versions_v4.VERSIONS)
    except Exception as exc:
        print("WARN: legacy versions unavailable (%s)" % exc)
        legacy = []

    data = {
        "groups": million["GROUPS"],
        "subject_banks": million["SUBJECT_BANKS"],
        "profile_sets": profile_sets,
        "palettes": list(million["PALETTES"]),
        "compositions": list(million["COMPOSITIONS"]),
        "surfaces": list(million["SURFACES"]),
        "safe_subject_rule": million["SAFE_SUBJECT_RULE"],
        "safe_recipe_rule": million["SAFE_RECIPE_RULE"],
        "legacy_versions": legacy,
        "ambiences": AMBIENCES,
        "woman_profiles": WOMAN_PROFILES,
    }

    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    with open(os.path.abspath(OUT), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)

    print("Wrote", os.path.abspath(OUT), os.path.getsize(os.path.abspath(OUT)), "bytes")
    print("  groups        :", len(data["groups"]))
    print("  legacy rows   :", len(data["legacy_versions"]))
    for g in data["groups"]:
        bank = [l for l in data["subject_banks"][g["key"]].splitlines() if "|" in l]
        print("    %-16s %-14s subjects=%d profiles=%d"
              % (g["key"], g["label"], len(bank), len(data["profile_sets"][g["key"]])))


if __name__ == "__main__":
    main()
