"""动态参数载荷（`field_schema` + `value_1..N`）与记录节点的 prompt 拾取。

两件事放一个模块，是因为它们共用同一套「字段收集」实现：

1. **动态参数**：前端编辑器把用户增删的参数条目写成 JSON 清单（`field_schema`），
   每条目把「参数名」绑定到一个可手输、也可连线的 `value_N` 槽：

       [{"name": "模型", "slot": 1}, {"name": "seed", "slot": 3}]

   slot = 最小空闲槽号（1 起），删除行即回收该槽（前端负责断开该槽的连线）。
   为兼容手写与手工构造的工作流，payload 还接受 `{"名":"值"}`、`[["名","值"]]`、每行 `名=值`。

   ⚠️ `dynamic_field_inputs()` 必须**追加**在各节点既有 optional 的末尾：`widgets_values`
   按 widget 顺序位置化存取，插在中间会让旧工作流保存的既有值整体错位。

2. **prompt 拾取**：图中放了记录节点就不必接线，保存节点（与核心 `SaveImage` 的补丁）
   从隐藏 `PROMPT` 重建 `record_any`——`extract_record_any` / `merge_record_any`。
"""
import json
import logging

from .meta import build_record_any, parse_field_entry
from .naming import FIELDS_CLASS_TYPE, LEGACY_FIELD_PREFIX, RECORD_CLASS_TYPES, SUMMARY_SUFFIX
from .values import is_blank, is_link, publish_safe


# ======================================================================= 动态参数
# 各元数据节点统一支持「动态参数」：前端编辑器把用户增删的参数条目写成一份 JSON 清单
# （`field_schema`），每条目把「参数名」绑定到一个可手输、也可连线的 `value_N` 输入槽：
#
#     [{"name": "模型", "slot": 1}, {"name": "seed", "slot": 3}]
#
# slot = 最小空闲槽号（1 起），删除行即回收该槽（前端负责断开该槽的连线）。
# 为兼容手写与手工构造的工作流，payload 还接受三种形态：
#
#     {"模型": "SDXL", "seed": 42}      → 直接就是容器（不查槽位）
#     [["模型", "SDXL"], ["seed", 42]]  → 名值对
#     model=SDXL\nseed=42               → 每行 `名=值`（也容忍 `名: 值`）
#
# ⚠️ `dynamic_field_inputs()` 必须**追加**在各节点既有 optional 的末尾：`widgets_values`
# 按 widget 顺序位置化存取，插在中间会让旧工作流保存的既有值整体错位。

DYNAMIC_FIELD_SLOTS = 12
DYNAMIC_NAME_MAX = 64

_SCHEMA_TOOLTIP = (
    "动态参数清单（JSON 数组，由前端编辑器自动维护）："
    '[{"name":"参数名","slot":1}, …]；slot 指向下方的 value_N 输入槽。'
    '也支持手写 {"名":"值"}、[["名","值"], …] 或每行 `名=值`。'
)


def dynamic_field_inputs():
    """动态参数的统一入参片段：`field_schema` 清单 + `value_1..N` 值槽。"""
    inputs = {
        "field_schema": ("STRING", {"default": "", "tooltip": _SCHEMA_TOOLTIP}),
    }
    for i in range(1, DYNAMIC_FIELD_SLOTS + 1):
        inputs[f"value_{i}"] = (
            "STRING",
            {
                "default": "",
                "tooltip": f"动态参数值槽 {i}：由参数清单里的 slot 引用，可手输，也可从上游连线。",
            },
        )
    return inputs


def validate_entries(entries, where=""):
    """校验并规整 `(参数名, 槽号, 字面值)` 条目：空名丢弃、超长截断、越界槽号丢弃。"""
    out = []
    for name, slot, literal in entries:
        name = (name or "").strip()
        if not name:
            continue
        if len(name) > DYNAMIC_NAME_MAX:
            logging.warning(
                "[Image-Metadata-Tools] %s 参数名超长（%d>%d），已截断：%.40r",
                where or "节点", len(name), DYNAMIC_NAME_MAX, name,
            )
            name = name[:DYNAMIC_NAME_MAX]
        if slot is not None:
            try:
                slot = int(slot)
            except (TypeError, ValueError):
                slot = None
            if slot is not None and not (1 <= slot <= DYNAMIC_FIELD_SLOTS):
                logging.warning(
                    "[Image-Metadata-Tools] %s 槽号 %s 超出 1..%d，已忽略参数 %.80r",
                    where or "节点", slot, DYNAMIC_FIELD_SLOTS, name,
                )
                continue
        out.append((name, slot, literal))
    return out


def parse_dynamic_schema(payload, where=""):
    """解析 `field_schema` 载荷 → 有序条目列表 `[(参数名, 槽号或None, 字面值或None)]`。

    四种形态见本节开头注释。**任何情况下都不抛异常**（节点必须仍可执行）：
    参数名为空丢弃、超长截断告警、槽号非法/越界丢弃告警、载荷完全无法识别时告警并返回空列表。
    """
    if payload is None or (isinstance(payload, str) and not payload.strip()):
        return []
    if isinstance(payload, (dict, list)):
        data = payload
    else:
        text = str(payload).strip()
        try:
            data = json.loads(text)
        except Exception:
            # 行文本形态：每行 `名=值`
            rows = []
            for line in text.splitlines():
                parsed = parse_field_entry(line)
                if parsed is not None:
                    rows.append((parsed[0], None, parsed[1]))
            if not rows:
                logging.warning(
                    "[Image-Metadata-Tools] %s 的 field_schema 无法解析，已忽略：%.120r",
                    where or "节点", text,
                )
            return validate_entries(rows, where)

    if not isinstance(data, (dict, list)):
        logging.warning(
            "[Image-Metadata-Tools] %s 的 field_schema 无法解析，已忽略：%.120r",
            where or "节点", payload,
        )
        return []

    raw = []
    if isinstance(data, dict):
        for key, value in data.items():
            raw.append((str(key), None, value))
    else:
        for item in data:
            if isinstance(item, dict):
                raw.append((str(item.get("name") or ""), item.get("slot"), None))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                raw.append((str(item[0]), None, item[1]))
            elif isinstance(item, str):
                parsed = parse_field_entry(item)
                if parsed is not None:
                    raw.append((parsed[0], None, parsed[1]))
    return validate_entries(raw, where)


def getter_from_inputs(inputs):
    """取值器：`value_<slot>` 就是该槽位的入参名（执行与读 prompt 时形态一致）。"""
    return lambda slot: inputs.get(f"value_{slot}")


def collect_dynamic_fields(payload, value_getter, where=""):
    """按参数清单收集动态字段 → dict；**同名字段靠后的条目覆盖靠前的**。

    槽位值为空、或仍是连线引用（读原始 prompt 时无法解析上游）的条目直接跳过。
    """
    container = {}
    for name, slot, literal in parse_dynamic_schema(payload, where):
        value = literal if slot is None else value_getter(slot)
        if is_blank(value) or is_link(value):
            continue
        container[name] = publish_safe(value)
    return container


def collect_node_fields(field_schema, inputs, where=""):
    """节点内取值的便捷入口：等价于 `collect_dynamic_fields(field_schema, getter_from_inputs(inputs))`。

    记录节点与保存节点都只需一行即可拿到动态字段，避免各处重复拼取值器。
    """
    return collect_dynamic_fields(field_schema, getter_from_inputs(inputs), where)


def extract_legacy_field_rows(inputs):
    """兼容 Autogrow 时代的「记录多字段元数据」：入参键 `fields.field_N`，值 `字段名=值`。

    按 N 的**数值**排序（`field_2` 在 `field_10` 之前），保证同名字段仍是靠后的行覆盖靠前的。
    """
    container = {}

    def _legacy_key(kv):
        key = str(kv[0])
        suffix = key[len(LEGACY_FIELD_PREFIX):] if key.startswith(LEGACY_FIELD_PREFIX) else ""
        try:
            return (0, int(suffix), "")
        except ValueError:
            return (1, 0, key)

    for key, value in sorted(inputs.items(), key=_legacy_key):
        if not str(key).startswith(LEGACY_FIELD_PREFIX):
            continue
        parsed = parse_field_entry(value)
        if parsed is not None:
            container[parsed[0]] = parsed[1]
    return container


# ====================================================================== prompt 拾取
# 保存节点（`SaveImageWebP` / `SaveImagePNG` / `SaveImageAndLatent`）以及核心 `SaveImage`
# 的补丁都靠这里：图中**放了记录节点但不必接线**，元数据会自动被拾取写入。
#
# 识别的 class_type：
# - `RecordImageMetadata`（旧名 `RecordAnyToMetadata`）；
# - `RecordMetadataFields`（V3，含其旧版 Autogrow 的 `fields.field_N` 行文本）；
# - 以上各名的汇总分类别名（带 `SUMMARY_SUFFIX` 后缀）——先剥后缀再按原名识别。


def extract_record_any(prompt):
    """返回第一个命中的记录节点重建出的容器；没有则返回 None。

    优先级：专用入参（`field_name`/`latent_path`/`prompt`）> 本节点动态参数 > 旧版字段行。
    **只认字面量**：连线引用（`["node_id", socket]`）会被 `build_record_any` 跳过。
    """
    if not isinstance(prompt, dict):
        return None
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type")
        if not isinstance(class_type, str):
            continue
        # 汇总分类别名（<原名>@tools）与原节点同一实现，剥掉后缀按原名识别
        if class_type.endswith(SUMMARY_SUFFIX):
            class_type = class_type[: -len(SUMMARY_SUFFIX)]
        inputs = node.get("inputs") or {}
        if class_type in RECORD_CLASS_TYPES:
            container = collect_dynamic_fields(
                inputs.get("field_schema"), getter_from_inputs(inputs), class_type
            )
            # 专用入参优先于动态字段（保护 latent_path / prompt 等保留键）
            container.update(
                build_record_any(
                    inputs.get("any_value"),
                    inputs.get("field_name"),
                    inputs.get("latent_path"),
                    inputs.get("prompt"),
                )
            )
        elif class_type == FIELDS_CLASS_TYPE:
            container = extract_legacy_field_rows(inputs)
            container.update(
                collect_dynamic_fields(
                    inputs.get("field_schema"), getter_from_inputs(inputs), class_type
                )
            )
        else:
            continue
        if container:
            return container
    return None


def merge_record_any(api_prompt, field_schema, inputs, where=""):
    """保存节点通用：上游拾取到的 `record_any` 叠加**本节点**的动态参数（本节点覆盖同名）。

    三个保存节点原先各自写这两行，现在收敛到一处，保证叠加顺序一致：
    「图中上游记录节点」< 「本保存节点的动态参数」< 「`latent_path` / `prompt` 便捷入参」。
    """
    record_any = extract_record_any(api_prompt) or {}
    record_any.update(collect_dynamic_fields(field_schema, getter_from_inputs(inputs), where))
    return record_any
