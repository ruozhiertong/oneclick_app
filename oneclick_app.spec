# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（跨平台 onedir，生成 dist/一键出图/）。

在目标平台本机运行（PyInstaller 不支持交叉编译）：
    python build.py                 # 推荐：自动检查环境并打包
或直接：
    python -m PyInstaller --noconfirm oneclick_app.spec

产物：
    macOS   dist/一键出图/一键出图
    Windows dist/一键出图/一键出图.exe
    Linux   dist/一键出图/一键出图

说明：
 - 采用 onedir 布局：所有资源统一在 _internal/ 下，路径与源码一致，
   避免 macOS .app 把 Resources/Frameworks 拆分导致的资源定位问题。
 - cv2 从冻结模块图排除、整包作为数据分发，并配合 runtime hook
   pyi_rth_cv2.py 直接加载原生扩展，规避 opencv 引导的递归导入。
 - webview 平台后端按当前系统选择：macOS=cocoa，Windows=winforms/EdgeChromium，
   Linux=GTK 或 Qt（取决于已安装的绑定）。
"""
import os
import sys
from pathlib import Path

import cv2  # 仅用于定位源包路径（构建机上可正常 import）
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
CV2_DIR = os.path.dirname(cv2.__file__)
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

# 运行时数据文件（onedir 下均在 _internal/ 内，路径与源码一致）：
#  - web/                 网页界面（webui.WEB_DIR = HERE/web）
#  - theme_data.json      主题库（themes.DATA_PATH = __file__ 同级）
#  - cv2 整包             由 runtime hook 直接加载原生扩展
#  - webview 自带资源      js/css 等
#  - config.json          首次使用时复制到 ~/.oneclick_app/config.json
datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "oneclick_pillow" / "theme_data.json"), "oneclick_pillow"),
    (CV2_DIR, "cv2"),
    (str(ROOT / "config.json"), "."),   # 首次使用复制到 ~/.oneclick_app/config.json
]
datas += collect_data_files("webview")


def _have(module):
    try:
        __import__(module)
        return True
    except Exception:
        return False


# webview 的平台后端隐藏导入：未安装的绑定不要强行加入，否则会产生
# "Hidden import not found" 噪声甚至收集失败。
hiddenimports = collect_submodules("numpy.core")
if IS_MAC:
    hiddenimports += ["webview.platforms.cocoa"]
elif IS_WIN:
    hiddenimports += ["webview.platforms.winforms", "webview.platforms.edgechromium"]
else:
    if _have("gi"):
        hiddenimports += ["webview.platforms.gtk"]
    if _have("PyQt5") or _have("PyQt6") or _have("qtpy"):
        hiddenimports += ["webview.platforms.qt"]

a = Analysis(
    [str(ROOT / "gui.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[str(ROOT / "pyi_rth_cv2.py")],
    excludes=["cv2"],       # 排除出冻结模块图，交由 runtime hook 加载原生库
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="一键出图",
    debug=False,
    strip=False,
    upx=False,
    console=False,          # windowed：双击不弹终端（Windows 下即 --noconsole）
    icon=str(ROOT / "app.ico") if IS_WIN and (ROOT / "app.ico").is_file() else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    strip=False,
    upx=False,
    name="一键出图",
)

# macOS 额外生成可双击的 .app（Windows/Linux 不需要）。
# 资源统一在 Contents/Frameworks 下，sys._MEIPASS 指向那里，代码无需区分。
if IS_MAC:
    app = BUNDLE(
        coll,
        name="一键出图.app",
        icon=None,
        bundle_identifier="com.oneclick.pillow",
        info_plist={
            "CFBundleDisplayName": "一键出图",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "10.15",
        },
    )
