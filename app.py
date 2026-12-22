#!/usr/bin/env python3
"""一键出图 —— 独立命令行工具。

用法示例：
  # 离线跑通全流程（不出图，用占位图验证流水线）
  python app.py run --mock --groups 2 --out ./output

  # 使用 OpenAI 兼容图像 API
  python app.py run --config config.json --group pets --groups 3 --out ./output

  # 只看提示词，不出图
  python app.py prompt --group pets --seed 42

  # 启动本地网页界面
  python app.py serve --port 8765

  # 启动桌面窗口（pywebview 内嵌网页界面，需 pip install pywebview）
  python app.py gui
"""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from oneclick_pillow import pipeline, prompts, themes  # noqa: E402
from oneclick_pillow.backends import (  # noqa: E402
    ImageError, build_backend, generate_vision_title, join_url,
)
from oneclick_pillow import titles as title_tool  # noqa: E402

CONFIG_NAME = "config.json"


def load_config(path=None):
    path = Path(path) if path else HERE / CONFIG_NAME
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit("配置文件解析失败 %s: %s" % (path, exc))


def make_backend(args, config):
    """Resolve the backend from CLI flags, then config file."""
    if args.mock:
        return build_backend({"kind": "mock"})
    kind = args.backend or config.get("backend", {}).get("kind") or config.get("kind")
    if not kind:
        raise SystemExit(
            "未指定生图后端。请使用 --mock 离线试跑，或提供 --config/--backend，"
            "例如 --backend openai-compat 并在配置里给出 base 与 api_key。"
        )
    backend_cfg = dict(config.get("backend") or {})
    if kind in ("openai", "openai-compat", "openai_compat"):
        backend_cfg["kind"] = "openai-compat"
        for key in ("base", "api_key", "model", "size", "quality",
                    "output_format", "timeout", "endpoint", "proxy",
                    "response_format", "upload_base", "resolution", "aspect_ratio"):
            if args.__dict__.get(key):
                backend_cfg[key] = getattr(args, key)
    else:
        backend_cfg["kind"] = kind
    if not backend_cfg.get("base") and kind in ("openai", "openai-compat", "openai_compat"):
        base = config.get("base") or os.environ.get("ONECLICK_IMAGE_BASE") or ""
        key = config.get("api_key") or os.environ.get("ONECLICK_IMAGE_API_KEY") or ""
        backend_cfg.setdefault("base", base)
        backend_cfg.setdefault("api_key", key)
    try:
        return build_backend(backend_cfg)
    except ImageError as exc:
        raise SystemExit(str(exc))


def build_themes(args):
    if args.theme_file:
        data = json.loads(Path(args.theme_file).read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else [data]
        out = []
        for row in rows:
            theme = dict(row)
            out.append(themes.ensure_outline(theme))
        return out
    if args.legacy is not None:
        return [themes.legacy_theme(args.legacy)]
    out = []
    for i in range(max(1, args.groups)):
        seed = args.seed + i if args.seed is not None else None
        out.append(themes.random_theme(group_key=args.group, seed=seed))
    return out


def existing_groups(base_dir, batch):
    """Return the themes already used for this batch (full theme objects).

    A re-run must land on the SAME theme for the same group, otherwise the
    resume logic would skip the old images and mix two themes together.
    """
    manifest = Path(base_dir) / batch / ".themes.json"
    if not manifest.is_file():
        return []
    try:
        rows = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(rows, dict):
        rows = [rows.get(str(i)) for i in range(1, len(rows) + 1)]
    return [row for row in rows if isinstance(row, dict)]


def save_groups(base_dir, batch, rows):
    """Persist the chosen themes so a re-run reuses them verbatim."""
    manifest = Path(base_dir) / batch / ".themes.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(list(rows), ensure_ascii=False, indent=1), encoding="utf-8"
    )


def make_upgrades(args):
    flags = []
    if args.upgrade:
        flags = [f.strip() for f in args.upgrade.split(",") if f.strip()]
    return prompts.Upgrades.from_flags(flags)


def cmd_run(args):
    config = load_config(args.config)
    backend = make_backend(args, config)
    upgrades = make_upgrades(args)

    base = Path(args.out).resolve()
    batch = args.batch or pipeline.batch_id(args.day, args.batch_index)
    base = base / batch

    # A previous run for this batch may already exist: reuse its themes so a
    # re-run continues the same group instead of mixing two themes.
    saved = existing_groups(base.parent, batch)
    if saved and not args.theme_file and args.legacy is None:
        theme_rows = [themes.ensure_outline(dict(row)) for row in saved][: max(1, args.groups)]
        if len(theme_rows) < max(1, args.groups):
            theme_rows += build_themes(args)[len(theme_rows):]
        print("复用批次 %s 已有的主题配置（断点续做）" % batch)
    else:
        theme_rows = build_themes(args)

    print("后端      : %s" % getattr(backend, "name", "?"))
    print("批次      : %s" % batch)
    print("输出目录  : %s" % base)
    print("组数      : %d   每组张数: %d" % (len(theme_rows), args.count))
    print("增强开关  : %s" % (args.upgrade or "无（源码原版）"))
    ai_on = bool(args.ai_title and getattr(backend, "name", "") == "openai-compat")
    print("AI 标题   : %s" % (("开（模型 %s）" % (args.title_model or "gpt-4o"))
                              if ai_on else "关"))
    print("-" * 68)

    def progress(done, total, text, image=None):
        print("  [%d/%d] %s%s" % (done, total, text, ("  -> %s" % image) if image else ""))

    title_provider = None
    if ai_on:
        tcfg = dict(config.get("backend") or {})
        tcfg.setdefault("kind", "openai-compat")
        for key in ("base", "api_key", "proxy"):
            if getattr(args, key, None):
                tcfg[key] = getattr(args, key)
        if args.title_model:
            tcfg["title_model"] = args.title_model

        def title_provider(theme, std_path, category):
            mdl = tcfg.get("title_model") or "gpt-4o"
            print("  [标题] 调用视觉模型 %s 生成标题…" % mdl)
            text = generate_vision_title(tcfg, std_path.read_bytes(), category)
            print("  [标题] %s" % ((text or "")[:80]))
            return text

    results = pipeline.run_batch(
        backend, theme_rows, base,
        batch=batch, count=args.count, size_cm=args.size_cm,
        category=args.category, upgrades=upgrades, progress=progress,
        title_provider=title_provider,
        rename=not args.no_rename,
    )

    save_groups(base.parent, batch, theme_rows)

    print("-" * 68)
    for result in results:
        status = "OK" if not result["errors"] else "部分失败: %s" % list(result["errors"])
        print("第%02d组  %-46s %s" % (result["group_index"], result["title"][:46], status))
        print("        %s" % result["group_dir"])
    print("-" * 68)
    print("完成。标题索引: %s" % (base / "全部标题.txt"))


def cmd_prompt(args):
    theme_rows = build_themes(args)
    upgrades = make_upgrades(args)
    for index, theme in enumerate(theme_rows, start=1):
        std = prompts.standard_prompt(theme, upgrades)
        slots, scenes = prompts.scene_prompts(theme, count=args.count, upgrades=upgrades,
                                              size_cm=args.size_cm)
        print("=" * 78)
        print("第%02d组  %s   outline=%s" % (index, theme.get("label", ""), theme.get("outline_key", "")))
        print("=" * 78)
        print("[标准图 %d 字符]" % len(std))
        print(std)
        print()
        for slot, text in scenes.items():
            print("[%s  %d 字符]" % (slot, len(text)))
            print(text)
            print()
        if args.json:
            out = {
                "label": theme.get("label"),
                "outline_key": theme.get("outline_key"),
                "standard_prompt": std,
                "scenes": scenes,
            }
            path = Path(args.out or ".") / ("prompt_%02d.json" % index)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
            print("已写出 %s" % path)


def cmd_doctor(args):
    """Show the effective API endpoints and probe them (no image is billed)."""
    config = load_config(args.config)
    backend_cfg = dict(config.get("backend") or {})
    kind = (args.backend or backend_cfg.get("kind") or config.get("kind") or "openai-compat")
    backend_cfg["kind"] = kind
    for key in ("base", "api_key", "model", "endpoint", "proxy",
                "response_format", "upload_base", "resolution", "aspect_ratio"):
        value = getattr(args, key, None)
        if value:
            backend_cfg[key] = value
    if not backend_cfg.get("base"):
        backend_cfg["base"] = (config.get("base")
                               or os.environ.get("ONECLICK_IMAGE_BASE") or "")
    if not backend_cfg.get("api_key"):
        backend_cfg["api_key"] = (config.get("api_key")
                                  or os.environ.get("ONECLICK_IMAGE_API_KEY") or "")

    try:
        backend = build_backend(backend_cfg)
    except ImageError as exc:
        raise SystemExit(str(exc))

    if getattr(backend, "name", "") != "openai-compat":
        print("后端      : %s（无需网络检测）" % backend.name)
        return

    print("后端      : %s" % backend.name)
    print("模型      : %s" % backend.model)
    print("Base 输入 : %s" % (backend_cfg.get("base") or "(未配置)"))
    print("Base 实际 : %s" % backend.base)
    print("生成端点  : %s" % backend._url(backend.endpoint or "/images/generations"))
    print("编辑端点  : %s" % backend._url("/images/edits"))
    print("返回方式  : %s%s" % (backend.response_format,
                               "（推荐：图片随 JSON 返回，无需连 CDN）"
                               if backend.response_format == "b64_json" else "（下载模式）"))
    print("上传地址  : %s" % (
        join_url(backend.upload_base, "/images/uploads")
        if backend.upload_base else "未配置（用 multipart 直传）"))
    print("Key       : %s" % ("已配置" if backend.api_key else "未配置"))
    print("网络      : %s" % backend.transport.describe())
    print("-" * 68)
    ok = False
    for label, url in (("模型列表", backend._url("/models")),
                       ("API 根  ", backend.base)):
        status, detail = backend.probe(url)
        print("  %s %s -> HTTP %s %s" % (label, url, status or "网络错误",
                                          detail if status else detail))
        if status and status < 400:
            ok = True
    print("-" * 68)

    # Check the public upload endpoint too (a different host when configured).
    if backend.upload_base:
        upload_url = join_url(backend.upload_base, "/images/uploads")
        status, detail = backend.probe(upload_url)
        print("上传端点  : %s -> HTTP %s %s" % (upload_url, status or "网络错误",
                                                 detail))
        if status and status < 400:
            ok = True

    # Download check: the image CDN is a different host from the API and is
    # where "connection reset by peer" usually happens. With b64_json this
    # hop is skipped entirely, so this is only needed for url mode.
    if args.download_check:
        from oneclick_pillow.transport import IMAGE_ACCEPT
        status, detail = backend.probe(args.download_check, accept=IMAGE_ACCEPT)
        print("图片下载  : %s -> HTTP %s %s" % (args.download_check,
                                                status or "网络错误", detail))
        if status and status < 400:
            ok = True

    if ok:
        print("连接正常。可以开始生成。")
    else:
        print("连接失败。请检查 base 地址与 API Key 是否正确。")
        print("提示：base 只填 API 根地址（如 https://host/v1），")
        print("      程序会自动补全版本段并去掉误粘的 /chat/completions 后缀。")
        print("若报错为「下载图片失败 / Connection reset by peer」，")
        print("      说明图片 CDN 主机连不上，可加 --proxy http://127.0.0.1:7890 走代理，")
        print("      或用 doctor --download-check <图片URL> 单独测该主机。")


def cmd_groups(args):
    for row in themes.list_groups():
        print("%d. %-14s (%s)  %s" % (row["no"], row["label"], row["key"], row["kind"]))


def cmd_title(args):
    system, user = title_tool.title_prompt(args.category)
    print("SYSTEM:")
    print(system)
    print()
    print("USER:")
    print(user)
    if args.image:
        print()
        print("提示词要求读取图片: %s" % args.image)


def cmd_serve(args):
    from webui import serve

    config = load_config(args.config)
    config_path = Path(args.config) if args.config else (HERE / CONFIG_NAME)
    serve(HERE, host=args.host, port=args.port, config=config,
          config_path=config_path)


def cmd_gui(args):
    import gui

    if args.config:
        config_path = Path(args.config)
        gui.run(config_path)
    else:
        # 让 gui 按 冻结(PyInstaller)/开发 自动解析默认配置路径。
        gui.run()


def main():
    parser = argparse.ArgumentParser(
        prog="app.py",
        description="一键出图 —— 从「小詹AI」提取的独立应用",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--config", help="配置文件路径 (默认 ./config.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="生成商品图")
    p_run.add_argument("--out", default="./output", help="输出根目录")
    p_run.add_argument("--group", help="主题分组: pets/fantasy/ocean/festive/nature_cosmos/retro_trend/shaped_objects/fruits_food/flowers_plants/dinosaurs/insects/music_instruments/wildlife/birds/reptiles/vehicles/home_living/sports_outdoor/space_tech/desserts/funny_animals/goofy_objects/novelty/surreal/hype_beasts/meme_toys/desk_memes/viral_gadgets/funny_fusions/letters/numbers/leaves/holiday_letters")
    p_run.add_argument("--groups", type=int, default=1, help="生成几组")
    p_run.add_argument("--count", type=int, default=9, help="每组张数 (7-10)")
    p_run.add_argument("--size-cm", type=int, default=40, help="标注的最长边厘米数")
    p_run.add_argument("--category", default="pillow-shape", help="pillow-shape / backdrop-gen / socks")
    p_run.add_argument("--seed", type=int, help="随机种子（相同种子结果可复现）")
    p_run.add_argument("--batch", help="批次号 (默认 日期_001)")
    p_run.add_argument("--batch-index", type=int, default=1, help="批次序号")
    p_run.add_argument("--day", help="批次日期 (默认今天)")
    p_run.add_argument("--upgrade", help="提示词增强开关，逗号分隔: full_bleed,subject_is_pillow,smooth_contour")
    p_run.add_argument("--no-rename", action="store_true", help="不重命名，保留槽位文件名")
    p_run.add_argument("--mock", action="store_true", help="使用占位图离线试跑，不调用任何 API")
    p_run.add_argument("--backend", help="后端: openai-compat / hunyuan / command / mock")
    p_run.add_argument("--base", help="图像 API base URL")
    p_run.add_argument("--api-key", help="图像 API key")
    p_run.add_argument("--model", help="图像模型名")
    p_run.add_argument("--endpoint", help="自定义生图端点路径（覆盖 /images/generations）")
    p_run.add_argument("--proxy", help="HTTP 代理，如 http://127.0.0.1:7890（用于访问图片 CDN）")
    p_run.add_argument("--response-format", choices=["b64_json", "url"],
                       help="图片返回方式，默认 b64_json（免下载，推荐）")
    p_run.add_argument("--upload-base", help="独立公开上传地址（免 Key 上传参考图）")
    p_run.add_argument("--resolution", help="分辨率档位 1k/2k/4k（部分网关使用）")
    p_run.add_argument("--aspect-ratio", help="画面比例，如 3:4（部分网关使用）")
    p_run.add_argument("--ai-title", action="store_true",
                       help="用视觉模型看图生成标题（复用图像网关的 base/key，失败回退模板标题）")
    p_run.add_argument("--title-model", help="标题模型名，默认 gpt-4o（需网关支持 /chat/completions 视觉）")
    p_run.add_argument("--theme-file", help="自定义主题 JSON")
    p_run.add_argument("--legacy", type=int, help="使用内置的第 N 组手写主题")
    p_run.set_defaults(func=cmd_run)

    p_prompt = sub.add_parser("prompt", help="只打印提示词，不出图")
    p_prompt.add_argument("--group")
    p_prompt.add_argument("--groups", type=int, default=1)
    p_prompt.add_argument("--count", type=int, default=9)
    p_prompt.add_argument("--seed", type=int)
    p_prompt.add_argument("--size-cm", type=int, default=40, help="标注的最长边厘米数")
    p_prompt.add_argument("--upgrade")
    p_prompt.add_argument("--theme-file")
    p_prompt.add_argument("--legacy", type=int)
    p_prompt.add_argument("--json", action="store_true", help="同时写出 JSON")
    p_prompt.add_argument("--out")
    p_prompt.set_defaults(func=cmd_prompt)

    p_groups = sub.add_parser("groups", help="列出主题分组")
    p_groups.set_defaults(func=cmd_groups)

    p_doctor = sub.add_parser("doctor", help="检查 API 配置与连通性（不消耗额度）")
    p_doctor.add_argument("--config")
    p_doctor.add_argument("--backend")
    p_doctor.add_argument("--base")
    p_doctor.add_argument("--api-key")
    p_doctor.add_argument("--model")
    p_doctor.add_argument("--endpoint")
    p_doctor.add_argument("--proxy", help="HTTP 代理，如 http://127.0.0.1:7890")
    p_doctor.add_argument("--response-format", choices=["b64_json", "url"])
    p_doctor.add_argument("--upload-base", help="独立公开上传地址")
    p_doctor.add_argument("--resolution")
    p_doctor.add_argument("--aspect-ratio")
    p_doctor.add_argument("--download-check", help="额外测试一个图片 URL 的可达性")
    p_doctor.set_defaults(func=cmd_doctor)

    p_title = sub.add_parser("title", help="打印标题生成提示词")
    p_title.add_argument("--category", default="pillow-shape")
    p_title.add_argument("--image", help="首图路径（供视觉模型读取）")
    p_title.set_defaults(func=cmd_title)

    p_serve = sub.add_parser("serve", help="启动本地网页界面")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.set_defaults(func=cmd_serve)

    p_gui = sub.add_parser("gui", help="启动桌面窗口（pywebview 内嵌网页界面）")
    p_gui.set_defaults(func=cmd_gui)

    args = parser.parse_args()
    from oneclick_pillow.logging_config import setup_logging
    setup_logging(console=True)
    args.func(args)


if __name__ == "__main__":
    main()
