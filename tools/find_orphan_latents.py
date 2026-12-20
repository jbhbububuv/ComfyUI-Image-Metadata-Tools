#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描两个目录（图片目录 / latent 目录），找出「没有对应图片」的 latent 文件。

判定依据（优先级从高到低）
--------------------------
1. **图片元数据中的 latent 路径为准**（权威）：本包保存的图片会把 latent 的**真实路径**
   写进图片元数据 —— PNG 在 `record_any` 文本块里，WebP 在 XMP 的 `record_any` 字段里，
    AVIF 在 EXIF 的 `record_any:<JSON>` 标签里（与 ComfyUI 内置 AVIF 同格式）。
   只要某张图片的元数据指向某个 latent，该 latent 就视为「有图片对应」，**不再看文件名**。
   这一点对 batch 尤其重要：一次保存多张图只写 **一个** latent
   （`abc_00001_.latent` + `abc_00001_.png`/`abc_00002_.png`/…），
   仅按文件名匹配会把 `abc_00001_.latent` 误判为孤儿。
2. **文件名兜底**：仅在图片**没有**可用 latent 路径元数据时，才按「相对路径去掉扩展名」
   匹配（不区分大小写），与 `<前缀>_<5位序号>_.<扩展名>` 命名约定一致；
   若某条只是「大小写不同」才匹配上（如 `anima_00001_.latent` ↔ `Anima_00001_.png`），
   报告会在末尾额外提示数量与样例，交由人工确认。

因此：图片 A 的元数据指向 L1 时，即使存在与 A 同名的 L2，L2 也会被判定为孤儿
（报告里标注「同名图片的元数据指向别的 latent」）——这就是「以元数据为准」。

用法
----
    python tools/find_orphan_latents.py <图片目录> <latent目录> [选项]

    python tools/find_orphan_latents.py output latents
    python tools/find_orphan_latents.py output latents --json
    python tools/find_orphan_latents.py output latents --move-to latents_orphans

退出码
------
    0 = 未发现孤立 latent
    1 = 发现孤立 latent
    2 = 参数或目录错误

安全说明
--------
默认**只读**：只扫描并打印报告，不改动任何文件。
``--move-to DIR`` 会把孤立文件 **移动** 到指定目录（可恢复、不覆盖同名文件）。
本脚本刻意不提供硬删除功能；确认无用后请自行清理。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys

# 常见图片扩展名 / latent 扩展名（ComfyUI 核心 SaveLatent 与本包节点均用 .latent）
DEFAULT_IMAGE_EXTS = ("png", "webp", "jpg", "jpeg", "bmp", "tif", "tiff", "avif", "gif")
DEFAULT_LATENT_EXTS = ("latent",)

# 元数据里记录 latent 真实路径的键名（见 nodes.py 的 _build_record_any / SaveImageAndLatent）
LATENT_PATH_KEY = "latent_path"

# PNG 文本块来自文件声明的长度不可信：设硬上限，并在读取前用文件剩余大小交叉校验，
# 防止伪造 length 触发巨量内存分配；zTXt 解压同样限长，避免解压炸弹。
_PNG_MAX_CHUNK = 8 * 1024 * 1024
_PNG_MAX_DECOMPRESSED = 8 * 1024 * 1024


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _ext_of(name: str) -> str:
    """取小写扩展名（不含点）；无扩展名返回空串。"""
    return os.path.splitext(name)[1].lstrip(".").lower()


def _parse_exts(value: str | None, default) -> set:
    """解析 `--image-ext png,webp` 形式的逗号/分号分隔扩展名列表。"""
    if not value:
        return {e.lower().lstrip(".") for e in default}
    out = set()
    for part in value.replace(";", ",").split(","):
        p = part.strip().lower().lstrip(".")
        if p:
            out.add(p)
    return out or {e.lower().lstrip(".") for e in default}


def _raw_stem(rel_path: str, mode: str) -> str:
    """取原始大小写的匹配主体：去掉扩展名、统一分隔符。

    mode="relpath" → 用相对路径（含子目录）；mode="basename" → 只用文件名。
    """
    rel = rel_path.replace("\\", "/")
    if mode == "basename":
        rel = rel.rsplit("/", 1)[-1]
    return os.path.splitext(rel)[0]


def _match_key(rel_path: str, mode: str) -> str:
    """生成文件名匹配键：去掉扩展名、统一分隔符、转小写（小写 → 大小写不敏感匹配）。"""
    return _raw_stem(rel_path, mode).lower()


def _norm_abs(path: str) -> str:
    """规范化绝对路径用于比较：abspath + normcase（Windows 下统一分隔符并忽略大小写）。"""
    return os.path.normcase(os.path.abspath(path))


def _human_size(num: float) -> str:
    """把字节数格式化为易读字符串。"""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} TB"


def _walk_files(root: str, exts: set, recursive: bool):
    """遍历 root，返回扩展名命中的文件列表 [(完整路径, 相对路径)]。

    followlinks=False：不跟随符号链接目录，避免递归成环或越界。
    """
    results = []
    if not recursive:
        try:
            names = os.listdir(root)
        except OSError:
            return results
        for name in names:
            full = os.path.join(root, name)
            if os.path.isfile(full) and _ext_of(name) in exts:
                results.append((full, name))
        return results

    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            if _ext_of(name) in exts:
                full = os.path.join(dirpath, name)
                results.append((full, os.path.relpath(full, root)))
    return results


# --------------------------------------------------------------------------- #
# 读取图片元数据里的 latent 路径（不依赖 ComfyUI 运行时）
# --------------------------------------------------------------------------- #
def _png_text_chunks(path: str) -> dict:
    """纯 Python 读取 PNG 的 tEXt/iTXt 文本块。

    只读块头、对非文本块直接 seek 跳过图像数据，因此比让 PIL 打开整张图快得多
    （实测 ~1ms/张，PIL 约 20-35ms/张）；文本块位于 IDAT 之后也能读到。
    """
    out = {}
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return out
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            f.seek(8)
            while True:
                header = f.read(8)
                if len(header) < 8:
                    break
                length = int.from_bytes(header[:4], "big")
                ctype = header[4:8]
                # 块长度完全来自文件头：超过上限或超过剩余字节数（含 4 字节 CRC）即视为畸形，
                # 停止解析而不是按声明长度 f.read() ——否则 30 字节文件也能骗出 4GB 分配。
                if length > _PNG_MAX_CHUNK or length > file_size - f.tell() - 4:
                    break
                if ctype == b"tEXt":
                    data = f.read(length)
                    key, _, value = data.partition(b"\x00")
                    out[key.decode("latin-1")] = value.decode("latin-1")
                elif ctype == b"iTXt":
                    data = f.read(length)
                    key, _, rest = data.partition(b"\x00")
                    try:
                        comp = rest[0] if rest else 1
                        body = rest[2:] if len(rest) > 2 else b""
                        parts = body.split(b"\x00", 2)
                        text = parts[2] if len(parts) > 2 else b""
                        if comp == 0:  # 仅处理未压缩的 iTXt
                            out[key.decode("latin-1")] = text.decode("utf-8", "replace")
                    except Exception:
                        pass
                elif ctype == b"zTXt":
                    data = f.read(length)
                    key, _, rest = data.partition(b"\x00")
                    if rest[:1] == b"\x00":  # 压缩方法 0 = zlib
                        try:
                            import zlib
                            # 限长解压：压缩数据本身合法但解压后可能膨胀到 GB 级（解压炸弹）。
                            dec = zlib.decompressobj()
                            text = dec.decompress(rest[1:], _PNG_MAX_DECOMPRESSED)
                            if dec.eof:
                                out[key.decode("latin-1")] = text.decode("latin-1")
                        except Exception:
                            pass
                else:
                    f.seek(length, os.SEEK_CUR)  # 跳过图像/其它数据
                f.read(4)  # CRC
                if ctype == b"IEND":
                    break
    except OSError:
        pass
    return out


def _webp_xmp_bytes(path: str) -> bytes | None:
    """纯 Python 从 WebP 的 RIFF 容器里取出 XMP 块（PIL 不可用时的兜底）。"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        payload = data[pos + 8:pos + 8 + size]
        if fourcc == b"XMP ":
            return payload
        pos += 8 + size + (size & 1)  # RIFF 块按偶数字节对齐
    return None


def _parse_xmp_json(xmp) -> dict | None:
    """从 XMP 块里取出 <comfy:metadata> 的 JSON 内容（CDATA 包裹）。"""
    if not xmp:
        return None
    data = xmp if isinstance(xmp, bytes) else str(xmp).encode("utf-8", "replace")
    text = data.decode("utf-8", "replace")
    match = re.search(r"<!\[CDATA\[(.*?)\]\]>", text, re.DOTALL)
    if not match:
        match = re.search(r"<comfy:metadata>(.*?)</comfy:metadata>", text, re.DOTALL)
    if not match:
        return None
    try:
        obj = json.loads(match.group(1))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


_AVIF_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,62}$")


def _parse_avif_exif(exif) -> dict:
    """解析 AVIF EXIF 项里的 `键:JSON` 字符串标签（含溢出包 `metadata_extra`）。"""
    out = {}
    if exif is None:
        return out
    try:
        items = list(exif.items())
    except Exception:
        return out
    for _tag, value in items:
        if not isinstance(value, str) or ":" not in value:
            continue
        key, _, rest = value.partition(":")
        key = key.strip()
        if not key or not _AVIF_KEY_RE.match(key):
            continue
        try:
            parsed = json.loads(rest)
        except Exception:
            continue
        if key.lower() == "metadata_extra" and isinstance(parsed, dict):
            for k, v in parsed.items():
                out.setdefault(str(k).lower(), v)
        else:
            out.setdefault(key.lower(), parsed)
    return out


def _pil_metadata(path: str):
    """用 PIL 读取图片的文本块与 XMP（返回 (小写键文本字典, XMP JSON 或 None)）。

    AVIF 没有文本块/XMP：解析 EXIF 的 `键:JSON` 标签合并进 `texts`（值可为 dict）。
    """
    texts = {}
    xmp_obj = None
    try:
        from PIL import Image
    except Exception:
        return texts, None
    try:
        with Image.open(path) as img:
            for key, value in (getattr(img, "text", None) or {}).items():
                texts[str(key)] = value
            for key, value in img.info.items():
                if isinstance(value, str):
                    texts.setdefault(str(key), value)
            xmp_obj = _parse_xmp_json(img.info.get("xmp") or img.info.get("metadata"))
            if (img.format or "").upper() == "AVIF":
                try:
                    for key, value in _parse_avif_exif(img.getexif()).items():
                        texts.setdefault(str(key), value)
                except Exception:
                    pass
    except Exception:
        pass
    return texts, xmp_obj


def _record_any_from_texts(texts: dict):
    """在文本块字典里找 `record_any`（键名大小写不敏感）并解析其 JSON（AVIF EXIF 已是对象）。"""
    for key, value in texts.items():
        if key.lower() == "record_any":
            if isinstance(value, dict):
                return value
            if isinstance(value, str) and value.strip():
                try:
                    obj = json.loads(value)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    return obj
    return None


def _read_record_any(path: str):
    """读取图片元数据中的 `record_any` 字典；读不到返回 None。

    - PNG：`record_any` 以 JSON 字符串存于 tEXt/iTXt 文本块 → 走纯 Python 块扫描（快）；
      未命中时再用 PIL 兜底（应对非常规编码的文本块）。
    - WebP：整包元数据 JSON 存于 XMP 的 CDATA 中，`record_any` 是其中一个键 → PIL 优先，
      取不到再直接解析 RIFF 的 XMP 块。
    - AVIF：元数据写在 EXIF 的 `键:JSON` 标签里（`record_any` 是其中一项）→ PIL 读取即可。
    """
    ext = _ext_of(path)

    if ext == "png":
        texts = _png_text_chunks(path)
        obj = _record_any_from_texts(texts)
        if obj is not None:
            return obj
        if texts:
            return None   # 已读到文本块但没有 record_any → 确定无，不必再开 PIL（省时间）
        texts, _xmp = _pil_metadata(path)   # 块扫描没读到任何文本：用 PIL 兜底
        return _record_any_from_texts(texts)

    texts, xmp_obj = _pil_metadata(path)
    if isinstance(xmp_obj, dict) and isinstance(xmp_obj.get("record_any"), dict):
        return xmp_obj["record_any"]
    if ext == "webp":
        xmp_obj = _parse_xmp_json(_webp_xmp_bytes(path))
        if isinstance(xmp_obj, dict) and isinstance(xmp_obj.get("record_any"), dict):
            return xmp_obj["record_any"]
    return _record_any_from_texts(texts)


def _read_latent_path(path: str) -> str | None:
    """读取图片元数据里的 `record_any.latent_path`；无有效值返回 None。"""
    record_any = _read_record_any(path)
    if not isinstance(record_any, dict):
        return None
    value = record_any.get(LATENT_PATH_KEY)
    # 跳过空值与节点引用（["node_id", socket] 形态）
    if value is None or isinstance(value, (list, tuple, dict)):
        return None
    text = str(value).strip().strip('"').strip("'")
    return text or None


def _candidate_norms(raw: str, latent_dir: str, image_dir: str) -> set:
    """把元数据里的 latent 路径展开成若干候选规范路径，尽量宽容地建立关联。

    绝对路径直接用；相对路径依次尝试相对 latent 目录、图片目录、当前工作目录，
    避免因相对路径写法不同而误判为孤儿 / 误报为“文件缺失”。
    """
    cands = set()
    if os.path.isabs(raw):
        cands.add(_norm_abs(raw))
    else:
        for base in (latent_dir, image_dir, os.getcwd()):
            cands.add(_norm_abs(os.path.join(base, raw)))
        cands.add(_norm_abs(raw))
    return cands


# --------------------------------------------------------------------------- #
# 核心逻辑
# --------------------------------------------------------------------------- #
def scan(image_dir: str, latent_dir: str, image_exts: set, latent_exts: set,
         recursive: bool = True, match: str = "relpath",
         use_metadata: bool = True, progress: bool = False) -> dict:
    """扫描两目录，返回统计与孤立 latent 列表（只读，不修改任何文件）。

    判定顺序：先看图片元数据里的 latent 路径（权威），无元数据的图片才参与文件名匹配。
    """
    images = _walk_files(image_dir, image_exts, recursive)
    latents = _walk_files(latent_dir, latent_exts, recursive)

    name_pool = {}             # 没有 latent 路径元数据的图片：小写 stem -> 原始 stem
    meta_stems = {}            # 有元数据的图片 stem -> 元数据指向的原始路径
    referenced = set()         # 所有元数据指向路径的候选规范形式
    meta_refs = {}             # 原始路径 -> 其候选规范形式集合（用于存在性检查）
    meta_image_count = 0

    total = len(images)
    for index, (full, rel) in enumerate(images, 1):
        if progress and (index % 200 == 0 or index == total):
            print(f"\r读取图片元数据… {index}/{total}", end="", file=sys.stderr, flush=True)
        stem = _match_key(rel, match)
        raw = _read_latent_path(full) if use_metadata else None
        if raw:
            meta_image_count += 1
            meta_stems.setdefault(stem, raw)
            cands = _candidate_norms(raw, latent_dir, os.path.dirname(full))
            referenced |= cands
            meta_refs.setdefault(raw, set()).update(cands)
        else:
            name_pool.setdefault(stem, _raw_stem(rel, match))
    if progress and total:
        print("", file=sys.stderr, flush=True)

    orphans = []
    case_mismatch = []
    for full, rel in sorted(latents, key=lambda x: x[1].lower()):
        stem = _match_key(rel, match)
        if _norm_abs(full) in referenced:
            continue                                   # 元数据指向它 → 有对应图片
        if stem in name_pool:
            image_stem = name_pool[stem]
            if image_stem != _raw_stem(rel, match):
                # 只有大小写不同（Windows 上视为同一文件名，但未必是同一批产物）
                case_mismatch.append((rel, image_stem))
            continue
        if stem in meta_stems:
            reason = "meta_mismatch"                   # 同名图片的元数据指向了别的 latent
        else:
            reason = "no_image"                        # 完全没有对应图片
        try:
            size = os.path.getsize(full)
        except OSError:
            size = 0
        orphans.append({
            "path": os.path.abspath(full),
            "rel": rel,
            "size": size,
            "reason": reason,
            "expected": meta_stems.get(stem),
        })

    # 元数据指向的 latent 是否真的存在于磁盘：所有候选解析都不存在才算“缺失”
    referenced_missing = sorted(
        raw for raw, cands in meta_refs.items()
        if not any(os.path.exists(p) for p in cands)
    )

    return {
        "image_dir": os.path.abspath(image_dir),
        "latent_dir": os.path.abspath(latent_dir),
        "image_count": len(images),
        "latent_count": len(latents),
        "meta_image_count": meta_image_count,
        "meta_reference_count": len(meta_refs),
        "meta_missing_count": len(referenced_missing),
        "meta_missing": referenced_missing[:50],
        "case_mismatch_count": len(case_mismatch),
        "case_mismatch": case_mismatch[:50],
        "orphan_count": len(orphans),
        "orphan_total_size": sum(o["size"] for o in orphans),
        "orphans": orphans,
    }


def _unique_path(path: str) -> str:
    """若 path 已存在，追加 ` (1)`、` (2)` … 直到不冲突，避免覆盖已有文件。"""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 1
    while True:
        cand = f"{stem} ({i}){ext}"
        if not os.path.exists(cand):
            return cand
        i += 1


def _is_within(path: str, root: str) -> bool:
    """path 是否等于/位于 root 之内（跨盘符返回 False）。"""
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def move_orphans(orphans, target_root: str):
    """把孤立文件移动到 target_root（保留相对目录结构），返回 (已移动列表, 失败列表)。"""
    moved = []
    failed = []
    for item in orphans:
        try:
            dst = os.path.join(target_root, item["rel"])
            parent = os.path.dirname(dst)
            if parent:
                os.makedirs(parent, exist_ok=True)
            dst = _unique_path(dst)
            shutil.move(item["path"], dst)
            moved.append(dst)
        except Exception as exc:  # 单个文件失败不中断其余移动，最后统一报告
            failed.append((item["path"], str(exc)))
    return moved, failed


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def _print_report(result: dict, quiet: bool, moved=None):
    """打印人类可读报告。"""
    if not quiet:
        meta_note = ""
        if result["meta_image_count"]:
            meta_note = f"（其中 {result['meta_image_count']} 个元数据含 latent 路径，以其为准）"
        print(f"图片目录 : {result['image_dir']}")
        print(f"latent目录: {result['latent_dir']}")
        print(f"图片文件 : {result['image_count']} 个{meta_note}    latent 文件: {result['latent_count']} 个")
        print("-" * 72)

    if result["orphan_count"]:
        print(f"发现 {result['orphan_count']} 个没有对应图片的 latent 文件：")
        for i, item in enumerate(result["orphans"], 1):
            note = ""
            if item["reason"] == "meta_mismatch" and item["expected"]:
                note = f"   [同名图片的元数据指向: {item['expected']}]"
            print(f"  {i:>4}. {item['rel']}    ({_human_size(item['size'])}){note}")
        print("-" * 72)
        print(f"合计: {result['orphan_count']} 个, {_human_size(result['orphan_total_size'])}")
    else:
        print("未发现没有对应图片的 latent 文件。")

    if result["meta_missing_count"]:
        print(f"提示: 有 {result['meta_missing_count']} 个图片元数据指向的 latent 在磁盘上不存在"
              f"（例如: {result['meta_missing'][0]}）。")

    if result["case_mismatch_count"]:
        sample_lat, sample_img = result["case_mismatch"][0]
        print(f"提示: 有 {result['case_mismatch_count']} 个 latent 是按「仅大小写不同」的文件名匹配上的"
              f"（例如 {sample_lat} ↔ {sample_img}），请确认是否属于同一批产物。")

    if moved:
        print(f"已移动到目录: {result['moved_to']}")
        for path in moved:
            print(f"  -> {os.path.relpath(path, result['moved_to'])}")
    if result.get("move_planned") is not None:
        print(f"预演：将移动 {len(result['move_planned'])} 个文件到目录: {result['moved_to']}（未实际移动）")
        for rel in result["move_planned"]:
            print(f"  -> {rel}")
    for path, err in result.get("move_failed") or []:
        print(f"[移动失败] {path}: {err}", file=sys.stderr)


def main(argv=None) -> int:
    # Windows 控制台默认可能不是 UTF-8，尽量切到 UTF-8 以免中文乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        prog="find_orphan_latents.py",
        description="扫描图片目录与 latent 目录，找出没有对应图片的 latent 文件（默认只读不改动）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "判定依据：优先看图片元数据里的 latent 路径（PNG 的 record_any 文本块 /\n"
            "WebP 的 XMP），以其为准；只有没有该元数据的图片才按文件名匹配。\n"
            "文件名匹配默认按相对路径去扩展名（不区分大小写），与 <前缀>_<5位序号>_.<扩展名>\n"
            "一致；目录结构不一致时可用 --match basename。\n\n"
            "退出码：0=无孤立文件  1=发现孤立文件  2=参数/目录错误"
        ),
    )
    parser.add_argument("image_dir", help="图片目录（png/webp/... 所在目录）")
    parser.add_argument("latent_dir", help="latent 目录（.latent 所在目录）")
    parser.add_argument(
        "--no-recursive", dest="recursive", action="store_false",
        help="只扫描目录第一层，不递归子目录（默认递归）",
    )
    parser.add_argument(
        "--no-metadata", dest="use_metadata", action="store_false",
        help="忽略图片元数据，只按文件名匹配（默认优先以元数据里的 latent 路径为准）",
    )
    parser.add_argument(
        "--match", choices=("relpath", "basename"), default="relpath",
        help="文件名匹配方式：relpath=按相对路径（默认）；basename=只按文件名",
    )
    parser.add_argument("--image-ext", default=None,
                        help="图片扩展名，逗号分隔；默认 " + ",".join(DEFAULT_IMAGE_EXTS))
    parser.add_argument("--latent-ext", default=None,
                        help="latent 扩展名，逗号分隔；默认 " + ",".join(DEFAULT_LATENT_EXTS))
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--move-to", metavar="DIR", default=None,
                        help="把孤立文件移动到 DIR（保留相对结构、不覆盖同名文件）；不指定则只报告")
    parser.add_argument("--dry-run", action="store_true",
                        help="配合 --move-to：只列出将移动的文件，不实际移动")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="配合 --move-to：跳过交互确认（非交互环境实际移动时必须显式指定）")
    parser.add_argument("-q", "--quiet", action="store_true", help="精简输出（--json 时自动精简）")
    args = parser.parse_args(argv)

    for label, path in (("图片目录", args.image_dir), ("latent目录", args.latent_dir)):
        if not os.path.isdir(path):
            print(f"错误：{label} 不存在或不是目录：{path}", file=sys.stderr)
            return 2

    result = scan(
        args.image_dir,
        args.latent_dir,
        _parse_exts(args.image_ext, DEFAULT_IMAGE_EXTS),
        _parse_exts(args.latent_ext, DEFAULT_LATENT_EXTS),
        recursive=args.recursive,
        match=args.match,
        use_metadata=args.use_metadata,
        progress=(not args.quiet and not args.json),
    )

    moved = None
    if args.move_to and result["orphans"]:
        # 目标落在被扫描的图片/latent 目录内 → 移过去下次还会被当成孤立文件（且相对路径逐级叠加）
        if _is_within(args.move_to, args.image_dir) or _is_within(args.move_to, args.latent_dir):
            print("错误：--move-to 目标目录不能位于被扫描的图片目录或 latent 目录内："
                  f"{os.path.abspath(args.move_to)}", file=sys.stderr)
            return 2
        result["moved_to"] = os.path.abspath(args.move_to)
        if args.dry_run:
            result["move_planned"] = [item["rel"] for item in result["orphans"]]
        else:
            if not args.yes:
                if not sys.stdin.isatty():
                    print("错误：--move-to 移动文件需要确认；非交互环境请显式加 --yes。", file=sys.stderr)
                    return 2
                print(f"即将移动 {result['orphan_count']} 个孤立文件到：{result['moved_to']}")
                try:
                    answer = input("确认执行请输入 yes：").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print("\n未读取到确认输入，已取消，未移动任何文件。", file=sys.stderr)
                    return 2
                if answer != "yes":
                    print("已取消，未移动任何文件。")
                    return 1
            os.makedirs(args.move_to, exist_ok=True)
            moved, failed = move_orphans(result["orphans"], args.move_to)
            result["move_failed"] = failed

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_report(result, quiet=args.quiet, moved=moved)

    return 1 if result["orphan_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
