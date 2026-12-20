# 验证「动态参数」：入参结构、清单解析与校验、五个元数据节点的落盘结果、前端扩展语法
#
# 覆盖 user 需求：
#   1) 各元数据节点能动态增删参数条目（field_schema 清单 + value_N 值槽）；
#   2) 参数数量变化时的校验与保存规则（空名丢弃、超长截断、非法槽号丢弃、同名后者覆盖）；
#   3) 旧工作流兼容（widgets_values 位置化：新入参必须追加在既有入参之后）；
#   4) SaveImageAndLatent 的 quality 条件显隐（前端 JS 部分）。
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import atexit
import shutil
import tempfile

_TMP_DIRS = []
_ORIG_MKDTEMP = tempfile.mkdtemp


def _tracked_mkdtemp(*args, **kwargs):
    path = _ORIG_MKDTEMP(*args, **kwargs)
    if path not in _TMP_DIRS:
        _TMP_DIRS.append(path)
    return path


tempfile.mkdtemp = _tracked_mkdtemp
atexit.register(lambda: [shutil.rmtree(p, ignore_errors=True) for p in _TMP_DIRS])

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG_DIR))


def _find_node():
    """定位 node 可执行文件：优先 PATH，其次 workbuddy 自带的最新版本目录。

    不写死版本号——node 升级后旧路径会消失（曾因写死 22.22.2 而整套 JS 断言报
    FileNotFoundError）。
    """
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

# ---- 先把输出目录指向临时目录，再导入包（节点 __init__ 里会读 output_directory）----
import folder_paths  # noqa: E402

TMP_ROOT = tempfile.mkdtemp(prefix="cimt_dfmt_")
OUT_DIR = os.path.join(TMP_ROOT, "output")
os.makedirs(OUT_DIR, exist_ok=True)
folder_paths.get_output_directory = lambda: OUT_DIR

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

import torch  # noqa: E402
from PIL import Image  # noqa: E402

import comfy_api.latest._io as _v3io  # noqa: E402

nodes = sys.modules["cimt.nodes"]
SLOTS = nodes.DYNAMIC_FIELD_SLOTS

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def make_image(w=8, h=8):
    return torch.rand((1, h, w, 3))


def output_inputs(cls):
    """按前端建 widget 的顺序：required 在前、optional 在后（隐藏入参不建 widget）。"""
    info = cls.INPUT_TYPES()
    out = []
    for group in ("required", "optional"):
        for key in (info.get(group) or {}):
            out.append(key)
    return out


# ============ 1. 入参结构 ============
print("== 1. 入参结构 ==")
DYNAMIC_NODES = {
    "RecordImageMetadata": ["image", "any_value", "field_name", "latent_path", "prompt"],
    "RecordMetadataFields": [],
    "SaveImageAndLatent": ["image_save_path", "latent_save_path", "common_prefix", "format",
                           "quality", "images", "samples", "prompt", "metadata"],
    "SaveImageAndLatentDual": ["image_save_path", "latent_save_path", "common_prefix", "format",
                               "quality", "images_pass1", "samples_pass1", "images_pass2",
                               "samples_pass2", "prompt", "metadata"],
    "SaveImageWebP": ["images", "filename_prefix", "quality", "metadata"],
    "SaveImageAVIF": ["images", "filename_prefix", "quality", "metadata"],
    "SaveImagePNG": ["images", "filename_prefix"],
}

# 动态入参（field_schema + value_N）必须是一段连续的尾巴。动态块**之后**只允许追加白名单里的
# 新入参（追加在末尾同样不移动旧 widgets_values，旧工作流按位置读值仍然对齐）。
TRAILING_EXTRA = {
    "SaveImageAndLatent": ["suffix", "negative_prompt"],
    "SaveImageAndLatentDual": ["prompt_pass2", "suffix", "negative_prompt"],
}

for name, legacy in DYNAMIC_NODES.items():
    cls = pkg.NODE_CLASS_MAPPINGS[name]
    info = cls.INPUT_TYPES()
    opt = info.get("optional") or {}
    check(f"{name}: 有 field_schema", "field_schema" in opt)
    check(f"{name}: 有 value_1..{SLOTS}",
          all(f"value_{i}" in opt for i in range(1, SLOTS + 1)))
    order = output_inputs(cls)
    extra = TRAILING_EXTRA.get(name, [])
    block_end = len(order) - len(extra)
    tail = order[block_end - 1 - SLOTS:block_end]
    check(f"{name}: 动态入参是一段连续尾巴（旧 widgets_values 位置不变）",
          tail == ["field_schema"] + [f"value_{i}" for i in range(1, SLOTS + 1)],
          f"tail={tail[:2]}…{tail[-1:]}")
    if extra:
        check(f"{name}: 新入参只追加在动态块之后（末尾）",
              order[-len(extra):] == extra, f"got={order[-len(extra):]}")
    check(f"{name}: 既有入参顺序未被改动",
          [k for k in order
           if not (k == "field_schema" or k.startswith("value_") or k in extra)] == legacy,
          f"got={[k for k in order if not (k == 'field_schema' or k.startswith('value_'))]}")

# 汇总分类别名同样具备（子类继承）
for name in DYNAMIC_NODES:
    alias = pkg.NODE_CLASS_MAPPINGS.get(name + "@tools")
    check(f"{name}@tools 别名存在且继承动态入参",
          alias is not None and "field_schema" in (alias.INPUT_TYPES().get("optional") or {}))

# ============ 2. 清单解析与校验规则 ============
print("\n== 2. 清单解析与校验 ==")
get = lambda mapping: (lambda slot: mapping.get(f"value_{slot}"))

std = [{"name": "模型", "slot": 1}, {"name": "seed", "slot": 3}]
got = nodes._collect_dynamic_fields(json.dumps(std, ensure_ascii=False),
                                    get({"value_1": "SDXL", "value_3": "42"}))
check("标准形态：按 slot 取槽位值", got == {"模型": "SDXL", "seed": "42"}, f"got={got}")

got = nodes._collect_dynamic_fields(json.dumps(std, ensure_ascii=False), get({"value_1": "SDXL"}))
check("槽位为空 → 该参数不写入", got == {"模型": "SDXL"}, f"got={got}")

got = nodes._collect_dynamic_fields(json.dumps(std, ensure_ascii=False),
                                    get({"value_3": ["7", 0]}))
check("槽位是连线引用（读 prompt 场景）→ 跳过", got == {}, f"got={got}")

got = nodes._collect_dynamic_fields(
    json.dumps([{"name": "  ", "slot": 1}, {"name": "ok", "slot": 1}]), get({"value_1": "v"}))
check("空参数名条目被丢弃", got == {"ok": "v"}, f"got={got}")

long_name = "x" * 80
got = nodes._collect_dynamic_fields(json.dumps([{"name": long_name, "slot": 1}]),
                                    get({"value_1": "v"}))
check("超长参数名截断到 64", list(got) == ["x" * 64], f"len={len(list(got)[0]) if got else 0}")

got = nodes._collect_dynamic_fields(
    json.dumps([{"name": "bad", "slot": 999}, {"name": "ok", "slot": 2}]),
    get({"value_2": "v"}))
check("越界槽号条目被丢弃", got == {"ok": "v"}, f"got={got}")

got = nodes._collect_dynamic_fields(json.dumps([{"name": "k", "slot": 1}, {"name": "k", "slot": 2}]),
                                    get({"value_1": "a", "value_2": "b"}))
check("同名参数：靠后的行覆盖靠前的行", got == {"k": "b"}, f"got={got}")

check("dict 形态（手写）直接成容器",
      nodes._collect_dynamic_fields('{"a": 1, "b": true}', get({})) == {"a": 1, "b": True})
check("名值对数组形态",
      nodes._collect_dynamic_fields('[["a", "1"], ["b", "2"]]', get({})) == {"a": "1", "b": "2"})
check("行文本形态（旧 `字段名=值`）",
      nodes._collect_dynamic_fields("model=SDXL\nsteps: 30", get({})) == {"model": "SDXL", "steps": "30"})
check("非法 JSON → 空容器且不抛异常",
      nodes._collect_dynamic_fields("{not json", get({})) == {})
check("空载荷 → 空容器", nodes._collect_dynamic_fields("", get({})) == {})

# ============ 3. 节点执行：RecordImageMetadata / RecordMetadataFields ============
print("\n== 3. 记录节点执行 ==")
img = make_image()
rec = pkg.NODE_CLASS_MAPPINGS["RecordImageMetadata"]()
out = rec.record(img, field_schema=json.dumps([{"name": "模型", "slot": 2}], ensure_ascii=False),
                 **{"value_1": "", "value_2": "SDXL"})
container = json.loads(out[1])
check("RecordImageMetadata: 动态字段进入 record_any_json", container == {"模型": "SDXL"},
      f"got={container}")

out = rec.record(img, any_value="v1", field_name="单值",
                 field_schema=json.dumps([{"name": "单值", "slot": 1}]),
                 value_1="动态")
container = json.loads(out[1])
check("RecordImageMetadata: 专用入参优先于同名动态字段", container == {"单值": "v1"},
      f"got={container}")

v3cls = pkg.NODE_CLASS_MAPPINGS["RecordMetadataFields"]
v3out = v3cls.execute(**{"field_schema": json.dumps([{"name": "a", "slot": 1}]),
                         "value_1": "A", "fields.field_1": "legacy=L"})
res = v3out.result if hasattr(v3out, "result") else v3out[0]
v3c = json.loads(res[0] if isinstance(res, tuple) else res)
check("RecordMetadataFields: 动态参数 + 旧 fields.field_N 兼容合并",
      v3c == {"legacy": "L", "a": "A"}, f"got={v3c}")

schema = v3cls.define_schema()
check("RecordMetadataFields: 已移除 Autogrow，改为 field_schema/value_N",
      all(getattr(i, "id", "") != "fields" for i in schema.inputs))
check("RecordMetadataFields: accept_all_inputs=True（旧工作流入参兜底）",
      schema.accept_all_inputs is True)
check("RecordMetadataFields: 已不是动态输入（无 COMFY_AUTOGROW_V3）",
      "COMFY_AUTOGROW_V3" not in json.dumps(v3cls.INPUT_TYPES(), ensure_ascii=False))

# ============ 4. 保存节点落盘：PNG / WebP / SaveImageAndLatent ============
print("\n== 4. 保存节点落盘 ==")
SCHEMA = json.dumps([{"name": "模型", "slot": 1}, {"name": "步骤", "slot": 2}],
                    ensure_ascii=False)

png_cls = pkg.NODE_CLASS_MAPPINGS["SaveImagePNG"]
r = png_cls().save_images(make_image(), filename_prefix="dfmt_png",
                          field_schema=SCHEMA, **{"value_1": "SDXL", "value_2": "30"})
png_path = r["result"][0]
with Image.open(png_path) as im:
    ra = json.loads(im.text["record_any"])
check("SaveImagePNG: record_any 写入动态参数",
      ra.get("模型") == "SDXL" and ra.get("步骤") == "30", f"got={ra}")

r = png_cls().save_images(make_image(), filename_prefix="dfmt_png_alias",
                          field_schema=json.dumps({"手写": "值"}, ensure_ascii=False))
with Image.open(r["result"][0]) as im:
    ra = json.loads(im.text["record_any"])
check("SaveImagePNG: 手写 dict 载荷也能落盘", ra == {"手写": "值"}, f"got={ra}")

cwebp = os.path.join(nodes.webp_config.BIN_DIR, "cwebp.exe")
if os.path.isfile(cwebp):
    webp_cls = pkg.NODE_CLASS_MAPPINGS["SaveImageWebP"]
    r = webp_cls().save_images(make_image(), filename_prefix="dfmt_webp", quality=80,
                               field_schema=SCHEMA, **{"value_1": "SDXL", "value_2": "30"})
    webp_path = os.path.join(OUT_DIR, r["ui"]["images"][0]["filename"])
    meta = nodes._gather_image_metadata(webp_path)
    ra = meta.get("record_any")
    check("SaveImageWebP: XMP 里写入动态参数",
          isinstance(ra, dict) and ra.get("模型") == "SDXL" and ra.get("步骤") == "30",
          f"got={ra}")

    sal = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]()
    latent = {"samples": torch.rand((1, 4, 2, 2))}
    r = sal.save(images=make_image(), samples=latent, format="webp", quality=80,
                 image_save_path="dfmt_sal_img", latent_save_path="dfmt_sal_lat",
                 common_prefix="dfmt_sal", prompt="p-dyn", field_schema=SCHEMA,
                 **{"value_1": "SDXL", "value_2": "30"})
    img_out, lat_out = r["result"][2], r["result"][1]
    meta = nodes._gather_image_metadata(img_out)
    ra = meta.get("record_any")
    check("SaveImageAndLatent(webp): 动态参数 + latent_path + prompt 共存",
          isinstance(ra, dict) and ra.get("模型") == "SDXL" and ra.get("步骤") == "30"
          and ra.get("latent_path") == lat_out and ra.get("prompt") == "p-dyn", f"got={ra}")
    check("SaveImageAndLatent(webp): latent 文件确实写出", os.path.isfile(lat_out))
else:
    print("[SKIP] 未找到 cwebp.exe，跳过 WebP 落盘校验")

png_sal = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]()
r = png_sal.save(images=make_image(), format="png", common_prefix="dfmt_sal_png",
                 image_save_path="dfmt_sal_png", latent_save_path="dfmt_sal_png",
                 field_schema=SCHEMA, **{"value_1": "SDXL", "value_2": "30"})
with Image.open(r["result"][2]) as im:
    ra = json.loads(im.text["record_any"])
check("SaveImageAndLatent(png): 动态参数落盘", ra.get("模型") == "SDXL", f"got={ra}")

# ============ 5. 上游记录节点 → 保存节点（读 prompt 拾取）============
print("\n== 5. prompt 拾取链路 ==")
fake_prompt = {
    "1": {"class_type": "RecordImageMetadata",
          "inputs": {"any_value": "", "field_name": "", "latent_path": "",
                     "field_schema": json.dumps([{"name": "上游", "slot": 1}], ensure_ascii=False),
                     "value_1": "U"}},
    "2": {"class_type": "SaveImageAndLatent", "inputs": {"images": ["1", 0]}},
}
check("_extract_record_any: 识别 RecordImageMetadata 的动态参数",
      pkg._extract_record_any(fake_prompt) == {"上游": "U"},
      f"got={pkg._extract_record_any(fake_prompt)}")

fake_prompt["1"]["class_type"] = "RecordImageMetadata@tools"
check("_extract_record_any: @tools 别名同样识别",
      pkg._extract_record_any(fake_prompt) == {"上游": "U"})

fake_v3 = {"1": {"class_type": "RecordMetadataFields",
                 "inputs": {"field_schema": json.dumps([{"name": "v3", "slot": 2}], ensure_ascii=False),
                            "value_2": "V"}}}
check("_extract_record_any: 识别 RecordMetadataFields 的动态参数",
      pkg._extract_record_any(fake_v3) == {"v3": "V"})

fake_legacy = {"1": {"class_type": "RecordMetadataFields",
                     "inputs": {"fields.field_1": "model=SDXL", "fields.field_3": "steps: 30"}}}
check("_extract_record_any: 旧 Autogrow 工作流仍可解析",
      pkg._extract_record_any(fake_legacy) == {"model": "SDXL", "steps": "30"})

check("_extract_record_any: 空 prompt 返回 None", pkg._extract_record_any({}) is None)

# ============ 6. 前端扩展 ============
print("\n== 6. 前端扩展 ==")
dfmt_js = os.path.join(PKG_DIR, "web", "dynamic_fields.js")
tools_js = os.path.join(PKG_DIR, "web", "metadata_tools.js")
for path in (dfmt_js, tools_js):
    if not NODE_EXE:
        print(f"[SKIP] 未找到 node 可执行文件，跳过 {os.path.basename(path)} 语法校验")
        break
    proc = subprocess.run([NODE_EXE, "--check", path], capture_output=True, text=True)
    check(f"{os.path.basename(path)} 语法有效", proc.returncode == 0, proc.stderr.strip()[:200])

check("WEB_DIRECTORY 仍导出 ./web", getattr(pkg, "WEB_DIRECTORY", None) == "./web")
with open(dfmt_js, encoding="utf-8") as f:
    src = f.read()
check("dynamic_fields.js: 覆盖 7 个元数据节点",
      all(n in src for n in ["RecordImageMetadata", "RecordMetadataFields",
                             "SaveImageAndLatent", "SaveImageAndLatentDual",
                             "SaveImageWebP", "SaveImageAVIF", "SaveImagePNG"]))
check("dynamic_fields.js: 归一化匹配 @tools 别名", 'SUMMARY_SUFFIX = "@tools"' in src)
check("dynamic_fields.js: 只重排 serialize:false 的 DOM 行（保护 widgets_values 位置）",
      "ROW_WIDGET_RE" in src and "list.splice(0, list.length, ...out)" in src)
check("dynamic_fields.js: 重排无损（配不到 value_N 的行补回末尾，绝不丢 widget）",
      "rowsBySlot" in src and "placed" in src and "st.pending?.domWidget" in src)
check("dynamic_fields.js: 固化行登记进清单（否则 writeSchema 漏写、槽号被重复分配 → 只能加一条）",
      "promoteRow" in src and "st.rows.push(row)" in src and "st.rows.includes(row)" in src)
check("dynamic_fields.js: 空名行不写入清单", "r.slot > 0 && trimName(r.name)" in src)
check("dynamic_fields.js: 不做手动尺寸计算（布局全交给前端 arrange）",
      "node.arrange?.()" in src and ".computeSize(" not in src and ".setSize(" not in src)

# 前端逻辑的无头行为测试：把模块真跑起来（最小 DOM + 最小 LGraphNode 桩），
# 断言可观测结果（widgets 顺序 / value_N 隐藏 / field_schema 内容 / DOM 行存亡）
harness = os.path.join(PKG_DIR, "tools", "verify_dynamic_fields_js.mjs")
check("存在前端行为测试 tools/verify_dynamic_fields_js.mjs", os.path.exists(harness))
if os.path.exists(harness) and NODE_EXE:
    proc = subprocess.run([NODE_EXE, harness], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    n_js = (proc.stdout or "").count("[PASS]")
    check(f"前端行为测试全部通过（{n_js} 项断言）",
          proc.returncode == 0 and "ALL OK" in (proc.stdout or ""),
          ((proc.stdout or "") + (proc.stderr or ""))[-400:])

with open(tools_js, encoding="utf-8") as f:
    src_t = f.read()
check("metadata_tools.js: quality 显隐改为归一化名匹配（单采 + 二采）",
      "hasQualityWidget(nodeData?.name)" in src_t and "normalizeNodeName" in src_t
      and '"SaveImageAndLatent", "SaveImageAndLatentDual"' in src_t)
check("metadata_tools.js: quality 按有损格式集合显隐（webp + avif；png 隐藏）",
      'QUALITY_FORMATS = new Set(["webp", "avif"])' in src_t
      and "QUALITY_FORMATS.has(formatWidget.value)" in src_t)

# ============ 7. 中文本地化对账 ============
print("\n== 7. 本地化 ==")
with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    zh = json.load(f)
for name in list(DYNAMIC_NODES) + [n + "@tools" for n in DYNAMIC_NODES]:
    entry = zh.get(name)
    ok = bool(entry) and "field_schema" in entry["inputs"] and \
        all(f"value_{i}" in entry["inputs"] for i in range(1, SLOTS + 1))
    check(f"locales: {name} 覆盖动态入参中文名", ok)
check("locales: 旧 fields.field_N 条目已清理",
      all(k != "fields" and not k.startswith("fields.")
          for e in zh.values() for k in (e.get("inputs") or {})))
check("locales: RecordMetadataFields 显示名同步",
      zh["RecordMetadataFields"]["display_name"] == "记录多字段元数据（可增删参数）")
check("显示名映射同步",
      pkg.NODE_DISPLAY_NAME_MAPPINGS["RecordMetadataFields"] == "记录多字段元数据（可增删参数）")

# ============ 收尾 ============
print()
shutil.rmtree(TMP_ROOT, ignore_errors=True)
if failures:
    print(f"共 {len(failures)} 项失败:")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("ALL OK")
