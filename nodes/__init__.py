"""节点层：`nodes/` 包的装配入口。

    record.py    记录类（V1 `RecordImageMetadata` + V3 `RecordMetadataFields`）
    view.py      查看类（`ViewImageMetadata` / `ConvertImageToWorkflow`）
    save.py      保存类（WebP / PNG / Latent / 统合节点）
    save_avif.py AVIF 保存节点
    save_dual.py 二采保存节点（两张图 + 两个 latent，继承统合节点）
    switch.py    多路懒开关（每组二选一，共用布尔开关，懒执行）
    text.py      文本类（`PreviewTextPassthrough` / `RandomPromptPicker`）
    register.py  注册装配（原名 + 旧名别名 + `@tools` 汇总别名）

本模块把这些名字聚合成 `sys.modules["<包名>.nodes"]` 的稳定访问面：`tools/verify_*.py`
与外部脚本按 `nodes.<符号>` 取节点类、映射表，以及共享层符号（`DYNAMIC_FIELD_SLOTS`、
`pick_own_metadata`、`webp_config`）；文件末尾另有一段**旧私有名兼容**（重构前的下划线名）。

⚠️ 与 ComfyUI 核心同名模块区分：取核心节点模块要用 `sys.modules.get("nodes")`
（见包根 `__init__._patch_core_saveimage`），**不要** `import nodes`。
"""
from .. import webp_config  # noqa: F401  保留 nodes.webp_config 的访问路径
# 共享层直通名：外部脚本按 `nodes.<符号>` 取这几个（其余共享逻辑请直接用 `core.<符号>`）
from ..core import DYNAMIC_FIELD_SLOTS, extract_record_any, pick_own_metadata  # noqa: F401
from .record import RecordImageMetadata, RecordMetadataFields, RecordMetadataFieldsSummary
from .register import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from .save import SaveImageAndLatent, SaveImagePNG, SaveImageWebP, SaveLatentFile
from .save_avif import SaveImageAVIF
from .save_dual import SaveImageAndLatentDual
from .switch import DEFAULT_GROUPS, MAX_GROUPS, LazySwitchMulti, clamp_groups, input_name
from .text import PreviewTextPassthrough, RandomPromptPicker
from .view import ConvertImageToWorkflow, ViewImageMetadata


# ================================================== 旧私有名兼容（勿新增用法）
# 重构前这些符号带下划线前缀、集中在单个 nodes.py 里；保留同名再导出，
# 让既有的外部脚本与 `tools/verify_*.py` 继续可用。**新代码请直接用无下划线的公开名。**
from ..core import (  # noqa: E402
    attach_metadata as _attach_metadata,
    build_record_any as _build_record_any,
    build_xmp_packet as _build_xmp_packet,
    collect_dynamic_fields as _collect_dynamic_fields,
    dynamic_field_inputs as _dynamic_field_inputs,
    encode_lossy as _encode_lossy,
    extract_legacy_field_rows as _extract_legacy_field_rows,
    extract_record_any as _extract_record_any,
    gather_image_metadata as _gather_image_metadata,
    getter_from_inputs as _dynamic_getter_from_inputs,
    is_blank as _is_blank,
    is_link as _is_link,
    joint_next_index as _joint_next_index,
    max_index_in_dir as _max_index_in_dir,
    parse_dynamic_schema as _parse_dynamic_schema,
    parse_field_entry as _parse_field_entry,
    parse_xmp_metadata as _parse_xmp_metadata,
    publish_safe as _publish_safe,
    resolve_save_dir as _resolve_save_dir,
    run as _run,
    tensor_to_pil as _tensor_to_pil,
    to_json_str as _to_json_str,
    validate_entries as _validate_dynamic_entries,
)
from ..core import (  # noqa: E402
    LEGACY_ALIASES as _LEGACY_ALIASES,
    SUMMARY_CATEGORY as _SUMMARY_CATEGORY,
    SUMMARY_SUFFIX as _SUMMARY_SUFFIX,
    V3_AVAILABLE as _V3_AVAILABLE,
    v3io as _v3io,
)

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "RecordImageMetadata",
    "ViewImageMetadata",
    "SaveImageWebP",
    "SaveImageAVIF",
    "SaveImagePNG",
    "SaveLatentFile",
    "SaveImageAndLatent",
    "SaveImageAndLatentDual",
    "ConvertImageToWorkflow",
    "PreviewTextPassthrough",
    "RandomPromptPicker",
    "LazySwitchMulti",
    # 懒开关的配套常量（前端插槽数与后端入参名同源，验证脚本按此对账）
    "MAX_GROUPS",
    "DEFAULT_GROUPS",
    "input_name",
    "clamp_groups",
    # V3（旧版 ComfyUI 下为 None）
    "RecordMetadataFields",
    "RecordMetadataFieldsSummary",
]
