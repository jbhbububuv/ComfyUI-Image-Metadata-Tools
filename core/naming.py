"""注册名、汇总分类与运行期探针（共享层的常量区）。

集中放这里是为了让「共享逻辑」（动态参数要剥 `@tools` 后缀、prompt 拾取要按 class_type
识别记录节点）与「注册装配」（`nodes/register.py`）读到同一份常量。

前端 `web/*.js` 里有一份等价的 JS 副本（汇总分类后缀、旧名别名），改动时两边要同步。

V3 探针（`V3_AVAILABLE` / `v3io`）也在本模块：注册装配与 V3 节点读同一个判定，
避免两处各写一次 try/except。
"""
from comfy.cli_args import args


try:
    from comfy_api.latest import io as v3io

    V3_AVAILABLE = True
except Exception:  # 旧版 ComfyUI 无 comfy_api.latest.io
    v3io = None
    V3_AVAILABLE = False


# ====================================================================== 命名常量
# 注册名、旧名别名与汇总分类后缀集中一处：节点注册层（nodes.py）与
# 「按 class_type 识别记录节点」（本文件的 prompt 拾取分区）共用同一份常量。

# 汇总分类（第二入口）：注册名 <原名>@tools，category 统一为 metadata_tools（「元数据工具」）
SUMMARY_CATEGORY = "metadata_tools"
SUMMARY_SUFFIX = "@tools"

# 旧注册名 → 现注册名。旧工作流的 class_type 仍可加载（生成 DEPRECATED 子类别名）。
LEGACY_ALIASES = {
    "RecordAnyToMetadata": "RecordImageMetadata",
    "ImageMetadataViewer": "ViewImageMetadata",
    "SaveWebP_Lossy": "SaveImageWebP",
    "SavePNGWithPath": "SaveImagePNG",
    "SaveLatentWithPath": "SaveLatentFile",
    "ImageToWorkflow": "ConvertImageToWorkflow",
}
DEPRECATED_PREFIX = "（旧）"

# `extract_record_any` 需要识别的「记录元数据」节点 class_type（含旧名）
RECORD_CLASS_TYPES = ("RecordImageMetadata", "RecordAnyToMetadata")
# 多字段记录节点（V3）的 class_type，以及其旧版 Autogrow 字段行的入参前缀
FIELDS_CLASS_TYPE = "RecordMetadataFields"
LEGACY_FIELD_PREFIX = "fields."


# ====================================================================== 兼容探针
def metadata_disabled():
    """`--disable-metadata` 是否生效（沿用核心 SaveImage/SaveLatent 的同名开关语义）。

    用函数而不是模块级常量：`args` 可能在测试/嵌入场景下于导入后才被改写，
    且核心节点本身也是每次执行时才读该值。
    """
    return bool(getattr(args, "disable_metadata", False))
