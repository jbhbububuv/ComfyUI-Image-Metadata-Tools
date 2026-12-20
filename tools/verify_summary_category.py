# 验证「汇总分类 metadata_tools」：别名注册、category 正确性（含缓存污染顺序测试）、
# 执行等价性、_extract_record_any 识别、locales 对账
import importlib.util
import json
import os
import sys

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG_DIR))

sys.path.insert(0, COMFY_ROOT)

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

from comfy_api.latest import _io as _v3io

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


SUFFIX = "@tools"
CAT = "metadata_tools"
V1_NAMES = ["RecordImageMetadata", "ViewImageMetadata", "SaveImageWebP", "SaveImageAVIF",
            "SaveImagePNG",
            "SaveLatentFile", "SaveImageAndLatent", "SaveImageAndLatentDual",
            "ConvertImageToWorkflow", "PreviewTextPassthrough", "RandomPromptPicker",
            "LazySwitchMulti"]
V3_NAME = "RecordMetadataFields"
ALL_NAMES = V1_NAMES + [V3_NAME]

mappings = pkg.NODE_CLASS_MAPPINGS

# ---- 1. 注册与显示名 ----
for n in ALL_NAMES:
    check(f"{n}{SUFFIX} 已注册", n + SUFFIX in mappings)
    check(f"{n}{SUFFIX} 显示名与原名一致",
          pkg.NODE_DISPLAY_NAME_MAPPINGS.get(n + SUFFIX) == pkg.NODE_DISPLAY_NAME_MAPPINGS.get(n))

# ---- 2. 原节点分类未变 ----
for n in V1_NAMES:
    check(f"{n} 原分类未变", mappings[n].CATEGORY != CAT, f"CATEGORY={mappings[n].CATEGORY}")

# ---- 3. V1 别名 category 与行为等价 ----
for n in V1_NAMES:
    alias = mappings[n + SUFFIX]
    check(f"{n}{SUFFIX} CATEGORY={CAT}", alias.CATEGORY == CAT, f"CATEGORY={alias.CATEGORY}")
    check(f"{n}{SUFFIX} 是原类子类", issubclass(alias, mappings[n]))

# SaveImageAndLatent@tools 实例化 + save 方法存在
inst = mappings["SaveImageAndLatent@tools"]()
check("SaveImageAndLatent@tools 可实例化", hasattr(inst, "save") and hasattr(inst, "output_dir"))

# ---- 4. 缓存污染顺序测试（关键）----
# 模拟 server 行为：先对 V3 父类读 OUTPUT_NODE / INPUT_TYPES（触发 GET_SCHEMA 缓存到父类），
# 再验证别名类的 CATEGORY 不被父类缓存污染。
parent = mappings[V3_NAME]
_ = parent.OUTPUT_NODE          # 触发父类 GET_SCHEMA → 父类._CATEGORY 被缓存
_ = parent.INPUT_TYPES()
check("父类触发 GET_SCHEMA 后父类 category 正常", parent.CATEGORY == "image/metadata",
      f"CATEGORY={parent.CATEGORY}")
alias_v3 = mappings[V3_NAME + SUFFIX]
check("★ V3 别名 category 不被父类缓存污染", alias_v3.CATEGORY == CAT,
      f"CATEGORY={alias_v3.CATEGORY}")

# ---- 5. V3 别名 schema 等价性 ----
info_p, info_a = parent.INPUT_TYPES(), alias_v3.INPUT_TYPES()
check("V3 别名 INPUT_TYPES 与父类等价", json.dumps(info_p, default=str) == json.dumps(info_a, default=str))

out = alias_v3.execute(**{"field_schema": json.dumps([{"name": "a", "slot": 1}]),
                          "value_1": "1", "fields.field_2": "b: 2"})
res = out.result if hasattr(out, "result") else out[0]
check("V3 别名 execute 正常（动态参数 + 旧字段行兼容）",
      json.loads(res[0]) == {"b": "2", "a": "1"}, f"got={res[0]}")

# 动态参数形态：@tools class_type 的 prompt 用 field_schema + value_N 键
live = {"field_schema": json.dumps([{"name": "k", "slot": 1}]), "value_1": "v"}
valid, hidden, v3 = _v3io.get_finalized_class_inputs(info_a, live)
check("V3 别名动态入参清单就位",
      "field_schema" in valid["optional"] and "value_1" in valid["optional"],
      f"optional={sorted(valid['optional'])[:3]}…")

# ---- 6. _extract_record_any 识别 @tools class_type ----
fake = {"1": {"class_type": "RecordMetadataFields@tools",
              "inputs": {"fields.field_1": "model=SDXL"}},
        "2": {"class_type": "SaveImageAndLatent@tools", "inputs": {}}}
check("_extract_record_any 识别 RecordMetadataFields@tools",
      pkg._extract_record_any(fake) == {"model": "SDXL"},
      f"got={pkg._extract_record_any(fake)}")

fake2 = {"1": {"class_type": "RecordImageMetadata@tools",
               "inputs": {"any_value": "x", "field_name": "tag"}},
         "2": {"class_type": "SaveImageAndLatent", "inputs": {}}}
check("_extract_record_any 识别 RecordImageMetadata@tools",
      pkg._extract_record_any(fake2) == {"tag": "x"})

# 原名识别不受影响
fake3 = {"1": {"class_type": "RecordMetadataFields", "inputs": {"fields.field_1": "k=v"}}}
check("原名 RecordMetadataFields 仍识别", pkg._extract_record_any(fake3) == {"k": "v"})

# ---- 7. locales 对账 ----
with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    nd = json.load(f)
for n in ALL_NAMES:
    check(f"locales 有 {n}{SUFFIX} 条目", n + SUFFIX in nd)
    if n + SUFFIX in nd:
        check(f"{n}{SUFFIX} 译名与原名一致", nd[n + SUFFIX] == nd[n])
with open(os.path.join(PKG_DIR, "locales", "zh", "main.json"), encoding="utf-8") as f:
    mn = json.load(f)
check("main.json 有 metadata_tools 分类翻译",
      mn.get("nodeCategories", {}).get("metadata_tools") == "元数据工具")

# 全量对账：每个注册名（原节点 / @tools 别名 / 旧名别名 / V3）的 locale 条目都必须覆盖
# 该节点 INPUT_TYPES 的真实入参键（旧别名继承新类入参，漏译会退回英文内部名）
for reg_name, reg_cls in mappings.items():
    if reg_name not in nd:
        check(f"locales: {reg_name} 有条目", False)
        continue
    info = reg_cls.INPUT_TYPES()
    declared = list(info.get("required") or {}) + list(info.get("optional") or {})
    zh_inputs = nd[reg_name].get("inputs") or {}
    missing = [k for k in declared if k not in zh_inputs]
    check(f"locales: {reg_name} 覆盖全部入参键（{len(declared)} 个）", not missing, str(missing))

print()
if failures:
    print(f"共 {len(failures)} 项失败:", failures)
    sys.exit(1)
print("ALL OK")
