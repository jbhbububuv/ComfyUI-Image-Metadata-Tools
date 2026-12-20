"""多路懒开关：一个共享布尔值，在每组两个输入之间二选一。

    第 1 组：input_1_1 / input_1_2  →  output_1
    第 2 组：input_2_1 / input_2_2  →  output_2
    ...

`switch=False` 取每组第 1 路，`True` 取第 2 路；**组数由 `groups` 控件决定**，
前端（`web/lazy_switch.js`）按它增删插槽，所以节点上只会露出实际用到的组。
类型用 ComfyUI 通配类型 `"*"`（即 `IO.ANY`），任意类型都能连。

## 为什么是「懒」的

仿 KJNodes 的 `LazySwitchKJ`：所有数据入参标 `lazy: True` 并实现 `check_lazy_status`，
**只把当前需要的那一路纳入强依赖**，没被选中的分支的上游根本不执行。

两处比 KJ 多做的判断（多路场景必须处理，否则会报错或白跑）：

1. **只请求「连了线但还没算出来」的入参**。`check_lazy_status` 拿到的 kwargs 里：
   连了线但上游未完成 → 值为 `None`；**压根没连线 → 键根本不出现**。
   若把后者也返回，`ExecutionList.make_input_strong_link` 会抛
   `NodeInputError: Node X says it needs input Y, but there is no input to that node at all`
   （见 `comfy_execution/graph.py:135`）。
2. **输出没人用的组不拉输入**。通过 `dynprompt` 扫描整个 prompt，看哪些输出口真的被下游
   连线消费（`_consumed_outputs`）；没被消费的组直接跳过，连了线也不会拖上游一起跑。
   判不出来（拿不到 dynprompt）就退回保守策略：所有组都当作被消费。
"""
from ..core import is_link

# 与 web/lazy_switch.js 的 MAX_GROUPS 必须一致（前端负责按 groups 增删插槽）
MAX_GROUPS = 8
DEFAULT_GROUPS = 2
ANY = "*"  # ComfyUI 通配类型，等价于 comfy.comfy_types.node_typing.IO.ANY


def input_name(group, slot):
    """第 `group` 组第 `slot` 路的入参名：`input_<group>_<slot>`。"""
    return f"input_{group}_{slot}"


def clamp_groups(value):
    """把 `groups` 夹到 [1, MAX_GROUPS]；非法值退回默认组数。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_GROUPS
    return max(1, min(MAX_GROUPS, number))


def _consumed_outputs(dynprompt, unique_id):
    """本节点哪些输出口（0 基）被下游连线消费；无法判断时返回 None（保守：全要）。"""
    if dynprompt is None or unique_id is None:
        return None
    try:
        node_id = str(unique_id)
        used = set()
        for other in dynprompt.all_node_ids():
            if other == node_id:
                continue
            node = dynprompt.get_node(other) or {}
            for value in (node.get("inputs") or {}).values():
                if is_link(value) and str(value[0]) == node_id:
                    used.add(int(value[1]))
        return used
    except Exception:  # mogrified prompt / 适配层差异 → 交给保守策略
        return None


class LazySwitchMulti:
    """在每组两个输入之间二选一，共用同一个布尔开关（懒执行）。"""

    @classmethod
    def INPUT_TYPES(cls):
        optional = {}
        for group in range(1, MAX_GROUPS + 1):
            for slot in (1, 2):
                optional[input_name(group, slot)] = (
                    ANY,
                    {
                        "lazy": True,
                        "tooltip": (
                            f"第 {group} 组第 {slot} 路（参数名 {input_name(group, slot)}）。"
                            f"开关关闭取各路第 1 路、打开取第 2 路；未选中的分支不会执行。"
                        ),
                    },
                )
        # 空的布尔控件放在所有数据入参之后 → 节点上显示在下方，各组共用
        optional["switch"] = (
            "BOOLEAN",
            {
                "default": False,
                "label_on": "第 2 路",
                "label_off": "第 1 路",
                "tooltip": "所有组共用的开关：关闭 = 每组取第 1 路，打开 = 每组取第 2 路。",
            },
        )
        return {
            "required": {
                "groups": (
                    "INT",
                    {
                        "default": DEFAULT_GROUPS,
                        "min": 1,
                        "max": MAX_GROUPS,
                        "step": 1,
                        "tooltip": (
                            f"组数（1~{MAX_GROUPS}）。前端按它增删 input_<组>_1/input_<组>_2 与 "
                            f"output_<组> 插槽，改小会断开被移除组的连线。"
                        ),
                    },
                ),
            },
            "optional": optional,
            "hidden": {"unique_id": "UNIQUE_ID", "dynprompt": "DYNPROMPT"},
        }

    RETURN_TYPES = (ANY,) * MAX_GROUPS
    RETURN_NAMES = tuple(f"output_{group}" for group in range(1, MAX_GROUPS + 1))
    FUNCTION = "switch"
    CATEGORY = "utils/switch"
    DESCRIPTION = (
        "多路懒开关：每组两个输入二选一输出，共用同一个布尔开关。"
        "只请求被选中的那一路并只拉被下游用到的组，未选中的分支不执行。"
    )
    SEARCH_ALIASES = ["lazy switch", "switch", "懒开关", "多路开关", "二选一"]

    def check_lazy_status(self, groups=DEFAULT_GROUPS, switch=False,
                          unique_id=None, dynprompt=None, **kwargs):
        """只返回「当前需要、且已连线但尚未算出」的入参名（其余一律不请求）。"""
        used = _consumed_outputs(dynprompt, unique_id)
        need = []
        for group in range(1, clamp_groups(groups) + 1):
            if used is not None and (group - 1) not in used:
                continue
            name = input_name(group, 2 if switch else 1)
            # 键不存在 = 没连线（请求它会触发 NodeInputError），因此必须过滤
            if name in kwargs and kwargs[name] is None:
                need.append(name)
        return need

    def switch(self, groups=DEFAULT_GROUPS, switch=False,
               unique_id=None, dynprompt=None, **kwargs):
        count = clamp_groups(groups)
        out = [kwargs.get(input_name(group, 2 if switch else 1))
               for group in range(1, count + 1)]
        out.extend([None] * (MAX_GROUPS - len(out)))  # 补齐到 RETURN_TYPES 长度
        return tuple(out)
