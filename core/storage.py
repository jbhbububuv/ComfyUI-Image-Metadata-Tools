"""输出目录语义、图片与 latent 联合取号、输出文件名与输入目录枚举。

保存目录约定（本包所有保存节点一致）：
**相对路径相对 ComfyUI 输出目录(output)，留空 = 直接保存在 output 中，绝对路径直接使用。**
"""
import os
import re

import folder_paths


# ==================================================================== 目录与取号
# 保存目录约定（本包所有保存节点一致）：
# **相对路径相对 ComfyUI 输出目录(output)，留空 = 直接保存在 output 中，绝对路径直接使用。**


def resolve_save_dir(path, output_dir):
    """把用户输入当作目录：空串回退 `output_dir`；绝对路径直接使用；相对路径拼到 `output_dir` 下。

    `os.path.isabs` 在 Windows 上同时识别 `D:\\` 与 `D:/` 两种写法；但 `/sub`、`\\sub`
    这类仅以分隔符开头的写法在 Windows 上不算绝对路径，直接交给 `os.path.join` 会重置到
    当前盘符根（`D:\\sub`）——这里先剥掉前导分隔符，按相对 output 的路径处理。
    """
    p = (path or "").strip()
    if not p:
        return output_dir
    if not os.path.isabs(p):
        if p.startswith(("/", "\\")):
            p = p.lstrip("/\\")
        p = os.path.join(output_dir, p)
    return os.path.normpath(p)


def relative_subfolder(directory, output_dir):
    """目录相对 ComfyUI 输出目录的子目录名（`/` 分隔，供前端 `/view?subfolder=` 取图）。

    返回 `""` 的两种情况：目录就是 `output_dir` 本身（或在其之上/之外，如绝对路径填到别处）。
    前端只用 `filename + subfolder + type` 拼取图 URL，`subfolder` 填错就像文件不存在（404）——
    所以宁可回退空串（此时前端按 output 根目录找，通常也找不到），也不要给出带 `..` 的路径。
    """
    try:
        rel = os.path.relpath(os.path.abspath(directory), os.path.abspath(output_dir))
    except ValueError:  # Windows 跨盘符（如 output 在 C:、目录在 D:）时 relpath 抛 ValueError
        return ""
    if os.path.isabs(rel) or rel == ".." or rel.startswith(".." + os.sep):
        return ""
    return "" if rel == "." else rel.replace(os.sep, "/")


def max_index_in_dir(directory, prefix):
    """扫描 directory 下形如 `<prefix>_<数字>...` 的文件，返回其中最大序号；无匹配返回 0。

    匹配语义镜像核心 `folder_paths.get_save_image_path`（`<basename>_<digits>_`），
    并额外兼容无尾下划线的旧文件（`prefix_00001.png`）。前缀里的正则元字符用 `re.escape` 处理。
    """
    if not directory:
        return 0
    try:
        names = os.listdir(directory)
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return 0
    flags = re.IGNORECASE if os.name == "nt" else 0
    pattern = re.compile(r"^" + re.escape(prefix) + r"_(\d+)(?:_|\.|$)", flags)
    best = 0
    for name in names:
        m = pattern.match(name)
        if m:
            best = max(best, int(m.group(1)))
    return best


def joint_next_index(image_dir, latent_dir, prefix):
    """联合取号：N = 1 + max(图片目录最大序号, latent 目录最大序号)；两目录皆无匹配则 N=1。

    保证同一前缀下图片与 latent 使用相同序号（不会出现 latent_2 与 png_3 的错位）。
    """
    return max(
        max_index_in_dir(image_dir, prefix),
        max_index_in_dir(latent_dir, prefix),
    ) + 1


# 文件名里不允许出现的字符（Windows 非法字符 + 控制字符）；路径分隔符也在内，
# 防止用户填写的后缀把文件写到预期目录之外。
_ILLEGAL_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def normalize_filename_suffix(suffix):
    r"""规范化用户填写的文件名后缀；返回空串表示不加后缀。

    - 非法文件名字符（`< > : " / \ | ? *` 与控制字符）替换为 `_`；
    - 去掉首尾空白、下划线、点（避免与 `numbered_filename` 自身插入的 `_` 叠成 `__`，
      也避免 Windows 会静默剥掉的尾随点/空格）。
    """
    if not isinstance(suffix, str):
        return ""
    s = _ILLEGAL_FILENAME_CHARS.sub("_", suffix.strip())
    return s.strip("_. ")


def normalize_filename_prefix(prefix):
    """规范化 `common_prefix`：替换路径分隔符与非法文件名字符，空/非法值回退 `ComfyUI`。

    前缀直接参与 `os.path.join` 与取号扫描，若含 `/`、`\\`、`..` 会把文件写到子目录/目录外，
    且联合取号只扫描目录顶层 → 重复执行会撞号覆盖。这里把非法字符统一换成 `_`，
    去掉首尾空白与尾随点（Windows 不允许），保证前缀永远是单个安全的文件名片段。
    """
    if not isinstance(prefix, str):
        return "ComfyUI"
    s = _ILLEGAL_FILENAME_CHARS.sub("_", prefix.strip()).strip(" .")
    return s or "ComfyUI"


def numbered_filename(prefix, index, ext, suffix=""):
    r"""输出文件名：`<前缀>_<5位序号>_.<扩展名>`（与本包及核心 SaveImage 的命名一致）。

    给了 `suffix` 则做成 `<前缀>_<序号>_<suffix>.<扩展名>`（如 `A_00012_一采.png`），
    供「二采」保存节点区分同一序号下的一采/二采文件。两种形态都能被
    `max_index_in_dir` 的 `^(前缀)_(数字)(?:_|\.|$)` 匹配，故联合取号照常继续。
    """
    if suffix:
        return f"{prefix}_{index:05}_{suffix}.{ext}"
    return f"{prefix}_{index:05}_.{ext}"


def list_input_files(content_types, extensions=None):
    """input 目录下的文件列表（按内容类型与可选扩展名过滤、已排序），用于节点的文件下拉。

    `content_types` 是 MIME 顶层类别（`["image"]` / `["video"]` / `["audio"]` / `["model"]`，
    见 `folder_paths.filter_files_content_types`）；`extensions` 是可选扩展名白名单
    （如 `("png", "webp")`，不带点、不区分大小写）。
    """
    input_dir = folder_paths.get_input_directory()
    files = [f for f in os.listdir(input_dir) if os.path.isfile(os.path.join(input_dir, f))]
    files = folder_paths.filter_files_content_types(files, content_types)
    if extensions:
        wanted = {str(ext).lower().lstrip(".") for ext in extensions}
        files = [f for f in files if f.lower().rsplit(".", 1)[-1] in wanted]
    return sorted(files)
