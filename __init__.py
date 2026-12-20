"""ComfyUI-Image-Metadata-Tools：包入口。

结构（**简单两层**，职责连贯优先，`tools/verify_package_layout.py` 强制）：

    __init__.py     本文件：只做装配（注册映射 / 前端目录 / 核心 SaveImage 补丁）
    core/           共享层：naming·values·meta·dynamic·webp·storage + 装配入口
    nodes/          节点层：record·view·save·save_dual·switch·text·register + 装配入口
    webp_config.py  libwebp 工具路径配置
    web/            前端扩展（动态参数编辑器、质量条件显隐、文本预览、懒开关插槽）
    tools/          非节点的独立脚本（清理工具与验证脚本）

依赖单向：`nodes/ → core/`，`core/` 不知道 `nodes/` 存在。

本文件只做三件事：

1. 暴露 ComfyUI 需要的 `NODE_CLASS_MAPPINGS` / `NODE_DISPLAY_NAME_MAPPINGS`；
2. 暴露前端扩展目录 `WEB_DIRECTORY`（`web/*.js`）；
3. 给核心内置 `SaveImage` 打补丁，让存 PNG 时也带上本包的 `record_any`。
"""
import sys

from .core import extract_record_any
from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

# 兼容重构前的包级私有名（当时由 `from .nodes import _extract_record_any` 引入）
_extract_record_any = extract_record_any

# 前端扩展目录：quality 条件显隐、动态参数编辑器、文本预览
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]


def _patch_core_saveimage():
    """让核心内置 SaveImage(存 PNG) 也把 RecordAny 的自定义元数据写入 PNG 文本块。

    核心 SaveImage 会把 extra_pnginfo 的所有键写成 PNG 文本块；这里把解析出的
    record_any 容器注入 extra_pnginfo，即可与 prompt/workflow 一同保存。
    """
    # 核心 nodes 模块在自定义节点加载前已被 ComfyUI 导入，避免和本包的 nodes.py 撞名
    core_nodes = sys.modules.get("nodes")
    if core_nodes is None:
        return
    save_cls = getattr(core_nodes, "SaveImage", None)
    if save_cls is None or getattr(save_cls, "_record_any_patched", False):
        return
    orig = save_cls.save_images

    def patched(self, *args, **kwargs):
        # 兼容位置参数调用：save_images(images, filename_prefix, prompt, extra_pnginfo)
        prompt = kwargs.get("prompt") if "prompt" in kwargs else (args[2] if len(args) > 2 else None)
        extra = (kwargs.get("extra_pnginfo") if "extra_pnginfo" in kwargs
                 else (args[3] if len(args) > 3 else None))
        record_any = extract_record_any(prompt)
        if record_any:
            merged = dict(extra) if isinstance(extra, dict) else {}
            merged["record_any"] = record_any
            if len(args) > 3:
                args = args[:3] + (merged,) + args[4:]
            else:
                kwargs = dict(kwargs)
                kwargs["extra_pnginfo"] = merged
        return orig(self, *args, **kwargs)

    save_cls.save_images = patched
    save_cls._record_any_patched = True


_patch_core_saveimage()
