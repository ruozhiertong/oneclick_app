#!/usr/bin/env python3
"""一键出图 —— 跨平台打包脚本。

PyInstaller 不能交叉编译：必须在目标平台（macOS / Windows / Linux）本机运行。

用法：
    python build.py

前置依赖：
    三个平台共有：pip install pyinstaller pillow numpy opencv-python
    桌面窗口  ：pip install pywebview
    Linux 还需  ：GTK 绑定（python3-gi）或 PyQt5（二选一，pywebview 用）

产物：
    dist/一键出图/      整个目录一起分发，双击其中的可执行文件运行
    macOS   -> 内为 一键出图
    Windows -> 内为 一键出图.exe
    Linux   -> 内为 一键出图
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / "oneclick_app.spec"


def check_env():
    missing = []
    for mod in ("PyInstaller", "cv2", "numpy", "PIL", "webview"):
        try:
            __import__(mod)
        except Exception:
            missing.append(mod)
    if missing:
        sys.stderr.write(
            "缺少打包依赖: %s\n请先安装：\n"
            "    pip install pyinstaller pillow numpy opencv-python pywebview\n"
            "（Linux 另需 python3-gi 或 PyQt5）\n" % ", ".join(missing)
        )
        return False
    return True


def main():
    if not check_env():
        return 1

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", str(SPEC)]
    print("运行:", " ".join(cmd))
    rc = subprocess.call(cmd, cwd=str(ROOT))
    if rc != 0:
        sys.stderr.write("打包失败（退出码 %d）\n" % rc)
        return rc

    out_dir = ROOT / "dist" / "一键出图"
    exe = out_dir / ("一键出图.exe" if sys.platform.startswith("win") else "一键出图")
    print("\n打包完成：")
    print("  目录：%s" % out_dir)
    print("  运行：%s" % exe)
    if sys.platform == "darwin":
        print("  .app：%s（双击即可运行）" % (ROOT / "dist" / "一键出图.app"))
        print("提示：分发时拷贝 一键出图.app 即可（.app 已包含全部依赖）。")
    else:
        print("提示：分发时请拷贝整个 dist/一键出图 目录，而不是单个可执行文件。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
