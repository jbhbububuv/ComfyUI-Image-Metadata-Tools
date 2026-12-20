# 验证「查看图片元数据」节点的「仅显示本包数据」选项（own_only）。
#
# 覆盖 user 需求：
#   1) ViewImageMetadata 增加「仅显示当前节点包所添加的数据」选项；
#   2) 对 WebP：只读出元数据节点输入的那部分（record_any / custom_metadata），
#      不含 ComfyUI 自动保存的 prompt（API 工作流）、workflow（前端图）、client_id 等；
#   3) 对 PNG：同样滤掉原 PNG 自动保存的工作流等内容（prompt / workflow / extra_pnginfo 各键）；
#   4) 与既有入参（field_name）的交互、空数据降级、text 输出形态、locale 对账。
import importlib.util
import json
import os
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

sys.path.insert(0, COMFY_ROOT)

# ---- 先把输出目录指向临时目录、并把 get_annotated_filepath 改成恒等（便于直接传绝对路径）----
import folder_paths  # noqa: E402

TMP_ROOT = tempfile.mkdtemp(prefix="cimt_vm_")
OUT_DIR = os.path.join(TMP_ROOT, "output")
os.makedirs(OUT_DIR, exist_ok=True)
folder_paths.get_output_directory = lambda: OUT_DIR
folder_paths.get_annotated_filepath = lambda name: name

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

import torch  # noqa: E402
from PIL import Image  # noqa: E402

core = pkg.core
nodes = sys.modules["cimt.nodes"]
VIEW = pkg.NODE_CLASS_MAPPINGS["ViewImageMetadata"]

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def make_image(w=8, h=8):
    return torch.rand((1, h, w, 3))


def view(path, **kw):
    """调用节点、取回字符串结果。"""
    return VIEW().get_metadata(image=path, **kw)[0]


PROMPT = {"1": {"class_type": "KSampler", "inputs": {"seed": 1}}}
EXTRA = {"workflow": {"nodes": [], "links": []}, "client_id": "abc-123"}
SCHEMA = json.dumps([{"name": "模型", "slot": 1}], ensure_ascii=False)

# ============ 1. 入参结构 ============
print("== 1. 入参结构 ==")
info = VIEW.INPUT_TYPES()
opt = info.get("optional") or {}
req = info.get("required") or {}
check("own_only 是可选 BOOLEAN 且默认 False",
      opt.get("own_only", [None])[0] == "BOOLEAN"
      and opt["own_only"][1].get("default") is False,
      str(opt.get("own_only")))
check("own_only 追加在既有入参之后（旧 widgets_values 位置不变）",
      list(req) == ["image", "format"] and list(opt) == ["field_name", "own_only"],
      f"required={list(req)} optional={list(opt)}")
alias = pkg.NODE_CLASS_MAPPINGS["ViewImageMetadata@tools"]
check("@tools 别名同样带 own_only（子类继承）",
      "own_only" in (alias.INPUT_TYPES().get("optional") or {}))

# ============ 2. PNG：滤掉自动保存的工作流 ============
print("\n== 2. PNG（含 prompt / workflow / client_id / record_any）==")
png_cls = pkg.NODE_CLASS_MAPPINGS["SaveImagePNG"]
r = png_cls().save_images(make_image(), filename_prefix="vm_png", prompt=PROMPT,
                          extra_pnginfo=EXTRA, field_schema=SCHEMA, **{"value_1": "SDXL"})
png_path = r["result"][0]

full = json.loads(view(png_path, format="json"))
check("对照组（未开 own_only）：prompt / workflow / record_any 都在",
      "prompt" in full["text"] and "record_any" in full["text"],
      f"text keys={sorted(full['text'])}")

own = json.loads(view(png_path, format="json", own_only=True))
check("own_only：只剩 record_any", set(own) == {"record_any"}, f"got={sorted(own)}")
check("own_only：record_any 已解析成对象且内容正确",
      own.get("record_any") == {"模型": "SDXL"}, f"got={own.get('record_any')}")
check("own_only：不含 record_any 之外的本包键（PNG 路径不写 custom_metadata 时不硬塞）",
      "custom_metadata" not in own)

own_field = view(png_path, format="json", field_name="record_any", own_only=True)
check("own_only + field_name=record_any：输出该字段的 JSON",
      json.loads(own_field) == {"模型": "SDXL"}, f"got={own_field!r}")
check("own_only + field_name=prompt：被滤掉 → 空串",
      view(png_path, format="json", field_name="prompt", own_only=True) == "")

own_text = view(png_path, format="text", own_only=True)
check("own_only + text：只列本包键，不带 workflow/prompt",
      "[本包添加的元数据]" in own_text and "record_any" in own_text
      and "workflow" not in own_text and "prompt" not in own_text,
      repr(own_text[:80]))

# ============ 3. WebP：读出元数据节点输入的那部分 ============
print("\n== 3. WebP（XMP 里混着本包数据与自动保存的工作流）==")
cwebp = os.path.join(nodes.webp_config.BIN_DIR, "cwebp.exe")
if not os.path.isfile(cwebp):
    print("[SKIP] 未找到 cwebp.exe，跳过 WebP 校验")
else:
    webp_cls = pkg.NODE_CLASS_MAPPINGS["SaveImageWebP"]
    r = webp_cls().save_images(make_image(), filename_prefix="vm_webp", quality=80,
                               metadata='{"来自记录节点": 1}', prompt=PROMPT,
                               extra_pnginfo=EXTRA, field_schema=SCHEMA, **{"value_1": "SDXL"})
    webp_path = os.path.join(OUT_DIR, r["ui"]["images"][0]["filename"])

    raw = core.gather_image_metadata(webp_path)
    check("对照组：WebP 的 XMP 里确实同时有 prompt/workflow/client_id/record_any",
          {"prompt", "workflow", "client_id", "record_any", "custom_metadata"} <= set(raw),
          f"got={sorted(k for k in raw if k in ('prompt', 'workflow', 'client_id', 'record_any', 'custom_metadata'))}")

    own = json.loads(view(webp_path, format="json", own_only=True))
    check("own_only：只留 record_any + custom_metadata",
          set(own) == {"record_any", "custom_metadata"}, f"got={sorted(own)}")
    check("own_only：不含原 PNG 会自动保存的工作流等内容",
          not ({"prompt", "workflow", "client_id"} & set(own)), f"got={sorted(own)}")
    check("own_only：record_any 内容正确",
          own.get("record_any") == {"模型": "SDXL"}, f"got={own.get('record_any')}")
    check("own_only：custom_metadata 的 JSON 字符串被解析成对象",
          own.get("custom_metadata") == {"来自记录节点": 1}, f"got={own.get('custom_metadata')!r}")
    check("own_only + field_name=custom_metadata：可单独取该键",
          json.loads(view(webp_path, format="json", field_name="custom_metadata",
                          own_only=True)) == {"来自记录节点": 1})
    check("own_only + field_name=workflow：被滤掉 → 空串",
          view(webp_path, format="json", field_name="workflow", own_only=True) == "")

    # 只存图的 SaveImageAndLatent（PNG）也应带上用户传入的 metadata
    sal = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]()
    r = sal.save(images=make_image(), format="png", common_prefix="vm_sal",
                 image_save_path="vm_sal", latent_save_path="vm_sal",
                 metadata='{"自定义": true}', prompt="p-own",
                 extra_pnginfo=EXTRA, field_schema=SCHEMA, **{"value_1": "SDXL"})
    own = json.loads(view(r["result"][2], format="json", own_only=True))
    check("SaveImageAndLatent(PNG)：own_only 含 record_any + custom_metadata，不含 workflow",
          set(own) == {"record_any", "custom_metadata"}
          and own["record_any"].get("prompt") == "p-own"
          and own["record_any"].get("模型") == "SDXL",
          f"got={sorted(own)}")

# ============ 4. 无本包数据 / EXIF 降级 ============
print("\n== 4. 无本包数据与 EXIF ==")
plain = os.path.join(OUT_DIR, "vm_plain.png")
core.tensor_to_pil(make_image()[0]).save(plain)
check("图片里没有本包数据 → own_only 输出 {}",
      json.loads(view(plain, format="json", own_only=True)) == {})
check("图片里没有本包数据 → text 给出明确提示",
      "没有本包添加的元数据" in view(plain, format="text", own_only=True))

exif_path = os.path.join(OUT_DIR, "vm_exif.png")
exif = Image.Exif()
exif[271] = "test-maker"          # Make
with Image.open(plain) as im:
    info_obj = core.build_png_info(prompt=PROMPT, extra_pnginfo=EXTRA,
                                   record_any={"模型": "SDXL"})
    im.save(exif_path, pnginfo=info_obj, exif=exif)
full = json.loads(view(exif_path, format="json"))
own = json.loads(view(exif_path, format="json", own_only=True))
check("带 EXIF 的 PNG：全量模式有 exif 段、own_only 无",
      bool(full.get("exif")) and set(own) == {"record_any"}, f"exif={bool(full.get('exif'))}")

# ============ 5. pick_own_metadata 单元规则 ============
print("\n== 5. pick_own_metadata 规则 ==")
check("键名大小写不敏感",
      set(core.pick_own_metadata({"Record_Any": '{"a": 1}', "PROMPT": {}})) == {"record_any"})
check("JSON 字符串被解析", core.pick_own_metadata({"record_any": '{"a": 1}'})["record_any"] == {"a": 1})
check("非 JSON 字符串原样保留",
      core.pick_own_metadata({"custom_metadata": "not json"})["custom_metadata"] == "not json")
check("dict 值原样保留",
      core.pick_own_metadata({"record_any": {"a": [1, 2]}})["record_any"] == {"a": [1, 2]})
check("空/None 输入 → {}", core.pick_own_metadata({}) == {} and core.pick_own_metadata(None) == {})
check("只认 OWN_METADATA_KEYS 里的键，其余（prompt/workflow/…）一律丢弃",
      core.pick_own_metadata({"prompt": 1, "workflow": 2, "client_id": 3, "xmp_raw": 4}) == {})
check("常量声明与实现一致",
      core.OWN_METADATA_KEYS == ("record_any", "custom_metadata"))
check("包级与 nodes 都能拿到（兼容面）",
      pkg.core.pick_own_metadata is nodes.pick_own_metadata)

# ============ 6. locale 对账 ============
print("\n== 6. locale 对账 ==")
with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    loc = json.load(f)
for reg in ("ViewImageMetadata", "ViewImageMetadata@tools"):
    got = ((loc.get(reg) or {}).get("inputs") or {}).get("own_only", {}).get("name")
    check(f"locales: {reg} 的 own_only 有中文名", got == "仅本包数据", f"got={got!r}")

# ============ 汇总 ============
print()
if failures:
    print(f"{len(failures)} 项失败：")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("ALL OK")
