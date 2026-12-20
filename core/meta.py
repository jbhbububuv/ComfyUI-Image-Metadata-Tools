"""`record_any` 容器 + 元数据载体（本包写到图片里的元数据由本模块统一建模）。

- `record_any` 容器：本包记录的**所有内容**都在一个顶层元数据键下，避免占用工作流 `prompt` 键；
- 载体三种：**WebP** 写标准 XMP 块（`build_xmp_packet` + `webpmux -set xmp`）；
  **PNG** 用 `PIL.PngImagePlugin.PngInfo` 写 tEXt 文本块；
  **AVIF** 写 EXIF 项（`core.avif` 注入：`prompt` → tag `0x0110`，其余键从 `0x010F` 递减，
  值形如 `"<键>:<JSON>"`；本模块 `parse_avif_exif` 读回）；
- 组装入口（复用点）：`collect_metadata_dict`（WebP/AVIF 字典）与 `build_png_info`（PNG 文本块）；
- `OWN_METADATA_KEYS` / `pick_own_metadata`：区分「本包添加的键」与「ComfyUI 自动保存的键」。
"""
import json
import re

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .values import is_blank, is_link, publish_safe


# ================================================================== record_any 容器
# 本包记录的**所有内容**都放在**一个顶层元数据键 `record_any`** 下，避免占用工作流
# `prompt` 键。本节是该容器的唯一建模点。

# 以第一个 = 或 : 为分隔；字段名限 64 字符内（值中可再含 = / :，如 `url=http://x`）
FIELD_ENTRY_RE = re.compile(r"^\s*([^=:]{1,64}?)\s*[=:]\s*(.*)$", re.DOTALL)


def parse_field_entry(value):
    """解析一行 `字段名=值`（也容忍 `字段名: 值`），返回 (字段名, 安全值) 或 None。"""
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    m = FIELD_ENTRY_RE.match(value)
    if not m:
        return None
    name = m.group(1).strip()
    if not name:
        return None
    return name, publish_safe(m.group(2).strip())


def build_record_any(any_value=None, field_name="", latent_path="", prompt=""):
    """构建 RecordAny 容器：有名字的进字典，无名字的进 default 列表；跳过节点引用与空值。

    改动容器结构应只改这里——各记录节点与保存节点的自动拾取都复用本函数。
    """
    container = {}
    defaults = []
    name = (field_name or "").strip()
    if not is_blank(any_value) and not is_link(any_value):
        if name:
            container[name] = publish_safe(any_value)
        else:
            defaults.append(publish_safe(any_value))
    if not is_blank(latent_path) and not is_link(latent_path):
        container["latent_path"] = publish_safe(latent_path)
    if not is_blank(prompt) and not is_link(prompt):
        container["prompt"] = publish_safe(prompt)
    if defaults:
        container["default"] = defaults
    return container


# ====================================================================== 元数据载体
# 三种载体：
# - **WebP**：无 tEXt 文本块，元数据写入标准 **XMP 块**（`build_xmp_packet` + `webpmux -set xmp`）；
# - **PNG**：用 `PIL.PngImagePlugin.PngInfo` 写成 tEXt 文本块；
# - **AVIF**：写 EXIF 项（与 ComfyUI 内置 `SaveImageAdvanced` 的 avif 分支同一格式，
#   `core.avif._avif_exif` 写入，本模块 `parse_avif_exif` 读回）。
# 组装入口是本节的复用点：三个保存节点原先各自手拼元数据字典 / PngInfo，
# 现在统一走 `collect_metadata_dict` 与 `build_png_info`，保证键布局与核心 SaveImage 一致。

# XMP 里 <comfy:metadata> 的内容（优先取其中 CDATA 内容，支持被拆成多段的 CDATA）
_META_RE = re.compile(r"<comfy:metadata>(.*?)</comfy:metadata>", re.DOTALL)
_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
_CDATA_ESCAPE_END = "]]]]><![CDATA[>"

# 本包**自己添加**的顶层元数据键：
# - `record_any`：记录节点（`RecordImageMetadata` / `RecordMetadataFields`）与各保存节点写入；
# - `custom_metadata`：记录节点的 `record_any_json` 接到保存节点的 `metadata` 入参时写入。
# 除此之外 PNG/WebP 里还有一堆 **ComfyUI 自动保存**的键（`prompt` = API 工作流、
# `workflow` = 前端图、`client_id` 等 `extra_pnginfo` 项），它们不是本包数据——
# `ViewImageMetadata` 的「仅显示本包数据」按本元组过滤（见 `pick_own_metadata`）。
OWN_METADATA_KEYS = ("record_any", "custom_metadata")


def build_xmp_packet(metadata_str):
    """把元数据 JSON 包进标准 XMP，用 CDATA 避免 XML 转义问题。

    CDATA 内的 `]]>` 会提前结束区段 → 标准做法是拆成多段 CDATA 再拼接
    （`]]>` → `]]]]><![CDATA[>`），保证生成的 XMP 始终是合法 XML。
    """
    safe_str = metadata_str.replace("]]>", _CDATA_ESCAPE_END)
    return (
        b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="ComfyUI-Image-Metadata-Tools">\n'
        b'  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        b'    <rdf:Description rdf:about="" xmlns:comfy="http://comfyui.webp.metadata/">\n'
        + b"      <comfy:metadata><![CDATA["
        + safe_str.encode("utf-8", "replace")
        + b"]]></comfy:metadata>\n"
        + b"    </rdf:Description>\n"
        + b"  </rdf:RDF>\n"
        + b"</x:xmpmeta>\n"
        + b'<?xpacket end="w"?>'
    )


def parse_xmp_metadata(xmp):
    """从 XMP 块里取出 `<comfy:metadata>` 内的 JSON 内容。

    只认 `<comfy:metadata>` 标签内的内容（避免误取第三方 XMP 里其它 CDATA 块）；
    解析失败时返回原始字符串（而非 None），便于调用方展示未识别的 XMP。
    """
    if not xmp:
        return None
    data = xmp if isinstance(xmp, bytes) else str(xmp).encode("utf-8", "replace")
    text = data.decode("utf-8", "replace")
    m = _META_RE.search(text)
    if not m:
        return None
    body = m.group(1).strip()
    if body.startswith("<![CDATA[") and body.endswith("]]>"):
        content = body[len("<![CDATA["):-len("]]>")].replace(_CDATA_ESCAPE_END, "]]>")
    else:
        parts = _CDATA_RE.findall(body)
        content = "".join(parts) if parts else body
    try:
        return json.loads(content)
    except Exception:
        return content


# AVIF 的 EXIF 项里，本包 / 内置 AVIF 把每个元数据键写成 `"<键>:<JSON>"` 字符串标签；
# 键名限制为安全 ASCII 标识符（与写入端 `core.avif._AVIF_KEY_RE` 一致）。
_AVIF_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,62}$")
_AVIF_EXTRA_KEY = "metadata_extra"


def parse_avif_exif(exif):
    """解析 AVIF 的 EXIF 项：`"<键>:<JSON>"` 字符串标签 → 小写键字典。

    - 只认「安全键名 + 冒号后是合法 JSON」的字符串标签：写入端一律 `json.dumps`，
      普通相机 EXIF 字符串（如 `Make:Canon`、`Model:canon eos`）不会误入；
    - `metadata_extra` 标签（写不下 / 非安全键名的溢出包）展开回原键；
    - 溢出包内的键统一小写化（与 `gather_image_metadata` 的键名小写化一致）。
    """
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
        if key.lower() == _AVIF_EXTRA_KEY and isinstance(parsed, dict):
            for k, v in parsed.items():
                out.setdefault(str(k).lower(), v)
        else:
            out.setdefault(key.lower(), parsed)
    return out


def _read_avif_exif(img):
    """从已打开的 PIL 图片读 EXIF 并解析 AVIF 元数据（读不到返回 {}，绝不抛异常）。"""
    try:
        parsed = parse_avif_exif(img.getexif())
        if parsed:
            return parsed
    except Exception:
        pass
    raw = img.info.get("exif")
    if isinstance(raw, (bytes, bytearray)):
        try:
            return parse_avif_exif(Image.Exif().load(bytes(raw)))
        except Exception:
            pass
    return {}


def gather_image_metadata(file_path):
    """汇总图片元数据：PIL `info` + PNG 文本块(`img.text`) + WebP 的 XMP + AVIF 的 EXIF。

    返回**键名小写化**的扁平字典；XMP / AVIF EXIF 解析出的字段用 `setdefault` 落入，
    即 PNG 文本块 / `info` 里已有的同名键优先于解析出的同名字段。
    """
    meta = {}
    with Image.open(file_path) as img:
        for k, v in img.info.items():
            if isinstance(v, (str, int, float, bool)):
                meta[str(k).lower()] = v
        for k, v in (getattr(img, "text", None) or {}).items():
            meta[str(k).lower()] = v
        xmp_content = parse_xmp_metadata(img.info.get("xmp") or img.info.get("metadata"))
        if xmp_content is not None:
            if isinstance(xmp_content, dict):
                for k, v in xmp_content.items():
                    meta.setdefault(str(k).lower(), v)
            else:
                meta.setdefault("xmp_raw", xmp_content)
        if (img.format or "").upper() == "AVIF":
            for k, v in _read_avif_exif(img).items():
                meta.setdefault(str(k).lower(), v)
    return meta


def pick_own_metadata(mapping):
    """从（扁平化的）元数据字典里挑出**本包添加**的键，见 `OWN_METADATA_KEYS`。

    键名大小写不敏感（`gather_image_metadata` 已把键小写化，但本函数也容忍直接传原始
    `img.info` / `img.text`）。值若为 JSON 字符串（PNG tEXt 的写法）会就地解析成对象，
    WebP 的 XMP 路径本来就是 dict，保持原样。
    """
    lowered = {str(k).lower(): v for k, v in (mapping or {}).items()}
    out = {}
    for key in OWN_METADATA_KEYS:
        if key not in lowered:
            continue
        value = lowered[key]
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except Exception:
                pass
        out[key] = value
    return out


def collect_metadata_dict(prompt=None, extra_pnginfo=None, custom_metadata=None, record_any=None):
    """组装落盘用的元数据字典（WebP / JSON 路径）。

    键布局与核心 `SaveImage` 的 PNG 文本块保持一致：
    `prompt` + `extra_pnginfo` 各键各自成项 + 可选的 `custom_metadata` / `record_any`。
    空值不写入——`record_any` 为空 dict 时**不产生该键**（与旧行为一致）。
    """
    metadata = {}
    if prompt is not None:
        metadata["prompt"] = prompt
    if extra_pnginfo is not None:
        for key, value in extra_pnginfo.items():
            metadata[str(key)] = value
    if custom_metadata is not None and not (
        isinstance(custom_metadata, str) and not custom_metadata.strip()
    ):
        metadata["custom_metadata"] = custom_metadata
    if record_any:
        metadata["record_any"] = record_any
    return metadata


def build_png_info(prompt=None, extra_pnginfo=None, custom_metadata=None, record_any=None,
                   disabled=False):
    """构建 PNG 的 tEXt 文本块（`PngInfo`）；`disabled=True` 时返回 None。

    与 `collect_metadata_dict` 同一套键布局，只是值是 JSON 字符串——三个保存节点共用，
    避免各自手写一遍 add_text。
    """
    if disabled:
        return None
    info = PngInfo()
    if prompt is not None:
        info.add_text("prompt", json.dumps(prompt, default=str))
    if extra_pnginfo is not None:
        for key, value in extra_pnginfo.items():
            info.add_text(str(key), json.dumps(value, default=str))
    if custom_metadata is not None and not (
        isinstance(custom_metadata, str) and not custom_metadata.strip()
    ):
        info.add_text("custom_metadata", json.dumps(custom_metadata, ensure_ascii=False, default=str))
    if record_any:
        info.add_text("record_any", json.dumps(record_any, ensure_ascii=False, default=str))
    return info
