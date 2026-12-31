#!/usr/bin/env python3
"""Local web UI for the standalone one-click pillow app.

Standard library only (http.server) -- no extra web framework needed.
Serves the single page in web/ and a small JSON API:

  GET  /api/groups                  list theme groups
  GET  /api/config                  current backend config (secrets masked)
  POST /api/preview                 build prompts for a theme, no image calls
  POST /api/generate                start a generation job
  GET  /api/job/<id>                job status
  GET  /api/files/<batch>/<path>    serve a produced image
  POST /api/jobs/stop               stop all running jobs
  POST /api/open-dir                open the image output dir in the file manager
"""

import json
import logging
import mimetypes
import os
import random
import subprocess
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
sys_path = str(HERE)
import sys

if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from oneclick_pillow import pipeline, prompts, themes  # noqa: E402
from oneclick_pillow import titles as title_tool  # noqa: E402
from oneclick_pillow.backends import (  # noqa: E402
    ImageError, build_backend, generate_theme_ideas, generate_vision_title,
    join_url, normalize_base,
)

WEB_DIR = HERE / "web"
JOBS = {}
JOBS_LOCK = threading.Lock()
logger = logging.getLogger("oneclick.webui")


def _mask(cfg):
    cfg = dict(cfg or {})
    if cfg.get("api_key"):
        key = str(cfg["api_key"])
        cfg["api_key"] = (key[:6] + "..." + key[-4:]) if len(key) > 12 else "***"
    return cfg


def log(job, text):
    """写一条任务日志：同时进内存队列（前端轮询）和统一日志文件。"""
    job["log"].append(text)
    job["log"] = job["log"][-60:]
    logger.info("[job %s] %s", job.get("id", "?"), text)


def _fresh_batch_id(root):
    """挑一个尚未存在的批次号。

    自动批次号只精确到分钟，同一分钟内再次生成会命中上一批的目录，
    断点续做逻辑会直接复用旧图，表现为「怎么生成都一样」。这里顺延
    批次序号，保证每次自动任务都写进全新目录、真正重新随机。
    """
    day, _, index = pipeline.batch_id().rpartition("_")
    n = int(index)
    while (Path(root) / ("%s_%03d" % (day, n))).exists():
        n += 1
    return "%s_%03d" % (day, n)


def open_in_file_manager(path):
    """在系统文件管理器中打开目录。"""
    path = str(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def open_output_dir(output_root=None):
    """在文件管理器中打开图片保存根目录（不存在则创建），返回该路径。

    桌面壳（gui.py）直接调用本函数，浏览器模式走 POST /api/open-dir。
    """
    target = Path(output_root or (HERE / "output")).resolve()
    target.mkdir(parents=True, exist_ok=True)
    open_in_file_manager(target)
    return str(target)


def _backend_info(config):
    """Describe the effective backend and the URLs it will call."""
    config = dict(config or {})
    backend_cfg = dict(config.get("backend") or {})
    kind = backend_cfg.get("kind") or config.get("kind") or "mock"
    info = {
        "kind": kind,
        "base": backend_cfg.get("base") or config.get("base") or "",
        "model": backend_cfg.get("model") or config.get("model") or "",
        "proxy": backend_cfg.get("proxy") or config.get("proxy") or "",
        "response_format": backend_cfg.get("response_format") or "b64_json",
        "upload_base": backend_cfg.get("upload_base") or config.get("upload_base") or "",
        "resolution": backend_cfg.get("resolution") or "",
        "aspect_ratio": backend_cfg.get("aspect_ratio") or "",
        "title_model": backend_cfg.get("title_model") or config.get("title_model") or "",
        "ai_title": bool(backend_cfg.get("ai_title")),
        "title_prompt_user": backend_cfg.get("title_prompt_user") or "",
        "title_prompt_system": backend_cfg.get("title_prompt_system") or "",
        "api_key_set": bool(backend_cfg.get("api_key") or config.get("api_key")),
        "output_root": config.get("output_root") or "",
        "config_path": config.get("config_path") or "",
    }
    if kind in ("openai", "openai-compat", "openai_compat") and info["base"]:
        try:
            root = normalize_base(info["base"])
        except Exception:
            root = info["base"]
        info["resolved_base"] = root
        info["generations_url"] = join_url(root, "/images/generations")
        info["edits_url"] = join_url(root, "/images/edits")
        if info["upload_base"]:
            try:
                info["uploads_url"] = join_url(normalize_base(info["upload_base"]),
                                               "/images/uploads")
            except Exception:
                info["uploads_url"] = info["upload_base"] + "/v1/images/uploads"
    return info


def _make_backend(config):
    backend_cfg = dict((config or {}).get("backend") or {})
    kind = backend_cfg.get("kind") or (config or {}).get("kind") or "mock"
    backend_cfg["kind"] = kind
    if kind in ("openai", "openai-compat", "openai_compat"):
        backend_cfg["kind"] = "openai-compat"
    return build_backend(backend_cfg)


class Handler(BaseHTTPRequestHandler):
    server_version = "OneClickPillow/1.0"

    def log_message(self, fmt, *args):
        pass

    # -- helpers ---------------------------------------------------------
    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        print(path)
        path = path.replace('/xrai','')
        print(path)
        try:
            if path in ("", "/index.html") or path in ("/", "/index.html"):
                return self._send(200, (WEB_DIR / "index.html").read_text(encoding="utf-8"),
                                  "text/html; charset=utf-8")
            if path == "/api/groups":
                return self._json({"groups": themes.list_groups()})
            if path == "/api/config":
                return self._json({"config": _mask(self.server.app_config),
                                   "backend": _backend_info(self.server.app_config)})
            if path.startswith("/api/job/"):
                job_id = path.rsplit("/", 1)[-1]
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                if not job:
                    return self._json({"error": "job not found"}, 404)
                return self._json(job)
            if path.startswith("/api/files/"):
                rel = unquote(path[len("/api/files/"):])
                return self._serve_file(rel)
            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def do_POST(self):
        path = urlparse(self.path).path
        print(path)
        path = path.replace('/xrai','')
        print(path)
        # print(self._body())
        # return self._json({"error": "not found"}, 404)
        try:
            if path == "/api/preview":
                return self._preview(self._body())
            if path == "/api/generate":
                return self._generate(self._body())
            if path == "/api/ai_themes":
                return self._ai_themes(self._body())
            if path == "/api/backend/test":
                return self._test_backend(self._body())
            if path == "/api/backend/test-image":
                return self._test_image(self._body())
            if path == "/api/backend/save":
                return self._save_backend(self._body())
            if path == "/api/open-dir":
                return self._open_dir(self._body())
            if path == "/api/jobs/stop":
                return self._stop_jobs()
            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def _save_backend(self, body):
        """Persist backend settings to config.json next to the app."""
        cfg = dict(self.server.app_config)
        backend_cfg = dict(cfg.get("backend") or {})
        backend_cfg.setdefault("kind", "openai-compat")
        if body.get("base"):
            backend_cfg["base"] = str(body["base"]).strip()
        if body.get("api_key"):
            backend_cfg["api_key"] = str(body["api_key"]).strip()
        if body.get("model"):
            backend_cfg["model"] = str(body["model"]).strip()
        if "proxy" in body:
            backend_cfg["proxy"] = str(body.get("proxy") or "").strip()
        if body.get("response_format"):
            backend_cfg["response_format"] = str(body["response_format"]).strip()
        if "upload_base" in body:
            backend_cfg["upload_base"] = str(body.get("upload_base") or "").strip()
        if "resolution" in body:
            backend_cfg["resolution"] = str(body.get("resolution") or "").strip()
        if "aspect_ratio" in body:
            backend_cfg["aspect_ratio"] = str(body.get("aspect_ratio") or "").strip()
        if "title_model" in body:
            backend_cfg["title_model"] = str(body.get("title_model") or "").strip()
        if "ai_title" in body:
            backend_cfg["ai_title"] = bool(body.get("ai_title"))
        if "title_prompt_user" in body:
            backend_cfg["title_prompt_user"] = str(body.get("title_prompt_user") or "").strip()
        if "title_prompt_system" in body:
            backend_cfg["title_prompt_system"] = str(body.get("title_prompt_system") or "").strip()
        cfg["backend"] = backend_cfg
        # 图片保存根目录（网页可配置），空则保留原值
        if "output_root" in body:
            out = str(body.get("output_root") or "").strip()
            if out:
                cfg["output_root"] = out

        path = Path(self.server.app_config.get("config_path") or (HERE / "config.json"))
        try:
            if path.is_file():
                existing = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    # 以当前配置为准（含新 backend / output_root），
                    # 仅把磁盘上当前未暴露的字段补回，避免丢失其它配置。
                    for k, v in existing.items():
                        cfg.setdefault(k, v)
            path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            return self._json({"ok": False, "error": "写入 config.json 失败: %s" % exc}, 500)

        self.server.app_config = cfg
        info = _backend_info(cfg)
        return self._json({"ok": True, "base": info.get("base"),
                           "resolved_base": info.get("resolved_base"),
                           "proxy": info.get("proxy"),
                           "output_root": cfg.get("output_root"),
                           "path": str(path)})

    def _test_backend(self, body):
        """Probe the configured image API without generating an image.

        Issues a GET on the API root and on /models (both free) so a wrong
        base URL or a bad key is reported as a readable message instead of
        surfacing later as a 404 during the first real generation.
        """
        cfg = dict(self.server.app_config)
        backend_cfg = dict(cfg.get("backend") or {})
        if body.get("base"):
            backend_cfg["base"] = body["base"]
        if body.get("api_key"):
            backend_cfg["api_key"] = body["api_key"]
        if body.get("model"):
            backend_cfg["model"] = body["model"]
        if "proxy" in body:
            backend_cfg["proxy"] = str(body.get("proxy") or "").strip()
        if body.get("response_format"):
            backend_cfg["response_format"] = str(body["response_format"]).strip()
        if "upload_base" in body:
            backend_cfg["upload_base"] = str(body.get("upload_base") or "").strip()
        backend_cfg.setdefault("kind", "openai-compat")

        try:
            backend = build_backend(backend_cfg)
        except ImageError as exc:
            return self._json({"ok": False, "error": str(exc)}, 400)
        if getattr(backend, "name", "") != "openai-compat":
            return self._json({"ok": True, "message": "当前后端为 %s，跳过连通性测试"
                                               % backend.name})

        results = []
        ok = False
        probes = [("模型列表", backend._url("/models")),
                  ("API 根", backend.base)]
        if backend.upload_base:
            probes.append(("上传端点", join_url(backend.upload_base, "/images/uploads")))
        for label, url in probes:
            status, detail = backend.probe(url)
            results.append({"label": label, "url": url,
                            "status": status, "detail": detail})
            if status and status < 400:
                ok = True
        return self._json({
            "ok": ok,
            "base": backend.base,
            "generations_url": backend._url(backend.endpoint or "/images/generations"),
            "edits_url": backend._url("/images/edits"),
            "response_format": backend.response_format,
            "uploads_url": join_url(backend.upload_base, "/images/uploads") if backend.upload_base else "",
            "network": backend.transport.describe(),
            "results": results,
        })

    def _test_image(self, body):
        """Check that an image URL can actually be downloaded.

        The image CDN is a different host from the API host; this is where
        "Connection reset by peer" shows up, and it costs nothing to test.
        """
        url = str(body.get("url") or "").strip()
        if not url:
            return self._json({"ok": False, "error": "缺少图片地址"}, 400)

        cfg = dict(self.server.app_config)
        backend_cfg = dict(cfg.get("backend") or {})
        if body.get("base"):
            backend_cfg["base"] = body["base"]
        if body.get("api_key"):
            backend_cfg["api_key"] = body["api_key"]
        if body.get("model"):
            backend_cfg["model"] = body["model"]
        if "proxy" in body:
            backend_cfg["proxy"] = str(body.get("proxy") or "").strip()
        backend_cfg.setdefault("kind", "openai-compat")

        try:
            backend = build_backend(backend_cfg)
        except ImageError as exc:
            return self._json({"ok": False, "error": str(exc)}, 400)

        from oneclick_pillow.transport import IMAGE_ACCEPT

        status, detail = backend.probe(url, accept=IMAGE_ACCEPT)
        return self._json({
            "ok": bool(status and status < 400),
            "url": url,
            "status": status,
            "detail": detail,
            "network": backend.transport.describe(),
        })

    def _stop_jobs(self):
        """停止所有正在运行的任务：置停止标记，由各任务在自己的可中断点结束。"""
        stopped = []
        with JOBS_LOCK:
            for job_id, job in JOBS.items():
                if job.get("status") == "running" and not job.get("stop"):
                    job["stop"] = True
                    log(job, "收到停止请求：当前组生成完成后停止")
                    stopped.append(job_id)
        return self._json({"ok": True, "stopped": stopped})

    def _open_dir(self, body):
        """浏览器模式下由服务代为打开图片保存根目录（桌面壳走原生接口）。"""
        try:
            target = open_output_dir(self.server.app_config.get("output_root"))
        except Exception as exc:
            return self._json({"ok": False, "error": str(exc)}, 500)
        return self._json({"ok": True, "path": target})

    def _serve_file(self, rel):
        root = (Path(self.server.app_config.get("output_root") or (HERE / "output")).resolve())
        target = (root / rel).resolve()
        if not str(target).startswith(str(root)) or not target.is_file():
            return self._json({"error": "file not found"}, 404)
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        return self._send(200, target.read_bytes(), ctype)

    def _ai_themes(self, body):
        """让文本模型按用户给的主题组生成一批具体主题。"""
        group_name = str(body.get("group_name") or "").strip()
        if not group_name:
            return self._json({"error": "请先填写主题组名称"}, 400)
        count = int(body.get("theme_count") or 50)
        avoid = str(body.get("avoid") or "").strip()
        config = dict(self.server.app_config.get("backend") or {})
        model = str(body.get("model") or "").strip() or None
        try:
            items = generate_theme_ideas(config, group_name, count=count, model=model,
                                         avoid=avoid)
        except ImageError as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json({"ok": True, "group_name": group_name,
                           "model": model or config.get("title_model") or "gpt-4o",
                           "themes": items})

    def _preview(self, body):
        group = body.get("group") or None
        seed = body.get("seed")
        seed = int(seed) if seed not in (None, "") else None
        subject = str(body.get("subject") or "").strip()
        style = str(body.get("style") or "").strip()
        ambience = str(body.get("ambience") or "").strip()
        palette = str(body.get("palette") or "").strip()
        composition = str(body.get("composition") or "").strip()
        surface = str(body.get("surface") or "").strip()
        outline = str(body.get("outline") or "").strip()
        woman = str(body.get("woman") or "").strip()
        woman_place = str(body.get("woman_place") or "").strip()
        woman_face = str(body.get("woman_face") or "").strip()
        avoid = str(body.get("avoid") or "").strip()
        ai_themes = body.get("themes") if isinstance(body.get("themes"), list) else []
        if group == themes.AI_GROUP_KEY:
            if not ai_themes:
                return self._json({"error": "请先点「AI 生成主题」再预览"}, 400)
            item = ai_themes[0] if isinstance(ai_themes[0], dict) else {}
            if not str(item.get("subject") or "").strip():
                return self._json({"error": "AI 主题缺少主体描述"}, 400)
            theme = themes.custom_theme(
                group, str(item.get("subject") or ""), seed=seed,
                style=str(item.get("style") or style),
                ambience=str(item.get("ambience") or ambience),
                palette=str(item.get("palette") or palette),
                composition=str(item.get("pose") or composition),
                surface=surface, outline=outline,
                woman=str(item.get("woman") or woman),
                woman_place=str(item.get("woman_place") or woman_place),
                woman_face=str(item.get("woman_face") or woman_face),
                label=str(item.get("name") or ""),
                kind=str(item.get("kind") or ""),
                avoid=str(item.get("avoid") or avoid))
        elif (subject or style or ambience or palette or composition or surface
                or outline or woman or woman_place or woman_face):
            try:
                theme = themes.custom_theme(
                    group, subject, seed=seed, style=style, ambience=ambience,
                    palette=palette, composition=composition,
                    surface=surface, outline=outline, woman=woman,
                    woman_place=woman_place, woman_face=woman_face)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
        else:
            theme = themes.random_theme(group_key=group, seed=seed)
        upgrades = prompts.Upgrades.from_flags(body.get("upgrade") or [])
        std_options = prompts.StandardOptions.from_mapping(body.get("std"))
        std = prompts.standard_prompt(theme, upgrades, options=std_options)
        _slots, scenes = prompts.scene_prompts(
            theme, count=int(body.get("count") or 9), upgrades=upgrades,
            size_cm=int(body.get("size_cm") or 40),
        )
        return self._json({
            "label": theme.get("label"),
            "outline_key": theme.get("outline_key"),
            "subject": theme.get("subject"),
            "standard_prompt": std,
            "scenes": scenes,
        })

    def _generate(self, body):
        group = body.get("group") or None
        seed = body.get("seed")
        seed = int(seed) if seed not in (None, "") else None
        count = int(body.get("count") or 9)
        group_count = int(body.get("groups") or 1)
        upgrades = prompts.Upgrades.from_flags(body.get("upgrade") or [])
        std_options = prompts.StandardOptions.from_mapping(body.get("std"))

        config = dict(self.server.app_config)
        root = Path(config.get("output_root") or (HERE / "output")).resolve()

        # 未指定种子时抽一个随机种子：每次生成都不同，并写进任务日志，
        # 想复现时把该数字填回「随机种子」即可。
        seed_auto = seed is None
        if seed_auto:
            seed = random.randrange(1 << 30)
        # 未指定批次时用全新批次目录，避免复用上一次的 .completed.json。
        batch = body.get("batch") or _fresh_batch_id(root)

        try:
            backend = _make_backend(config)
        except ImageError as exc:
            return self._json({"error": str(exc)}, 400)

        # Vision-model title generation (optional). Reuses the image relay's
        # base/api_key/proxy; any failure falls back to the template title
        # inside the pipeline, so a run never breaks because of titling.
        ai_title = bool(body.get("ai_title"))
        title_model = str(body.get("title_model") or "").strip()
        title_provider = None
        if ai_title and getattr(backend, "name", "") == "openai-compat":
            tcfg = dict(config.get("backend") or {})
            tcfg.setdefault("kind", "openai-compat")
            if title_model:
                tcfg["title_model"] = title_model
            # 自定义标题提示词：从请求体或已保存配置里取，覆盖内置模板。
            for field in ("title_prompt_user", "title_prompt_system"):
                if field in body:
                    tcfg[field] = str(body.get(field) or "").strip()

            def make_title_provider(cfg):
                def tp(theme, std_path, category):
                    with JOBS_LOCK:
                        j = JOBS.get(job_id)
                        if j:
                            log(j, "生成标题（视觉模型 %s）…"
                                % (cfg.get("title_model") or "gpt-4o"))
                    text = generate_vision_title(cfg, std_path.read_bytes(), category)
                    with JOBS_LOCK:
                        j = JOBS.get(job_id)
                        if j:
                            log(j, "AI 标题: " + (text or "").strip())
                    return text
                return tp

            title_provider = make_title_provider(tcfg)

        theme_rows = []
        ai_themes = body.get("themes") if isinstance(body.get("themes"), list) else []
        subject = str(body.get("subject") or "").strip()
        style = str(body.get("style") or "").strip()
        ambience = str(body.get("ambience") or "").strip()
        palette = str(body.get("palette") or "").strip()
        composition = str(body.get("composition") or "").strip()
        surface = str(body.get("surface") or "").strip()
        outline = str(body.get("outline") or "").strip()
        woman = str(body.get("woman") or "").strip()
        woman_place = str(body.get("woman_place") or "").strip()
        woman_face = str(body.get("woman_face") or "").strip()
        avoid = str(body.get("avoid") or "").strip()
        if group == themes.AI_GROUP_KEY:
            # AI 主题策划：组数直接等于 AI 主题条数，一条主题就是一组。
            if not ai_themes:
                return self._json({"error": "请先点「AI 生成主题」"}, 400)
            try:
                for i, item in enumerate(ai_themes):
                    item = item if isinstance(item, dict) else {}
                    theme_rows.append(themes.custom_theme(
                        group, str(item.get("subject") or ""),
                        seed=(seed + i) if seed is not None else None,
                        style=str(item.get("style") or style),
                        ambience=str(item.get("ambience") or ambience),
                        palette=str(item.get("palette") or palette),
                        composition=str(item.get("pose") or composition),
                        surface=surface, outline=outline,
                        woman=str(item.get("woman") or woman),
                        woman_place=str(item.get("woman_place") or woman_place),
                        woman_face=str(item.get("woman_face") or woman_face),
                        label=str(item.get("name") or ""),
                        kind=str(item.get("kind") or ""),
                        avoid=str(item.get("avoid") or avoid)))
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            group_count = len(theme_rows)
        elif (subject or style or ambience or palette or composition or surface
                or outline or woman or woman_place or woman_face):
            # 自定义主体是同一个主体，多组只会重复，固定为 1 组；
            # 其余自定义项仍可按组数生成不同主题。
            if subject:
                group_count = 1
            for i in range(group_count):
                theme_rows.append(themes.custom_theme(
                    group, subject,
                    seed=(seed + i) if seed is not None else None,
                    style=style, ambience=ambience, palette=palette,
                    composition=composition, surface=surface, outline=outline,
                    woman=woman, woman_place=woman_place,
                    woman_face=woman_face))
        else:
            theme_rows = [themes.random_theme(group_key=group,
                                              seed=(seed + i) if seed is not None else None)
                          for i in range(group_count)]

        job_id = uuid.uuid4().hex[:12]
        base_dir = root / batch
        with JOBS_LOCK:
            JOBS[job_id] = {
                "id": job_id, "status": "running", "done": 0, "total": count * group_count,
                "batch": batch, "log": [], "groups": [], "error": "", "stop": False,
            }

        def stop_requested():
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                return bool(job and job.get("stop"))

        def worker():
            logger.info("任务 %s 开始: batch=%s 组数=%d 每组=%d 输出=%s",
                        job_id, batch, group_count, count, base_dir)
            if seed_auto:
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                    if job:
                        log(job, "未指定种子，本次随机种子: %d（可填回「随机种子」复现）" % seed)
            try:
                index_rows = []
                for index, theme in enumerate(theme_rows, start=1):
                    # 停止只在组边界生效：正在生成的这一组一定跑完。
                    if stop_requested():
                        title_tool.write_batch_index(base_dir, index_rows)
                        with JOBS_LOCK:
                            job = JOBS[job_id]
                            job["status"] = "stopped"
                            job["error"] = "已停止生成"
                            log(job, "已停止：当前组已完成，已生成的图片全部保留")
                        return
                    folder = pipeline.group_dir_name(index, theme.get("label", "款"))
                    gdir = base_dir / folder
                    gdir.mkdir(parents=True, exist_ok=True)

                    with JOBS_LOCK:
                        job = JOBS[job_id]
                        group_entry = next((g for g in job["groups"]
                                            if g.get("index") == index), None)
                        if group_entry is None:
                            group_entry = {
                                "index": index,
                                "label": theme.get("label", "") or "",
                                "folder": folder,
                                "images": [],
                                "errors": {},
                            }
                            job["groups"].append(group_entry)

                    # Per-group progress: pushes each produced image into the job
                    # as soon as it lands on disk, so the UI can render it live.
                    offset = (index - 1) * count

                    def make_progress(entry, folder_name, off):
                        def pg(done, total, text, image=None):
                            with JOBS_LOCK:
                                job = JOBS.get(job_id)
                                if not job:
                                    return
                                job["done"] = off + int(done or 0)
                                log(job, text)
                                if image:
                                    url = "/api/files/%s/%s/%s" % (batch, folder_name, image)
                                    if url not in entry["images"]:
                                        entry["images"].append(url)
                        return pg

                    pg = make_progress(group_entry, folder, offset)
                    pipe = pipeline.Pipeline(
                        backend, upgrades=upgrades, count=count,
                        size_cm=int(body.get("size_cm") or 40),
                        category=body.get("category") or "pillow-shape",
                        progress=pg,
                        title_provider=title_provider,
                        std_options=std_options,
                    )
                    result = pipe.run(gdir, theme, batch=batch, group_index=index,
                                      rename=True, title=None,
                                      category=body.get("category") or "pillow-shape")

                    # Group finished: files were renamed to their final names, so
                    # swap the live (slot-named) URLs for the final ones.
                    with JOBS_LOCK:
                        job = JOBS[job_id]
                        group_entry["label"] = result["title"]
                        group_entry["errors"] = result["errors"]
                        group_entry["images"] = [
                            "/api/files/%s/%s/%s" % (batch, folder, name)
                            for name in result["files"]
                        ]
                    index_rows.append((index, result["title"]))

                title_tool.write_batch_index(base_dir, index_rows)
                with JOBS_LOCK:
                    JOBS[job_id]["status"] = "done"
            except Exception as exc:
                logger.exception("任务 %s 失败", job_id)
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                    job["status"] = "error"
                    job["error"] = str(exc)

        threading.Thread(target=worker, daemon=True).start()
        return self._json({"job_id": job_id, "batch": batch})


def create_server(root, host="127.0.0.1", port=8765, config=None, config_path=None):
    """Build (but do not start) the HTTP server.

    ``port=0`` lets the OS pick a free port; read the actual one from
    ``httpd.server_address[1]``. Returns the server so callers (e.g. the PyQt
    desktop shell) can run ``serve_forever()`` on a background thread and
    shut it down when the window closes.
    """
    config = dict(config or {})
    config.setdefault("output_root", str(root / "output"))
    config.setdefault("config_path", str(config_path or (root / "config.json")))
    from oneclick_pillow.logging_config import setup_logging
    setup_logging()
    handler = type("BoundHandler", (Handler,), {})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.app_config = config
    return httpd


def serve(root, host="127.0.0.1", port=8765, config=None, config_path=None):
    httpd = create_server(root, host, port, config, config_path)
    host, port = httpd.server_address[0], httpd.server_address[1]
    print("一键出图 服务已启动:  http://%s:%d" % (host, port))
    print("输出目录: %s" % httpd.app_config["output_root"])
    print("配置文件: %s" % httpd.app_config["config_path"])
    print("按 Ctrl+C 停止")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve(HERE)
