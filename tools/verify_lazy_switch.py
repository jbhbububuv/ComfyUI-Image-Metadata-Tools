# 验证多路懒开关 LazySwitchMulti：入参/输出结构、二选一语义、**真实核心懒执行**
# （用 execution.get_input_data 展开真实 prompt，再喂给 check_lazy_status）、
# @tools 别名、前端插槽同步脚本、locales 与分类标签。
#
# 重点覆盖两处「多路场景特有的坑」：
#   1) 未连线的入参不能出现在 check_lazy_status 的返回里 —— 否则
#      ExecutionList.make_input_strong_link 抛 NodeInputError（graph.py:135）；
#   2) 输出没人消费的组不该拖上游一起执行（不同于 KJ 单输出节点）。
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG_DIR))
WEB_DIR = os.path.join(PKG_DIR, "web")


def _find_node():
    """定位 node 可执行文件：优先 PATH，其次 workbuddy 自带的最新版本目录（不写死版本号）。"""
    exe = shutil.which("node")
    if exe:
        return exe
    base = os.path.join(os.path.expanduser("~"), ".workbuddy", "binaries", "node", "versions")
    found = sorted(
        os.path.join(d, "node.exe") for d in
        (os.path.join(base, v) for v in (os.listdir(base) if os.path.isdir(base) else []))
        if os.path.isfile(os.path.join(d, "node.exe"))
    )
    return found[-1] if found else ""


NODE_EXE = _find_node()

sys.path.insert(0, COMFY_ROOT)

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

nodes_mod = sys.modules["cimt.nodes"]

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


# ============ 1. 注册 ============
print("== 1. 注册与分类 ==")

CLS = pkg.NODE_CLASS_MAPPINGS.get("LazySwitchMulti")
ALIAS = pkg.NODE_CLASS_MAPPINGS.get("LazySwitchMulti@tools")

check("注册名 LazySwitchMulti 存在", CLS is not None)
check("汇总别名 LazySwitchMulti@tools 存在", ALIAS is not None)
check("原分类 = utils/switch", getattr(CLS, "CATEGORY", None) == "utils/switch",
      repr(getattr(CLS, "CATEGORY", None)))
check("@tools 别名分类 = metadata_tools", getattr(ALIAS, "CATEGORY", None) == "metadata_tools",
      repr(getattr(ALIAS, "CATEGORY", None)))
check("显示名 = 多路懒开关（原名与别名一致）",
      pkg.NODE_DISPLAY_NAME_MAPPINGS.get("LazySwitchMulti") == "多路懒开关"
      and pkg.NODE_DISPLAY_NAME_MAPPINGS.get("LazySwitchMulti@tools") == "多路懒开关")

# ============ 2. 入参结构 ============
print("\n== 2. 入参结构 ==")

INFO = CLS.INPUT_TYPES()
required = INFO.get("required") or {}
optional = INFO.get("optional") or {}
hidden = INFO.get("hidden") or {}

MAX_GROUPS = nodes_mod.MAX_GROUPS
DEFAULT_GROUPS = nodes_mod.DEFAULT_GROUPS

check("required 只有 groups", list(required) == ["groups"], str(list(required)))
groups_spec = required.get("groups", (None, {}))
check("groups 是 INT 且默认/上下限正确",
      groups_spec[0] == "INT"
      and groups_spec[1].get("default") == DEFAULT_GROUPS
      and groups_spec[1].get("min") == 1
      and groups_spec[1].get("max") == MAX_GROUPS,
      str(groups_spec))

expect_inputs = [f"input_{g}_{s}" for g in range(1, MAX_GROUPS + 1) for s in (1, 2)]
got_inputs = [k for k in optional if k != "switch"]
check(f"optional 恰好声明 {MAX_GROUPS * 2} 个数据入参，名字与顺序为 input_<组>_<路>",
      got_inputs == expect_inputs,
      f"多={sorted(set(got_inputs) - set(expect_inputs))} 少={sorted(set(expect_inputs) - set(got_inputs))}")
check("数据入参全部为通配类型 *", all(optional[k][0] == "*" for k in expect_inputs))
check("数据入参全部标记 lazy", all(optional[k][1].get("lazy") is True for k in expect_inputs))
check("布尔开关排在 optional 最末尾（节点上位于数据入参之后）",
      list(optional)[-1] == "switch", str(list(optional)[-1:]))
check("switch 是 BOOLEAN 且默认 False",
      optional.get("switch", (None, {}))[0] == "BOOLEAN"
      and optional["switch"][1].get("default") is False,
      str(optional.get("switch")))
check("hidden 暴露 unique_id / dynprompt（跳过未消费组与定位自身要用）",
      hidden.get("unique_id") == "UNIQUE_ID" and hidden.get("dynprompt") == "DYNPROMPT",
      str(hidden))

# ============ 3. 输出契约 ============
print("\n== 3. 输出契约 ==")

check(f"RETURN_TYPES 为 {MAX_GROUPS} 个 *", list(CLS.RETURN_TYPES) == ["*"] * MAX_GROUPS,
      str(CLS.RETURN_TYPES))
check("RETURN_NAMES = output_1..output_N",
      list(CLS.RETURN_NAMES) == [f"output_{g}" for g in range(1, MAX_GROUPS + 1)],
      str(CLS.RETURN_NAMES))
check("FUNCTION = switch 且可调用", CLS.FUNCTION == "switch" and callable(getattr(CLS, CLS.FUNCTION)))

# ============ 4. 二选一语义 ============
print("\n== 4. 二选一语义 ==")

instance = CLS()
A1, B1, A2, B2 = "g1s1", "g1s2", "g2s1", "g2s2"

out = instance.switch(groups=2, switch=False, input_1_1=A1, input_1_2=B1, input_2_1=A2, input_2_2=B2)
check("开关关闭 → 每组取第 1 路", out[:2] == (A1, A2), str(out[:2]))
out = instance.switch(groups=2, switch=True, input_1_1=A1, input_1_2=B1, input_2_1=A2, input_2_2=B2)
check("开关打开 → 每组取第 2 路", out[:2] == (B1, B2), str(out[:2]))
check(f"输出补齐到 {MAX_GROUPS} 项且多出的为 None",
      len(out) == MAX_GROUPS and all(v is None for v in out[2:]), str(out))

out = instance.switch(groups=3, switch=False, input_1_1=A1, input_2_1=A2, input_3_1="g3s1")
check("组数=3 → 取三组", out[:3] == (A1, A2, "g3s1"), str(out[:3]))

out = instance.switch(groups=1, switch=False)
check("某组没连线 → 该组输出 None", out == (None,) * MAX_GROUPS, str(out[:2]))

check("组数夹取：0→1 / 99→8 / 非法→默认 2",
      nodes_mod.clamp_groups(0) == 1
      and nodes_mod.clamp_groups(99) == MAX_GROUPS
      and nodes_mod.clamp_groups("abc") == DEFAULT_GROUPS
      and nodes_mod.clamp_groups(None) == DEFAULT_GROUPS,
      f"{nodes_mod.clamp_groups(0)}/{nodes_mod.clamp_groups(99)}/{nodes_mod.clamp_groups('abc')}")

# ============ 5. 真实核心懒执行 ============
print("\n== 5. 懒执行（真实 get_input_data + DynamicPrompt）==")

from comfy_execution.graph import DynamicPrompt  # noqa: E402
from execution import get_input_data  # noqa: E402

MY_ID = "7"


def make_prompt(switch=False, groups=2, inputs=None, consumers=(0,), absent=()):
    """构造一个最小 prompt：本节点 + 若干只消费指定输出口的下游节点。"""
    node_inputs = {"groups": groups, "switch": switch}
    for name, source in (inputs or {}).items():
        node_inputs[name] = source
    for name in absent:
        node_inputs.pop(name, None)
    prompt = {MY_ID: {"class_type": "LazySwitchMulti", "inputs": node_inputs}}
    for index, slot in enumerate(consumers):
        prompt[f"c{index}"] = {
            "class_type": "LazySwitchMulti",
            "inputs": {"groups": 1, "switch": False, "input_1_1": [MY_ID, slot]},
        }
    return prompt, node_inputs


def lazy_status(prompt, node_inputs):
    """按 execution.py 的方式展开入参（slice_dict 取 [0]）后调用 check_lazy_status。"""
    dynprompt = DynamicPrompt(prompt)
    data, _missing, _v3 = get_input_data(node_inputs, CLS, MY_ID, None, dynprompt)
    sliced = {k: v[0] if len(v) > 0 else None for k, v in data.items()}
    return instance.check_lazy_status(**sliced), data


LINK_11, LINK_12 = ["src", 0], ["src", 1]
LINK_21, LINK_22 = ["src2", 0], ["src2", 1]

# 5.1 两个输出都被消费 + 两路都连线未算出 → 两组各请求被选中的那一路
prompt, node_inputs = make_prompt(
    switch=False, consumers=(0, 1),
    inputs={"input_1_1": LINK_11, "input_2_1": LINK_21},
)
need, data = lazy_status(prompt, node_inputs)
check("两组都被消费、开关关闭 → 请求 input_1_1 + input_2_1",
      need == ["input_1_1", "input_2_1"], str(need))
check("真实展开中「连了线未算出」的值为 (None,)（正是判定依据）",
      data.get("input_1_1") == (None,), str(data.get("input_1_1")))

# 5.2 只消费 output_1 → 第 2 组不拉（这是多路懒开关与 KJ 单输出节点的关键差异）
prompt, node_inputs = make_prompt(
    switch=False, consumers=(0,),
    inputs={"input_1_1": LINK_11, "input_2_1": LINK_21},
)
need, _ = lazy_status(prompt, node_inputs)
check("只有 output_1 被下游用到 → 完全不请求第 2 组（上游不执行）",
      need == ["input_1_1"], str(need))

# 5.3 开关打开 → 取第 2 路
prompt, node_inputs = make_prompt(
    switch=True, consumers=(0, 1),
    inputs={"input_1_1": LINK_11, "input_1_2": LINK_12,
            "input_2_1": LINK_21, "input_2_2": LINK_22},
)
need, _ = lazy_status(prompt, node_inputs)
check("开关打开 → 请求的是第 2 路（input_1_2 / input_2_2）",
      need == ["input_1_2", "input_2_2"], str(need))

# 5.4 未连线 → 绝不能请求（否则 make_input_strong_link 抛 NodeInputError）
prompt, node_inputs = make_prompt(
    switch=True, consumers=(0, 1), inputs={"input_1_1": LINK_11},
    absent=("input_1_2", "input_2_1", "input_2_2"),
)
need, data = lazy_status(prompt, node_inputs)
check("被选中的一路没连线 → 返回空，不请求（避免 NodeInputError）",
      need == [], str(need))
check("未连线的入参在真实展开中「键根本不存在」（不是 None）",
      "input_1_2" not in data, str(sorted(data)))

# 5.5 已算出（有值）→ 不再请求
prompt, node_inputs = make_prompt(
    switch=False, consumers=(0, 1), inputs={"input_1_1": LINK_11, "input_2_1": LINK_21},
)
resolved = instance.check_lazy_status(
    groups=2, switch=False, unique_id=MY_ID, dynprompt=DynamicPrompt(prompt),
    input_1_1="ready", input_2_1=None,
)
check("已算出的一路不再请求，未算出的照旧请求", resolved == ["input_2_1"], str(resolved))

# 5.6 拿不到 dynprompt → 保守策略：全组都当被消费
resolved = instance.check_lazy_status(
    groups=2, switch=False, unique_id=None, dynprompt=None,
    input_1_1=None, input_2_1=None,
)
check("无 dynprompt 时退回保守策略（所有组都请求）",
      resolved == ["input_1_1", "input_2_1"], str(resolved))

# 5.7 下游指到别的节点 → 不算消费
prompt, node_inputs = make_prompt(switch=False, consumers=(), inputs={"input_1_1": LINK_11})
prompt["other"] = {"class_type": "LazySwitchMulti",
                   "inputs": {"input_1_1": ["9", 0]}}  # 指向 9 号节点，与本节点无关
need, _ = lazy_status(prompt, node_inputs)
check("下游只引用别的节点 → 本节点输出视为无人消费，不请求输入", need == [], str(need))

# 5.8 组数大于被消费的输出数 → 只按组数上限裁剪，不越界
prompt, node_inputs = make_prompt(
    switch=False, groups=1, consumers=(0, 1),
    inputs={"input_1_1": LINK_11, "input_2_1": LINK_21},
)
need, _ = lazy_status(prompt, node_inputs)
check("组数=1 时只考虑第 1 组（多余的消费者不影响）", need == ["input_1_1"], str(need))

# ============ 6. @tools 别名等价 ============
print("\n== 6. @tools 别名等价 ==")

alias_info = ALIAS.INPUT_TYPES()
check("别名入参结构与原名一致", alias_info == INFO)
check("别名执行结果与原名一致",
      ALIAS().switch(groups=2, switch=True, input_1_1=A1, input_1_2=B1) ==
      instance.switch(groups=2, switch=True, input_1_1=A1, input_1_2=B1))

# ============ 7. 前端插槽同步脚本 ============
print("\n== 7. 前端 lazy_switch.js ==")

JS_PATH = os.path.join(WEB_DIR, "lazy_switch.js")
check("web/lazy_switch.js 存在", os.path.isfile(JS_PATH), JS_PATH)

js_src = open(JS_PATH, encoding="utf-8").read() if os.path.isfile(JS_PATH) else ""

if NODE_EXE:
    proc = subprocess.run([NODE_EXE, "--check", JS_PATH], capture_output=True, text=True)
    check("lazy_switch.js 语法有效", proc.returncode == 0, proc.stderr.strip()[:200])
else:
    check("lazy_switch.js 语法有效", False, "未找到 node 可执行文件")

js_max = re.search(r"MAX_GROUPS\s*=\s*(\d+)", js_src)
check(f"前端 MAX_GROUPS 与后端一致（{MAX_GROUPS}）",
      bool(js_max) and int(js_max.group(1)) == MAX_GROUPS,
      js_max.group(0) if js_max else "未找到")
js_default = re.search(r"DEFAULT_GROUPS\s*=\s*(\d+)", js_src)
check(f"前端 DEFAULT_GROUPS 与后端一致（{DEFAULT_GROUPS}）",
      bool(js_default) and int(js_default.group(1)) == DEFAULT_GROUPS,
      js_default.group(0) if js_default else "未找到")

# 插槽命名公式必须与 input_name 同构：floor(i/2)+1 组、i%2+1 路
check("前端插槽命名公式与 input_name 同构",
      "${Math.floor(index / 2) + 1}_${(index % 2) + 1}" in js_src.replace("$ {", "${"))
check("前端按归一化节点名匹配（能同时覆盖 <原名>@tools 别名）",
      "normalizeNodeName(nodeData?.name) !== NODE_NAME" in js_src
      and 'endsWith(SUMMARY_SUFFIX)' in js_src)
check("前端只从尾部裁剪、不重排既有插槽（保住下游连到正确输出口）",
      "node.removeInput(index)" in js_src and "node.removeOutput(index)" in js_src
      and "splice(0" not in js_src)
check("前端在裁剪前先断开该插槽的连线",
      "dropLink(node, last?.link)" in js_src
      and "last?.links" in js_src)
check("前端只操作数据插槽（跳过 groups/switch 等控件插槽）",
      "INPUT_SLOT_RE = /^input_\\d+_\\d+$/" in js_src
      and "OUTPUT_SLOT_RE = /^output_\\d+$/" in js_src
      and "dataInputs(node)" in js_src and "dataOutputs(node)" in js_src)
check("前端补插槽时带中文 localized_name（新增组不显示内部名）",
      "localized_name:" in js_src and "组 ${Math.floor(index / 2) + 1} · 路 ${(index % 2) + 1}" in js_src)
check("前端在节点创建与工作流载入两处都做同步",
      "nodeType.prototype.onNodeCreated" in js_src and "nodeType.prototype.onConfigure" in js_src)

# ============ 8. locales 与分类标签 ============
print("\n== 8. locales ==")

zh = json.load(open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8"))
zh_main = json.load(open(os.path.join(PKG_DIR, "locales", "zh", "main.json"), encoding="utf-8"))

for name in ("LazySwitchMulti", "LazySwitchMulti@tools"):
    entry = zh.get(name) or {}
    inputs = entry.get("inputs") or {}
    outputs = entry.get("outputs") or {}
    check(f"locales: {name} 有条目且显示名为「多路懒开关」",
          entry.get("display_name") == "多路懒开关", str(entry.get("display_name")))
    check(f"locales: {name} 的 groups / switch 有中文名",
          inputs.get("groups", {}).get("name") == "组数"
          and inputs.get("switch", {}).get("name") == "共用开关",
          str(list(inputs)))
    check(f"locales: {name} 的 8 个输出都有中文名",
          set(outputs) == {str(i) for i in range(MAX_GROUPS)}
          and all(v.get("name") for v in outputs.values()),
          str(sorted(outputs)))

check("locales: 原名与 @tools 条目完全一致",
      zh.get("LazySwitchMulti") == zh.get("LazySwitchMulti@tools"))

cats = zh_main.get("nodeCategories") or {}
check("locales: 新分类 utils/switch 有中文标签",
      cats.get("utils") == "工具" and cats.get("switch") == "开关", str(cats))

# ============ 9. 结构与文档对账 ============
print("\n== 9. 包结构与文档对账 ==")

layout = open(os.path.join(PKG_DIR, "tools", "verify_package_layout.py"), encoding="utf-8").read()
node_modules = re.search(r"NODE_MODULES = \[(.*?)\]", layout, re.S)
check("verify_package_layout.py 已收录 nodes/switch.py 模块",
      bool(node_modules) and '"switch"' in node_modules.group(1),
      node_modules.group(1).strip() if node_modules else "未找到 NODE_MODULES")
check("verify_package_layout.py 的注册契约已包含 LazySwitchMulti",
      '"LazySwitchMulti"' in layout)

# ============ 10. 真实执行引擎端到端 ============
# 单元级已经证明「入参展开」正确，这里用 PromptExecutor 真跑 prompt，证明懒执行的实际后果：
# 未选中的分支**根本不执行**（用一个会抛异常的桩节点验证）、未被下游用到的组也**不拉上游**。
print("\n== 10. 真实执行引擎端到端 ==")

import asyncio  # noqa: E402
import uuid  # noqa: E402

import nodes as core_nodes  # noqa: E402  核心节点模块（本包是 sys.modules["cimt.nodes"]）
from execution import PromptExecutor  # noqa: E402

# 10.0 权威导入自检：走 ComfyUI 自己的加载路径（不是 spec 装配）
check("核心 load_custom_node 能加载本包", asyncio.run(core_nodes.load_custom_node(PKG_DIR)) is True)
core_names = [k for k in core_nodes.NODE_CLASS_MAPPINGS if k.startswith("LazySwitchMulti")]
check("核心注册表里有原名与 @tools 别名",
      sorted(core_names) == ["LazySwitchMulti", "LazySwitchMulti@tools"], str(core_names))


class _Boom:
    """一旦被执行就抛异常 —— 用来证明「没被选中/没被用到」的分支确实没跑。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    RETURN_TYPES = ("*",)
    FUNCTION = "go"
    CATEGORY = "test"

    def go(self):
        raise RuntimeError("BOOM 被执行了")


def _make_value_cls(text):
    class _Value:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {}}

        RETURN_TYPES = ("*",)
        FUNCTION = "go"
        CATEGORY = "test"

        def go(self):
            return (text,)

    return _Value


class _Preview:
    """OUTPUT_NODE 桩：把收到的值记进 history_result，方便断言透传给谁。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"source": ("*", {})}}

    RETURN_TYPES = ("STRING",)
    FUNCTION = "main"
    OUTPUT_NODE = True
    CATEGORY = "test"

    def main(self, source=None):
        return {"ui": {"text": [repr(source)]}, "result": (repr(source),)}


core_nodes.NODE_CLASS_MAPPINGS["TestBoom"] = _Boom
core_nodes.NODE_CLASS_MAPPINGS["TestValueA"] = _make_value_cls("AAA")
core_nodes.NODE_CLASS_MAPPINGS["TestValueB"] = _make_value_cls("BBB")
core_nodes.NODE_CLASS_MAPPINGS["TestPreview"] = _Preview


def _noop(*args, **kwargs):
    return None


class _StubServer:
    """PromptExecutor 只需要这些接口（send_sync 等），客户端为 None。"""

    client_id = None
    last_node_id = None
    last_prompt_id = None
    send_sync = staticmethod(_noop)
    send_message = staticmethod(_noop)
    send_progress = staticmethod(_noop)
    queue_updated = staticmethod(_noop)

    def __getattr__(self, item):
        return _noop


def run_prompt(prompt, outputs):
    executor = PromptExecutor(_StubServer(), cache_args={"ram": 1.0, "ram_inactive": 0.5})
    return executor.execute(prompt, str(uuid.uuid4()), {}, outputs)


def preview_text(run, node_id):
    return ((run.history_result or {}).get("outputs") or {}).get(node_id, {}).get("text", [None])[0]


# 10.1 开关关闭且选中第 1 路 → 第 2 路的 Boom 不得执行
prompt = {
    "1": {"class_type": "TestPreview", "inputs": {"source": ["sw", 0]}},
    "sw": {"class_type": "LazySwitchMulti", "inputs": {
        "groups": 1, "switch": False, "input_1_1": ["a", 0], "input_1_2": ["boom", 0]}},
    "a": {"class_type": "TestValueA", "inputs": {}},
    "boom": {"class_type": "TestBoom", "inputs": {}},
}
run = run_prompt(prompt, ["1"])
check("开关关闭：未选中的第 2 路不执行（接的是会抛异常的节点仍然成功）", run.success,
      str(run.status_messages[-1:]))
check("开关关闭：输出的是第 1 路的值", preview_text(run, "1") == "'AAA'", preview_text(run, "1"))

# 10.2 开关打开 → 第 2 路（Boom）被执行 => 必然失败，证明开关真的在切换
prompt["sw"]["inputs"]["switch"] = True
run = run_prompt(prompt, ["1"])
check("开关打开：改走第 2 路，Boom 被执行（run 失败）", not run.success)
check("失败原因确实是 Boom 抛的异常",
      any("BOOM" in str(message) for message in run.status_messages),
      str([m for m in run.status_messages if "error" in str(m[0])])[:200])

# 10.3 多路特有点：output_2 没人用 → 第 2 组不拉上游（接 Boom 也照样成功）
prompt = {
    "1": {"class_type": "TestPreview", "inputs": {"source": ["sw", 0]}},
    "sw": {"class_type": "LazySwitchMulti", "inputs": {
        "groups": 2, "switch": False,
        "input_1_1": ["a", 0], "input_2_1": ["boom", 0]}},
    "a": {"class_type": "TestValueA", "inputs": {}},
    "boom": {"class_type": "TestBoom", "inputs": {}},
}
run = run_prompt(prompt, ["1"])
check("只用到 output_1：第 2 组上游完全不执行（接 Boom 仍成功）", run.success,
      str(run.status_messages[-1:]))
check("只用到 output_1：透传值是第 1 路的", preview_text(run, "1") == "'AAA'", preview_text(run, "1"))

# 10.4 两个输出都被下游用到 → 两组各自独立取到本组的值
prompt = {
    "p1": {"class_type": "TestPreview", "inputs": {"source": ["sw", 0]}},
    "p2": {"class_type": "TestPreview", "inputs": {"source": ["sw", 1]}},
    "sw": {"class_type": "LazySwitchMulti", "inputs": {
        "groups": 2, "switch": True,
        "input_1_1": ["a", 0], "input_1_2": ["b", 0],
        "input_2_1": ["a", 0], "input_2_2": ["b", 0]}},
    "a": {"class_type": "TestValueA", "inputs": {}},
    "b": {"class_type": "TestValueB", "inputs": {}},
}
run = run_prompt(prompt, ["p1", "p2"])
check("两组都用时执行成功", run.success, str(run.status_messages[-1:]))
check("output_1 = 第 1 组第 2 路（BBB）", preview_text(run, "p1") == "'BBB'", preview_text(run, "p1"))
check("output_2 = 第 2 组第 2 路（BBB）", preview_text(run, "p2") == "'BBB'", preview_text(run, "p2"))

# 10.5 第 2 组没连线、但下游仍读 output_2 → 输出 None，不报错
prompt["sw"]["inputs"].pop("input_2_1")
prompt["sw"]["inputs"].pop("input_2_2")
run = run_prompt(prompt, ["p1", "p2"])
check("某一组没连线时下游拿到 None 而不报错", run.success and preview_text(run, "p2") == "None",
      f"success={run.success} p2={preview_text(run, 'p2')}")

# ============ 收尾 ============
print()
if failures:
    print(f"{len(failures)} 项失败：")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("全部通过")
