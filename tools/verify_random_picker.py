# 验证「随机取词」节点 RandomPromptPicker
#
# 目标逻辑（用户给的伪代码）：
#   a = input()                         # 整段提示词
#   b = a.split(input(symbol))          # 按分隔符切分
#   b = list(set(b))                    # 去重
#   return ",".join(random.sample(b, randint(input(min), input(max))))
#
# 断言分组：
#   1. 注册与结构（INPUT_TYPES 键序、RETURN_TYPES/NAMES/FUNCTION/CATEGORY、seed 的 control_after_generate）
#   2. 切分（含空白分隔符、多字符分隔符）
#   3. 去重（含 trim）
#   4. 数量：min/max 写反自动交换、超过池大小夹取、0 条、越界不抛异常
#   5. 抽取语义：抽样数落在区间内、无重复（unique=True）、unique=False 时可重复
#   6. seed：同 seed 可复现（含**跨进程**，验证去重保序而非 set）、不同 seed 会变、seed<0 真随机
#   7. 输出：join_symbol 生效、count 与条目数一致、空输入降级为空串且不抛异常
#   8. 汇总分类别名与中文 locale 对账
import importlib.util
import json
import os
import subprocess
import sys

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG_DIR))
PY_EXE = os.path.join(os.path.dirname(COMFY_ROOT), "python", "python.exe")

sys.path.insert(0, COMFY_ROOT)

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

nodes = sys.modules["cimt.nodes"]
PICKER = nodes.RandomPromptPicker
REG_NAME = "RandomPromptPicker"

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def pick(**kwargs):
    return PICKER().pick(**kwargs)


def items_of(result, joiner=","):
    return [] if result == "" else result.split(joiner)


# ---------------------------------------------------------------- 1. 注册与结构
print("== 1. 注册与结构 ==")

missing = [k for k in (REG_NAME, REG_NAME + "@tools") if k not in nodes.NODE_CLASS_MAPPINGS]
check("NODE_CLASS_MAPPINGS 已注册原名与 @tools 别名", not missing, str(missing))

it = PICKER.INPUT_TYPES()["required"]
expected_keys = ["text", "symbol", "min_count", "max_count", "seed", "unique", "trim", "join_symbol"]
check("INPUT_TYPES.required 键序与预期一致", list(it.keys()) == expected_keys, str(list(it.keys())))

check("RETURN_TYPES 为 (STRING, INT)", PICKER.RETURN_TYPES == ("STRING", "INT"), str(PICKER.RETURN_TYPES))
check("RETURN_NAMES 为 (result, count)", PICKER.RETURN_NAMES == ("result", "count"), str(PICKER.RETURN_NAMES))
check("FUNCTION == 'pick'", PICKER.FUNCTION == "pick", PICKER.FUNCTION)
check("CATEGORY == 'text/random'", PICKER.CATEGORY == "text/random", PICKER.CATEGORY)
check("未设置 OUTPUT_NODE（非终端节点）", not getattr(PICKER, "OUTPUT_NODE", False))

check("text 为多行输入", it["text"][1].get("multiline") is True)
check("text 关闭动态提示词替换", it["text"][1].get("dynamicPrompts") is False)
check(
    "seed 开了 control_after_generate（否则输出被缓存、第二次不进队列不重抽）",
    it["seed"][1].get("control_after_generate") is True,
)
check("seed 允许 -1（表示真随机）", it["seed"][1].get("min") == -1 and it["seed"][1].get("default") == -1)
check("min_count / max_count 为 INT 且 min=0", all(it[k][0] == "INT" and it[k][1]["min"] == 0 for k in ("min_count", "max_count")))
check("unique / trim 为 BOOLEAN 且默认 True", all(it[k][0] == "BOOLEAN" and it[k][1]["default"] is True for k in ("unique", "trim")))

# ---------------------------------------------------------------- 2. 切分
print("\n== 2. 切分 ==")

COUNT_ONLY = dict(min_count=4, max_count=4, unique=False, trim=False)  # 抽满，便于看池子

res, cnt = pick(text="a,b,c,d", symbol=",", seed=1, **COUNT_ONLY)
check("逗号切分", cnt == 4 and sorted(items_of(res)) == ["a", "b", "c", "d"], res)

res, cnt = pick(text="a||b||c", symbol="||", seed=1, min_count=3, max_count=3, unique=False, trim=False)
check("多字符分隔符按整串匹配", cnt == 3 and sorted(items_of(res)) == ["a", "b", "c"], res)

res, cnt = pick(text="a  b\tc\nd", symbol="", seed=1, **COUNT_ONLY)
check("分隔符留空 → 按任意空白切分", cnt == 4 and sorted(items_of(res)) == ["a", "b", "c", "d"], res)

res, cnt = pick(text="a,b,c", symbol=";", seed=1, min_count=3, max_count=3, unique=False)
check("分隔符不匹配时整段算一项", cnt == 1 and res == "a,b,c", repr(res))

# ---------------------------------------------------------------- 3. 去重与 trim
print("\n== 3. 去重与 trim ==")

res, cnt = pick(text="b,a,b,c,a", symbol=",", seed=7, min_count=3, max_count=3, unique=True)
check("unique=True：重复项被去掉，池只剩 3 个", cnt == 3 and sorted(items_of(res)) == ["a", "b", "c"], res)

res, cnt = pick(text="b,a,b,c,a", symbol=",", seed=7, min_count=5, max_count=5, unique=False)
check("unique=False：保留重复项，池有 5 个", cnt == 5 and len(items_of(res)) == 5, res)

res, cnt = pick(text=" a , b ,,c ", symbol=",", seed=1, min_count=3, max_count=3, trim=True)
check("trim=True：去首尾空白且空条目被丢弃", cnt == 3 and sorted(items_of(res)) == ["a", "b", "c"], res)

res, cnt = pick(text=" a , b ,,c ", symbol=",", seed=1, min_count=3, max_count=3, trim=False)
check("trim=False：保留首尾空白（空条目仍丢弃）", cnt == 3 and " a " in items_of(res), res)

# ---------------------------------------------------------------- 4. 数量夹取
print("\n== 4. 数量夹取 ==")

POOL3 = dict(text="a,b,c", symbol=",", seed=3, unique=True, trim=True)

res, cnt = pick(min_count=10, max_count=20, **POOL3)
check("min/max 超过池大小 → 夹取为池大小且不抛异常", cnt == 3 and sorted(items_of(res)) == ["a", "b", "c"], f"count={cnt}")

res, cnt = pick(min_count=99999, max_count=99999, **POOL3)
check("极端越界（99999）不抛 ValueError", cnt == 3, f"count={cnt}")

for _ in range(30):
    _, cnt = pick(min_count=3, max_count=1, **POOL3)  # 写反
    if not (1 <= cnt <= 3):
        break
check("min/max 写反 → 自动交换，count 落在 [1,3]", 1 <= cnt <= 3, f"count={cnt}")

res, cnt = pick(text="a,b,c", symbol=",", seed=3, min_count=-5, max_count=-1)
check("负数 min/max → 夹到 0，输出空串", cnt == 0 and res == "", f"count={cnt} res={res!r}")

res, cnt = pick(text="a,b,c", symbol=",", seed=3, min_count=0, max_count=0)
check("min=max=0 → 抽 0 条", cnt == 0 and res == "", f"count={cnt}")

# ---------------------------------------------------------------- 5. 抽取语义
print("\n== 5. 抽取语义 ==")

counts = set()
dup_seen = False
for s in range(200):
    res, cnt = pick(text="a,b,c,d,e", symbol=",", seed=s, min_count=2, max_count=4)
    counts.add(cnt)
    parts = items_of(res)
    if cnt != len(parts) or len(set(parts)) != len(parts):
        dup_seen = True
        break
check("抽样数始终落在 [min,max] 区间且 result 条数与 count 一致", not dup_seen, "出现条数不符或重复项")
check("min!=max 时确实会取到不同数量（随机性生效）", counts == {2, 3, 4}, str(sorted(counts)))

# ---------------------------------------------------------------- 6. seed
print("\n== 6. seed ==")

a = [pick(text="a,b,c,d,e,f", symbol=",", seed=20261014, min_count=3, max_count=3)[0] for _ in range(5)]
check("同 seed 多次调用结果完全一致（可复现）", len(set(a)) == 1, str(set(a)))

b = {pick(text="a,b,c,d,e,f", symbol=",", seed=s, min_count=3, max_count=3)[0] for s in range(20)}
check("不同 seed 会给出不同结果", len(b) > 1, f"{len(b)} 种/20")

c = {pick(text="a,b,c,d,e,f", symbol=",", seed=-1, min_count=3, max_count=3)[0] for _ in range(20)}
check("seed=-1 → 真随机，多次结果不同", len(c) > 1, f"{len(c)} 种/20")

# 跨进程同 seed 必须一致 —— 这同时验证「去重保序」（set() 的顺序受 PYTHONHASHSEED 影响，
# 换成 list(set(b)) 会让样本随进程变化，本断言即会失败）
SUB = (
    "import importlib.util,sys;"
    f"sys.path.insert(0,{COMFY_ROOT!r});"
    f"spec=importlib.util.spec_from_file_location('cimt',{os.path.join(PKG_DIR, '__init__.py')!r},"
    f"submodule_search_locations=[{PKG_DIR!r}]);"
    "m=importlib.util.module_from_spec(spec);sys.modules['cimt']=m;spec.loader.exec_module(m);"
    "cls=m.nodes.RandomPromptPicker;"
    "print(cls().pick(text='q,w,e,r,t,y,u,i,o,p', symbol=',', seed=424242, min_count=6, max_count=6,"
    " unique=True, trim=True, join_symbol=',')[0])"
)
outs = []
for hashseed in ("1", "2", "random"):
    env = dict(os.environ, PYTHONHASHSEED=hashseed)
    p = subprocess.run([PY_EXE, "-c", SUB], capture_output=True, text=True, env=env)
    outs.append((p.returncode, p.stdout.strip(), p.stderr[-300:]))
check(
    "跨进程（不同 PYTHONHASHSEED）同 seed 结果一致 → 去重是保序的",
    len({o[1] for o in outs}) == 1 and all(o[0] == 0 for o in outs),
    str([(o[0], o[1]) for o in outs]),
)

# ---------------------------------------------------------------- 7. 输出
print("\n== 7. 输出 ==")

res, cnt = pick(text="a,b,c", symbol=",", seed=5, min_count=3, max_count=3, join_symbol=" | ")
check("join_symbol 生效", res.count(" | ") == 2, repr(res))

res, cnt = pick(text="  ", symbol=",", seed=1, min_count=1, max_count=1)
check("纯空白输入 → 空串 + count=0（不抛异常）", res == "" and cnt == 0, f"res={res!r} count={cnt}")

res, cnt = pick(text=",,,", symbol=",", seed=1, min_count=1, max_count=1)
check("全是分隔符 → 空串 + count=0", res == "" and cnt == 0, f"res={res!r} count={cnt}")

res, cnt = pick(text=None, symbol=None, seed=1)
check("text/symbol 传 None 不崩（降级为空串）", res == "" and cnt == 0, f"res={res!r} count={cnt}")

res, cnt = pick(text="", symbol=",", seed=1)
check("空输入返回值类型为 (str, int)", isinstance(res, str) and isinstance(cnt, int))

# ---------------------------------------------------------------- 8. 别名与 locale
print("\n== 8. 汇总分类别名与中文 locale ==")

alias = nodes.NODE_CLASS_MAPPINGS[REG_NAME + "@tools"]
check("别名 CATEGORY 为 metadata_tools", getattr(alias, "CATEGORY", None) == "metadata_tools", str(getattr(alias, "CATEGORY", None)))
check("原节点 CATEGORY 未被改动", nodes.NODE_CLASS_MAPPINGS[REG_NAME].CATEGORY == "text/random")
check(
    "别名与原节点显示名一致",
    nodes.NODE_DISPLAY_NAME_MAPPINGS[REG_NAME]
    == nodes.NODE_DISPLAY_NAME_MAPPINGS[REG_NAME + "@tools"],
    nodes.NODE_DISPLAY_NAME_MAPPINGS[REG_NAME],
)
check("别名执行结果与原节点等价", alias().pick(text="a,b,c", symbol=",", seed=9, min_count=2, max_count=2)
      == nodes.NODE_CLASS_MAPPINGS[REG_NAME]().pick(text="a,b,c", symbol=",", seed=9, min_count=2, max_count=2))

with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    defs = json.load(f)
with open(os.path.join(PKG_DIR, "locales", "zh", "main.json"), encoding="utf-8") as f:
    main = json.load(f)

want_display = nodes.NODE_DISPLAY_NAME_MAPPINGS[REG_NAME]
for key in (REG_NAME, REG_NAME + "@tools"):
    entry = defs.get(key)
    if not entry:
        check(f"locale 存在 {key}", False)
        continue
    check(f"locale {key} 入参键集合与 INPUT_TYPES 一致",
          set(entry["inputs"]) == set(expected_keys), str(sorted(set(entry["inputs"]) ^ set(expected_keys))))
    check(f"locale {key} 显示名与注册表一致", entry["display_name"] == want_display, entry["display_name"])
    check(f"locale {key} 两个输出均有中文名",
          all(entry["outputs"].get(str(i), {}).get("name") for i in (0, 1)))
    check(f"locale {key} 无空译名",
          all(v.get("name") for v in entry["inputs"].values()) and all(v.get("name") for v in entry["outputs"].values()))

check("main.json 有 random 分类译名", main["nodeCategories"].get("random") == "随机", str(main["nodeCategories"].get("random")))

# ---------------------------------------------------------------- 汇总
print()
if failures:
    print(f"{len(failures)} 项失败：")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("ALL OK")
