"""记录类节点：把任意输入记录成 `record_any` JSON（V1 单值 / V3 多字段）。

两类节点同属「记录」职责——都把用户输入收集进 `record_any` 容器，输出 JSON 字符串或透传图像；
共用逻辑一律从 `..core` 取（动态参数载荷、容器构建、旧字段行兼容）。
"""
import json

from ..core import (
    DYNAMIC_FIELD_SLOTS,
    SUMMARY_CATEGORY,
    SUMMARY_SUFFIX,
    V3_AVAILABLE,
    build_record_any,
    collect_node_fields,
    dynamic_field_inputs,
    extract_legacy_field_rows,
    v3io,
)


# ======================================================================== 记录类节点
class RecordImageMetadata:
    """把任意值记录为可写入输出图像元数据的 JSON 字符串，并透传图像。

    支持**动态参数**（`field_schema` + `value_1..N`，见 `core.py` 的动态参数分区）：前端
    编辑器里每输入一个参数名就会为该行生成一个可手输/可连线的参数值输入项，并自动追加
    新的空行。动态字段与单值入参同处一个容器；**专用入参
    （any_value/field_name/latent_path/prompt）优先于同名的动态字段**。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE", {"tooltip": "需要透传到保存节点的图像。"}),
            },
            "optional": {
                "any_value": (
                    "*",
                    {"tooltip": "任意值（可留空）：不填 field_name 时归入 default 列表，否则以其命名。"},
                ),
                "field_name": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "为 any_value 指定字段名（可留空，留空归入 default 列表）。",
                    },
                ),
                "latent_path": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "潜空间保存路径，可接 SaveLatentFile 的 full_path（可留空）。",
                    },
                ),
                "prompt": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "记录一个名为 prompt 的字段（可留空）。",
                    },
                ),
                # ⚠️ 动态参数必须追加在既有入参之后（widgets_values 位置化）
                **dynamic_field_inputs(),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("image", "record_any_json")
    FUNCTION = "record"
    CATEGORY = "image/metadata"

    def record(self, image, any_value=None, field_name="", latent_path="", prompt="",
               field_schema="", **kwargs):
        container = collect_node_fields(field_schema, kwargs, "RecordImageMetadata")
        # 专用入参优先于动态字段（保护 latent_path / prompt 等保留键）
        container.update(build_record_any(any_value, field_name, latent_path, prompt))
        record_json = json.dumps(container, ensure_ascii=False, default=str)
        return (image, record_json)


# =============================================================== V3 节点（新 API）
# 只在 ComfyUI 带 V3 API（`comfy_api.latest.io`）时定义类；旧环境 `V3_ENTRIES` 为空 dict，
# 注册装配据此跳过，V1 节点不受影响。

# 显示名（注册装配与本分区共用同一份，避免两处写同一个中文名）
DISPLAY_NAME = "记录多字段元数据（可增删参数）"

_NODE_ID = "RecordMetadataFields"
_DESCRIPTION = (
    "动态增删参数的多字段元数据记录节点：先输入参数名，节点随即生成对应的"
    "参数值输入项并追加一个新的空参数名输入项；输出 record_any_json，"
    "可被本包保存节点自动拾取。"
)

# 注册名 → (类, 显示名)；旧版 ComfyUI 下为空
V3_ENTRIES = {}
# 先在模块级占位，保证旧版 ComfyUI 下这两个名字依然存在（值为 None）。
RecordMetadataFields = None
RecordMetadataFieldsSummary = None


if V3_AVAILABLE:

    def _dynamic_field_v3_inputs():
        """动态参数入参（V3 形态，与 V1 节点的 `dynamic_field_inputs()` 同名同义）。"""
        inputs = [
            v3io.String.Input(
                "field_schema",
                display_name="动态参数清单",
                optional=True,
                default="",
                tooltip=(
                    "动态参数清单（JSON 数组，由前端编辑器自动维护）："
                    '[{"name":"参数名","slot":1}, …]；slot 指向下方的 value_N 输入槽。'
                    '也支持手写 {"名":"值"}、[["名","值"], …] 或每行 `名=值`。'
                ),
            ),
        ]
        for i in range(1, DYNAMIC_FIELD_SLOTS + 1):
            inputs.append(
                v3io.String.Input(
                    f"value_{i}",
                    display_name=f"参数值 {i}",
                    optional=True,
                    default="",
                    tooltip=f"动态参数值槽 {i}：由参数清单里的 slot 引用，可手输，也可从上游连线。",
                )
            )
        return inputs

    def _fields_schema(node_id, category):
        """本节点及其汇总别名共用的 Schema 构建（每次调用生成新实例）。"""
        return v3io.Schema(
            node_id=node_id,
            display_name=DISPLAY_NAME,
            category=category,
            description=_DESCRIPTION,
            inputs=_dynamic_field_v3_inputs(),
            outputs=[
                v3io.String.Output(display_name="record_any_json"),
            ],
            # 兼容 Autogrow 时代的旧工作流：`fields.field_N` 已不在 Schema 中，
            # 靠 accept_all_inputs 把它们收进 kwargs，再按 `字段名=值` 解析（见 execute）。
            accept_all_inputs=True,
        )

    class RecordMetadataFields(v3io.ComfyNode):
        """记录多字段元数据（动态增删参数）。

        入参由前端「动态参数编辑器」驱动：`field_schema` 是有序参数清单
        （`[{"name": 参数名, "slot": 槽号}, …]`），`value_N` 是各参数值的输入槽
        （可手输，也可从上游连线）。参数条目的增删与联动全部在前端完成，
        本节点只负责按清单收集、校验、合并，输出 record_any_json 供本包保存节点拾取。
        """

        @classmethod
        def define_schema(cls):
            return _fields_schema(_NODE_ID, "image/metadata")

        @classmethod
        def execute(cls, field_schema: str = "", **kwargs) -> v3io.NodeOutput:
            # 旧版 Autogrow 字段行先落入，再被动态参数覆盖（同名以动态参数为准）
            container = extract_legacy_field_rows(kwargs)
            container.update(collect_node_fields(field_schema, kwargs, _NODE_ID))
            return v3io.NodeOutput(json.dumps(container, ensure_ascii=False, default=str))

    class RecordMetadataFieldsSummary(RecordMetadataFields):
        """`RecordMetadataFields` 的汇总分类别名（category=metadata_tools）。

        ⚠️ 必须在类定义时预置 `_CATEGORY`：父类一旦先触发 GET_SCHEMA（如 server 构建
        object_info 时读 OUTPUT_NODE），会把 category 缓存在父类上，子类经 MRO 读到
        父类的非 None 缓存后就不再走 define_schema，别名 category 会失效。
        """

        _CATEGORY = SUMMARY_CATEGORY

        @classmethod
        def define_schema(cls):
            return _fields_schema(_NODE_ID + SUMMARY_SUFFIX, SUMMARY_CATEGORY)

    V3_ENTRIES = {
        _NODE_ID: (RecordMetadataFields, DISPLAY_NAME),
        _NODE_ID + SUMMARY_SUFFIX: (RecordMetadataFieldsSummary, DISPLAY_NAME),
    }
