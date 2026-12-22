"""The one-click generation pipeline.

Mirrors pillow_gen.generate() (pillow_gen.py:1482-1900) with the licensing,
billing, publishing and upstream-relay concerns removed:

  stage 1  standard.png   text-to-image, one per group (the only reference)
  stage 2  scene slots    image-to-image with standard.png as the reference
  stage 3  local slots    03_size / 06_multiview composed locally from standard.png
  stage 4  badges         every scene image gets the two top capsules
  stage 5  titles         标题.txt per group, 全部标题.txt per batch
  stage 6  renaming       日期_批次_NN组_NNN.png

Everything is resumable: finished slots are recorded in .completed.json and
skipped on the next run.
"""

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import imaging, prompts, titles

log = logging.getLogger("oneclick.pipeline")

SLOT_ORDER = ["01_scene", "02_scene", "03_size", "04_woman", "05_woman",
              "06_multiview", "07_scene", "08_scene"]
EXTRA_SLOT_ORDER = ["09_scene", "10_scene"]
LOCAL_SLOTS = ("03_size", "06_multiview")

STANDARD_MIN_BYTES = 20000
COMPLETED_MANIFEST = ".completed.json"

_MAX_PARALLEL = 3
_MAX_ATTEMPTS = 3


class PipelineError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Resume support
# ---------------------------------------------------------------------------

def _manifest_path(out_dir):
    return Path(out_dir) / COMPLETED_MANIFEST


def _load_completed(out_dir):
    try:
        raw = json.loads(_manifest_path(out_dir).read_text(encoding="utf-8"))
        rows = raw.get("slots") if isinstance(raw, dict) else []
    except Exception:
        return set()
    try:
        return {str(s) for s in rows if s and Path(str(s)).name == str(s)}
    except Exception:
        return set()


def _mark_completed(out_dir, slot):
    slot = str(slot or "").strip()
    if not slot or Path(slot).name != slot:
        return False
    path = _manifest_path(out_dir)
    slots = _load_completed(out_dir)
    if slot in slots:
        return True
    slots.add(slot)
    tmp = path.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps({"version": 1, "slots": sorted(slots),
                                    "updated": time.time()}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass
    return True


# ---------------------------------------------------------------------------
# Naming
# ---------------------------------------------------------------------------

def batch_id(day=None, index=1):
    day = day or time.strftime("%Y%m%d%H%M")
    return "%s_%03d" % (day, int(index))


def group_dir_name(index, label):
    label = re.sub(r"[\\/:*?\"<>|]", "", str(label or "")).strip()
    label = label.replace("·", "·")[:24] or "款"
    return "第%02d组_%s" % (int(index), label)


def _slot_number_map(count=9):
    """Map each slot to its output number; the standard image is always last.

    The original project numbers images ...101..108 with the reference image
    as ...109, so for count=9 the eight slots are 001-008 and the standard
    image is 009. For count=10 there are nine slots, so the standard image
    becomes 010 -- numbering by slot order avoids a collision with the
    optional 09_scene / 10_scene slots.
    """
    slots = (SLOT_ORDER + EXTRA_SLOT_ORDER)[: max(1, int(count)) - 1]
    mapping = {}
    for index, slot in enumerate(slots, start=1):
        mapping[slot] = index
    mapping["standard"] = len(slots) + 1
    return mapping


def _rename_targets(batch, group_index, count=9):
    numbers = _slot_number_map(count)
    return {
        slot: "%s_%02d_%03d.png" % (batch, int(group_index), number)
        for slot, number in numbers.items()
    }


def rename_images(group_dir, batch, group_index, dry_run=False, count=9):
    """Rename slot files to 日期_批次_NN组_NNN.png."""
    group_dir = Path(group_dir)
    mapping = _rename_targets(batch, group_index, count)

    results = []
    for slot, target_name in mapping.items():
        src = group_dir / (slot + ".png")
        if not src.is_file():
            continue
        dst = group_dir / target_name
        results.append((src, dst))
        if dry_run:
            continue
        if dst.exists():
            dst.unlink()
        shutil.move(str(src), str(dst))
    if not dry_run:
        _mark_completed(group_dir, "renamed")
    return results


def restore_slots(group_dir, batch, group_index, count=9):
    """Undo a previous rename so a re-run can resume from the manifest.

    After renaming, the slot files no longer exist under their slot names, so
    the resume check would regenerate every image. This maps them back.
    """
    group_dir = Path(group_dir)
    mapping = _rename_targets(batch, group_index, count)

    restored = []
    for slot, target_name in mapping.items():
        dst = group_dir / target_name
        src = group_dir / (slot + ".png")
        if dst.is_file() and not src.is_file():
            shutil.move(str(dst), str(src))
            restored.append(slot)
    return restored


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

class Pipeline:
    def __init__(self, backend, upgrades=None, count=9, size_cm=40,
                 category="pillow-shape", max_workers=_MAX_PARALLEL, progress=None,
                 title_provider=None, std_options=None):
        self.backend = backend
        self.upgrades = upgrades or prompts.Upgrades()
        self.std_options = std_options or prompts.StandardOptions()
        self.count = int(count)
        self.size_cm = int(size_cm)
        self.category = category
        self.max_workers = max_workers
        self.progress = progress
        # Optional callable(theme, std_path, category) -> raw title string.
        # Invoked after the standard (first) image is on disk so a vision
        # model can title from the actual picture. Any exception falls back
        # to the template title so generation never breaks.
        self.title_provider = title_provider
        self.errors = {}

    def _emit(self, done, total, text, image=None):
        if self.progress:
            try:
                self.progress(done, total, text, image)
            except TypeError:
                self.progress(done, total, text)

    # -- stage 1 ---------------------------------------------------------
    def _standard_image(self, out_dir, theme, completed):
        std_path = out_dir / "standard.png"
        # The source checks the file size (pillow_gen.py:1537). The manifest is
        # checked too so a finished standard image is never re-billed, even if
        # the file is smaller than the threshold (e.g. a compact mock render).
        if ("standard" in completed) or (
            std_path.exists() and std_path.stat().st_size > STANDARD_MIN_BYTES
        ):
            self._emit(0, self.count, "复用已有标准图 standard.png", "standard.png")
            return std_path
        # 每次真正出图都换一条微变化短语，保证同主题同提示词也不会得到同一张图；
        # 完整提示词（含该短语）写入 standard_prompt.txt，便于复现。
        variation = prompts.pick_variation(prompts.subject_kind(theme))
        prompt = prompts.standard_prompt(theme, self.upgrades, variation=variation,
                                         options=self.std_options)
        (out_dir / "standard_prompt.txt").write_text(prompt, encoding="utf-8")
        self._emit(0, self.count, "生成标准图（印花基准）…")
        raw = self._call(prompt, None, "standard")
        std_path.write_bytes(raw)
        _mark_completed(out_dir, "standard")
        completed.add("standard")
        self._emit(0, self.count, "标准图完成", "standard.png")
        return std_path

    # -- stage 2 ---------------------------------------------------------
    def _render_scenes(self, out_dir, theme, std_bytes, completed):
        slots, scene_prompts = prompts.scene_prompts(
            theme, count=self.count, use_scene_layouts=True, upgrades=self.upgrades,
            size_cm=self.size_cm,
        )
        jobs = []
        for slot in slots:
            if slot in LOCAL_SLOTS:
                continue
            text = scene_prompts.get(slot)
            if not text:
                continue
            existing = out_dir / (slot + ".png")
            if slot in completed and existing.is_file() and existing.stat().st_size > 0:
                continue
            jobs.append((slot, text))
        if not jobs:
            return completed

        failures = []
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            if not jobs:
                break
            with ThreadPoolExecutor(max_workers=min(self.max_workers, len(jobs))) as pool:
                futures = {
                    pool.submit(self._call, text, std_bytes, slot): (slot, text)
                    for slot, text in jobs
                }
                for future in as_completed(futures):
                    slot, text = futures[future]
                    try:
                        raw = future.result()
                        if not raw or len(raw) < 1000:
                            raise PipelineError("图片返回的数据不完整")
                        path = out_dir / (slot + ".png")
                        tmp = path.with_suffix(".png.tmp")
                        tmp.write_bytes(raw)
                        tmp.replace(path)
                        imaging.add_badges(str(path))
                        _mark_completed(out_dir, slot)
                        completed.add(slot)
                        self._emit(len(completed), self.count, "已生成 %s" % slot, slot + ".png")
                    except Exception as exc:
                        failures.append((slot, text, exc))
                        self.errors[slot] = str(exc)[:220]
                        log.error("场景 %s 生成失败: %s", slot, exc)
            jobs = [(slot, text) for slot, text, exc in failures]
            if jobs and attempt < _MAX_ATTEMPTS:
                self._emit(len(completed), self.count, "重试 %d 张失败场景图…" % len(jobs))
                time.sleep(1.0 * attempt)
        return completed

    # -- stage 3 ---------------------------------------------------------
    def _compose_local(self, out_dir, std_path, completed):
        size_path = out_dir / "03_size.png"
        if not (size_path.is_file() and size_path.stat().st_size > 0):
            try:
                orientation = imaging.make_size_sheet(str(std_path), str(size_path), self.size_cm)
                _mark_completed(out_dir, "03_size")
                completed.add("03_size")
                self._emit(len(completed), self.count, "已完成 03_size（%s尺寸图）" % (orientation or ""),
                           "03_size.png")
            except Exception as exc:
                self.errors["03_size"] = str(exc)[:220]
                log.error("尺寸图合成失败: %s", exc)
                self._emit(len(completed), self.count, "尺寸图合成失败")

        multi_path = out_dir / "06_multiview.png"
        if not (multi_path.is_file() and multi_path.stat().st_size > 0):
            try:
                imaging.compose_front_back_plate(str(std_path), str(multi_path), include_badges=True)
                _mark_completed(out_dir, "06_multiview")
                completed.add("06_multiview")
                self._emit(len(completed), self.count, "已完成 06_multiview", "06_multiview.png")
            except Exception as exc:
                self.errors["06_multiview"] = str(exc)[:220]
                log.error("正反面图合成失败: %s", exc)
                self._emit(len(completed), self.count, "正反面图合成失败")
        return completed

    # -- backend call with retry ----------------------------------------
    def _call(self, prompt, ref_bytes, slot):
        last = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                return self.backend.generate(prompt, ref_bytes=ref_bytes,
                                             request_id="oneclick-%s" % uuid.uuid4().hex[:12])
            except Exception as exc:
                last = exc
                log.warning("%s 第 %d 次调用失败: %s", slot, attempt, exc)
                retryable = getattr(exc, "retryable", False)
                if not retryable or attempt >= _MAX_ATTEMPTS:
                    break
                time.sleep(1.0 * attempt)
        raise last if last else PipelineError("%s 生图失败" % slot)

    # -- main ------------------------------------------------------------
    def run(self, out_dir, theme, batch=None, group_index=1, rename=True,
            title=None, category=None):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        batch = batch or batch_id()
        category = category or self.category

        completed = _load_completed(out_dir)
        # A previous run may have renamed the files; put them back so the
        # resume check below sees the slots and skips finished work.
        restored = restore_slots(out_dir, batch, group_index, self.count)
        if restored:
            self._emit(0, self.count, "恢复上次已完成的 %d 个槽位" % len(restored))
        self._emit(0, self.count, "随机选中：%s" % theme.get("label", ""))

        try:
            std_path = self._standard_image(out_dir, theme, completed)
            std_bytes = std_path.read_bytes()
        except Exception as exc:
            log.error("标准图生成失败，该组跳过: %s", exc)
            self.errors["standard"] = str(exc)[:220]
            self._emit(0, self.count, "标准图失败，本组跳过: %s" % str(exc)[:300])
            return {
                "out_dir": str(out_dir),
                "title": "",
                "batch": batch,
                "slots": sorted(completed),
                "errors": dict(self.errors),
                "files": sorted(p.name for p in out_dir.glob("*.png")),
                "failed": True,
                "stage": "standard",
            }

        completed = self._render_scenes(out_dir, theme, std_bytes, completed)
        completed = self._compose_local(out_dir, std_path, completed)

        # Titles: explicit override wins; otherwise ask the vision model
        # (title_provider, reading the first image that just landed on disk);
        # anything goes wrong -> deterministic template title keeps the run
        # complete and 标题.txt always written.
        if title:
            final_title = titles.fit_title(titles.clean_title(title), category)
        elif self.title_provider:
            try:
                cleaned = titles.clean_title(
                    titles.pick_title(self.title_provider(theme, std_path, category),
                                      category))
                final_title = titles.fit_title(cleaned, category)
                if final_title != cleaned:
                    self._emit(len(completed), self.count,
                               "AI 标题超长（%d 字符），已按分句裁剪到 %d 字符内"
                               % (titles.title_units(cleaned),
                                  titles.PILLOW_TITLE_MAX_CHARS))
            except Exception as exc:
                log.error("AI 标题生成失败，回退模板标题: %s", exc)
                self._emit(len(completed), self.count,
                           "AI 标题失败，回退模板标题: %s" % str(exc)[:300])
                final_title = titles.fallback_title(theme, category)
        else:
            final_title = titles.fallback_title(theme, category)
        if not final_title:
            final_title = titles.fallback_title(theme, category)
        ok, message = titles.validate(final_title, category)
        if not ok:
            log.warning("标题不可用（%s），回退模板标题: %s", message, final_title)
            self._emit(len(completed), self.count,
                       "标题不可用（%s），已回退模板标题" % message)
            fallback = titles.fallback_title(theme, category)
            final_title = fallback
            ok, message = titles.validate(final_title, category)
        titles.write_title(out_dir, final_title)

        if rename:
            rename_images(out_dir, batch, group_index, count=self.count)

        return {
            "out_dir": str(out_dir),
            "title": final_title,
            "batch": batch,
            "slots": sorted(completed),
            "errors": dict(self.errors),
            "files": sorted(p.name for p in out_dir.glob("*.png")),
        }


def run_batch(backend, themes, base_dir, batch=None, count=9, size_cm=40,
              category="pillow-shape", upgrades=None, progress=None,
              title_provider=None, rename=True):
    """Run several groups into one batch directory."""
    base_dir = Path(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    batch = batch or batch_id()
    results = []
    index_rows = []
    for index, theme in enumerate(themes, start=1):
        gdir = base_dir / group_dir_name(index, theme.get("label", "款"))
        gdir.mkdir(parents=True, exist_ok=True)
        pipeline = Pipeline(backend, upgrades=upgrades, count=count, size_cm=size_cm,
                            category=category, progress=progress,
                            title_provider=title_provider)
        result = pipeline.run(gdir, theme, batch=batch, group_index=index,
                              rename=rename, category=category)
        result["group_index"] = index
        result["group_dir"] = str(gdir)
        results.append(result)
        index_rows.append((index, result["title"]))
    titles.write_batch_index(base_dir, index_rows)
    return results
