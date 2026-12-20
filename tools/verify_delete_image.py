# 验证 delete_image_and_latent.py：引用判定、多步删除边界、回收站/彻底删除、异常处理
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zlib

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG))
PY = os.path.join(os.path.dirname(COMFY_ROOT), "python", "python.exe")
SCRIPT = os.path.join(PKG, "tools", "delete_image_and_latent.py")

_TMP_ROOTS = []


def mkdtemp(prefix="cimt_del_"):
    root = tempfile.mkdtemp(prefix=prefix)
    _TMP_ROOTS.append(root)
    return root


atexit.register(lambda: [shutil.rmtree(p, ignore_errors=True) for p in _TMP_ROOTS])

from PIL import Image, PngImagePlugin

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def make_png(path, latent_ref=None):
    """生成 PNG；latent_ref 非空时写入 record_any.latent_path 元数据。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGBA", (4, 4), (255, 128, 0, 255))
    if latent_ref:
        meta = PngImagePlugin.PngInfo()
        meta.add_text("record_any", json.dumps({"latent_path": latent_ref}))
        img.save(path, pnginfo=meta)
    else:
        img.save(path)


def make_latent(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"latent-data")


def run(args, yes=True):
    # 实际删除默认补 --yes；需要验证确认门槛时传 yes=False
    if yes and "--dry-run" not in args:
        args = list(args) + ["--yes"]
    return subprocess.run([PY, SCRIPT] + args, capture_output=True, text=True)


def fixture(n_images=1, batch_meta=1):
    """夹具：t_00001..t_0000N.png；前 batch_meta 张写元数据指向 t_00001_.latent，
    其余无元数据（batch 共享语义）。返回 (dir, lat_dir)。"""
    root = mkdtemp(prefix="cimt_del_")
    img_dir = os.path.join(root, "img")
    lat_dir = os.path.join(root, "lat")
    os.makedirs(img_dir)
    os.makedirs(lat_dir)
    make_latent(os.path.join(lat_dir, "t_00001_.latent"))
    for i in range(1, n_images + 1):
        ref = os.path.join(lat_dir, "t_00001_.latent") if i <= batch_meta else None
        make_png(os.path.join(img_dir, f"t_{i:05d}_.png"), ref)
    return img_dir, lat_dir


L1 = "t_00001_.latent"

# ---- A. 删除唯一图像 → 图与 latent 都删 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--mode", "permanent"])
check("A 退出码 0", p.returncode == 0, p.stderr[-200:])
check("A 图像已删", not os.path.exists(os.path.join(img_dir, "t_00001_.png")))
check("A latent 已删（无剩余引用）", not os.path.exists(os.path.join(lat_dir, L1)))

# ---- B. batch 共享：删无元数据的 t_00002 → latent 保留 ----
img_dir, lat_dir = fixture(2, 1)
p = run([os.path.join(img_dir, "t_00002_.png"), lat_dir, "--mode", "permanent"])
check("B 退出码 0", p.returncode == 0, p.stderr[-200:])
check("B 图像已删", not os.path.exists(os.path.join(img_dir, "t_00002_.png")))
check("B latent 保留（t_00001 仍引用）", os.path.exists(os.path.join(lat_dir, L1)))

# ---- C. 用户边界：latent 对应序号 1-4，分三步删（2,3 → 1 → 4）----
img_dir, lat_dir = fixture(4, 1)
p = run([os.path.join(img_dir, "t_00002_.png"), os.path.join(img_dir, "t_00003_.png"),
         lat_dir, "--mode", "permanent"])
check("C1 退出码 0", p.returncode == 0, p.stderr[-200:])
check("C1 图 2、3 已删", not os.path.exists(os.path.join(img_dir, "t_00002_.png"))
      and not os.path.exists(os.path.join(img_dir, "t_00003_.png")))
check("C1 latent 保留（1、4 仍引用）", os.path.exists(os.path.join(lat_dir, L1)))
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--mode", "permanent"])
check("C2 删 1 后 latent 仍保留（4 引用）", p.returncode == 0
      and os.path.exists(os.path.join(lat_dir, L1)), p.stderr[-200:])
check("C2 图 1 已删", not os.path.exists(os.path.join(img_dir, "t_00001_.png")))
p = run([os.path.join(img_dir, "t_00004_.png"), lat_dir, "--mode", "permanent"])
check("C3 删 4 后 latent 终于删除", p.returncode == 0
      and not os.path.exists(os.path.join(lat_dir, L1)), p.stderr[-200:])

# ---- D. 同前缀被其它前缀隔开（序号相邻不止差 1）：t_00001 与 t_00003 共享，x_00002 无关 ----
root = mkdtemp(prefix="cimt_del_")
img_dir, lat_dir = os.path.join(root, "img"), os.path.join(root, "lat")
os.makedirs(img_dir); os.makedirs(lat_dir)
make_latent(os.path.join(lat_dir, L1))
make_png(os.path.join(img_dir, "t_00001_.png"), os.path.join(lat_dir, L1))
make_png(os.path.join(img_dir, "x_00002_.png"), None)     # 其它前缀，无元数据
make_png(os.path.join(img_dir, "t_00003_.png"), None)     # 无元数据，启发式 → t_00001_.latent
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--mode", "permanent"])
check("D 退出码 0", p.returncode == 0, p.stderr[-200:])
check("D latent 保留（t_00003 跨间隔仍引用）", os.path.exists(os.path.join(lat_dir, L1)))

# ---- E. 图像文件不存在 → 跳过，退出码 0 ----
img_dir, lat_dir = fixture(1, 1)
ghost = os.path.join(img_dir, "no_such_.png")
p = run([ghost, lat_dir, "--mode", "permanent"])
check("E 退出码 0（缺失只统计）", p.returncode == 0, p.stderr[-200:])
check("E 统计含缺失", "缺失 1" in p.stdout or "images_missing" in p.stdout)
check("E 未误删其它文件", os.path.exists(os.path.join(img_dir, "t_00001_.png")))

# ---- F. 元数据指向的 latent 缺失 → 只删图，不报错 ----
img_dir, lat_dir = fixture(1, 0)
make_png(os.path.join(img_dir, "t_00002_.png"), os.path.join(lat_dir, "gone_.latent"))
p = run([os.path.join(img_dir, "t_00002_.png"), lat_dir, "--mode", "permanent"])
check("F 退出码 0", p.returncode == 0, p.stderr[-200:])
check("F 图像已删", not os.path.exists(os.path.join(img_dir, "t_00002_.png")))
check("F 统计含指向缺失", "指向缺失" in p.stdout or "latents_missing" in p.stdout)
check("F 其它 latent 未误删", os.path.exists(os.path.join(lat_dir, L1)))

# ---- G. dry-run：什么都没动 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--dry-run"])
check("G 退出码 0", p.returncode == 0, p.stderr[-200:])
check("G 图像未删", os.path.exists(os.path.join(img_dir, "t_00001_.png")))
check("G latent 未删", os.path.exists(os.path.join(lat_dir, L1)))
check("G 输出含预演统计", "将删除" in p.stdout)

# ---- H. 回收站模式（默认）：文件从原位置消失 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir])
check("H 退出码 0", p.returncode == 0, p.stderr[-200:])
check("H 图像已离开原位置（进回收站）", not os.path.exists(os.path.join(img_dir, "t_00001_.png")))
check("H latent 已离开原位置", not os.path.exists(os.path.join(lat_dir, L1)))

# ---- I. 目录输入 + --recursive：删除子树全部图像 → 全部 latent 删 ----
root = mkdtemp(prefix="cimt_del_")
img_dir, lat_dir = os.path.join(root, "img"), os.path.join(root, "lat")
sub = os.path.join(img_dir, "sub")
make_png(os.path.join(img_dir, "t_00001_.png"), os.path.join(lat_dir, "t_00001_.latent"))
make_png(os.path.join(sub, "t_00002_.png"), os.path.join(lat_dir, "t_00001_.latent"))
make_latent(os.path.join(lat_dir, "t_00001_.latent"))
p = run([img_dir, lat_dir, "--recursive", "--mode", "permanent"])
check("I 退出码 0", p.returncode == 0, p.stderr[-200:])
check("I 子树图像全删", not os.path.exists(os.path.join(img_dir, "t_00001_.png"))
      and not os.path.exists(os.path.join(sub, "t_00002_.png")))
check("I latent 删除（子树无剩余引用）", not os.path.exists(os.path.join(lat_dir, L1)))

# ---- J. --no-metadata：忽略元数据，纯启发式 ----
img_dir, lat_dir = fixture(2, 2)   # 两张都有元数据
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--mode", "permanent", "--no-metadata"])
check("J 退出码 0", p.returncode == 0, p.stderr[-200:])
check("J latent 保留（t_00002 启发式引用）", os.path.exists(os.path.join(lat_dir, L1)))

# ---- K. JSON 输出 ----
img_dir, lat_dir = fixture(2, 1)
p = run([os.path.join(img_dir, "t_00002_.png"), lat_dir, "--mode", "permanent", "--json"])
try:
    data = json.loads(p.stdout)
    ok = data.get("images_deleted") == 1 and data.get("latents_deleted") == 0
except Exception as e:
    ok = False
    data = str(e)
check("K JSON 统计可解析且正确", ok, str(data)[:150])

# ---- L. latent 文件夹不存在 → 退出码 2 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), os.path.join(lat_dir, "no_dir")])
check("L 用法错误退出码 2", p.returncode == 2, f"rc={p.returncode}")

# ---- M. 确认门槛：非交互环境不带 --yes 拒绝执行 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--mode", "permanent"], yes=False)
check("M 非交互且无 --yes → 退出码 2", p.returncode == 2, f"rc={p.returncode} / {p.stderr[-200:]}")
check("M 未删除任何文件", os.path.exists(os.path.join(img_dir, "t_00001_.png"))
      and os.path.exists(os.path.join(lat_dir, L1)))

# ---- N. dry-run JSON：deleted 保持 0，planned 表示将删数 ----
img_dir, lat_dir = fixture(1, 1)
p = run([os.path.join(img_dir, "t_00001_.png"), lat_dir, "--dry-run", "--json"])
try:
    data = json.loads(p.stdout)
    ok = (data.get("images_deleted") == 0 and data.get("latents_deleted") == 0
          and data.get("latents_planned") == 1)
except Exception as e:
    ok = False
    data = str(e)
check("N dry-run JSON：只填 planned，deleted 保持 0", ok, str(data)[:180])

# ---- O. --prune-empty-dirs 只删本次清空的目录，不碰原有空目录 ----
root = mkdtemp(prefix="cimt_del_")
img_dir, lat_dir = os.path.join(root, "img"), os.path.join(root, "lat")
sub1 = os.path.join(img_dir, "sub1")
sub2 = os.path.join(sub1, "sub2")
pre_empty_img = os.path.join(img_dir, "keep_empty")
pre_empty_lat = os.path.join(lat_dir, "lat_keep")
os.makedirs(sub2); os.makedirs(pre_empty_img); os.makedirs(pre_empty_lat)
make_png(os.path.join(sub2, "t_00001_.png"), os.path.join(lat_dir, "t_00001_.latent"))
make_latent(os.path.join(lat_dir, "t_00001_.latent"))
p = run([img_dir, lat_dir, "--recursive", "--mode", "permanent", "--prune-empty-dirs"])
check("O 退出码 0", p.returncode == 0, p.stderr[-200:])
check("O 本次清空的目录链被删（sub2、sub1）",
      not os.path.exists(sub2) and not os.path.exists(sub1))
check("O 原本就有空目录保留（img/keep_empty、lat/lat_keep）",
      os.path.isdir(pre_empty_img) and os.path.isdir(pre_empty_lat))

# ---- P. 恶意 PNG 文本块：长度伪造 / 解压炸弹不再放大内存 ----
sys.path.insert(0, os.path.join(PKG, "tools"))
import find_orphan_latents as orphan  # noqa: E402

def write_fake_png(name, declared, ctype, payload):
    path = os.path.join(mkdtemp(prefix="cimt_png_"), name)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + declared.to_bytes(4, "big") + ctype
                + payload + b"\x00\x00\x00\x00")
    return path

huge = write_fake_png("huge.png", 200_000_000, b"tEXt", b"k\x00v")
check("P 伪造 200MB 块长度不会按声明读取分配", orphan._png_text_chunks(huge) == {})

normal_payload = b'record_any\x00{"latent_path": "x.latent"}'
normal = write_fake_png("normal.png", len(normal_payload), b"tEXt", normal_payload)
check("P 正常 tEXt 块仍可解析（防护不误伤）",
      "latent_path" in orphan._png_text_chunks(normal).get("record_any", ""))

bomb_payload = b"k\x00\x00" + zlib.compress(b"A" * (12 * 1024 * 1024))
bomb = write_fake_png("bomb.png", len(bomb_payload), b"zTXt", bomb_payload)
check("P zTXt 解压炸弹超上限被丢弃", orphan._png_text_chunks(bomb) == {})

print()
if failures:
    print(f"共 {len(failures)} 项失败:", failures)
    sys.exit(1)
print("ALL OK")
