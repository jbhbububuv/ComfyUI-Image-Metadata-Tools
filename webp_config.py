"""libwebp 工具路径配置（cwebp / webpmux）。

查找顺序：
1. 环境变量 `WEBP_BIN_DIR`（显式指定，优先级最高）；
2. `PATH` 中的 `cwebp`；
3. Windows 常见安装目录 `%ProgramFiles%\\libwebp*\\bin` 与
   `%ProgramFiles(x86)%\\libwebp*\\bin`（libwebp Windows 发行包解压后）；
4. 都找不到时 `BIN_DIR = ""`，等到实际保存 WebP 时才报错并提示安装/设置。

示例：`WEBP_BIN_DIR=D:\\tools\\libwebp\\bin`（Unix：`/usr/local/bin`）。
"""
import glob
import os
import shutil

_EXE = ".exe" if os.name == "nt" else ""


def _detect_bin_dir():
    """按「环境变量 → PATH → Windows 常见目录」顺序解析 libwebp 的 bin 目录。"""
    env = os.environ.get("WEBP_BIN_DIR")
    if env:
        return env
    found = shutil.which("cwebp")
    if found:
        return os.path.dirname(found)
    if os.name == "nt":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)")]
        for root in roots:
            if not root:
                continue
            for d in sorted(glob.glob(os.path.join(root, "libwebp*", "bin")), reverse=True):
                if os.path.isfile(os.path.join(d, "cwebp.exe")):
                    return d
    return ""


BIN_DIR = _detect_bin_dir()


def _tool_path(name):
    if BIN_DIR:
        path = os.path.join(BIN_DIR, name)
        if os.path.isfile(path):
            return path
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(
        f"未找到 {name}：请安装 libwebp 并将其 bin 目录加入 PATH，"
        f"或设置环境变量 WEBP_BIN_DIR 指向 bin 目录（当前：{BIN_DIR or '未设置'}）"
    )


def get_cwebp_path():
    return _tool_path("cwebp" + _EXE)


def get_webpmux_path():
    return _tool_path("webpmux" + _EXE)
