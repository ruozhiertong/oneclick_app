"""PyInstaller runtime hook —— 冻结启动时预加载 cv2 原生扩展。

opencv 的 cv2/__init__.py 引导会 pop cv2 后再次 import 以加载原生库，在
PyInstaller 冻结环境下该二次导入会重新执行包 __init__ 而触发 recursion。
本钩子在主程序运行前，直接把打包进来的原生 cv2.abi3.so 加载为顶层 "cv2"
模块并注册进 sys.modules，使后续 `import cv2` 命中缓存、不再触发包引导。

oneclick_pillow/imaging.py 只使用 cv2 的原生核心函数（imdecode/imencode/
floodFill/morphologyEx/GaussianBlur/merge/cvtColor 等），不依赖 cv2.aruco
等纯 Python 子模块，因此绕过包引导是安全的。
"""
import os
import sys

if getattr(sys, "frozen", False):
    # numpy C API 需先于 cv2 原生库初始化
    try:
        import numpy  # noqa: F401
        import numpy.core.multiarray  # noqa: F401
    except Exception:
        pass

    import importlib.util

    base = sys._MEIPASS
    cdir = os.path.join(base, "cv2")
    # 原生扩展后缀随平台不同：Windows 为 .pyd，macOS/Linux 为 .so
    suffixes = (".pyd",) if os.name == "nt" else (".so",)
    if os.path.isdir(cdir) and "cv2" not in sys.modules:
        so = next(
            (os.path.join(cdir, f) for f in os.listdir(cdir)
             if f.startswith("cv2.") and f.lower().endswith(suffixes)),
            None,
        )
        if so:
            spec = importlib.util.spec_from_file_location("cv2", so)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            sys.modules["cv2"] = mod
