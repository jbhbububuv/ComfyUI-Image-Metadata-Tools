"""libwebp 调用：`cwebp` 有损压缩 + `webpmux` 注入 XMP 元数据。

本模块是**唯一**接触 `webp_config` 的地方——保存节点只从这里拿工具路径，
换 libwebp 位置时只需改 `webp_config.py`（或设环境变量 `WEBP_BIN_DIR`）。
（`nodes/__init__.py` 仅为了兼容旧访问路径 `nodes.webp_config` 再导出该模块名，
不另取工具路径。）
"""
import os
import subprocess
import tempfile

from .meta import build_xmp_packet
from ..webp_config import get_cwebp_path, get_webpmux_path  # noqa: F401  由 `core/__init__` 再导出


# ==================================================================== libwebp 调用


def run(cmd, what):
    """执行外部命令，非零退出码或超时时抛 RuntimeError（带上 stderr，便于定位）。"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{what} 执行超时（>120s）") from exc
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"{what} 执行失败 (code={proc.returncode}): {msg}")
    return proc


def encode_lossy(image, quality, cwebp_path):
    """cwebp 有损压缩：PIL Image → WebP 字节。

    ⚠️ 刻意不带 `-lossy` / `-metadata`：此机的 cwebp 经 WIC 读 PNG，`-metadata` 无法复制
    元数据，且默认即为有损（**加 `-lossless` 才是无损**）。
    """
    with tempfile.TemporaryDirectory(prefix="comfy_webp_") as tmp:
        png_path = os.path.join(tmp, "src.png")
        raw_path = os.path.join(tmp, "raw.webp")
        image.save(png_path, "PNG")
        run(
            [cwebp_path, "-q", str(int(quality)), png_path, "-o", raw_path],
            "cwebp(有损压缩)",
        )
        with open(raw_path, "rb") as f:
            return f.read()


def attach_metadata(webp_bytes, metadata_str, webpmux_path):
    """用 webpmux 把元数据 JSON 以 XMP 块注入 WebP 文件，返回新的文件字节。"""
    with tempfile.TemporaryDirectory(prefix="comfy_webp_meta_") as tmp:
        raw_path = os.path.join(tmp, "raw.webp")
        xmp_path = os.path.join(tmp, "meta.xmp")
        final_path = os.path.join(tmp, "final.webp")
        with open(raw_path, "wb") as f:
            f.write(webp_bytes)
        with open(xmp_path, "wb") as f:
            f.write(build_xmp_packet(metadata_str))
        run(
            [webpmux_path, "-set", "xmp", xmp_path, raw_path, "-o", final_path],
            "webpmux(写入元数据)",
        )
        with open(final_path, "rb") as f:
            return f.read()


def encode_webp(image, quality, cwebp_path, metadata_str=None, webpmux_path=None):
    """有损压缩 + 可选元数据注入，一次拿到可直接落盘的 WebP 字节。

    `metadata_str` 为 None（如 `--disable-metadata`）时跳过 webpmux，只做压缩——
    两个 WebP 保存路径的差异就收敛在这个参数上。

    **两段在同一临时目录里接力（batch 保存的快路径）**：`encode_lossy` + `attach_metadata`
    串起来会把整份 WebP 读进内存再写回磁盘；这里让 cwebp 直接产出 `raw.webp`、webpmux 从
    磁盘读它写 `final.webp`，每张图因此少一次「临时目录创建 + 整文件往返」。
    """
    with tempfile.TemporaryDirectory(prefix="comfy_webp_") as tmp:
        png_path = os.path.join(tmp, "src.png")
        raw_path = os.path.join(tmp, "raw.webp")
        image.save(png_path, "PNG")
        run(
            [cwebp_path, "-q", str(int(quality)), png_path, "-o", raw_path],
            "cwebp(有损压缩)",
        )

        out_path = raw_path
        if metadata_str is not None and webpmux_path:
            xmp_path = os.path.join(tmp, "meta.xmp")
            final_path = os.path.join(tmp, "final.webp")
            with open(xmp_path, "wb") as f:
                f.write(build_xmp_packet(metadata_str))
            run(
                [webpmux_path, "-set", "xmp", xmp_path, raw_path, "-o", final_path],
                "webpmux(写入元数据)",
            )
            out_path = final_path

        with open(out_path, "rb") as f:
            return f.read()
