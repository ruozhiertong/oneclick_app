#!/usr/bin/env python3
"""一键出图 —— pywebview 桌面外壳。

用系统原生 WebView（macOS 上是 WKWebView）内嵌现有 Web 界面：后台线程启动
本地 webui 服务，再用原生窗口加载它。网页端的所有功能（折叠面板、逐张增量
显示、图片灯箱、AI 标题开关等）原样保留，只是承载容器从浏览器变成桌面窗口。

运行：
    python gui.py            # 直接启动桌面窗口
    python app.py gui        # 等价入口（走 app.py 的配置加载）

依赖：
    pip install pywebview
（网页版 python app.py serve 不需要这个依赖。）
"""

import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# PyInstaller 冻结后，代码与资源位于只读的 sys._MEIPASS；配置与输出写可写目录。
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BUNDLE_DIR = Path(sys._MEIPASS)                  # 只读资源（web/ 等）
    _exe_dir = Path(sys.executable).resolve().parent
    # macOS .app 内为 Contents/MacOS/xxx：输出放到 .app 所在目录，而非包体内部
    if _exe_dir.name == "MacOS" and _exe_dir.parent.name == "Contents":
        APP_DIR = _exe_dir.parents[2]
    else:
        APP_DIR = _exe_dir                            # 输出默认位置（app 同目录）
else:
    BUNDLE_DIR = HERE
    APP_DIR = HERE

# 配置固定放用户主目录隐藏目录：不随 dist 重新打包被清空，长期保留。
CONFIG_DIR = Path.home() / ".oneclick_app"


def default_config_path():
    return CONFIG_DIR / "config.json"


def _seed_config(config_path):
    """首次使用：把随 app 分发的 config.json 复制到配置目录。

    仅在目标文件不存在时执行，已存在则绝不再覆盖；包里没有 config.json
    时静默跳过（回落到代码默认值）。
    """
    if config_path.exists():
        return False
    bundled = BUNDLE_DIR / "config.json"
    if not bundled.is_file():
        return False
    try:
        data = json.loads(bundled.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        # 相对 output_root 归一化到 app 同目录，避免跟随启动时的 CWD。
        out = str(data.get("output_root") or "").strip()
        if out and not Path(out).is_absolute():
            data["output_root"] = str((APP_DIR / out).resolve())
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        return True
    except Exception as exc:
        sys.stderr.write("初始化 config.json 失败（将使用默认配置）: %s\n" % exc)
        return False


class _Api:
    """通过 pywebview 的 js_api 暴露给网页 JS 的原生能力。

    网页里用 `await window.pywebview.api.choose_dir()` 调用，返回 Promise。
    纯浏览器模式（python app.py serve）没有该对象，前端会回退为手动输入。
    """

    def __init__(self, server=None):
        # 持有 HTTP 服务对象，读取其运行中的 app_config：
        # 网页里保存新根目录后 app_config 会即时更新，这里不会拿到旧值。
        self.server = server

    def _output_root(self):
        cfg = getattr(self.server, "app_config", None) or {}
        return cfg.get("output_root")

    def choose_dir(self):
        import webview
        if not webview.windows:
            return ""
        # FOLDER_DIALOG 弹系统目录选择框，返回选中目录路径元组；取消则空。
        res = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
        return res[0] if res else ""

    def open_output_dir(self):
        """直接在本机打开图片保存根目录，不经 HTTP 请求，返回目录路径。"""
        import webui
        return webui.open_output_dir(self._output_root())


def run(config_path=None):
    """启动内嵌 HTTP 服务 + 原生窗口，返回进程退出码。

    config 由调用方加载（见 app.py）；直接运行本文件时由 main() 加载。
    """
    from oneclick_pillow.logging_config import setup_logging
    setup_logging()

    try:
        import webview
    except ImportError:
        sys.stderr.write(
            "缺少桌面依赖。请先安装：\n"
            "    pip install pywebview\n"
            "或改用网页版：python app.py serve\n"
        )
        return 1

    import webui

    # 配置优先级：显式路径 > 同目录 config.json > ~/.oneclick_app/config.json。
    # 同目录指程序所在目录（开发时是脚本目录，打包后是 app 所在目录），
    # 便于把配置跟随 app 一起分发；都不存在时回落到用户主目录并写入初始配置。
    from app import load_config
    if config_path:
        config_path = Path(config_path)
    else:
        local_config = APP_DIR / "config.json"
        config_path = local_config if local_config.is_file() else default_config_path()
    _seed_config(config_path) # 首次使用从 bundle 复制初始配置
    config = load_config(config_path)

    config = dict(config)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    APP_DIR.mkdir(parents=True, exist_ok=True)
    config.setdefault("output_root", str(APP_DIR / "output"))

    # 后台线程起本地 HTTP 服务；port=0 让系统选空闲端口，避免冲突。
    httpd = webui.create_server(BUNDLE_DIR, host="127.0.0.1", port=0,
                                config=config, config_path=config_path)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    # 原生窗口（系统 WebView）加载页面；webview.start() 阻塞到窗口关闭。
    # confirm_close：关窗前弹系统确认框，避免误点关闭中断正在生成的批次
    # （已生成的图片会保留，未生成的不会继续）。
    webview.create_window("一键出图 V2.2", "http://127.0.0.1:%d/" % port,
                          width=1280, height=880,
                          js_api=_Api(httpd),
                          confirm_close=True,
                          localization={
                              "global.quit": "退出",
                              "global.cancel": "取消",
                              "global.quitConfirmation": "确定要退出吗？正在生成的图片可能会中断。",
                          })
    try:
        webview.start()
    finally:
        # 关窗即退出：停掉后台 HTTP 服务。
        httpd.shutdown()
        httpd.server_close()
    return 0


def main():
    # 允许直接 `python gui.py` 启动；配置路径由 run() 按 冻结/开发 自动解析。
    return run(APP_DIR / "config.json")


if __name__ == "__main__":
    sys.exit(main())
