"""通用值处理：安全序列化、空值/引用判定、张量转 PIL。

本模块是共享层的依赖叶子，不导入包内其它模块。
"""
import json
import math

import numpy as np
import torch
from PIL import Image


# ====================================================================== 通用值处理
# 防御深度嵌套输入（如手工构造的 field_schema）导致 RecursionError；超过即省略该层。
_PUBLISH_MAX_DEPTH = 32


def publish_safe(value, _depth=0):
    """把任意值序列化成可落入元数据的 JSON 结构，避免写入巨大张量。

    张量只保留形状与类型摘要，图像只保留模式与尺寸；未知对象退化为截断的 repr。
    所有要进入元数据的值都必须经过本函数。递归最多 `_PUBLISH_MAX_DEPTH` 层，
    更深的容器直接替换为省略标记（防御恶意/畸形嵌套载荷）。
    """
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        # 非有限浮点（NaN/Infinity）不是合法 JSON，转成字符串避免写出坏元数据
        return value if math.isfinite(value) else str(value)
    if isinstance(value, torch.Tensor):
        return {
            "type": "tensor",
            "shape": list(value.shape),
            "dtype": str(value.dtype),
        }
    if isinstance(value, Image.Image):
        return {"type": "image", "mode": value.mode, "size": list(value.size)}
    if _depth >= _PUBLISH_MAX_DEPTH:
        return f"<嵌套深度超过 {_PUBLISH_MAX_DEPTH} 层，已省略>"
    if isinstance(value, (list, tuple)):
        return [publish_safe(v, _depth + 1) for v in value]
    if isinstance(value, dict):
        try:
            return {str(k): publish_safe(v, _depth + 1) for k, v in value.items()}
        except Exception:
            return repr(value)[:1000]
    # 其它未知对象：只保留类型与截断的 repr，避免异常/超大内容
    try:
        return {"type": str(type(value).__name__), "repr": repr(value)[:1000]}
    except Exception:
        return {"type": str(type(value).__name__)}


def tensor_to_pil(image):
    """ComfyUI 的 IMAGE 张量（[H, W, 3|4]，0..1 浮点）→ PIL Image。

    与核心 `SaveImage` 里 `Image.fromarray(np.clip(255. * img, 0, 255).astype(np.uint8))`
    的写法等价（3 通道 → RGB、4 通道 → RGBA），本包保存节点统一走这里以复用归一化与
    通道判定逻辑。
    """
    arr = 255.0 * image.cpu().numpy()
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.shape[-1] == 4:
        return Image.fromarray(arr, "RGBA")
    return Image.fromarray(arr, "RGB")


def to_json_str(value):
    """把值转成便于人读的 JSON 字符串；已是 JSON 字符串的会先解析再美化缩进。"""
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            return json.dumps(json.loads(value), ensure_ascii=False, indent=2)
        except Exception:
            return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def is_link(value):
    """判断是否为 ComfyUI 图中节点输出的引用（["node_id", socket_index]）。

    node_id 必须是字符串（prompt 键名可为任意字符串，不限于数字，如脚本构造的 prompt），
    socket_index 必须是 int；bool 不算 int。`nodes/switch.py` 用它识别 dynprompt 里的连线占位符。
    """
    return isinstance(value, (list, tuple)) and len(value) == 2 \
        and isinstance(value[0], str) and type(value[1]) is int


def is_blank(value):
    """空值判定：None、空字符串或纯空白字符串都算空（与各节点「留空不写入」的语义一致）。"""
    return value is None or (isinstance(value, str) and value.strip() == "")
