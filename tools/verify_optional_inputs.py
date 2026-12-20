# 验证 SaveImageAndLatent 三入参可选化：未连线跳过对应逻辑、序号与保存内容解耦
import importlib.util
import json
import logging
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

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

import torch
from PIL import Image

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def make_fixture():
    """独立夹具：图片目录已有 t_00003_.png，latent 目录已有 t_00005_.latent。"""
    img_dir = os.path.join(tempfile.mkdtemp(prefix="cimt_opt_"), "img")
    lat_dir = os.path.join(os.path.dirname(img_dir), "lat")
    os.makedirs(img_dir)
    os.makedirs(lat_dir)
    with open(os.path.join(img_dir, "t_00003_.png"), "wb") as f:
        f.write(b"png")
    with open(os.path.join(lat_dir, "t_00005_.latent"), "wb") as f:
        f.write(b"lat")
    return img_dir, lat_dir


IMG = torch.zeros(1, 8, 8, 3)          # batch=1 的假图
SAMPLES = {"samples": torch.zeros(1, 4, 8, 8)}
NODE_CLS = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent"]

# ---- 1. INPUT_TYPES：images/samples 在 optional ----
it = NODE_CLS.INPUT_TYPES()
check("images 已移到 optional", "images" in it["optional"] and "images" not in it["required"])
check("samples 已移到 optional", "samples" in it["optional"] and "samples" not in it["required"])
check("prompt 仍在 optional", "prompt" in it["optional"])
check("RETURN 仍 4 项", list(NODE_CLS.RETURN_NAMES) == ["images", "latent_path", "image_path", "prompt"])

# ---- 2. 只存图片（samples=None）：序号仍高于 latent 目录的 5 ----
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=None, image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="t", format="png", prompt="p1")
res = r["result"]
check("只存图: 新图序号 _00006_（高于 latent 序号 5）",
      os.path.isfile(os.path.join(img_dir, "t_00006_.png")), sorted(os.listdir(img_dir)))
check("只存图: latent 未保存、latent_path 输出为空串", res[1] == "")
check("只存图: image_path 输出正确", res[2] == os.path.join(img_dir, "t_00006_.png"))
check("只存图: images 输出原样透传", res[0] is IMG)
check("只存图: prompt 透传", res[3] == "p1")
check("只存图: ui.latents 为空列表", r["ui"]["latents"] == [])

# ---- 3. 只存 latent（images=None）：序号高于图片目录 3、也高于 latent 自身 5 ----
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=None, samples=SAMPLES, image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="t", format="png", prompt="p2")
res = r["result"]
check("只存latent: 新 latent 序号 _00006_", os.path.isfile(os.path.join(lat_dir, "t_00006_.latent")),
      sorted(os.listdir(lat_dir)))
check("只存latent: 图片目录无新文件", os.listdir(img_dir) == ["t_00003_.png"])
check("只存latent: images 输出为 None", res[0] is None)
check("只存latent: image_path 输出为空串", res[2] == "")
check("只存latent: latent_path 输出正确", res[1] == os.path.join(lat_dir, "t_00006_.latent"))
check("只存latent: ui.images 为空列表", r["ui"]["images"] == [])

# ---- 4. 都不传：什么都不存、prompt 透传 ----
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=None, samples=None, image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="t", format="png", prompt="p3")
res = r["result"]
check("都不传: 无新文件", os.listdir(img_dir) == ["t_00003_.png"]
      and os.listdir(lat_dir) == ["t_00005_.latent"],
      f"{os.listdir(img_dir)} / {os.listdir(lat_dir)}")
check("都不传: images 输出 None、路径全空串",
      res[0] is None and res[1] == "" and res[2] == "")
check("都不传: prompt 透传", res[3] == "p3")

# ---- 5. 都传（回归）：同号 _00006_，record_any 指向同号 latent ----
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="t", format="png", prompt="p4")
res = r["result"]
check("都传: 图与 latent 同号 _00006_",
      os.path.isfile(os.path.join(img_dir, "t_00006_.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")
check("都传: latent_path/image_path 正确",
      res[1] == os.path.join(lat_dir, "t_00006_.latent")
      and res[2] == os.path.join(img_dir, "t_00006_.png"))
with Image.open(res[2]) as im:
    meta = json.loads(im.info["record_any"])
check("都传: record_any.latent_path 指向同号 latent", meta.get("latent_path") == res[1])
check("都传: record_any.prompt 写入", meta.get("prompt") == "p4")

# ---- 6. 都不传且 prompt 为空：不写 record_any（间接验证——连图都没有，直接查返回）----
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=None, image_save_path=img_dir, latent_save_path=lat_dir,
                    common_prefix="t", format="png", prompt="")
with Image.open(r["result"][2]) as im:
    has_ra = "record_any" in im.info
check("只存图且 prompt 空: 不写空 record_any 键", not has_ra, f"info keys={list(im.info)}")

# ---- 7. @tools 别名同一实现 ----
img_dir, lat_dir = make_fixture()
alias = pkg.NODE_CLASS_MAPPINGS["SaveImageAndLatent@tools"]()
r2 = alias.save(images=IMG, samples=None, image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="t", format="png", prompt="via alias")
check("@tools 别名: 只存图也正常", os.path.isfile(os.path.join(img_dir, "t_00006_.png")))
check("@tools 别名: prompt 透传", r2["result"][3] == "via alias")

# ---- 8. 子目录保存：ui.subfolder 必须相对 output（否则前端 /view 取图 404）----
print("\n== 8. ui.subfolder（预览取图路径）==")
root = tempfile.mkdtemp(prefix="cimt_opt_sub_")
node = NODE_CLS()
node.output_dir = root  # 相对路径按这个假 output 解析（与真实 ComfyUI 的语义一致）
r = node.save(images=IMG, samples=SAMPLES, image_save_path="sub/img", latent_save_path="sub/lat",
              common_prefix="t", format="png", prompt="p5")
check("子目录: 图片 ui 条目的 subfolder = 相对 output 的子目录（/ 分隔）",
      [i["subfolder"] for i in r["ui"]["images"]] == ["sub/img"], str(r["ui"]["images"]))
check("子目录: latent ui 条目的 subfolder 同样相对 output",
      [i["subfolder"] for i in r["ui"]["latents"]] == ["sub/lat"], str(r["ui"]["latents"]))
check("子目录: filename + subfolder 能拼到真实文件",
      os.path.isfile(os.path.join(root, "sub", "img", r["ui"]["images"][0]["filename"]))
      and os.path.isfile(os.path.join(root, "sub", "lat", r["ui"]["latents"][0]["filename"])),
      str(r["ui"]))

outside = tempfile.mkdtemp(prefix="cimt_opt_outside_")
node2 = NODE_CLS()
node2.output_dir = root
r = node2.save(images=IMG, samples=None, image_save_path=outside,
               common_prefix="t", format="png", prompt="p6")
check("目录在 output 之外（绝对路径）: subfolder 回退空串（不给带 .. 的路径）",
      [i["subfolder"] for i in r["ui"]["images"]] == [""], str(r["ui"]["images"]))

# ---- 9. 文件名后缀 suffix（可选）：图片与 latent 共用、可规范化、参与取号 ----
print("\n== 9. 文件名后缀 suffix ==")
it = NODE_CLS.INPUT_TYPES()
opt = it["optional"]
check("negative_prompt 在 optional 且排在 suffix 之后（末尾，不移动旧 widgets_values）",
      "negative_prompt" in opt and list(opt)[-2:] == ["suffix", "negative_prompt"],
      str(list(opt)[-3:]))
check("suffix 仍是可选 STRING（默认空串）",
      opt["suffix"][0] == "STRING" and opt["suffix"][1].get("default") == "")
check("negative_prompt 是可选 STRING（默认空串 = 留空不写入）",
      opt["negative_prompt"][0] == "STRING"
      and opt["negative_prompt"][1].get("default") == "")

img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                    latent_save_path=lat_dir, common_prefix="t", format="png",
                    prompt="ps", suffix="v2")
res = r["result"]
check("suffix: 图片与 latent 都带同后缀、同序号",
      os.path.isfile(os.path.join(img_dir, "t_00006_v2.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_v2.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")
check("suffix: 输出路径 / ui 文件名都含后缀",
      res[1] == os.path.join(lat_dir, "t_00006_v2.latent")
      and res[2] == os.path.join(img_dir, "t_00006_v2.png")
      and [i["filename"] for i in r["ui"]["images"]] == ["t_00006_v2.png"]
      and [i["filename"] for i in r["ui"]["latents"]] == ["t_00006_v2.latent"],
      f"{res[1:3]} / {r['ui']}")
with Image.open(res[2]) as im:
    meta = json.loads(im.info["record_any"])
check("suffix: record_any.latent_path 指向带后缀的 latent",
      meta.get("latent_path") == res[1], repr(meta.get("latent_path")))

img_dir, lat_dir = make_fixture()
NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                latent_save_path=lat_dir, common_prefix="t", format="png", suffix="v2")
NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                latent_save_path=lat_dir, common_prefix="t", format="png", suffix="v2")
check("suffix: 带后缀文件参与联合取号 → 下次序号进位到 7",
      os.path.isfile(os.path.join(img_dir, "t_00007_v2.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00007_v2.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")

img_dir, lat_dir = make_fixture()
NODE_CLS().save(images=torch.zeros(2, 8, 8, 3), samples=SAMPLES,
                image_save_path=img_dir, latent_save_path=lat_dir,
                common_prefix="t", format="png", suffix="v2")
check("suffix: batch 逐张递增且都带后缀（latent 与首张图同号）",
      os.path.isfile(os.path.join(img_dir, "t_00006_v2.png"))
      and os.path.isfile(os.path.join(img_dir, "t_00007_v2.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_v2.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")

img_dir, lat_dir = make_fixture()
NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                latent_save_path=lat_dir, common_prefix="t", format="png",
                suffix="  _a/b:c*.  ")
check("suffix 规范化: 非法字符转下划线并去掉首尾 _./空格",
      os.path.isfile(os.path.join(img_dir, "t_00006_a_b_c.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_a_b_c.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")

img_dir, lat_dir = make_fixture()
NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                latent_save_path=lat_dir, common_prefix="t", format="png", suffix="_v2_")
check("suffix 规范化: 首尾下划线被去掉（不叠成 __）",
      os.path.isfile(os.path.join(img_dir, "t_00006_v2.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_v2.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")

img_dir, lat_dir = make_fixture()
records = []


class _Handler(logging.Handler):
    def emit(self, record):
        records.append(record.getMessage())


handler = _Handler()
logging.getLogger().addHandler(handler)
try:
    NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                    latent_save_path=lat_dir, common_prefix="t", format="png", suffix="///")
finally:
    logging.getLogger().removeHandler(handler)
check("suffix 规范化: 全是非法字符 → 按不加后缀处理",
      os.path.isfile(os.path.join(img_dir, "t_00006_.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")
check("suffix 规范化: 发生改写时打 warning（含原值与结果）",
      any("SaveImageAndLatent" in w and "'///'" in w and "''" in w for w in records),
      str(records))

img_dir, lat_dir = make_fixture()
NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                latent_save_path=lat_dir, common_prefix="t", format="png", suffix="   ")
check("suffix 纯空白: 等于不加后缀",
      os.path.isfile(os.path.join(img_dir, "t_00006_.png"))
      and os.path.isfile(os.path.join(lat_dir, "t_00006_.latent")),
      f"{sorted(os.listdir(img_dir))} / {sorted(os.listdir(lat_dir))}")

# ---- 10. 负面提示词 negative_prompt（可选）：写入 record_any.negative_prompt ----
print("\n== 10. 负面提示词 negative_prompt ==")
img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=SAMPLES, image_save_path=img_dir,
                    latent_save_path=lat_dir, common_prefix="t", format="png",
                    prompt="positive", negative_prompt="blurry, lowres")
with Image.open(r["result"][2]) as im:
    meta = json.loads(im.info["record_any"])
check("negative_prompt: 写入 record_any.negative_prompt，prompt 不受影响",
      meta.get("negative_prompt") == "blurry, lowres" and meta.get("prompt") == "positive",
      str(meta))

img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=None, image_save_path=img_dir,
                    latent_save_path=lat_dir, common_prefix="t", format="png",
                    prompt="positive", negative_prompt="   ")
with Image.open(r["result"][2]) as im:
    meta = json.loads(im.info["record_any"])
check("negative_prompt 纯空白: 等于留空，不写入该键",
      "negative_prompt" not in meta and meta.get("prompt") == "positive", str(meta))

img_dir, lat_dir = make_fixture()
r = NODE_CLS().save(images=IMG, samples=None, image_save_path=img_dir,
                    latent_save_path=lat_dir, common_prefix="t", format="png",
                    negative_prompt="explicit",
                    field_schema='[{"name":"negative_prompt","slot":1}]', value_1="from_dynamic")
with Image.open(r["result"][2]) as im:
    meta = json.loads(im.info["record_any"])
check("negative_prompt 专用入参优先于同名动态参数",
      meta.get("negative_prompt") == "explicit", str(meta))

print()
if failures:
    print(f"共 {len(failures)} 项失败:", failures)
    sys.exit(1)
print("ALL OK")
