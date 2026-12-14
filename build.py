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
import os

# ============================================
# 🔧 在模块加载时设置一次编码（全局生效）
# ============================================
def setup_console_encoding():
    """设置控制台编码为 UTF-8（仅在 Windows 上需要）"""
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
            sys.stderr.reconfigure(encoding='utf-8')
        except AttributeError:
            # Python 3.6 及以下
            import io
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    # 设置环境变量
    os.environ['PYTHONIOENCODING'] = 'utf-8'
    os.environ['PYTHONUTF8'] = '1'


# 统一使用 pyvenv
VENV_DIR = ".myvenv"
def get_venv_bin():
    """返回虚拟环境的可执行文件目录"""
    if os.name == 'nt':
        return os.path.join(VENV_DIR, 'Scripts')
    else:
        return os.path.join(VENV_DIR, 'bin')

def run_command(command, use_venv=True):
    """执行 shell 命令，可选择是否使用虚拟环境"""
    env = os.environ.copy()
    if use_venv:
        venv_bin = get_venv_bin()
        # 将虚拟环境 bin 目录插入 PATH 最前面，确保优先调用
        env['PATH'] = venv_bin + os.pathsep + env.get('PATH', '')
    try:
        subprocess.run(command, check=True, shell=True,
                       encoding='utf-8', env=env)
        print(f"success: {command}")
    except subprocess.CalledProcessError as e:
        print(f"failed: {command}")
        print(e)

def build_for_windows():
    exclude_modules = [
        # 1) 科学计算 / 可视化 / ML
        'dash', 'dash_core_components', 'dash_html_components',
        'matplotlib', 'pylab', 'contourpy', 'cycler', 'kiwisolver',
        'fonttools', 'scipy', 'skimage', 'sklearn', 'seaborn', 'altair',
        # 'cv2', 'opencv', 'opencv_python', 'opencv_contrib_python',
        'pyarrow', 'tables', 'h5py', 'numba',
        'torch', 'torchvision', 'torchaudio', 'torchtext',
        'tensorflow', 'tensorboard', 'tensorflow_estimator',
        'transformers', 'timm', 'sentencepiece',
        'nltk', 'spacy', 'gensim',
        'statsmodels', 'patsy', 'sympy',

        # 2) PyQt 未使用的子模块（macOS 下同样巨大）
        'PyQt5.QtWebEngine', 'PyQt5.QtWebEngineWidgets',
        'PyQt5.QtWebEngineCore', 'PyQt5.QtWebChannel',
        'PyQt5.QtQml', 'PyQt5.QtQuick', 'PyQt5.QtQuickWidgets',
        'PyQt5.Qt3DCore', 'PyQt5.Qt3DRender',
        'PyQt5.Qt3DAnimation', 'PyQt5.Qt3DExtras',
        'PyQt5.QtMultimedia', 'PyQt5.QtMultimediaWidgets',
        'PyQt5.QtSql', 'PyQt5.QtTest',
        'PyQt5.QtSensors', 'PyQt5.QtSerialPort',
        'PyQt5.QtPositioning', 'PyQt5.QtNfc',
        'PyQt5.QtBluetooth', 'PyQt5.QtTextToSpeech',
        'PyQt5.QtDataVisualization',
        'PyQtWebEngine',

        # 3) Web 框架
        'flask', 'flask_cors', 'flask_login', 'flask_migrate',
        'flask_sqlalchemy', 'flask_wtf', 'werkzeug',
        'jinja2', 'markupsafe',
        'django', 'fastapi', 'starlette', 'gradio', 'uvicorn',
        'tornado', 'sqlalchemy',

        # 4) Notebook / 调试 / 反编译工具
        'jupyter', 'IPython', 'ipykernel', 'nbformat', 'nbconvert',
        'jupyter_client', 'jupyter_core', 'jupyterlab_pygments',
        'prompt_toolkit', 'pexpect', 'ptyprocess',
        'pytest', 'unittest', 'pydoc', 'doctest',
        'pygments', 'rich',
        'uncompyle6', 'decompyle3',

        # 5) 标准库/其他里通常不需要的模块
        'tkinter', 'tkinter.ttk', 'tcl', 'tix',
        'lib2to3',
        'test', 'tests',
        'idlelib',
        'curses', 'readline', 'bsddb',
        'matplotlib.backends.backend_tkagg',
        'websockets',
        'pyzmq',
    ]
    exclude_str = ' '.join([f'--exclude-module {m}' for m in exclude_modules])

    project_root = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(project_root)
    

    #1. 核心作用：不用反斜杠 \ 实现字符串换行
    # Python 有个规则：
    # 只要表达式被圆括号 ()、方括号 []、大括号 {} 包裹，代码可以直接换行，不需要换行符 \。
    # 你这段代码本质是：把一整段 f-string 拆成多行书写，外层括号只是用来允许换行，不产生元组效果。
    command = (
        f'echo y | pyinstaller --onefile --windowed --name="一键出图" '
        f'--icon=app.ico '
        f'--add-data "web;web" '
        f'--add-data "./oneclick_pillow/theme_data.json;./oneclick_pillow/" '
        f'--add-data "./config.json;./" '
        # f'{exclude_str} '  # 添加排除项
        f'--clean --noconfirm gui.py'
    )

    run_command(command)


def build_for_linux():
    exclude_modules = [
        # 深度学习框架（你肯定没用到的）
        'torch', 'torchvision', 'torchaudio', 'torchtext',
        'tensorflow', 'tensorboard', 'tensorflow_estimator',
        'transformers', 'timm',

        # 科学计算（如果只用基础功能可以排除部分）
        'scipy', 'matplotlib', 'seaborn',

        # 其他冗余
        'pytest', 'unittest', 'pydoc', 'doctest',
        'jupyter', 'IPython', 'pygments',
        'jinja2',  # 除非你的html模板需要
        'flask', 'django', 'fastapi',  # web框架
        'gradio', 'altair', 'narwhals',
        'websockets', 'uvicorn',
        'sqlalchemy',  # 如果pandas不用sql功能
        'pyarrow',  # 如果pandas不用parquet
        'tkinter', 'matplotlib.backends.backend_tkagg',
    ]
    exclude_str = ' '.join([f'--exclude-module {m}' for m in exclude_modules])

    project_root = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(project_root)
    
    commands = [
        f'pyinstaller --onefile --windowed --name="一键出图" --icon=app.ico  --add-data "web:web" --add-data "./oneclick_pillow/theme_data.json:./oneclick_pillow/" --add-data "./config.json:./" --clean --noconfirm gui.py',
    ]
    for command in commands:
        run_command(command)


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

    # 立即执行（模块加载时）
    setup_console_encoding()

    # 使用pyvenv来统一编译环境。 减少环境影响。
    if os.name == 'nt':  # 'nt' for Windows
        # 创建虚拟环境（使用系统 Python）
        run_command("python -m venv " + VENV_DIR, False)
        # 安装依赖（使用虚拟环境中的 pip）。 后续的所有操作也都使用虚拟环境。
        run_command(
            "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn",
            use_venv=True
        )
        build_for_windows()
    elif os.name == 'posix':  # 'posix' for Linux/Unix/macOS
        run_command("python3 -m venv " + VENV_DIR, False)
        run_command(
            "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn",
            use_venv=True
        )
        build_for_linux()
    else:
        print("os is not supported")


if __name__ == "__main__":
    sys.exit(main())

