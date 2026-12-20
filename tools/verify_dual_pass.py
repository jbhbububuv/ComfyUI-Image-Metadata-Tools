# 验证二采保存节点 SaveImageAndLatentDual：入参结构、一采/二采文件名后缀、同序号、
# 各组 latent 归属、可选输入、batch 配对、序号连续、WebP 落盘、@tools 别名、locales。
import importlib.util
import json
import os
import shutil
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

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

import torch  # noqa: E402
from PIL import Image  # noqa: E402

nodes = sys.modules["cimt.nodes"]

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


TMP_ROOT = tempfile.mkdtemp(prefix="cimt_dual_")
cwebp = os.path.join(nodes.webp_config.BIN_DIR, "cwebp.exe")


def make_fixture():
    """独立夹具：图片目录已有 A_00003_.png，latent 目录已有 A_00005_.latent → 下一个序号 6。"""
    root = tempfile.mkdtemp(prefix="cimt_dual_case_", dir=TMP_ROOT)
    img_dir = os.path.join(root, "img")
    lat_dir = os.path.join(root, "lat")
    os.makedirs(img_dir)
    os.makedirs(lat_dir)
    with open(os.path.join(img_dir, "A_00003_.png"), "wb") as f:
        f.write(b"png")
    with open(os.path.join(lat_dir, "A_00005_.latent"), "wb") as f:
        f.write(b"lat")
    return img_dir, lat_dir


def listdir(d):
    return sorted(os.listdir(d))


def make_image(batch=1):
    # IMAGE 张量约定 (B,H,W,C)
    return torch.rand((batch, 8, 8, 3))


SAMPLES = {"samples": torch.zeros(1, 4, 8, 8)}
# 两采「不同的 latent」：两份内容不同才不会触发「相同输入只存一份」的合并逻辑
SAMPLES2 = {"samples": torch.ones(1, 4, 8, 8)}
DUAL = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatentDual"]

# ============ 1. 入参结构 ============
print("== 1. 入参结构 ==")
info = DUAL.INPUT_TYPES()
required = list(info["required"])
optional = list(info["optional"])
check("required 与单采节点一致（目录/前缀/格式/质量）",
      required == ["image_save_path", "latent_save_path", "common_prefix", "format", "quality"],
      str(required))
check("旧的单数入参 images / samples 已不存在于二采节点",
      "images" not in optional and "samples" not in optional)
check("新增四个数据入参且顺序为一采图/一采latent/二采图/二采latent",
      optional[:4] == ["images_pass1", "samples_pass1", "images_pass2", "samples_pass2"],
      str(optional[:4]))
check("一采两组入参仍是 IMAGE / LATENT（严格类型）",
      info["optional"]["images_pass1"][0] == "IMAGE"
      and info["optional"]["samples_pass1"][0] == "LATENT",
      f"{info['optional']['images_pass1'][0]!r} / {info['optional']['samples_pass1'][0]!r}")
check("二采两组入参类型放宽为任意 *（旁路透传防护）",
      info["optional"]["images_pass2"][0] == "*"
      and info["optional"]["samples_pass2"][0] == "*",
      f"{info['optional']['images_pass2'][0]!r} / {info['optional']['samples_pass2'][0]!r}")
check("prompt / metadata / 动态参数顺序不变，prompt_pass2 / suffix / negative_prompt 依次追加在末尾",
      optional[4:] == ["prompt", "metadata", "field_schema"]
      + [f"value_{i}" for i in range(1, 13)] + ["prompt_pass2", "suffix", "negative_prompt"],
      str(optional[4:]))
check("negative_prompt 是最后一个入参且默认空串（不移动 prompt_pass2 / suffix 位置）",
      optional[-1] == "negative_prompt" and info["optional"]["negative_prompt"][0] == "STRING"
      and info["optional"]["negative_prompt"][1].get("default") == "")
check("suffix 仍是可选 STRING（默认空串；排位不变，在 negative_prompt 之前）",
      info["optional"]["suffix"][0] == "STRING"
      and info["optional"]["suffix"][1].get("default") == "")
check("prompt_pass2 是可选 STRING（默认空 = 沿用一采提示词）",
      info["optional"]["prompt_pass2"][0] == "STRING"
      and info["optional"]["prompt_pass2"][1].get("default") == "")
check("隐藏输入键仍是 api_prompt / extra_pnginfo",
      info["hidden"].get("api_prompt") == "PROMPT"
      and info["hidden"].get("extra_pnginfo") == "EXTRA_PNGINFO")
check("RETURN 7 项且命名成对",
      list(DUAL.RETURN_NAMES) == ["images_pass1", "images_pass2",
                                 "latent_path_pass1", "latent_path_pass2",
                                 "image_path_pass1", "image_path_pass2", "prompt"],
      str(DUAL.RETURN_NAMES))
check("RETURN_TYPES 与 RETURN_NAMES 一一对应",
      len(DUAL.RETURN_TYPES) == len(DUAL.RETURN_NAMES) == 7)
check("复用单采节点类（继承）", issubclass(DUAL, pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]))
check("二采节点原分类仍是 image/save", DUAL.CATEGORY == "image/save")
check("二采节点未重复实现写入方法",
      not any(n in "".join(open(os.path.join(PKG_DIR, "nodes", "save_dual.py"),
                                encoding="utf-8").readlines())
              for n in ("def _save_images", "def _save_latent")))

# ============ 2. 两采齐存：同序号 + 文件名后缀 ============
print("\n== 2. 两采齐存 ==")
img_dir, lat_dir = make_fixture()
img1, img2 = make_image(), make_image()
r = DUAL().save(images_pass1=img1, samples_pass1=SAMPLES,
                images_pass2=img2, samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="p-dual")
res = r["result"]
check("图片目录恰好写出 A_00006_一采.png / A_00006_二采.png",
      listdir(img_dir) == ["A_00003_.png", "A_00006_一采.png", "A_00006_二采.png"],
      str(listdir(img_dir)))
check("latent 目录恰好写出 A_00006_一采.latent / A_00006_二采.latent",
      listdir(lat_dir) == ["A_00005_.latent", "A_00006_一采.latent", "A_00006_二采.latent"],
      str(listdir(lat_dir)))
check("两组图片同一序号（一采/二采只在后缀上不同）",
      os.path.isfile(os.path.join(img_dir, "A_00006_一采.png"))
      and os.path.isfile(os.path.join(img_dir, "A_00006_二采.png")))
check("返回 images_pass1 / images_pass2 原样透传", res[0] is img1 and res[1] is img2)
check("返回 latent 路径分别对应一采/二采",
      res[2] == os.path.join(lat_dir, "A_00006_一采.latent")
      and res[3] == os.path.join(lat_dir, "A_00006_二采.latent"),
      f"{res[2]} / {res[3]}")
check("返回图片路径分别对应一采/二采",
      res[4] == os.path.join(img_dir, "A_00006_一采.png")
      and res[5] == os.path.join(img_dir, "A_00006_二采.png"))
check("返回 prompt 透传", res[6] == "p-dual")
check("ui.images 两项、ui.latents 两项",
      len(r["ui"]["images"]) == 2 and len(r["ui"]["latents"]) == 2,
      f"{r['ui']}")

# 各组元数据的 latent_path 只指向自己那一采
with Image.open(os.path.join(img_dir, "A_00006_一采.png")) as im:
    ra1 = json.loads(im.text["record_any"])
with Image.open(os.path.join(img_dir, "A_00006_二采.png")) as im:
    ra2 = json.loads(im.text["record_any"])
check("一采图 record_any.latent_path 指向一采 latent",
      ra1.get("latent_path") == res[2], f"got={ra1.get('latent_path')}")
check("二采图 record_any.latent_path 指向二采 latent",
      ra2.get("latent_path") == res[3], f"got={ra2.get('latent_path')}")
check("两图都写入 prompt", ra1.get("prompt") == "p-dual" and ra2.get("prompt") == "p-dual")

# ============ 3. 序号连续（后缀文件名能被取号识别）============
print("\n== 3. 序号连续性 ==")
r2 = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                 images_pass2=make_image(), samples_pass2=SAMPLES2,
                 image_save_path=img_dir, latent_save_path=lat_dir,
                 common_prefix="A", format="png")
check("紧接着再存一次 → 自动进位到 _00007_（后缀文件名被 max_index 识别）",
      os.path.isfile(os.path.join(img_dir, "A_00007_一采.png"))
      and os.path.isfile(os.path.join(img_dir, "A_00007_二采.png"))
      and os.path.isfile(os.path.join(lat_dir, "A_00007_一采.latent"))
      and os.path.isfile(os.path.join(lat_dir, "A_00007_二采.latent")),
      f"{listdir(img_dir)} / {listdir(lat_dir)}")

# ============ 4. 可选输入：只传其中一采 / 都不传 ============
print("\n== 4. 可选输入 ==")
img_dir, lat_dir = make_fixture()
res = DUAL().save(images_pass2=make_image(), samples_pass2=SAMPLES,
                  image_save_path=img_dir, latent_save_path=lat_dir,
                  common_prefix="A", format="png")["result"]
check("只传二采：只写一份、不加后缀（与普通保存节点一致）",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("只传二采：一采输出全为空",
      res[0] is None and res[2] == "" and res[4] == "",
      f"{res[0]!r} {res[2]!r} {res[4]!r}")
check("只传二采：二采输出正常", res[1] is not None and res[3] != "" and res[5] != "")

img_dir, lat_dir = make_fixture()
res = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                  image_save_path=img_dir, latent_save_path=lat_dir,
                  common_prefix="A", format="png")["result"]
check("只传一采：只写一份、不加后缀（与普通保存节点一致）",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("只传一采：二采输出全为空",
      res[1] is None and res[3] == "" and res[5] == "")

img_dir, lat_dir = make_fixture()
r = DUAL().save(image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="px")
res = r["result"]
check("都不传：不写任何文件（序号也不消耗）",
      listdir(img_dir) == ["A_00003_.png"] and listdir(lat_dir) == ["A_00005_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("都不传：ui 全空、prompt 仍透传",
      r["ui"]["images"] == [] and r["ui"]["latents"] == [] and res[6] == "px")

# ============ 5. batch 配对：第 N 张一采与第 N 张二采同号 ============
print("\n== 5. batch 配对 ==")
img_dir, lat_dir = make_fixture()
DUAL().save(images_pass1=make_image(2), images_pass2=make_image(2),
            samples_pass1=SAMPLES, samples_pass2=SAMPLES2,
            image_save_path=img_dir, latent_save_path=lat_dir,
            common_prefix="A", format="png")
check("batch=2：一采/二采各自 6、7 号成对出现",
      {"A_00006_一采.png", "A_00007_一采.png",
       "A_00006_二采.png", "A_00007_二采.png"} <= set(listdir(img_dir)),
      str(listdir(img_dir)))
check("batch=2：latent 仍只有每采一个文件（对应首个序号）",
      listdir(lat_dir) == ["A_00005_.latent", "A_00006_一采.latent", "A_00006_二采.latent"],
      str(listdir(lat_dir)))

# ============ 6. 空元数据：只存图、无 latent/prompt 时不写 record_any 键 ============
print("\n== 6. 空元数据 ==")
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), images_pass2=make_image(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
with Image.open(r["result"][4]) as im:
    has_ra = "record_any" in im.text
check("无 latent / prompt / 动态参数时不写空 record_any 键", not has_ra,
      f"text keys={list(im.text)}")

# ============ 7. 动态参数 + prompt 拾取 ============
print("\n== 7. 动态参数与 prompt 拾取 ==")
img_dir, lat_dir = make_fixture()
upstream = {"1": {"class_type": "RecordImageMetadata",
                  "inputs": {"any_value": "上游值", "field_name": "上游字段"}},
            "2": {"class_type": "SaveImageAndLatentDual", "inputs": {}}}
r = DUAL().save(images_pass1=make_image(), images_pass2=make_image(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png",
                api_prompt=upstream,
                field_schema=json.dumps([{"name": "模型", "slot": 1}], ensure_ascii=False),
                **{"value_1": "SDXL"})
for path, label in ((r["result"][4], "一采图"), (r["result"][5], "二采图")):
    with Image.open(path) as im:
        ra = json.loads(im.text["record_any"])
    check(f"{label}：上游记录节点字段 + 本节点动态参数都在",
          ra.get("上游字段") == "上游值" and ra.get("模型") == "SDXL", f"got={ra}")

# ============ 8. WebP 落盘（cwebp 可用时）============
print("\n== 8. WebP（format=webp）==")
if os.path.isfile(cwebp):
    img_dir, lat_dir = make_fixture()
    r = DUAL().save(images_pass1=make_image(), images_pass2=make_image(),
                    samples_pass1=SAMPLES, samples_pass2=SAMPLES2,
                    image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="A", format="webp", quality=80, prompt="p-webp")
    check("webp：文件名仍是 _一采.webp / _二采.webp",
          os.path.isfile(os.path.join(img_dir, "A_00006_一采.webp"))
          and os.path.isfile(os.path.join(img_dir, "A_00006_二采.webp")),
          str(listdir(img_dir)))
    m1 = nodes._gather_image_metadata(os.path.join(img_dir, "A_00006_一采.webp"))
    m2 = nodes._gather_image_metadata(os.path.join(img_dir, "A_00006_二采.webp"))
    check("webp：XMP 里 latent_path 依然按采区分",
          (m1.get("record_any") or {}).get("latent_path") == r["result"][2]
          and (m2.get("record_any") or {}).get("latent_path") == r["result"][3],
          f"{m1.get('record_any')} / {m2.get('record_any')}")
else:
    print("[SKIP] 未找到 cwebp.exe，跳过 WebP 落盘校验")

# ============ 9. @tools 汇总分类别名 ============
print("\n== 9. @tools 别名 ==")
alias = pkg.NODE_CLASS_MAPPINGS.get("SaveImageAndLatentDual@tools")
check("SaveImageAndLatentDual@tools 已注册", alias is not None)
check("@tools 别名 CATEGORY=metadata_tools",
      getattr(alias, "CATEGORY", None) == "metadata_tools", f"{getattr(alias, 'CATEGORY', None)}")
check("@tools 别名显示名与原名一致",
      pkg.NODE_DISPLAY_NAME_MAPPINGS.get("SaveImageAndLatentDual@tools")
      == pkg.NODE_DISPLAY_NAME_MAPPINGS.get("SaveImageAndLatentDual"))
check("@tools 别名入参与原名一致",
      list(alias.INPUT_TYPES()["optional"]) == optional)
img_dir, lat_dir = make_fixture()
alias().save(images_pass1=make_image(), images_pass2=make_image(),
             image_save_path=img_dir, latent_save_path=lat_dir,
             common_prefix="A", format="png")
check("@tools 别名保存同样带后缀",
      os.path.isfile(os.path.join(img_dir, "A_00006_一采.png"))
      and os.path.isfile(os.path.join(img_dir, "A_00006_二采.png")))

# ============ 10. locales ============
print("\n== 10. 本地化 ==")
with open(os.path.join(PKG_DIR, "locales", "zh", "nodeDefs.json"), encoding="utf-8") as f:
    zh = json.load(f)
for name in ("SaveImageAndLatentDual", "SaveImageAndLatentDual@tools"):
    entry = zh.get(name) or {}
    inputs_zh = entry.get("inputs") or {}
    check(f"locales: {name} 有条目", bool(entry))
    check(f"locales: {name} 不含过时的 images / samples 键",
          "images" not in inputs_zh and "samples" not in inputs_zh,
          str([k for k in inputs_zh if k in ("images", "samples")]))
    check(f"locales: {name} 四个数据入参都有中文名",
          all(k in inputs_zh for k in ("images_pass1", "samples_pass1",
                                       "images_pass2", "samples_pass2")),
          str(sorted(inputs_zh)[:6]))
    check(f"locales: {name} 一采/二采译名带前缀",
          inputs_zh.get("images_pass1", {}).get("name") == "一采 图像"
          and inputs_zh.get("images_pass2", {}).get("name") == "二采 图像"
          and inputs_zh.get("samples_pass1", {}).get("name") == "一采 Latent"
          and inputs_zh.get("samples_pass2", {}).get("name") == "二采 Latent")
    outputs = entry.get("outputs") or {}
    check(f"locales: {name} 7 个输出都有中文名",
          sorted(outputs) == [str(i) for i in range(7)], str(sorted(outputs)))
check("locales: 两个条目都有 suffix 中文名",
      all((zh.get(n) or {}).get("inputs", {}).get("suffix", {}).get("name") == "文件名后缀"
          for n in ("SaveImageAndLatentDual", "SaveImageAndLatentDual@tools")),
      str(zh.get("SaveImageAndLatentDual", {}).get("inputs", {}).get("suffix")))
check("locales: 两个条目都有 negative_prompt 中文名（负面提示词）",
      all((zh.get(n) or {}).get("inputs", {}).get("negative_prompt", {}).get("name") == "负面提示词"
          for n in ("SaveImageAndLatentDual", "SaveImageAndLatentDual@tools")),
      str(zh.get("SaveImageAndLatentDual", {}).get("inputs", {}).get("negative_prompt")))
check("locales: 两个条目的译名完全一致（原名 / @tools）",
      zh.get("SaveImageAndLatentDual") == zh.get("SaveImageAndLatentDual@tools"))
check("locales: 两采提示词有区分（一采提示词 / 二采提示词）",
      zh["SaveImageAndLatentDual"]["inputs"]["prompt"]["name"] == "一采提示词"
      and zh["SaveImageAndLatentDual"]["inputs"]["prompt_pass2"]["name"] == "二采提示词")

# ============ 11. 两组输入完全相同 → 只存一份、不加后缀 ============
print("\n== 11. 相同输入只存一份（关闭二采后一采透传）==")
img = make_image()

# 11.1 同一个对象透传（关闭二采后最典型的形态）
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=img, samples_pass1=SAMPLES,
                images_pass2=img, samples_pass2=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="p-same")
res = r["result"]
check("同一对象：图片只写 A_00006_.png（无后缀，与普通保存节点一致）",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"], str(listdir(img_dir)))
check("同一对象：latent 只写 A_00006_.latent（无后缀）",
      listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"], str(listdir(lat_dir)))
check("同一对象：两采图片路径输出指向同一个文件",
      res[4] == res[5] == os.path.join(img_dir, "A_00006_.png"), f"{res[4]} / {res[5]}")
check("同一对象：两采 latent 路径输出指向同一个文件",
      res[2] == res[3] == os.path.join(lat_dir, "A_00006_.latent"), f"{res[2]} / {res[3]}")
check("同一对象：ui.images / ui.latents 各只一项",
      len(r["ui"]["images"]) == 1 and len(r["ui"]["latents"]) == 1, str(r["ui"]))
with Image.open(res[4]) as im:
    ra = json.loads(im.text["record_any"])
check("同一对象：唯一图片的 latent_path 指向唯一 latent",
      ra.get("latent_path") == os.path.join(lat_dir, "A_00006_.latent"), f"got={ra.get('latent_path')}")

# 11.2 内容相同但对象不同（clone）→ 仍算相同
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=img, samples_pass1=SAMPLES,
                images_pass2=img.clone(),
                samples_pass2={"samples": SAMPLES["samples"].clone()},
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
check("clone（值相同、对象不同）：仍只存一份无后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")

# 11.3 图相同、latent 不同 → 图一份无后缀，latent 两份带后缀（按组独立判定）
img_dir, lat_dir = make_fixture()
other_samples = {"samples": torch.ones(1, 4, 8, 8)}
r = DUAL().save(images_pass1=img, samples_pass1=SAMPLES,
                images_pass2=img, samples_pass2=other_samples,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("图同 / latent 不同：图只一份无后缀、latent 仍两份带后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_一采.latent", "A_00006_二采.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
with Image.open(res[4]) as im:
    ra = json.loads(im.text["record_any"])
check("图同 / latent 不同：唯一图片的 latent_path 指向一采 latent",
      ra.get("latent_path") == res[2], f"got={ra.get('latent_path')} 期望={res[2]}")
check("图同 / latent 不同：两采 latent 路径不同、输出仍各自可见",
      res[2] != res[3] and os.path.isfile(res[2]) and os.path.isfile(res[3]))

# 11.4 latent 相同、图不同 → latent 一份无后缀，图两份带后缀
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=img, samples_pass1=SAMPLES,
                images_pass2=make_image(),
                samples_pass2={"samples": SAMPLES["samples"].clone()},
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("latent 同 / 图不同：latent 一份无后缀、图仍两份带后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_一采.png", "A_00006_二采.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("latent 同 / 图不同：两采 latent 路径输出指向同一文件", res[2] == res[3])

# 11.5 batch>1 且两组相同 → 无后缀连续写两张
img_dir, lat_dir = make_fixture()
batch = make_image(2)
DUAL().save(images_pass1=batch, images_pass2=batch,
            samples_pass1=SAMPLES, samples_pass2=SAMPLES,
            image_save_path=img_dir, latent_save_path=lat_dir,
            common_prefix="A", format="png")
check("相同 batch=2：无后缀写出 6、7 两张（一对一批次仍逐张写）",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png", "A_00007_.png"],
      str(listdir(img_dir)))

# 11.6 相同输入连存两次：无后缀文件同样被取号识别 → 进位
img_dir, lat_dir = make_fixture()
for _ in range(2):
    DUAL().save(images_pass1=img, images_pass2=img,
                samples_pass1=SAMPLES, samples_pass2=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
check("相同输入连存两次：第二次进位到 _00007_（无后缀文件名仍被 max_index 识别）",
      os.path.isfile(os.path.join(img_dir, "A_00007_.png"))
      and os.path.isfile(os.path.join(lat_dir, "A_00007_.latent")),
      f"{listdir(img_dir)} / {listdir(lat_dir)}")

# ============ 12. 二采提示词（prompt_pass2）============
print("\n== 12. 二采提示词 ==")


def prompt_of(path):
    with Image.open(path) as im:
        raw = im.text.get("record_any")
    return (json.loads(raw) if raw else {}).get("prompt")


# 12.1 不填二采提示词 → 二采图沿用一采提示词
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词")
res = r["result"]
check("不填二采提示词：二采图沿用一采提示词",
      prompt_of(res[4]) == "一采词" and prompt_of(res[5]) == "一采词",
      f"{prompt_of(res[4])!r} / {prompt_of(res[5])!r}")

# 12.2 填二采提示词 → 只影响二采图
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词", prompt_pass2="二采词")
res = r["result"]
check("填二采提示词：一采图仍是一采提示词、二采图是二采提示词",
      prompt_of(res[4]) == "一采词" and prompt_of(res[5]) == "二采词",
      f"{prompt_of(res[4])!r} / {prompt_of(res[5])!r}")

# 12.3 图像完全相同但提示词不同 → 不能合并，仍各写一份（latent 仍可合并）
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=img, images_pass2=img,
                samples_pass1=SAMPLES, samples_pass2=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词", prompt_pass2="二采词")
res = r["result"]
check("图同 / 提示词不同：图片仍写两份带后缀（否则二采提示词会丢）",
      listdir(img_dir) == ["A_00003_.png", "A_00006_一采.png", "A_00006_二采.png"],
      str(listdir(img_dir)))
check("图同 / 提示词不同：两份图各自保存对应提示词",
      prompt_of(res[4]) == "一采词" and prompt_of(res[5]) == "二采词",
      f"{prompt_of(res[4])!r} / {prompt_of(res[5])!r}")
check("图同 / 提示词不同：latent 不受提示词影响，仍合并为一份无后缀",
      listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"], str(listdir(lat_dir)))

# 12.4 二采提示词纯空白 → 视为未填，图像相同仍可合并
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=img, images_pass2=img,
                samples_pass1=SAMPLES, samples_pass2=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词", prompt_pass2="   ")
check("二采提示词纯空白 = 未填：图相同仍只存一份无后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"], str(listdir(img_dir)))
check("二采提示词纯空白：唯一图片的 prompt 是一采提示词",
      prompt_of(r["result"][4]) == "一采词", f"{prompt_of(r['result'][4])!r}")

# 12.5 一采无提示词、二采有 → 只有二采图带 prompt
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), images_pass2=make_image(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="", prompt_pass2="仅二采词")
res = r["result"]
check("一采空 / 二采有：一采图不写 prompt 键", prompt_of(res[4]) is None,
      f"{prompt_of(res[4])!r}")
check("一采空 / 二采有：二采图写二采提示词", prompt_of(res[5]) == "仅二采词",
      f"{prompt_of(res[5])!r}")

# ============ 13. 子目录保存：ui.subfolder 相对 output ============
print("\n== 13. ui.subfolder ==")
root = tempfile.mkdtemp(prefix="cimt_dual_sub_", dir=TMP_ROOT)
node = DUAL()
node.output_dir = root  # 相对路径按这个假 output 解析（与真实 ComfyUI 语义一致）
r = node.save(images_pass1=make_image(), images_pass2=make_image(),
              samples_pass1=SAMPLES, samples_pass2=SAMPLES2,
              image_save_path="sub/img", latent_save_path="sub/lat",
              common_prefix="A", format="png")
check("子目录: 两张图的 ui.subfolder 都 = 相对 output 的子目录",
      [i["subfolder"] for i in r["ui"]["images"]] == ["sub/img", "sub/img"],
      str(r["ui"]["images"]))
check("子目录: 两个 latent 的 ui.subfolder 同样相对 output",
      [i["subfolder"] for i in r["ui"]["latents"]] == ["sub/lat", "sub/lat"],
      str(r["ui"]["latents"]))
check("子目录: filename + subfolder 拼出的文件都存在",
      all(os.path.isfile(os.path.join(root, "sub", "img", i["filename"]))
          for i in r["ui"]["images"])
      and all(os.path.isfile(os.path.join(root, "sub", "lat", i["filename"]))
              for i in r["ui"]["latents"]),
      str(r["ui"]))

# ============ 14. 透传防护：二采入参为任意类型，运行时按真实类型收敛 ============
print("\n== 14. 透传防护（二采入参 * 与类型收敛）==")
sd = sys.modules["cimt.nodes.save_dual"]


class FakeModel:
    """模拟被旁路（Bypass）后透传进来的 MODEL（ModelPatcher）/ 其它上游对象。"""


def capture_warnings(fn):
    import logging

    records = []

    class _Handler(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Handler()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        value = fn()
    finally:
        root.removeHandler(handler)
    return value, records


# 14.1 类型收敛函数本体
img_ok = make_image()
check("_coerce_images：IMAGE 张量原样返回",
      sd._coerce_images(img_ok, "images_pass2") is img_ok
      and sd._coerce_images(None, "images_pass2") is None)
check("_coerce_latent：合法 LATENT（dict + samples 张量）原样返回",
      sd._coerce_latent(SAMPLES, "samples_pass2") is SAMPLES)
_bad_latents = [
    {"samples": "not-a-tensor"},   # samples 不是张量
    {"model": object()},           # 键不对（旁路的 MODEL 对象包装）
    torch.zeros(1, 4, 8, 8),       # 直接收到 IMAGE 张量
    "latent",                      # 字符串
]
_coerced, _warns = capture_warnings(
    lambda: [sd._coerce_latent(v, "samples_pass2") for v in _bad_latents])
check("_coerce_latent：非 LATENT 形状一律按未连接（None）且每个都告警",
      _coerced == [None] * len(_bad_latents) and len(_warns) == len(_bad_latents)
      and all("samples_pass2" in w and "非 LATENT" in w for w in _warns),
      f"{_coerced} / {_warns}")
_img_bad, _warns2 = capture_warnings(lambda: [
    sd._coerce_images(SAMPLES, "images_pass2"),        # LATENT dict
    sd._coerce_images("x", "images_pass2"),
    sd._coerce_images(FakeModel(), "images_pass2"),
])
check("_coerce_images：非张量（LATENT dict / 字符串 / MODEL）一律 None 且告警",
      _img_bad == [None, None, None] and len(_warns2) == 3
      and all("images_pass2" in w and "非 IMAGE" in w for w in _warns2),
      f"{_img_bad} / {_warns2}")

# 14.2 整组二采被旁路：两侧都收到 MODEL → 只存一采、单份无后缀
img_dir, lat_dir = make_fixture()


def run_14_2():
    return DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                       images_pass2=FakeModel(), samples_pass2=FakeModel(),
                       image_save_path=img_dir, latent_save_path=lat_dir,
                       common_prefix="A", format="png", prompt="p1")


r, warns = capture_warnings(run_14_2)
res = r["result"]
check("二采收到 MODEL：不抛错、只存一采单份且不加后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("二采收到 MODEL：二采输出全为空（不把垃圾对象往输出传）",
      res[1] is None and res[3] == "" and res[5] == "",
      f"{res[1]!r} {res[3]!r} {res[5]!r}")
check("二采收到 MODEL：两路各打一条告警，含入参名与类型名",
      len(warns) == 2
      and any("images_pass2" in w and "FakeModel" in w for w in warns)
      and any("samples_pass2" in w and "FakeModel" in w for w in warns),
      str(warns))

# 14.3 仅二采图像无效 → 图单份无后缀、latent 仍两份带后缀
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=FakeModel(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("仅二采图像无效：图单份无后缀、latent 仍两份带后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_一采.latent", "A_00006_二采.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("仅二采图像无效：images_pass2 输出 None、image_path_pass2 为空串，latent 路径正常",
      res[1] is None and res[5] == ""
      and res[3] == os.path.join(lat_dir, "A_00006_二采.latent"),
      f"{res[1]!r} {res[5]!r} {res[3]!r}")

# 14.4 仅二采 latent 无效 → 图两份带后缀、latent 单份无后缀
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=FakeModel(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("仅二采 latent 无效：图两份带后缀、latent 单份无后缀",
      listdir(img_dir) == ["A_00003_.png", "A_00006_一采.png", "A_00006_二采.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("仅二采 latent 无效：latent_path_pass2 为空串，images_pass2 仍原样输出",
      res[3] == "" and res[1] is not None and res[5] == os.path.join(img_dir, "A_00006_二采.png"),
      f"{res[3]!r} {res[5]!r}")

# 14.5 类型错位（旁路把 LATENT 透传到图像口、IMAGE 透传到 latent 口）→ 两侧都忽略
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=SAMPLES, samples_pass2=make_image(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("类型错位（LATENT→图像口、IMAGE→latent 口）：都按未连接处理，只存一采单份",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"]
      and res[1] is None and res[3] == "",
      f"{listdir(img_dir)} / {listdir(lat_dir)} / {res[1]!r} {res[3]!r}")

# 14.6 只有二采且收到垃圾 → 什么都不写（序号不消耗、不建目录）
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass2=FakeModel(), samples_pass2=FakeModel(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png")
res = r["result"]
check("只有二采且全是垃圾：不写任何文件、ui 全空、输出全空",
      listdir(img_dir) == ["A_00003_.png"] and listdir(lat_dir) == ["A_00005_.latent"]
      and r["ui"]["images"] == [] and r["ui"]["latents"] == []
      and res[1] is None and res[3] == "" and res[5] == "",
      f"{listdir(img_dir)} / {listdir(lat_dir)} / {r['ui']} / {res}")

# 14.7 二采图像无效 + 填了二采提示词 → 单份一采图仍写一采提示词（不被二采词覆盖）
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass2=SAMPLES,
                images_pass2=FakeModel(),
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词", prompt_pass2="二采词")
res = r["result"]
check("二采图无效但填了二采提示词：单份图（一采图）仍是一采提示词",
      prompt_of(res[4]) == "一采词", repr(prompt_of(res[4])))
check("二采图无效 + 只接二采 latent：latent 按单份无后缀写入",
      listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"], str(listdir(lat_dir)))

# ============ 15. 自定义文件名后缀 suffix ============
print("\n== 15. 自定义文件名后缀 suffix ==")
img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", suffix="v2")
res = r["result"]
check("suffix + 两采：<前缀>_<序号>_<后缀>_一采/二采",
      listdir(img_dir) == ["A_00003_.png", "A_00006_v2_一采.png", "A_00006_v2_二采.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_v2_一采.latent", "A_00006_v2_二采.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("suffix + 两采：返回路径都带后缀",
      res[2] == os.path.join(lat_dir, "A_00006_v2_一采.latent")
      and res[3] == os.path.join(lat_dir, "A_00006_v2_二采.latent")
      and res[4] == os.path.join(img_dir, "A_00006_v2_一采.png")
      and res[5] == os.path.join(img_dir, "A_00006_v2_二采.png"),
      f"{res[2:6]}")

img_dir, lat_dir = make_fixture()
img = make_image()
r = DUAL().save(images_pass1=img, samples_pass1=SAMPLES,
                images_pass2=img, samples_pass2=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", suffix="v2")
res = r["result"]
check("suffix + 单份（相同输入去重）：只带用户后缀、不带一采/二采",
      listdir(img_dir) == ["A_00003_.png", "A_00006_v2.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_v2.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")
check("suffix + 单份：两采路径输出指向同一带后缀文件",
      res[2] == res[3] == os.path.join(lat_dir, "A_00006_v2.latent")
      and res[4] == res[5] == os.path.join(img_dir, "A_00006_v2.png"),
      f"{res[2:6]}")

img_dir, lat_dir = make_fixture()
DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
            image_save_path=img_dir, latent_save_path=lat_dir,
            common_prefix="A", format="png", suffix=" v2 ")
DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
            image_save_path=img_dir, latent_save_path=lat_dir,
            common_prefix="A", format="png", suffix="v2")
check("suffix + 单份：带后缀文件参与取号，第二次进位到 7",
      listdir(img_dir) == ["A_00003_.png", "A_00006_v2.png", "A_00007_v2.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_v2.latent", "A_00007_v2.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")

img_dir, lat_dir = make_fixture()
DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
            image_save_path=img_dir, latent_save_path=lat_dir,
            common_prefix="A", format="png", suffix="_a/b:c*_")
check("suffix 规范化（二采同样生效）：非法字符转下划线、首尾 _ 去掉",
      listdir(img_dir) == ["A_00003_.png", "A_00006_a_b_c.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_a_b_c.latent"],
      f"{listdir(img_dir)} / {listdir(lat_dir)}")

img_dir, lat_dir = make_fixture()
r, warns = capture_warnings(lambda: DUAL().save(
    images_pass1=make_image(), samples_pass1=SAMPLES,
    image_save_path=img_dir, latent_save_path=lat_dir,
    common_prefix="A", format="png", suffix="///"))
check("suffix 全是非法字符（二采）：回退为不加后缀并告警",
      listdir(img_dir) == ["A_00003_.png", "A_00006_.png"]
      and listdir(lat_dir) == ["A_00005_.latent", "A_00006_.latent"]
      and any("SaveImageAndLatentDual" in w and "'///'" in w and "''" in w for w in warns),
      f"{listdir(img_dir)} / {listdir(lat_dir)} / {warns}")

# ============ 16. 负面提示词 negative_prompt ============
print("\n== 16. 负面提示词 negative_prompt ==")


def record_of(path):
    with Image.open(path) as im:
        raw = im.text.get("record_any")
    return json.loads(raw) if raw else {}


img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", prompt="一采词", prompt_pass2="二采词",
                negative_prompt="neg词")
res = r["result"]
m1, m2 = record_of(res[4]), record_of(res[5])
check("negative_prompt + 两采：两份图片元数据都写入 record_any.negative_prompt",
      m1.get("negative_prompt") == "neg词" and m2.get("negative_prompt") == "neg词",
      f"{m1} / {m2}")
check("negative_prompt 不影响各采 prompt（一采词 / 二采词）",
      m1.get("prompt") == "一采词" and m2.get("prompt") == "二采词", f"{m1.get('prompt')} / {m2.get('prompt')}")

img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                images_pass2=make_image(), samples_pass2=SAMPLES2,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", negative_prompt="  ")
check("negative_prompt 纯空白 = 留空，不写入该键",
      all("negative_prompt" not in record_of(p) for p in r["result"][4:6]),
      f"{record_of(r['result'][4])} / {record_of(r['result'][5])}")

img_dir, lat_dir = make_fixture()
r = DUAL().save(images_pass1=make_image(), samples_pass1=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="A", format="png", negative_prompt="only_one")
check("negative_prompt + 单份（只连一采）：写入该份 record_any.negative_prompt",
      record_of(r["result"][4]).get("negative_prompt") == "only_one", str(record_of(r["result"][4])))

# ============ 收尾 ============
print()
shutil.rmtree(TMP_ROOT, ignore_errors=True)
if failures:
    print(f"共 {len(failures)} 项失败:", failures)
    sys.exit(1)
print("ALL OK")
