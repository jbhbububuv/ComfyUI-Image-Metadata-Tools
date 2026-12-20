"""注册装配：把节点类注册成三套名字（同一实现）。

1. **原名**（如 `SaveImageAndLatent`）—— 正向节点名；
2. **旧名**（`SaveWebP_Lossy` 等，见 `core.LEGACY_ALIASES`）—— 历史工作流的 `class_type`
   仍可加载，生成 `DEPRECATED` 子类，显示名带「（旧）」前缀；
3. **汇总分类别名**（`<原名>@tools`）—— 子类仅改 `CATEGORY` 为 `metadata_tools`，
   让「元数据工具」一级分类能列出本包全部节点，原分类不受影响。

⚠️ V3 别名（`RecordMetadataFields@tools`）不走第 3 条的动态子类，而是在 `nodes/record.py`
里显式定义并预置 `_CATEGORY`（父类 Schema 缓存会经 MRO 污染子类）。
"""
from ..core import DEPRECATED_PREFIX, LEGACY_ALIASES, SUMMARY_CATEGORY, SUMMARY_SUFFIX
from .record import RecordImageMetadata, V3_ENTRIES
from .save import SaveImageAndLatent, SaveImagePNG, SaveImageWebP, SaveLatentFile
from .save_avif import SaveImageAVIF
from .save_dual import SaveImageAndLatentDual
from .switch import LazySwitchMulti
from .text import PreviewTextPassthrough, RandomPromptPicker
from .view import ConvertImageToWorkflow, ViewImageMetadata


# ======================================================================== 注册装配
# V1 节点（顺序即菜单里的原始顺序；V3 节点单独装配）
_BASE_NODES = [
    RecordImageMetadata,
    ViewImageMetadata,
    SaveImageWebP,
    SaveImageAVIF,
    SaveImagePNG,
    SaveLatentFile,
    SaveImageAndLatent,
    SaveImageAndLatentDual,
    ConvertImageToWorkflow,
    PreviewTextPassthrough,
    RandomPromptPicker,
    LazySwitchMulti,
]

_DISPLAY_NAMES = {
    "RecordImageMetadata": "记录图片元数据",
    "ViewImageMetadata": "查看图片元数据",
    "SaveImageWebP": "保存 WebP（有损·含元数据）",
    "SaveImageAVIF": "保存 AVIF（有损·含元数据）",
    "SaveImagePNG": "保存 PNG（输出路径）",
    "SaveLatentFile": "保存 Latent（输出路径）",
    "SaveImageAndLatent": "保存图片与 Latent（含元数据）",
    "SaveImageAndLatentDual": "保存图片与 Latent（二采·含元数据）",
    "ConvertImageToWorkflow": "图片转工作流",
    "PreviewTextPassthrough": "预览文本（透传）",
    "RandomPromptPicker": "随机取词（提示词抽样）",
    "LazySwitchMulti": "多路懒开关",
}

NODE_CLASS_MAPPINGS = {cls.__name__: cls for cls in _BASE_NODES}
NODE_DISPLAY_NAME_MAPPINGS = dict(_DISPLAY_NAMES)

# V3 节点（旧版 ComfyUI 下 V3_ENTRIES 为空，自动跳过）
for _reg_name, (_cls, _display) in V3_ENTRIES.items():
    NODE_CLASS_MAPPINGS[_reg_name] = _cls
    NODE_DISPLAY_NAME_MAPPINGS[_reg_name] = _display


def _make_deprecated_alias(base_cls):
    """生成一个标记为 DEPRECATED 的子类，用作旧注册名别名（不影响新节点）。"""
    return type(base_cls.__name__ + "_LegacyAlias", (base_cls,), {"DEPRECATED": True})


for _old_name, _new_name in LEGACY_ALIASES.items():
    NODE_CLASS_MAPPINGS[_old_name] = _make_deprecated_alias(NODE_CLASS_MAPPINGS[_new_name])
    NODE_DISPLAY_NAME_MAPPINGS[_old_name] = DEPRECATED_PREFIX + NODE_DISPLAY_NAME_MAPPINGS[_new_name]


for _base in _BASE_NODES:
    _alias_cls = type(
        _base.__name__ + "_SummaryAlias", (_base,), {"CATEGORY": SUMMARY_CATEGORY}
    )
    _reg = _base.__name__ + SUMMARY_SUFFIX
    NODE_CLASS_MAPPINGS[_reg] = _alias_cls
    NODE_DISPLAY_NAME_MAPPINGS[_reg] = NODE_DISPLAY_NAME_MAPPINGS[_base.__name__]
