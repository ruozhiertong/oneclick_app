"""Chinese product title generation and validation.

Ports of listing_api.py:5762-5931. The original calls a licensed vision model
through `licauth.listing_title`; this module keeps the exact same prompt text,
cleaning, counting and validation rules, but lets the caller supply the title
by whatever means is available (vision model, manual entry, template).
"""

import re

PILLOW_TITLE_SYSTEM = "你是资深亚马逊与Temu电商运营专家。只输出一条中文商品标题，不要解释、序号、引号或换行。"
PILLOW_TITLE_MAX_CHARS = 160
PILLOW_TITLE_PREFIX = "1PC 2D FLAT "
PILLOW_TITLE_END = "2D平面款"
SOCKS_TITLE_PREFIX = "1Pair 2D FLAT "
SOCKS_TITLE_END = "2D平面印花袜"
BACKDROP_TITLE_PREFIX = "1pc, 2D Flat, backdrop/background，"

PILLOW_TITLE_PROMPT = (
    "1PC 2D FLAT \n"
    "请查看这张异形抱枕首图，像资深Temu运营一样只输出一条中文商品标题。\n"
    "参考结构（只学格式，不要照抄）：酷炫潮马造型抱枕，装饰枕 - 现代马主题靠垫，适用于卧室沙发装饰，"
    "手洗款礼物，适合宿舍房间，2D平面款。\n"
    "标题要求：总长度必须控制在90-120个字符之间，绝对不能超过125个字符；数字、英文和空格各算1个字符，"
    "中文算2个字符；超过上限时必须按完整分句删减功能词和场景词，不能截断'2D平面款'；"
    "标题开头必须原样带上'1PC 2D FLAT '，再接图案分析；先精准提炼主体造型或图案及主题氛围；"
    "格式为'造型或图案抱枕，装饰枕 - 主题靠垫，适用于场景，3-4个功能，适用场景，2D平面款'；"
    "短、自然、有搜索关键词，不要写成长篇图片描述；必须出现'抱枕'和'2D平面款'。\n"
    "禁止出现'仿真'、'仿生'以及任何暗示仿制效果的说法。\n"
    "禁止环保类词汇、LED或灯光描述、货号、编号、批次、SKU、件数、数量、套装、材质词、填充、"
    "毛绒、面料、棉、涤纶、亚麻、帆布以及'定制'二字。\n"
    "禁止出现宝宝、婴儿、男孩、女孩、儿童等跟孩子相关的描述词。\n"
    "禁止出现迷彩、武器等军事描述词。"

)

PILLOW_TITLE_BAD = re.compile(
    "宝宝|婴儿|男孩|女孩|儿童|迷彩|军事|武器|"
    "仿真|仿生|环保|可回收|低碳|节能|LED|灯光|灯效|货号|编号|批次|SKU|套装|材质|面料|填充|"
    "毛绒|棉|涤纶|聚酯|亚麻|帆布|定制|[0-9一二三四五六七八九十]+(?:件|个|只|套|张|片)",
    re.I,
)
PILLOW_TITLE_REMOVE = re.compile("(?:仿真|仿生)(?:设计|质感|造型|外观|效果)?")


def title_prompt(category="pillow-shape", custom_user="", custom_system=""):
    """Return the (system, user) prompt pair for a category.

    ``custom_user`` / ``custom_system`` let the GUI override the built-in
    prompt text; the built-in version is used when the override is empty.
    The validation / fitting logic in this module is unchanged, so a custom
    prompt must still produce titles that start with the required category
    prefix and end with the required suffix, otherwise ``validate()`` will
    reject them and the pipeline falls back to the template title.
    """
    category = str(category or "pillow-shape").strip().lower()
    system = str(custom_system or "").strip() or PILLOW_TITLE_SYSTEM
    user = str(custom_user or "").strip()
    if user:
        return system, user
    if category == "backdrop-gen":
        user = (
            BACKDROP_TITLE_PREFIX
            + "\n请查看这张背景布首图，像资深Temu运营一样只输出一条中文商品标题。\n"
            "标题要求：总长度控制在90-120个字符之间，绝不超过125个字符；数字、英文和空格各算1个字符，"
            "中文算2个字符；标题开头必须原样带上'1pc, 2D Flat, backdrop/background，'；"
            "必须出现'背景布'，不得出现'抱枕'或'2D平面款'；短、自然、有搜索关键词。\n"
            "禁止出现'仿真'、'仿生'以及任何暗示仿制效果的说法。\n"
            "禁止环保类词汇、LED或灯光描述、货号、编号、批次、SKU、件数、数量、套装、材质词、"
            "填充、毛绒、面料、棉、涤纶、亚麻、帆布以及'定制'二字。"
        )
    elif category == "socks":
        user = (
            SOCKS_TITLE_PREFIX
            + "\n请查看这张袜子首图，像资深Temu运营一样只输出一条中文商品标题。\n"
            "标题要求：总长度控制在90-120个字符之间，绝不超过125个字符；数字、英文和空格各算1个字符，"
            "中文算2个字符；标题开头必须原样带上'1Pair 2D FLAT '，结尾必须是'2D平面印花袜'；"
            "必须出现'袜子'；短、自然、有搜索关键词。\n"
            "禁止出现'仿真'、'仿生'以及任何暗示仿制效果的说法。\n"
            "禁止环保类词汇、LED或灯光描述、货号、编号、批次、SKU、件数、数量、套装、材质词、"
            "填充、毛绒、面料、棉、涤纶、亚麻、帆布以及'定制'二字。"
        )
    else:
        user = PILLOW_TITLE_PROMPT
    return system, user


def title_units(text):
    """ASCII counts 1, everything else counts 2 (listing_api._pillow_title_units)."""
    total = 0
    for ch in str(text or ""):
        total += 1 if ord(ch) < 128 else 2
    return total


def clean_title(text):
    """Strip prefixes, quotes and multi-line noise (listing_api._clean_listing_title)."""
    rows = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    if not rows:
        return ""
    title = re.sub(r"^(?:标题\s*[:：]\s*|\d+[.、]\s*)", "", rows[0]).strip()
    # title = re.sub(r"^JIT\s+1PC\s+2D\s+FLAT\s*[-:：]?\s*", "", title, flags=re.I)
    # title = re.sub(r"^JIT\s+1Pair\s+2D\s+FLAT\s*[-:：]?\s*", "", title, flags=re.I)
    # title = re.sub(
    #     r"^JIT\s+1pc\s*,?\s*2D\s+Flat\s*,?\s*backdrop\s*/\s*background\s*[，,:：-]?\s*",
    #     "", title, flags=re.I,
    # )
    title = title.strip("\"'“”‘’").strip()
    title = re.sub(r"[，,。；;：:\s]+$", "", title)
    return re.sub(r"\s+", " ", PILLOW_TITLE_REMOVE.sub("", title)).strip()


def validate(title, category="pillow-shape"):
    """Return (ok, message). Mirrors the source's acceptance test."""
    category = str(category or "pillow-shape").strip().lower()
    units = title_units(title)
    if units > PILLOW_TITLE_MAX_CHARS:
        return False, "标题过长：%d/%d 字符" % (units, PILLOW_TITLE_MAX_CHARS)
    if units < 8:
        return False, "标题过短：%d 字符" % units
    if PILLOW_TITLE_BAD.search(title):
        bad = PILLOW_TITLE_BAD.search(title).group(0)
        return False, "标题含禁用词：%s" % bad
    if category == "pillow-shape":
        if not title.startswith(PILLOW_TITLE_PREFIX):
            return False, "标题必须以 '%s' 开头" % PILLOW_TITLE_PREFIX
        if "抱枕" not in title:
            return False, "标题必须包含「抱枕」"
        if PILLOW_TITLE_END not in title:
            return False, "标题必须包含「%s」" % PILLOW_TITLE_END
    elif category == "backdrop-gen":
        if not title.startswith(BACKDROP_TITLE_PREFIX):
            return False, "标题必须以 '%s' 开头" % BACKDROP_TITLE_PREFIX
        if "背景布" not in title:
            return False, "标题必须包含「背景布」"
        if "抱枕" in title or "2D平面款" in title:
            return False, "背景布标题不得包含「抱枕」或「2D平面款」"
    elif category == "socks":
        if not title.startswith(SOCKS_TITLE_PREFIX):
            return False, "标题必须以 '%s' 开头" % SOCKS_TITLE_PREFIX
        if not title.endswith(SOCKS_TITLE_END):
            return False, "标题必须以「%s」结尾" % SOCKS_TITLE_END
        if "袜子" not in title:
            return False, "标题必须包含「袜子」"
    return True, "OK (%d 字符)" % units


_TITLE_PREFIX = {
    "pillow-shape": PILLOW_TITLE_PREFIX,
    "socks": SOCKS_TITLE_PREFIX,
    "backdrop-gen": BACKDROP_TITLE_PREFIX,
}
_TITLE_SUFFIX = {
    "pillow-shape": PILLOW_TITLE_END,
    "socks": SOCKS_TITLE_END,
}


def fit_title(title, category="pillow-shape"):
    """Trim an over-long title at clause boundaries, keeping required shell.

    The vision model regularly overshoots to 126-140 characters; rejecting
    the whole title silently swapped it for the template title, so the file
    no longer matched the "AI 标题" log line. Here the head clause and the
    required suffix words are always kept, and the middle clauses are added
    in order while they still fit.
    """
    category = str(category or "pillow-shape").strip().lower()
    title = clean_title(title)
    if title_units(title) <= PILLOW_TITLE_MAX_CHARS:
        return title
    prefix = _TITLE_PREFIX.get(category, "")
    suffix = _TITLE_SUFFIX.get(category, "")
    if prefix and not title.startswith(prefix):
        return title
    body = title[len(prefix):]
    if suffix and body.endswith(suffix):
        body = body[:-len(suffix)]
    body = re.sub(r"[，,。；;：:\s]+$", "", body)
    segments = [x.strip() for x in re.split(r"[，,]", body) if x.strip()]
    kept = []
    for segment in segments:
        candidate = prefix + "，".join(kept + [segment])
        if suffix:
            candidate += "，" + suffix
        if title_units(candidate) <= PILLOW_TITLE_MAX_CHARS:
            kept.append(segment)
    if not kept:
        return title
    fitted = prefix + "，".join(kept)
    if suffix:
        fitted += "，" + suffix
    return fitted


def pick_title(text, category="pillow-shape"):
    """Pick the real title line out of a noisy multi-line model reply.

    The vision model sometimes "thinks" first — e.g. `s="1PC 2D FLAT …"` plus
    a bit of Python to count characters — and only puts the final title on
    the last line. clean_title() keeps the first line, so those replies were
    rejected by validate() and silently replaced with the template title.
    Prefer the last line that carries the required prefix; otherwise fall
    back to the first non-empty line.
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    category = str(category or "pillow-shape").strip().lower()
    prefix = _TITLE_PREFIX.get(category, "")
    candidates = []
    for row in raw.splitlines():
        row = row.strip()
        if not row:
            continue
        row = row.strip("`'\"“”‘’").strip()
        # 去掉模型写的 s="…" / title=… / 标题:… 之类前缀与引号
        row = re.sub(r"^(?:title|s|text)\s*=\s*", "", row, flags=re.I).strip()
        row = re.sub(r"^(?:标题\s*[:：]\s*|\d+[.、]\s*)", "", row).strip()
        candidates.append(row.strip("`'\"“”‘’").strip())
    for row in reversed(candidates):
        if prefix and row.lower().startswith(prefix.lower()):
            return row
    return candidates[0] if candidates else ""


def fallback_title(theme, category="pillow-shape"):
    """Build a valid title from the theme alone.

    Used when no vision model is available: it keeps the output pipeline
    complete (标题.txt is always written) even fully offline.
    """
    label = str((theme or {}).get("label") or "可爱造型").strip()
    base = label.split("·")[0].strip() or "可爱造型"
    if category == "backdrop-gen":
        body = "%s 主题背景布 - 家用客厅卧室装饰挂布，手洗款礼物，适合宿舍房间" % base
        return clean_title(BACKDROP_TITLE_PREFIX + body)
    if category == "socks":
        body = "%s 主题印花 - 日常百搭家居服，情侣款礼物，透气舒适" % base
        return clean_title(SOCKS_TITLE_PREFIX + body + "，" + SOCKS_TITLE_END)
    body = "%s 造型抱枕 - 主题靠垫，适用于卧室沙发装饰，手洗款礼物，适合宿舍房间" % base
    return clean_title(PILLOW_TITLE_PREFIX + body + "，" + PILLOW_TITLE_END)


def write_title(group_dir, title):
    """Write 标题.txt into the group directory."""
    import os

    path = os.path.join(str(group_dir), "标题.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(title or "").strip() + "\n")
    return path


def write_batch_index(batch_dir, rows):
    """Write 全部标题.txt (index + title per line)."""
    import os

    path = os.path.join(str(batch_dir), "全部标题.txt")
    with open(path, "w", encoding="utf-8") as fh:
        for index, title in rows:
            fh.write("%02d\t%s\n" % (int(index), str(title or "").strip()))
    return path
