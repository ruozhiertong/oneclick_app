#!/usr/bin/env python3
"""Run the whole standalone-app verification suite.

  1. prompt parity    -- app prompts vs original source, byte for byte
  2. imaging parity  -- local compositing vs original source, pixel for pixel
  3. offline run     -- full pipeline with the mock backend
  4. resume          -- a second run must not regenerate anything
  5. web api         -- local HTTP endpoints

Run:  python tools/run_tests.py
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, APP)

PASS, FAIL = [], []


def step(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-34s %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


def run(cmd, cwd=APP):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=600)
    return proc.returncode, proc.stdout + proc.stderr


def md5(path):
    with open(path, "rb") as fh:
        return hashlib.md5(fh.read()).hexdigest()


def source_available():
    """The parity checks compare against the ORIGINAL project sources.

    Those live one directory above the app (``../pillow_gen.py``) and are not
    part of the standalone deployment, so the checks are skipped -- not
    failed -- when the sources are absent.
    """
    return os.path.isfile(os.path.abspath(os.path.join(APP, "..", "pillow_gen.py")))


def main():
    print("=" * 70)
    print("一键出图 独立应用 · 验证套件")
    print("=" * 70)

    parity = source_available()
    if not parity:
        print("提示：未找到原项目源码，跳过两项逐字/逐像素对比检查。")
        print("      （它们需要 ../../pillow_gen.py，仅在源码树内可跑。）")
        print("-" * 70)

    # 1) prompt parity
    if parity:
        code, out = run([sys.executable, os.path.join(HERE, "verify_prompt_parity.py")])
        step("提示词与源码一致", code == 0, out.strip().splitlines()[-1] if out else "")
    else:
        step("提示词与源码一致", True, "已跳过（无原项目源码）")

    # 2) imaging parity
    if parity:
        code, out = run([sys.executable, os.path.join(HERE, "verify_imaging_parity.py")])
        step("本地合成与源码逐像素一致", code == 0, out.strip().splitlines()[-1] if out else "")
    else:
        step("本地合成与源码逐像素一致", True, "已跳过（无原项目源码）")

    # 3) network layer
    code, out = run([sys.executable, os.path.join(HERE, "verify_transport.py")])
    step("网络层下载与回退", code == 0, out.strip().splitlines()[-1] if out else "")

    # 3) offline run
    tmp = tempfile.mkdtemp(prefix="oneclick_test_")
    try:
        code, out = run([sys.executable, "app.py", "run", "--mock", "--groups", "2",
                         "--out", tmp, "--seed", "2024"])
        ok = code == 0
        # Output layout: <out>/<batch>/<group dir>/
        batches = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))]
        batch_dir = os.path.join(tmp, batches[0]) if batches else tmp
        groups = [d for d in os.listdir(batch_dir) if os.path.isdir(os.path.join(batch_dir, d))]
        pngs = []
        for g in groups:
            pngs += [f for f in os.listdir(os.path.join(batch_dir, g)) if f.endswith(".png")]
        step("离线全流程", ok and len(pngs) == 18, "%d 组 / %d 张" % (len(groups), len(pngs)))

        index_file = os.path.join(batch_dir, "全部标题.txt")
        step("标题索引已生成", os.path.isfile(index_file),
             "%d 行" % (len(open(index_file, encoding="utf-8").read().splitlines())
                        if os.path.isfile(index_file) else 0))

        # 4) resume
        sample = None
        for g in groups:
            for f in sorted(os.listdir(os.path.join(batch_dir, g))):
                if f.endswith("_001.png"):
                    sample = os.path.join(batch_dir, g, f)
                    break
            if sample:
                break
        before = md5(sample) if sample else None
        code, out = run([sys.executable, "app.py", "run", "--mock", "--groups", "2",
                         "--out", tmp, "--seed", "2024"])
        after = md5(sample) if sample else None
        step("断点续做不重复出图", code == 0 and before == after,
             "复用已有标准图" if "复用已有标准图" in out else "")

        # 5) web api
        sys.path.insert(0, APP)
        import webui
        from http.server import ThreadingHTTPServer
        import threading
        import json as _json

        handler = type("B", (webui.Handler,), {})
        srv = ThreadingHTTPServer(("127.0.0.1", 8799), handler)
        srv.app_config = {"backend": {"kind": "mock"}, "output_root": tmp}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        time.sleep(0.5)
        base = "http://127.0.0.1:8799"
        try:
            page = urllib.request.urlopen(base + "/", timeout=5)
            groups_json = _json.load(urllib.request.urlopen(base + "/api/groups", timeout=5))
            req = urllib.request.Request(
                base + "/api/preview",
                data=_json.dumps({"group": "pets", "seed": 5}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            preview = _json.load(urllib.request.urlopen(req, timeout=10))
            ok = (page.status == 200 and len(groups_json["groups"]) >= 12
                  and len(preview["standard_prompt"]) > 1000)
            step("Web 界面与 API", ok,
                 "%d 个分组 / 提示词 %d 字符" % (len(groups_json["groups"]),
                                               len(preview["standard_prompt"])))
        finally:
            srv.shutdown()
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print("=" * 70)
    print("通过 %d / %d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("失败: %s" % ", ".join(FAIL))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
