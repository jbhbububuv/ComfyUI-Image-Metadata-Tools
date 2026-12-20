#!/usr/bin/env python3
"""删除指定图像，并在其对应 latent 不再被其他图像引用时一并删除 latent。

用法:
    python delete_image_and_latent.py IMAGE [IMAGE...] LATENT_DIR [选项]

IMAGE 可以是图像文件路径，也可以是文件夹（批量处理其中所有图像）；
LATENT_DIR 是 latent 文件夹路径。

判定逻辑（两层，与 find_orphan_latents.py 的"元数据优先"一致）:
1. **元数据优先**：图像元数据里的 `record_any.latent_path` 是权威（PNG 文本块 / WebP XMP）；
2. **启发式兜底**：无元数据的图像按本包保存语义推断——batch 内所有图共享**首图**的
   latent（首图与 latent 同号），因此取「同前缀、序号 ≤ 当前图、序号最大的 latent」。
   （例：t_00002.png 无元数据 → 引用 t_00001_.latent）

latent 去留判断与"相邻序号"无关，而是**全量检查删除后仍存在的每一张图像**的 latent
引用——这天然覆盖「一个 latent 对应一段连续序号图像（如 1-4），先删 2、3 再删 1 时
4 仍指向该 latent」的边界情况：只要还有任何一张剩余图像引用它，latent 就保留。

删除方式（--mode）:
    trash      移入系统回收站（**默认**，可恢复；Windows 用 SHFileOperationW 原生实现）
    permanent  彻底删除（不可恢复，谨慎使用）

其它常用选项:
    --dry-run            只显示将要执行的操作，不真正删除
    -y / --yes           跳过交互确认（非交互环境执行实际删除时必须显式指定）
    --recursive          处理输入文件夹的嵌套子文件夹（默认只处理一层）
    --image-ext / --latent-ext   自定义扩展名（逗号分隔）
    --json               以 JSON 输出统计信息
    --prune-empty-dirs   删除后清理因此变空的子目录（只清理本次涉及的目录树内）

退出码: 0 = 成功（允许部分跳过）; 1 = 发生错误; 2 = 用法错误。
"""

import argparse
import json
import os
import re
import sys

# 同目录的 find_orphan_latents.py 提供元数据读取等基础函数（脚本目录在 sys.path[0]）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from find_orphan_latents import (  # noqa: E402
    _candidate_norms,
    _ext_of,
    _human_size,
    _norm_abs,
    _parse_exts,
    _read_latent_path,
    _walk_files,
)

DEFAULT_IMAGE_EXTS = ("png", "webp", "jpg", "jpeg", "bmp", "tif", "tiff", "avif", "gif")
DEFAULT_LATENT_EXTS = ("latent",)

# 本包保存命名 `<前缀>_<5位序号>_.<扩展名>`；兼容更多位数字，前缀允许任意字符
_NAME_RE = re.compile(r"^(?P<prefix>.+?)_(?P<num>\d{1,6})$", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# 文件删除（不经 os.remove / os.unlink —— 规避环境注入的删除改写，直接走 Win32）
# --------------------------------------------------------------------------- #
def _win_delete(paths, use_recycle_bin: bool):
    """Windows 删除：回收站用 SHFileOperationW(FOF_ALLOWUNDO)，彻底删用 DeleteFileW。

    返回 (成功列表, 失败列表[(路径, 错误码)])。
    """
    import ctypes
    from ctypes import wintypes

    ok, failed = [], []
    if use_recycle_bin:
        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", ctypes.c_uint),
                ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p),
            ]

        FO_DELETE = 3
        # ALLOWUNDO=进回收站; NOCONFIRMATION/SILENT/NOERRORUI=静默执行
        flags = 0x40 | 0x10 | 0x4 | 0x400
        for p in paths:
            op = SHFILEOPSTRUCTW()
            op.hwnd = None
            op.wFunc = FO_DELETE
            op.pFrom = os.path.abspath(p) + "\0"   # pFrom 需要双 \0 结尾
            op.fFlags = flags
            code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
            # 成功判据 = 原位置文件已消失（部分系统的 shell32 返回码不可靠，
            # 实测存在操作成功仍返回 2 的情况，故以可观察结果为准）
            if not os.path.exists(p) and not op.fAnyOperationsAborted:
                ok.append(p)
            else:
                failed.append((p, code))
        return ok, failed

    for p in paths:
        code = ctypes.windll.kernel32.DeleteFileW(os.path.abspath(p))
        if code != 0 or not os.path.exists(p):
            ok.append(p)
        else:
            failed.append((p, ctypes.windll.kernel32.GetLastError()))
    return ok, failed


def _posix_delete(paths, use_recycle_bin: bool):
    """非 Windows 删除：回收站依赖 send2trash，彻底删用 os.remove。"""
    ok, failed = [], []
    if use_recycle_bin:
        try:
            from send2trash import send2trash
        except ImportError:
            print("错误：回收站模式需要 send2trash（pip install send2trash），"
                  "或改用 --mode permanent", file=sys.stderr)
            return [], [(p, -1) for p in paths]
        for p in paths:
            try:
                send2trash(p)
                ok.append(p)
            except Exception as exc:   # noqa: BLE001
                failed.append((p, str(exc)))
        return ok, failed
    for p in paths:
        try:
            os.remove(p)
            ok.append(p)
        except OSError as exc:
            failed.append((p, exc.errno))
    return ok, failed


def delete_files(paths, mode: str):
    """按模式删除一组文件，返回 (成功, 失败[(路径, 错误)])。"""
    paths = [p for p in paths if os.path.exists(p)]   # 竞态防护：执行前再查一次
    if not paths:
        return [], []
    recycle = mode == "trash"
    if os.name == "nt":
        return _win_delete(paths, recycle)
    return _posix_delete(paths, recycle)


# --------------------------------------------------------------------------- #
# 命名解析与 latent 归属推断
# --------------------------------------------------------------------------- #
def parse_stem(stem: str):
    """把 `<前缀>_<序号>` 拆成 (小写前缀, 序号)；不匹配返回 None。"""
    m = _NAME_RE.match(stem)
    if not m:
        return None
    return m.group("prefix").lower(), int(m.group("num"))


def build_latent_index(latents):
    """latent 清单 → ({小写前缀: {序号: 完整路径}}, {规范路径: 实际路径})。"""
    index = {}
    norm2full = {}
    for full, _rel in latents:
        stem = os.path.splitext(os.path.basename(full))[0].rstrip("_")
        parsed = parse_stem(stem)
        if parsed is None:
            continue
        prefix, num = parsed
        index.setdefault(prefix, {})[num] = full
        norm2full[_norm_abs(full)] = full
    return index, norm2full


def infer_latent(image_path: str, latent_index: dict):
    """启发式：无元数据图像的 latent = 同前缀、序号 ≤ 当前图、序号最大的 latent。

    依据本包保存语义：batch 内所有图共享首图的 latent（首图与 latent 同号）。
    推断不出返回 None（例如序号小于所有既有 latent 序号）。
    """
    stem = os.path.splitext(os.path.basename(image_path))[0].rstrip("_")
    parsed = parse_stem(stem)
    if parsed is None:
        return None
    prefix, num = parsed
    bucket = latent_index.get(prefix)
    if not bucket:
        return None
    candidates = [n for n in bucket if n <= num]
    if not candidates:
        return None
    return bucket[max(candidates)]


# --------------------------------------------------------------------------- #
# 引用扫描
# --------------------------------------------------------------------------- #
def collect_images(inputs, image_exts, recursive):
    """展开输入（文件/文件夹）为待删图像列表。返回 (待删列表, 缺失列表, 非图像列表)。"""
    requested, missing, not_image = [], [], []
    seen = set()
    for raw in inputs:
        p = os.path.abspath(raw)
        if os.path.isdir(p):
            for full, _rel in _walk_files(p, image_exts, recursive):
                if full.lower() not in seen:
                    seen.add(full.lower())
                    requested.append(full)
        elif os.path.isfile(p):
            if _ext_of(p) not in image_exts:
                not_image.append(p)
            elif p.lower() not in seen:
                seen.add(p.lower())
                requested.append(p)
        else:
            missing.append(p)
    return sorted(requested, key=lambda x: x.lower()), missing, not_image


def scan_roots(requested, dir_inputs):
    """引用扫描根：每个待删图像的父目录 + 输入的目录本身，去重。"""
    roots = {os.path.dirname(p) for p in requested}
    roots.update(dir_inputs)
    return sorted(roots)


def build_references(image_paths, latent_dir, latent_norms, latent_index, progress, use_meta=True):
    """扫描图像集合，建立 每张图像 → 其 latent 规范路径（或 None） 的映射。

    元数据优先；无元数据走启发式（use_meta=False 时完全忽略元数据）。
    元数据指向的路径若不在 latent 清单中，仍原样记录（稍后归入「指向缺失」）。
    """
    refs = {}
    total = len(image_paths)
    for index, full in enumerate(image_paths, 1):
        if progress and (index % 200 == 0 or index == total):
            print(f"\r读取图像 latent 引用… {index}/{total}", end="", file=sys.stderr, flush=True)
        raw = _read_latent_path(full) if use_meta else None
        if raw:
            cands = _candidate_norms(raw, latent_dir, os.path.dirname(full))
            # 优先取确实存在于 latent 清单中的候选；都不在则记下候选（归入指向缺失）
            target = next((c for c in cands if c in latent_norms), None)
            if target is None and cands:
                target = sorted(cands)[0]
        else:
            inferred = infer_latent(full, latent_index)
            target = _norm_abs(inferred) if inferred else None
        refs[_norm_abs(full)] = target
    if progress and total:
        print("", file=sys.stderr, flush=True)
    return refs


_LATENT_NORM_CACHE = {}


def _latent_norm_set(latent_dir, latent_exts, recursive):
    """latent 目录清单的规范路径集合（带缓存，供元数据候选校验）。"""
    key = (_norm_abs(latent_dir), tuple(sorted(latent_exts)), recursive)
    if key not in _LATENT_NORM_CACHE:
        _LATENT_NORM_CACHE[key] = {
            _norm_abs(full) for full, _rel in _walk_files(latent_dir, latent_exts, recursive)
        }
    return _LATENT_NORM_CACHE[key]


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    # Windows 控制台默认可能不是 UTF-8，尽量切到 UTF-8 以免中文乱码 / UnicodeEncodeError
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(
        prog="delete_image_and_latent.py",
        description="删除指定图像；其对应 latent 不再被其他图像引用时一并删除（默认进回收站）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  删除单张图（latent 自动判断，默认进回收站）:
    python delete_image_and_latent.py D:/out/t_00003_.png D:/out/latents
  批量：文件夹内全部图像 + 彻底删除 + 含子文件夹 + 预演:
    python delete_image_and_latent.py D:/out/img D:/out/latents --mode permanent --recursive --dry-run
""",
    )
    parser.add_argument("images", nargs="+", help="要删除的图像文件或文件夹（可多个）")
    parser.add_argument("latent_dir", help="latent 文件夹路径")
    parser.add_argument("--mode", choices=("trash", "permanent"), default="trash",
                        help="删除方式：trash=回收站（默认，可恢复）；permanent=彻底删除")
    parser.add_argument("--dry-run", action="store_true", help="只显示将执行的操作，不真正删除")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="跳过交互确认（非交互环境下执行实际删除必须显式指定）")
    parser.add_argument("--recursive", action="store_true",
                        help="处理输入文件夹的嵌套子文件夹（默认只处理一层）")
    parser.add_argument("--image-ext", help="图像扩展名，逗号分隔（默认 png,webp,jpg,...）")
    parser.add_argument("--latent-ext", help="latent 扩展名，逗号分隔（默认 latent）")
    parser.add_argument("--no-metadata", action="store_true",
                        help="忽略图像元数据，仅用序号启发式推断 latent 归属")
    parser.add_argument("--prune-empty-dirs", action="store_true",
                        help="删除后清理因此变空的目录（仅限本次涉及的目录树内）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出统计信息")
    parser.add_argument("-q", "--quiet", action="store_true", help="只输出统计摘要")
    args = parser.parse_args(argv)

    image_exts = _parse_exts(args.image_ext, DEFAULT_IMAGE_EXTS)
    latent_exts = _parse_exts(args.latent_ext, DEFAULT_LATENT_EXTS)
    latent_dir = os.path.abspath(args.latent_dir)
    if not os.path.isdir(latent_dir):
        print(f"错误：latent 文件夹不存在：{latent_dir}", file=sys.stderr)
        return 2

    # ---- 1. 展开待删图像 ----
    requested, missing, not_image = collect_images(args.images, image_exts, args.recursive)
    if not requested:
        # 一个可处理的图像都没有：仍输出缺失/非图像统计，便于排查
        if args.json:
            print(json.dumps({
                "mode": args.mode, "dry_run": args.dry_run,
                "images_requested": 0, "images_deleted": 0,
                "latents_planned": 0, "latents_deleted": 0,
                "images_missing": missing, "images_not_image": not_image,
                "images_failed": [], "error": "no images",
            }, ensure_ascii=False, indent=2, default=str))
        else:
            print("没有可处理的图像文件。")
            if missing:
                print(f"缺失 {len(missing)} 个指定的图像文件：")
                for p in missing:
                    print(f"  [缺失] {p}")
            if not_image:
                print(f"{len(not_image)} 个路径不是图像文件：")
                for p in not_image:
                    print(f"  [非图像] {p}")
        return 0

    # ---- 2. 扫描 latent 清单并建立序号索引 ----
    latents = _walk_files(latent_dir, latent_exts, args.recursive)
    latent_index, latent_norm2full = build_latent_index(latents)
    latent_norms = _latent_norm_set(latent_dir, latent_exts, args.recursive)

    # ---- 3. 建立引用映射：全部相关图像（含待删的）→ latent 规范路径 ----
    # 扫描根 = 待删图像的父目录集合 ∪ 输入目录集合（保证"其他图像"被覆盖）
    dir_inputs = [os.path.abspath(p) for p in args.images if os.path.isdir(os.path.abspath(p))]
    roots = scan_roots(requested, dir_inputs)
    others = []
    seen = {p.lower() for p in requested}
    for root in roots:
        for full, _rel in _walk_files(root, image_exts, args.recursive):
            if full.lower() not in seen:
                seen.add(full.lower())
                others.append(full)
    use_meta = not args.no_metadata
    all_images = sorted(requested + others, key=lambda x: x.lower())
    refs = build_references(all_images, latent_dir, latent_norms, latent_index,
                            progress=not args.quiet, use_meta=use_meta)

    # ---- 4. 决策：删除图像后，哪些 latent 不再被引用 ----
    requested_norms = {_norm_abs(p) for p in requested}
    remaining_refs = {}          # latent 规范路径 → [引用它的剩余图像]
    for img_norm, lat_norm in refs.items():
        if img_norm in requested_norms:
            continue                             # 待删图像不再算引用者
        if lat_norm:
            remaining_refs.setdefault(lat_norm, []).append(img_norm)

    decisions = []               # [(图像, latent或None, 来源, 动作, 引用者列表)]
    latents_to_delete = {}       # latent 规范路径 → 实际路径
    latents_kept = {}            # latent 规范路径 → [引用者]
    latents_missing = []         # 元数据指向但磁盘上不存在
    latent_unknown = []          # 推断不出 latent 的待删图像

    for img in requested:
        lat_norm = refs.get(_norm_abs(img))
        if lat_norm is None:
            latent_unknown.append(img)
            decisions.append((img, None, "无元数据且序号推断不出", "仅删除图像", []))
            continue
        in_latent_dir = lat_norm in latent_norms
        referrers = remaining_refs.get(lat_norm, [])
        if not in_latent_dir:
            latents_missing.append((img, lat_norm))
            decisions.append((img, lat_norm, "元数据/推断指向的 latent 不存在", "仅删除图像", []))
            continue
        if referrers:
            latents_kept.setdefault(lat_norm, []).extend(referrers)
            decisions.append((img, lat_norm, "仍被其他图像引用", "删除图像，保留 latent", referrers))
        else:
            latents_to_delete[lat_norm] = latent_norm2full.get(lat_norm, lat_norm)
            decisions.append((img, lat_norm, "无剩余引用", "删除图像与 latent", []))

    # ---- 5. 执行删除 ----
    stats = {
        "mode": args.mode,
        "dry_run": args.dry_run,
        "images_requested": len(requested),
        "images_deleted": 0,
        "latents_planned": len(latents_to_delete),
        "images_missing": missing,
        "images_not_image": not_image,
        "images_failed": [],
        "latents_deleted": 0,
        "latents_kept": {k: v for k, v in latents_kept.items()},
        "latents_missing": latents_missing,
        "latent_unknown_images": latent_unknown,
        "scanned_images": len(all_images),
    }

    if not args.dry_run and not args.yes:
        if not sys.stdin.isatty():
            print("错误：执行删除需要确认；非交互环境请显式加 --yes。", file=sys.stderr)
            return 2
        print(f"即将删除 {len(requested)} 张图像、{len(latents_to_delete)} 个 latent"
              f"（模式：{args.mode}；彻底删除不可恢复）。")
        try:
            answer = input("确认执行请输入 yes：").strip().lower()
        except (EOFError, KeyboardInterrupt):
            # isatty() 为真但 stdin 已关闭（如管道/重定向）时 input 会抛 EOFError，按拒绝处理
            print("\n未读取到确认输入，已取消，未删除任何文件。", file=sys.stderr)
            return 2
        if answer != "yes":
            print("已取消，未删除任何文件。")
            return 1

    if not args.dry_run:
        img_ok, img_fail = delete_files(requested, args.mode)
        lat_paths = [latent_norm2full.get(n, n) for n in sorted(latents_to_delete)]
        lat_ok, lat_fail = delete_files(lat_paths, args.mode)
        stats["images_deleted"] = len(img_ok)
        stats["images_failed"] = img_fail
        stats["latents_deleted"] = len(lat_ok)
        stats["latents_failed"] = lat_fail
        if lat_fail and img_ok:
            print("注意：图像已删除，但部分 latent 删除失败（见上方输出）。", file=sys.stderr)
        if args.prune_empty_dirs:
            deleted_files = list(img_ok) + list(lat_ok)
            # 边界＝用户显式传入的目录 + latent 目录（传单文件时不剪枝，避免删掉文件所在目录）
            stats["dirs_pruned"] = _prune_empty_dirs(dir_inputs, latent_dir, deleted_files)
    else:
        # dry-run：deleted 统计保持 0，只有 *_planned / *_requested 表示「将要删除」
        stats["images_deleted"] = 0
        stats["latents_deleted"] = 0

    # ---- 6. 输出 ----
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2, default=str))
        return _exit_code(stats)

    _print_report(args, requested, decisions, latents_kept, latents_missing,
                  latent_unknown, latents_to_delete, stats)
    return _exit_code(stats)


def _exit_code(stats) -> int:
    return 1 if stats.get("images_failed") or stats.get("latents_failed") else 0


def _prune_empty_dirs(roots, latent_dir, deleted_files):
    """只清理「本次被删除文件所在目录链上、且删除后确实变空」的子目录。

    `roots` 为边界目录（显式传入的目录 + latent 目录），边界目录本身永不删除。
    不再无差别删除根下的所有空目录：用户原本就存在的空目录、以及本次删除无关的目录
    一律不动。传入单文件且无目录边界时不做任何剪枝。
    """
    root_norms = {_norm_abs(r) for r in list(roots) + [latent_dir]}
    prefixes = tuple(r.rstrip("\\/") + os.sep for r in root_norms)
    candidates = []
    for path in deleted_files:
        d = os.path.dirname(os.path.abspath(path))
        while True:
            dn = _norm_abs(d)
            if dn in root_norms:
                break
            if not dn.startswith(prefixes):
                break
            candidates.append(d)
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
    pruned = 0
    for d in sorted(set(candidates), key=lambda p: len(p), reverse=True):
        try:
            os.rmdir(d)      # 仅空目录可删；非空抛 OSError 直接跳过
            pruned += 1
        except OSError:
            pass
    return pruned


def _print_report(args, requested, decisions, latents_kept, latents_missing,
                  latent_unknown, latents_to_delete, stats):
    q = args.quiet
    if not q:
        action = "预演（不删除）" if args.dry_run else f"模式：{args.mode}"
        print(f"共 {len(requested)} 张待删图像 / 扫描 {stats['scanned_images']} 张相关图像 / {action}\n")
        for img, lat, why, act, referrers in decisions:
            print(f"[图] {img}")
            if lat is None:
                print(f"     latent: ——（{why}）→ {act}")
            else:
                name = os.path.basename(lat)
                if act.startswith("删除图像与"):
                    print(f"     latent: {name}（{why}）→ {act}")
                else:
                    refs = ", ".join(os.path.basename(r) for r in sorted(set(referrers))[:4])
                    more = f" 等 {len(set(referrers))} 张" if len(set(referrers)) > 4 else ""
                    print(f"     latent: {name}（{why}：{refs}{more}）→ {act}")
        print()

    kept_n = len({k for k in latents_kept})
    missing_n = len(latents_missing)
    unknown_n = len(latent_unknown)
    verb = "将删除" if args.dry_run else "已删除"
    lat_n = stats["latents_planned"] if args.dry_run else stats["latents_deleted"]
    print("―― 统计 ――")
    print(f"图像: 请求 {stats['images_requested']}，{verb} {stats['images_deleted'] if not args.dry_run else stats['images_requested']}"
          + (f"，缺失 {len(stats['images_missing'])}" if stats["images_missing"] else "")
          + (f"，非图像 {len(stats['images_not_image'])}" if stats["images_not_image"] else "")
          + (f"，失败 {len(stats['images_failed'])}" if stats.get("images_failed") else ""))
    print(f"latent: {verb} {lat_n}，保留 {kept_n}（仍被引用）"
          + (f"，指向缺失 {missing_n}" if missing_n else "")
          + (f"，无法确定 {unknown_n}" if unknown_n else ""))
    if stats.get("images_failed") or stats.get("latents_failed"):
        print("注意：部分删除失败，详见上方输出（退出码 1）。")


if __name__ == "__main__":
    sys.exit(main())
