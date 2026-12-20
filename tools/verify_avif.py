# 验证 AVIF 支持：编码（PyAV + SVT-AV1，与内置 SaveImageAdvanced 同路线）、EXIF 元数据载体、
# SaveImageAVIF / 统合与二采节点 avif 分支、查看与转工作流回读、清理工具读取。
#
# 覆盖 user 需求：在内置 AVIF 基础上，实现本模块图片保存节点的其他功能
#   ① SaveImageAVIF（对标 SaveImageWebP：动态参数 / metadata / prompt 拾取 / 命名）
#   ② SaveImageAndLatent / SaveImageAndLatentDual 的 format=avif
#   ③ ViewImageMetadata / ConvertImageToWorkflow 读取 .avif
#   ④ 清理工具（find_orphan_latents / delete_image_and_latent）读 AVIF 元数据
import atexit
import importlib.util
import json
import os
import shutil
import sys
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

import folder_paths  # noqa: E402

TMP_ROOT = tempfile.mkdtemp(prefix="cimt_avif_")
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

_orphan_spec = importlib.util.spec_from_file_location(
    "cimt_orphan", os.path.join(PKG_DIR, "tools", "find_orphan_latents.py"))
orphan = importlib.util.module_from_spec(_orphan_spec)
_orphan_spec.loader.exec_module(orphan)

failures = []
n_pass = 0


def check(name, cond, detail=""):
    global n_pass
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if cond:
        n_pass += 1
    else:
        failures.append(name)


def make_tensor(w=16, h=16, batch=1, channels=3, seed=None):
    if seed is not None:
        torch.manual_seed(seed)
    return torch.rand((batch, h, w, channels))


def make_pil(color=(120, 60, 200), size=(16, 16), mode="RGB"):
    return Image.new(mode, size, color)


def decode_ok(data, size=None):
    """字节（或路径）→ 可被 PIL 识别为 AVIF 且尺寸匹配。"""
    import io
    with Image.open(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data) as im:
        return im.format == "AVIF" and (size is None or im.size == size)


AVIF = pkg.NODE_CLASS_MAPPINGS["SaveImageAVIF"]
SAL = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]
DUAL = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatentDual"]
VIEW = pkg.NODE_CLASS_MAPPINGS["ViewImageMetadata"]
CONV = pkg.NODE_CLASS_MAPPINGS["ConvertImageToWorkflow"]

PROMPT = {"1": {"class_type": "KSampler", "inputs": {"seed": 7}}}
EXTRA = {"workflow": {"nodes": [], "links": []}, "client_id": "avif-client"}

# ============ 1. 注册与入参 ============
print("== 1. 注册与入参 ==")
display = pkg.NODE_DISPLAY_NAME_MAPPINGS.get("SaveImageAVIF")
check("SaveImageAVIF 已注册且显示名/分类正确",
      AVIF.CATEGORY == "image/save" and display == "保存 AVIF（有损·含元数据）",
      f"{AVIF.CATEGORY} / {display}")
alias = pkg.NODE_CLASS_MAPPINGS.get("SaveImageAVIF@tools")
check("SaveImageAVIF@tools 汇总别名存在、继承原类、分类 metadata_tools",
      alias is not None and issubclass(alias, AVIF) and alias.CATEGORY == "metadata_tools"
      and pkg.NODE_DISPLAY_NAME_MAPPINGS.get("SaveImageAVIF@tools") == display)
check("RETURN_TYPES=IMAGE / RETURN_NAMES=images / OUTPUT_NODE / FUNCTION",
      tuple(AVIF.RETURN_TYPES) == ("IMAGE",) and tuple(AVIF.RETURN_NAMES) == ("images",)
      and AVIF.OUTPUT_NODE is True and AVIF.FUNCTION == "save_images")
info = AVIF.INPUT_TYPES()
req, opt = list(info["required"]), list(info["optional"])
check("required 键序 images/filename_prefix/quality（同 SaveImageWebP）",
      req == ["images", "filename_prefix", "quality"], str(req))
check("quality 为 INT 0-100 默认 80",
      info["required"]["quality"][0] == "INT"
      and info["required"]["quality"][1]["default"] == 80
      and info["required"]["quality"][1]["min"] == 0
      and info["required"]["quality"][1]["max"] == 100)
check("optional = metadata + 动态参数（field_schema + value_1..12 连续尾巴）",
      opt == ["metadata", "field_schema"]
      + [f"value_{i}" for i in range(1, nodes.DYNAMIC_FIELD_SLOTS + 1)],
      f"head={opt[:2]} tail={opt[-1]}")
check("hidden 入参 prompt/extra_pnginfo（与其它保存节点一致）",
      info.get("hidden") == {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"})
with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    zh = json.load(f)
for reg in ("SaveImageAVIF", "SaveImageAVIF@tools"):
    entry = zh.get(reg, {})
    check(f"locales: {reg} 显示名与入参中文名齐全",
          entry.get("display_name") == "保存 AVIF（有损·含元数据）"
          and all(k in entry.get("inputs", {})
                  for k in ("images", "filename_prefix", "quality", "metadata")),
          str(entry.get("display_name")))

# ============ 2. 质量映射与编码 ============
print("\n== 2. 质量映射与编码 ==")
crf_cases = {100: 1, 80: 13, 50: 32, 0: 63, 150: 1, -5: 63, "80": 13, None: 13}
got_crf = {q: core.quality_to_crf(q) for q in crf_cases}
check("quality_to_crf: 0-100 线性映射到 CRF 1-63 并夹取", got_crf == crf_cases, str(got_crf))

rgb = make_pil((30, 120, 200), (32, 24))
raw = core.encode_avif(rgb, 80)
check("encode_avif: RGB → 可解码的 AVIF（尺寸一致）", decode_ok(raw, (32, 24)))
check("AVIF 主品牌为 avif（前端读取器按主品牌识别）",
      raw[4:8] == b"ftyp" and raw[8:12] == b"avif", str(raw[:12]))
tmp_dir = tempfile.mkdtemp(prefix="cimt_avif_enc_")
rgb_path = os.path.join(tmp_dir, "solid.avif")
with open(rgb_path, "wb") as f:
    f.write(raw)
with Image.open(rgb_path) as im:
    decoded = im.convert("RGB").getpixel((16, 12))
check("编码可逆性（纯色近似还原，AVIF 有损容差内）",
      all(abs(a - b) <= 30 for a, b in zip(decoded, (30, 120, 200))), str(decoded))

gray_bytes = core.encode_avif(make_pil(128, (16, 16), "L"), 80)
check("encode_avif: 灰度 L 通道可编码", decode_ok(gray_bytes, (16, 16)))
try:
    core.encode_avif(make_pil((1, 2, 3, 255), (8, 8), "RGBA"), 80)
    rgba_err = None
except Exception as exc:  # noqa: BLE001
    rgba_err = str(exc)
check("encode_avif: RGBA 抛出中文可读错误（SVTAV1 不支持透明通道）",
      rgba_err is not None and "AVIF" in rgba_err and "透明" in rgba_err, str(rgba_err))
torch.manual_seed(11)
noise_pil = Image.fromarray((torch.rand((48, 48, 3)) * 255).to(torch.uint8).numpy())
low_bytes = core.encode_avif(noise_pil, 5)
high_bytes = core.encode_avif(noise_pil, 95)
check("quality 越小文件越小（5 级明显小于 95 级）",
      len(low_bytes) < len(high_bytes), f"{len(low_bytes)} vs {len(high_bytes)}")
no_meta_path = os.path.join(tmp_dir, "nometa.avif")
with open(no_meta_path, "wb") as f:
    f.write(core.encode_avif(make_pil(), 80, None))
with Image.open(no_meta_path) as im:
    check("metadata=None 时不写任何 EXIF 项", len(dict(im.getexif())) == 0)

# ============ 3. EXIF 元数据载体 ============
print("\n== 3. EXIF 元数据载体 ==")
meta_path = os.path.join(tmp_dir, "meta.avif")
meta_in = {"prompt": PROMPT, "alpha": 1, "beta": "二", "gamma": [1, 2]}
with open(meta_path, "wb") as f:
    f.write(core.encode_avif(rgb, 80, meta_in))
with Image.open(meta_path) as im:
    tags = dict(im.getexif())
check("prompt 固定写 tag 0x0110，值为 `prompt:<JSON>`",
      tags.get(0x0110) == "prompt:" + json.dumps(PROMPT, default=str), str(tags.get(0x0110))[:50])
check("其余键从 0x010F 递减，值形如 `<键>:<JSON>`",
      tags.get(0x010F) == "alpha:1" and tags.get(0x010E) == 'beta:"\\u4e8c"'
      and tags.get(0x010D) == "gamma:[1, 2]"
      and set(tags) == {0x0110, 0x010F, 0x010E, 0x010D}, str({hex(k): v for k, v in tags.items()}))
parsed = core.gather_image_metadata(meta_path)
check("gather_image_metadata 回读：键小写化且 JSON 类型还原",
      parsed.get("prompt") == PROMPT and parsed.get("alpha") == 1
      and parsed.get("beta") == "二" and parsed.get("gamma") == [1, 2], str(parsed))

many_in = {"prompt": "P", **{f"k{i}": i for i in range(1, 7)}}
many_path = os.path.join(tmp_dir, "many.avif")
with open(many_path, "wb") as f:
    f.write(core.encode_avif(rgb, 80, many_in))
with Image.open(many_path) as im:
    many_tags = dict(im.getexif())
check("超过 5 个键：溢出成 metadata_extra 放在最后一格（0x010B）",
      str(many_tags.get(0x010B, "")).startswith("metadata_extra:")
      and len(many_tags) == 6, str(len(many_tags)))
many_parsed = core.gather_image_metadata(many_path)
check("metadata_extra 展开回原键（prompt + k1..k6 全部还原）",
      all(many_parsed.get(k) == v for k, v in many_in.items())
      and set(many_parsed) == set(many_in), str(many_parsed))

weird_in = {"中文键": "值", "my key": 1, "metadata_extra": {"用户": "值"}}
weird_path = os.path.join(tmp_dir, "weird.avif")
with open(weird_path, "wb") as f:
    f.write(core.encode_avif(rgb, 80, weird_in))
weird_parsed = core.gather_image_metadata(weird_path)
check("非安全键名进 metadata_extra 并可还原（键名小写化）",
      weird_parsed.get("中文键") == "值" and weird_parsed.get("my key") == 1,
      str(weird_parsed))
check("用户键名 metadata_extra 不被当成溢出包（原值完整往返）",
      weird_parsed.get("metadata_extra") == {"用户": "值"}, str(weird_parsed.get("metadata_extra")))

from PIL import ExifTags  # noqa: E402,F401
cam = Image.Exif()
cam[0x010F] = "Canon EOS R5"
cam[0x010E] = "Lens:EF 24-70"
cam[0x010D] = "2024:07:01 12:00:00"
check("相机 EXIF 普通字符串不会被误认成本包元数据",
      core.parse_avif_exif(cam) == {}, str(core.parse_avif_exif(cam)))
check("parse_avif_exif(None) 返回空字典", core.parse_avif_exif(None) == {})

# ============ 4. SaveImageAVIF 落盘 ============
print("\n== 4. SaveImageAVIF 落盘 ==")
sal_prompt = {
    "1": {"class_type": "RecordImageMetadata",
          "inputs": {"any_value": "上游值", "field_name": "上游",
                     "field_schema": "", "latent_path": ""}},
    "2": {"class_type": "SaveImageAVIF", "inputs": {}},
}
schema = json.dumps([{"name": "模型", "slot": 1}], ensure_ascii=False)
batch = make_tensor(16, 16, 2, seed=3)
res = AVIF().save_images(
    batch, filename_prefix="avb", quality=70, metadata='{"记录": 1}',
    prompt=sal_prompt, extra_pnginfo=EXTRA, field_schema=schema, value_1="SDXL",
)
ui_imgs = res["ui"]["images"]
check("batch=2 逐张保存为 avb_00001_.avif / avb_00002_.avif",
      [d["filename"] for d in ui_imgs] == ["avb_00001_.avif", "avb_00002_.avif"]
      and all(os.path.isfile(os.path.join(OUT_DIR, d["filename"])) for d in ui_imgs),
      str(ui_imgs))
check("ui.images 带相对 subfolder 与 type=output",
      all(d["subfolder"] == "" and d["type"] == "output" for d in ui_imgs))
check("result 原样透传输入 images（同一对象）", res["result"][0] is batch)
avb1 = os.path.join(OUT_DIR, "avb_00001_.avif")
with Image.open(avb1) as im:
    check("落盘文件可被 PIL 识别为 AVIF（16x16）",
          im.format == "AVIF" and im.size == (16, 16))
m1 = core.gather_image_metadata(avb1)
ra = m1.get("record_any")
check("SaveImageAVIF: prompt 经隐藏入参写入 EXIF（顶层 prompt 键）",
      m1.get("prompt") == sal_prompt, str(type(m1.get("prompt"))))
check("SaveImageAVIF: extra_pnginfo 各键写入（workflow / client_id）",
      m1.get("workflow") == EXTRA["workflow"] and m1.get("client_id") == "avif-client")
check("SaveImageAVIF: metadata 入参写入 custom_metadata",
      m1.get("custom_metadata") == '{"记录": 1}'
      and core.pick_own_metadata(m1).get("custom_metadata") == {"记录": 1},
      str(m1.get("custom_metadata")))
check("SaveImageAVIF: 上游记录节点从 prompt 拾取 + 本节点动态参数合并",
      isinstance(ra, dict) and ra.get("上游") == "上游值" and ra.get("模型") == "SDXL",
      str(ra))

# %batch_num% 前缀：文件名按批序号展开，不残留占位符
res = AVIF().save_images(make_tensor(16, 16, 2, seed=4), filename_prefix="avm_%batch_num%")
check("%batch_num% 前缀逐张展开（文件名不含占位符）",
      len(res["ui"]["images"]) == 2
      and all("%batch_num%" not in d["filename"] for d in res["ui"]["images"]),
      str([d["filename"] for d in res["ui"]["images"]]))

# --disable-metadata（等价于命令行 --disable-metadata 的全局开关）
save_avif_mod = sys.modules["cimt.nodes.save_avif"]
orig_disabled = save_avif_mod.metadata_disabled
try:
    save_avif_mod.metadata_disabled = lambda: True
    res = AVIF().save_images(make_tensor(16, 16, 1, seed=5), filename_prefix="avoff",
                             quality=80, metadata='{"不写": 1}', prompt=PROMPT,
                             extra_pnginfo=EXTRA)
    avoff = os.path.join(OUT_DIR, res["ui"]["images"][0]["filename"])
    with Image.open(avoff) as im:
        off_tags = dict(im.getexif())
    check("disable-metadata: AVIF 照常保存但不写任何 EXIF 项",
          os.path.isfile(avoff) and off_tags == {}, str(off_tags))
finally:
    save_avif_mod.metadata_disabled = orig_disabled

try:
    AVIF().save_images(make_tensor(8, 8, 1, channels=4), filename_prefix="avrgba")
    rgba_node_err = None
except Exception as exc:  # noqa: BLE001
    rgba_node_err = str(exc)
check("SaveImageAVIF: RGBA 输入给出可读中文报错（不产出坏文件）",
      rgba_node_err is not None and "AVIF" in rgba_node_err, str(rgba_node_err))
check("SaveImageAVIF: 4 通道报错前未留下文件",
      not any(f.startswith("avrgba") for f in os.listdir(OUT_DIR)))

# ============ 5. 统合节点 / 二采节点 avif 分支 ============
print("\n== 5. 统合与二采节点 avif 分支 ==")
check("SaveImageAndLatent 的 format 选项含 avif",
      SAL.INPUT_TYPES()["required"]["format"][0] == ["png", "webp", "avif"])
latent = {"samples": torch.zeros(1, 4, 2, 2)}
r = SAL().save(images=make_tensor(16, 16, 1, seed=6), samples=latent,
               image_save_path="avsal_img", latent_save_path="avsal_lat",
               common_prefix="avsal", format="avif", quality=70,
               prompt="正向词", negative_prompt="负向词", metadata='{"记录": 1}',
               field_schema=schema, value_1="SDXL", suffix="试")
img_full, lat_full = r["result"][2], r["result"][1]
check("统合节点(avif): 图与 latent 同号同后缀（avsal_00001_试）",
      os.path.basename(img_full) == "avsal_00001_试.avif"
      and os.path.basename(lat_full) == "avsal_00001_试.latent", f"{img_full} / {lat_full}")
check("统合节点(avif): ui.images / ui.latents 带相对 output 的 subfolder",
      r["ui"]["images"][0]["subfolder"] == "avsal_img"
      and r["ui"]["latents"][0]["subfolder"] == "avsal_lat",
      str(r["ui"]))
with Image.open(img_full) as im:
    check("统合节点(avif): 落盘文件确实是 AVIF", im.format == "AVIF")
m_sal = core.gather_image_metadata(img_full)
ra_sal = m_sal.get("record_any")
check("统合节点(avif): record_any 含动态参数 / latent_path / prompt / negative_prompt",
      isinstance(ra_sal, dict) and ra_sal.get("模型") == "SDXL"
      and ra_sal.get("latent_path") == lat_full
      and ra_sal.get("prompt") == "正向词" and ra_sal.get("negative_prompt") == "负向词",
      str(ra_sal))
check("统合节点(avif): metadata 入参写 custom_metadata（pick_own_metadata 解析）",
      core.pick_own_metadata(m_sal).get("custom_metadata") == {"记录": 1},
      str(core.pick_own_metadata(m_sal)))

save_mod = sys.modules["cimt.nodes.save"]
orig_save_disabled = save_mod.metadata_disabled
try:
    save_mod.metadata_disabled = lambda: True
    r = SAL().save(images=make_tensor(16, 16, 1, seed=7), samples=latent,
                   image_save_path="avoff_sal_img", latent_save_path="avoff_sal_lat",
                   common_prefix="avoff_sal", format="avif", prompt="p")
    with Image.open(r["result"][2]) as im:
        sal_off_tags = dict(im.getexif())
    check("统合节点(avif) + disable-metadata: 不写 EXIF、图与 latent 仍落盘",
          sal_off_tags == {} and os.path.isfile(r["result"][1]), str(sal_off_tags))
finally:
    save_mod.metadata_disabled = orig_save_disabled

# 二采节点：两采不同数据 → 两份都带 一采/二采 后缀，各写自己的 latent_path
r = DUAL().save(images_pass1=make_tensor(16, 16, 1, seed=8),
                samples_pass1={"samples": torch.zeros(1, 4, 2, 2)},
                images_pass2=make_tensor(16, 16, 1, seed=9),
                samples_pass2={"samples": torch.ones(1, 4, 2, 2)},
                image_save_path="avdual_img", latent_save_path="avdual_lat",
                common_prefix="avdual", format="avif", quality=65,
                prompt="一采词", prompt_pass2="二采词")
dual_img_dir = os.path.join(OUT_DIR, "avdual_img")
dual_lat_dir = os.path.join(OUT_DIR, "avdual_lat")
check("二采节点(avif): 两份图片 _一采.avif / _二采.avif 与两份 latent",
      sorted(os.listdir(dual_img_dir)) == ["avdual_00001_一采.avif", "avdual_00001_二采.avif"]
      and sorted(os.listdir(dual_lat_dir)) == ["avdual_00001_一采.latent",
                                               "avdual_00001_二采.latent"],
      f"{sorted(os.listdir(dual_img_dir))} / {sorted(os.listdir(dual_lat_dir))}")
p1_path = os.path.join(dual_img_dir, "avdual_00001_一采.avif")
p2_path = os.path.join(dual_img_dir, "avdual_00001_二采.avif")
ra1 = core.gather_image_metadata(p1_path).get("record_any") or {}
ra2 = core.gather_image_metadata(p2_path).get("record_any") or {}
check("二采节点(avif): 一采图 latent_path 指向一采 latent、提示词为一采词",
      ra1.get("latent_path") == os.path.join(dual_lat_dir, "avdual_00001_一采.latent")
      and ra1.get("prompt") == "一采词", str(ra1))
check("二采节点(avif): 二采图 latent_path 指向二采 latent、提示词为二采词",
      ra2.get("latent_path") == os.path.join(dual_lat_dir, "avdual_00001_二采.latent")
      and ra2.get("prompt") == "二采词", str(ra2))

# 两组输入完全相同（关闭二采后透传）→ 只存一份、不加后缀
same = make_tensor(16, 16, 1, seed=10)
same_latent = {"samples": torch.zeros(1, 4, 2, 2)}
r = DUAL().save(images_pass1=same, samples_pass1=same_latent,
                images_pass2=same, samples_pass2=same_latent,
                image_save_path="avsingle_img", latent_save_path="avsingle_lat",
                common_prefix="avsingle", format="avif")
check("二采节点(avif): 两组输入相同只存一份且不加后缀",
      sorted(os.listdir(os.path.join(OUT_DIR, "avsingle_img"))) == ["avsingle_00001_.avif"]
      and sorted(os.listdir(os.path.join(OUT_DIR, "avsingle_lat"))) == ["avsingle_00001_.latent"]
      and r["result"][4] == r["result"][5]
      and len(r["ui"]["images"]) == 1, str(r["ui"]["images"]))

# ============ 6. 查看节点 / 转工作流回读 AVIF ============
print("\n== 6. 查看与转工作流回读 ==")
view_full = json.loads(VIEW().get_metadata(image=avb1, format="json")[0])
check("ViewImageMetadata(avif): info 展开 prompt / workflow / record_any / custom_metadata",
      view_full["info"].get("prompt") == sal_prompt
      and view_full["info"].get("record_any") == {"上游": "上游值", "模型": "SDXL"}
      and view_full["info"].get("workflow") == EXTRA["workflow"], str(sorted(view_full["info"])))
check("ViewImageMetadata(avif): exif 段保留原始标签值、info 不再重复输出裸 exif 字节",
      "Model" in view_full.get("exif", {})
      and str(view_full["exif"]["Model"]).startswith("prompt:")
      and "exif" not in view_full["info"], str(sorted(view_full["exif"])))
own = json.loads(VIEW().get_metadata(image=avb1, format="json", own_only=True)[0])
check("ViewImageMetadata(avif, own_only): 只留 record_any + custom_metadata",
      set(own) == {"record_any", "custom_metadata"}
      and own.get("record_any") == {"上游": "上游值", "模型": "SDXL"}, str(own))
check("ViewImageMetadata(avif, own_only) 过滤掉 prompt/workflow",
      "prompt" not in own and "workflow" not in own)
own_field = VIEW().get_metadata(image=avb1, field_name="record_any", own_only=True)[0]
check("ViewImageMetadata(avif, own_only + field_name=record_any)",
      json.loads(own_field) == {"上游": "上游值", "模型": "SDXL"}, own_field)
check("ViewImageMetadata(avif, own_only + field_name=prompt) 被滤掉 → 空串",
      VIEW().get_metadata(image=avb1, field_name="prompt", own_only=True)[0] == "")
own_text = VIEW().get_metadata(image=avb1, format="text", own_only=True)[0]
check("ViewImageMetadata(avif, text, own_only): 只列本包数据",
      "[本包添加的元数据]" in own_text and "record_any" in own_text
      and "workflow" not in own_text and "prompt" not in own_text, own_text[:80])
full_prompt = VIEW().get_metadata(image=avb1, field_name="prompt")[0]
check("ViewImageMetadata(avif, field_name=prompt) 全量模式返回 prompt JSON",
      json.loads(full_prompt) == sal_prompt, full_prompt[:80])

with open(os.path.join(PKG_DIR, "nodes", "view.py"), encoding="utf-8") as f:
    view_src = f.read()
check("ConvertImageToWorkflow 下拉扩展名白名单含 avif",
      'extensions=("png", "webp", "avif")' in view_src)

input_dir = tempfile.mkdtemp(prefix="cimt_avif_in_")
for name in ("a.avif", "b.png", "c.webp", "d.txt"):
    with open(os.path.join(input_dir, name), "wb") as f:
        f.write(b"x")
orig_input_dir = folder_paths.get_input_directory
try:
    folder_paths.get_input_directory = lambda: input_dir
    files = core.list_input_files(["image"], extensions=("png", "webp", "avif"))
finally:
    folder_paths.get_input_directory = orig_input_dir
check("list_input_files: avif 被识别为 image 并按白名单保留",
      files == ["a.avif", "b.png", "c.webp"], str(files))

r = CONV().convert(image=avb1, filename_prefix="avwf")
wf_saved = os.path.join(OUT_DIR, "avwf_00001_.json")
check("ConvertImageToWorkflow(avif): 提取 workflow 写出 .json",
      r["result"][0] is not None and json.loads(r["result"][0]) == EXTRA["workflow"]
      and os.path.isfile(wf_saved)
      and json.load(open(wf_saved, encoding="utf-8")) == EXTRA["workflow"],
      str(r["ui"]))
check("ConvertImageToWorkflow(avif): prompt 输出为 prompt JSON",
      json.loads(r["result"][1]) == sal_prompt)

# 只有 prompt（无 workflow）的 AVIF：工作流退化为 prompt JSON
res = AVIF().save_images(make_tensor(16, 16, 1, seed=12), filename_prefix="avp", prompt=PROMPT)
avp_path = os.path.join(OUT_DIR, res["ui"]["images"][0]["filename"])
r = CONV().convert(image=avp_path, filename_prefix="avpwf")
check("ConvertImageToWorkflow(avif 仅 prompt): 退回 prompt JSON 并保存",
      json.loads(r["result"][0]) == PROMPT and os.path.isfile(os.path.join(OUT_DIR, "avpwf_00001_.json")))

# ============ 7. 清理工具读 AVIF 元数据 ============
print("\n== 7. 清理工具读取 ==")
check("find_orphan_latents 默认图片扩展名含 avif",
      "avif" in orphan.DEFAULT_IMAGE_EXTS)

scan_root = tempfile.mkdtemp(prefix="cimt_avif_scan_")
scan_img = os.path.join(scan_root, "img")
scan_lat = os.path.join(scan_root, "lat")
r = SAL().save(images=make_tensor(16, 16, 1, seed=13),
               samples={"samples": torch.zeros(1, 4, 2, 2)},
               image_save_path=scan_img, latent_save_path=scan_lat,
               common_prefix="scan", format="avif", prompt="p")
scan_avif = os.path.join(scan_img, "scan_00001_.avif")
scan_lat_file = os.path.join(scan_lat, "scan_00001_.latent")
for name in ("scan_00002_.latent", "other_00001_.latent"):
    open(os.path.join(scan_lat, name), "wb").write(b"orphan")
check("cleanup: _read_record_any / _read_latent_path 读出 AVIF 的 latent_path",
      orphan._read_latent_path(scan_avif) == scan_lat_file
      and orphan._read_record_any(scan_avif) == {"latent_path": scan_lat_file, "prompt": "p"},
      str(orphan._read_record_any(scan_avif)))
scan_res = orphan.scan(scan_img, scan_lat, {"avif"}, {"latent"},
                       recursive=True, match="relpath", use_metadata=True)
check("cleanup: scan 把元数据指向的 latent 视为有图、未引用 latent 判为孤儿",
      scan_res["image_count"] == 1 and scan_res["meta_image_count"] == 1
      and scan_res["orphan_count"] == 2
      and sorted(o["rel"] for o in scan_res["orphans"])
      == ["other_00001_.latent", "scan_00002_.latent"],
      str([o["rel"] for o in scan_res["orphans"]]))

# 顶层键很多（record_any 被挤进 metadata_extra）时仍能读到 record_any.latent_path
ov_meta = {"prompt": PROMPT, "a": 1, "b": 2, "c": 3, "d": 4, "e": 5,
           "record_any": {"latent_path": "D:/fake/ov_00001_.latent"}}
ov_path = os.path.join(tmp_dir, "overflow.avif")
with open(ov_path, "wb") as f:
    f.write(core.encode_avif(rgb, 70, ov_meta))
with Image.open(ov_path) as im:
    ov_tags = dict(im.getexif())
check("溢出包场景: record_any 落入 metadata_extra 标签",
      str(ov_tags.get(0x010B, "")).startswith("metadata_extra:")
      and "record_any" in ov_tags[0x010B])
check("溢出包场景: _read_latent_path 仍能读出 record_any.latent_path",
      orphan._read_latent_path(ov_path) == "D:/fake/ov_00001_.latent"
      and core.gather_image_metadata(ov_path).get("record_any")
      == {"latent_path": "D:/fake/ov_00001_.latent"})

# ============ 收尾 ============
print()
total = n_pass + len(failures)
print(f"合计 {total} 项断言：PASS {n_pass} / FAIL {len(failures)}")
if failures:
    print(f"共 {len(failures)} 项失败:")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("ALL OK")
