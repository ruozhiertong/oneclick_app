"""一键出图 —— 从「小詹AI」项目提取的独立应用。

两阶段生图：
  阶段一  文生图产出 standard.png（白底基准图，全组唯一参考）
  阶段二  以 standard.png 为参考图生图，产出 6 张场景图
  本地    由 standard.png 派生 40cm 尺寸图与正反面图（零漂移、不花积分）

对外接口：
    from oneclick_pillow import run_group, build_backend, themes, prompts
"""

__version__ = "1.0.0"

from .backends import (  # noqa: F401
    CommandBackend,
    HunyuanBackend,
    ImageError,
    MockBackend,
    OpenAICompatBackend,
    build_backend,
)
from .pipeline import Pipeline, batch_id, group_dir_name, rename_images, run_batch  # noqa: F401
from .prompts import Upgrades, scene_prompts, standard_prompt  # noqa: F401
from . import imaging, prompts, themes, titles  # noqa: F401


def run_group(theme, backend, out_dir, **kwargs):
    """Generate one product group. Returns the pipeline result dict."""
    pipeline = Pipeline(
        backend,
        upgrades=kwargs.pop("upgrades", None),
        count=kwargs.pop("count", 9),
        size_cm=kwargs.pop("size_cm", 40),
        category=kwargs.pop("category", "pillow-shape"),
        progress=kwargs.pop("progress", None),
    )
    return pipeline.run(out_dir, theme, **kwargs)


__all__ = [
    "Pipeline",
    "run_batch",
    "run_group",
    "build_backend",
    "rename_images",
    "batch_id",
    "group_dir_name",
    "Upgrades",
    "standard_prompt",
    "scene_prompts",
    "themes",
    "prompts",
    "imaging",
    "titles",
    "ImageError",
    "MockBackend",
    "OpenAICompatBackend",
    "HunyuanBackend",
    "CommandBackend",
]
