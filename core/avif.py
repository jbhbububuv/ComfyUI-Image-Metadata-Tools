"""AVIF 保存编码（基于 ComfyUI 内置 AVIF 路线：PyAV + SVT-AV1）。

与核心 `SaveImageAdvanced` 的 avif 分支同一条技术路线：

- 编码：`av`（PyAV，ComfyUI 自带依赖）的 `libsvtav1`，`crf`（1-63，越小越好）；本包节点
  只有 `quality`（0-100，越大越好），由 `quality_to_crf` 线性映射；
- 像素格式：`yuv420p`（8-bit YUV420）+ sRGB（BT.709 / IEC 61966-2-1 / YUV colorspace=1）。
  SVT-AV1 不支持透明通道 → 仅支持 RGB / 灰度（RGBA 抛出与核心一致的错误）；
- 元数据：AVIF 没有 PNG tEXt / WebP XMP 的等价纯文本块——核心把元数据写进 AVIF 的
  **EXIF 项**：`prompt` 固定放在 tag `0x0110`，其余键按顺序从 `0x010F` 递减，值为
  `"<键>:<JSON>"`。本模块沿用同一格式（`_avif_exif`），核心前端读取器即可识别；
  - 可用标签只有 `0x0110..0x010B` 共 6 个（`0x010A` 以下是数值型标签，写字符串会报错）。
    键太多（或键名不是安全 ASCII 标识符）时，把余下键合并进最后一个标签的
    `metadata_extra:<JSON 对象>`，读取端（`core.meta.parse_avif_exif`）会展开回原键；
- 注入位置：编码完成后向 AVIF 容器追加 EXIF item（`inject_avif_metadata` 改写容器，
  不把整个媒体数据读进内存），与核心 `inject_avif_metadata` 的容器写法一致。

本模块是**唯一**接触 PyAV（`av`）的地方；读取回退见 `core.meta.gather_image_metadata` /
`parse_avif_exif`。
"""
import json
import os
import re
import struct
import tempfile
from fractions import Fraction

import av
import numpy as np
from av.video.reformatter import ColorPrimaries, ColorRange, ColorTrc
from PIL import Image


# ====================================================================== 质量 / 颜色
# 与核心内置 AVIF 的 `_AVIF_COLOR_PROPERTIES["sRGB"]` 一致
_AVIF_SRGB_COLOR = (ColorPrimaries.BT709, ColorTrc.IEC61966_2_1, 1)
_AVIF_CRF_MIN, _AVIF_CRF_MAX = 1, 63


def quality_to_crf(quality):
    """quality（0-100，越大越好）→ CRF（1-63，越小越好；100→1，0→63，80→13）。"""
    try:
        q = int(quality)
    except (TypeError, ValueError):
        q = 80
    q = max(0, min(100, q))
    return max(_AVIF_CRF_MIN, min(_AVIF_CRF_MAX, round((100 - q) * _AVIF_CRF_MAX / 100)))


def _avif_frame(image):
    """PIL 图（RGB / L）→ 已设置 sRGB 颜色属性的 yuv420p VideoFrame。"""
    if image.mode == "RGB":
        arr = np.asarray(image, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
    elif image.mode == "L":
        arr = np.asarray(image, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(arr, format="gray")
    else:
        raise ValueError(
            "AVIF 保存仅支持 RGB / 灰度图（PyAV 的 SVT-AV1 编码器不支持透明通道，"
            f"收到 mode={image.mode!r}）。"
        )
    color_primaries, color_trc, yuv_colorspace = _AVIF_SRGB_COLOR
    frame = frame.reformat(format="yuv420p", dst_colorspace=yuv_colorspace)
    frame.color_primaries = color_primaries
    frame.color_trc = color_trc
    frame.colorspace = yuv_colorspace
    frame.color_range = ColorRange.MPEG
    return frame


def _set_avif_color_properties(target):
    color_primaries, color_trc, yuv_colorspace = _AVIF_SRGB_COLOR
    target.color_primaries = color_primaries
    target.color_trc = color_trc
    target.colorspace = yuv_colorspace
    target.color_range = ColorRange.MPEG


# ====================================================================== EXIF 元数据
# 空 AVIF（编码好的裸文件）→ 追加 EXIF item 的 BMFF 改写逻辑，与核心内置实现同构。
_AVIF_PROMPT_TAG = 0x0110
# 0x0110 = Model（prompt 专用），其余从 0x010F 递减到 0x010B（共 5 格，最末格可放溢出包）
_AVIF_META_TAGS = (0x010F, 0x010E, 0x010D, 0x010C, 0x010B)
_AVIF_EXTRA_KEY = "metadata_extra"
_AVIF_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,62}$")


def _avif_exif(metadata):
    """把元数据字典写成 EXIF 字节（4 字节头 + TIFF）；`None` 表示没有可写内容。"""
    if not isinstance(metadata, dict) or not metadata:
        return None
    exif = Image.Exif()
    if "prompt" in metadata:
        exif[_AVIF_PROMPT_TAG] = "prompt:" + json.dumps(metadata["prompt"], default=str)
    others = [(str(k), v) for k, v in metadata.items() if str(k) != "prompt"]
    # 用户键名若本身叫 metadata_extra 必须走溢出包（否则会被读取端当成溢出包展开）
    safe = [(k, v) for k, v in others
            if _AVIF_KEY_RE.match(k) and k.lower() != _AVIF_EXTRA_KEY]
    extra = {k: v for k, v in others if (k, v) not in safe}
    slots = _AVIF_META_TAGS
    if len(safe) > len(slots) or extra:
        # 留出最后一格放 metadata_extra
        direct, rest = safe[:len(slots) - 1], safe[len(slots) - 1:]
        for k, v in rest:
            extra[k] = v
        for tag, (k, v) in zip(slots, direct):
            exif[tag] = f"{k}:{json.dumps(v, default=str)}"
        if extra:
            exif[slots[-1]] = f"{_AVIF_EXTRA_KEY}:{json.dumps(extra, default=str)}"
    else:
        for tag, (k, v) in zip(slots, safe):
            exif[tag] = f"{k}:{json.dumps(v, default=str)}"
    # Pillow 的 tobytes() 带 6 字节 "Exif\\0\\0" 头；AVIF 的 Exif item 载荷是 4 字节偏移 + TIFF
    return b"\x00\x00\x00\x00" + exif.tobytes()[6:]


def _bmff_box(box_type, payload):
    size = 8 + len(payload)
    if size > 0xFFFFFFFF:
        raise ValueError("AVIF metadata box is too large.")
    return struct.pack(">I4s", size, box_type) + payload


def _bmff_boxes(data, start, end):
    boxes = []
    pos = start
    while pos < end:
        if pos + 8 > end:
            raise ValueError("Invalid AVIF box structure.")
        size, box_type = struct.unpack_from(">I4s", data, pos)
        header_size = 8
        if size == 1:
            if pos + 16 > end:
                raise ValueError("Invalid AVIF extended-size box.")
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            header_size = 16
        elif size == 0:
            size = end - pos
        if size < header_size or pos + size > end:
            raise ValueError("Invalid AVIF box size.")
        boxes.append((pos, size, box_type, header_size))
        pos += size
    return boxes


def _add_avif_exif_item(meta, exif_offset, exif_length, offset_delta):
    """在 `meta` box 里新增一个 Exif item（并把它关联到主图），同时平移旧 extent 偏移。"""
    if meta[4:8] != b"meta" or len(meta) < 12:
        raise ValueError("AVIF metadata requires a valid meta box.")
    children = _bmff_boxes(meta, 12, len(meta))
    child_by_type = {box_type: (pos, size, header_size) for pos, size, box_type, header_size in children}
    if not all(box_type in child_by_type for box_type in (b"pitm", b"iloc", b"iinf")):
        raise ValueError("AVIF metadata boxes are incomplete.")

    pitm_pos, pitm_size, _ = child_by_type[b"pitm"]
    pitm = meta[pitm_pos:pitm_pos + pitm_size]
    if pitm[8] != 0:
        raise ValueError("Unsupported AVIF primary-item format.")
    primary_item_id = struct.unpack_from(">H", pitm, 12)[0]

    iloc_pos, iloc_size, _ = child_by_type[b"iloc"]
    iloc = bytearray(meta[iloc_pos:iloc_pos + iloc_size])
    if iloc[8] != 0 or iloc[12] != 0x44 or iloc[13] != 0:
        raise ValueError("Unsupported AVIF item-location format.")
    item_count = struct.unpack_from(">H", iloc, 14)[0]
    cursor = 16
    item_ids = []
    for _ in range(item_count):
        item_id, _, extent_count = struct.unpack_from(">HHH", iloc, cursor)
        cursor += 6
        item_ids.append(item_id)
        for _ in range(extent_count):
            extent_offset = struct.unpack_from(">I", iloc, cursor)[0]
            struct.pack_into(">I", iloc, cursor, extent_offset + offset_delta)
            cursor += 8
    if cursor != len(iloc):
        raise ValueError("Unsupported AVIF item-location entries.")
    exif_item_id = max(item_ids) + 1
    if exif_item_id > 0xFFFF or exif_offset > 0xFFFFFFFF or exif_length > 0xFFFFFFFF:
        raise ValueError("AVIF metadata exceeds 32-bit item limits.")
    struct.pack_into(">H", iloc, 14, item_count + 1)
    iloc.extend(struct.pack(">HHHII", exif_item_id, 0, 1, exif_offset, exif_length))
    struct.pack_into(">I", iloc, 0, len(iloc))

    iinf_pos, iinf_size, _ = child_by_type[b"iinf"]
    iinf = bytearray(meta[iinf_pos:iinf_pos + iinf_size])
    if iinf[8] != 0:
        raise ValueError("Unsupported AVIF item-information format.")
    iinf_count = struct.unpack_from(">H", iinf, 12)[0]
    struct.pack_into(">H", iinf, 12, iinf_count + 1)
    infe_payload = b"\x02\x00\x00\x00" + struct.pack(">HH4s", exif_item_id, 0, b"Exif") + b"\x00"
    iinf.extend(_bmff_box(b"infe", infe_payload))
    struct.pack_into(">I", iinf, 0, len(iinf))

    cdsc = _bmff_box(b"cdsc", struct.pack(">HHH", exif_item_id, 1, primary_item_id))
    if b"iref" in child_by_type:
        iref_pos, iref_size, _ = child_by_type[b"iref"]
        iref = bytearray(meta[iref_pos:iref_pos + iref_size])
        if iref[8] != 0:
            raise ValueError("Unsupported AVIF item-reference format.")
        iref.extend(cdsc)
        struct.pack_into(">I", iref, 0, len(iref))
    else:
        iref = _bmff_box(b"iref", b"\x00\x00\x00\x00" + cdsc)

    output = bytearray(meta[:12])
    for pos, size, box_type, _ in children:
        if box_type == b"iloc":
            output.extend(iloc)
        elif box_type == b"iinf":
            output.extend(iinf)
            if b"iref" not in child_by_type:
                output.extend(iref)
        elif box_type == b"iref":
            output.extend(iref)
        else:
            output.extend(meta[pos:pos + size])
    struct.pack_into(">I", output, 0, len(output))
    return bytes(output)


def _adjust_avif_chunk_offsets(moov, offset_delta):
    """meta box 变大 delta 字节后，前移了 mdat → 修正 moov 里各 chunk 的偏移量。"""
    output = bytearray(moov)
    containers = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}

    def adjust(start, end):
        for pos, size, box_type, header_size in _bmff_boxes(output, start, end):
            if box_type in containers:
                adjust(pos + header_size, pos + size)
            elif box_type in (b"stco", b"co64"):
                entry_size = 4 if box_type == b"stco" else 8
                entry_count = struct.unpack_from(">I", output, pos + header_size + 4)[0]
                cursor = pos + header_size + 8
                if cursor + entry_count * entry_size != pos + size:
                    raise ValueError("Invalid AVIF chunk-offset table.")
                value_format = ">I" if entry_size == 4 else ">Q"
                for _ in range(entry_count):
                    value = struct.unpack_from(value_format, output, cursor)[0]
                    struct.pack_into(value_format, output, cursor, value + offset_delta)
                    cursor += entry_size

    adjust(0, len(output))
    return bytes(output)


def _copy_file_bytes(source, destination, size):
    remaining = size
    while remaining:
        chunk = source.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError("Unexpected end of AVIF file.")
        destination.write(chunk)
        remaining -= len(chunk)


def inject_avif_metadata(path, metadata):
    """给已编码的 AVIF 文件追加 EXIF 元数据项（原地改写，逐块拷贝不整读媒体数据）。"""
    if not metadata:
        return
    exif = _avif_exif(metadata)
    if not exif:
        return
    file_size = os.path.getsize(path)
    top_level_boxes = []
    with open(path, "rb") as source:
        pos = 0
        while pos < file_size:
            source.seek(pos)
            header = source.read(8)
            if len(header) != 8:
                raise ValueError("Invalid AVIF box header.")
            size, box_type = struct.unpack(">I4s", header)
            header_size = 8
            size_field = size
            if size == 1:
                extended_size = source.read(8)
                if len(extended_size) != 8:
                    raise ValueError("Invalid AVIF extended-size box.")
                size = struct.unpack(">Q", extended_size)[0]
                header_size = 16
            elif size == 0:
                size = file_size - pos
            if size < header_size or pos + size > file_size:
                raise ValueError("Invalid AVIF top-level box size.")
            top_level_boxes.append((pos, size, box_type, header_size, size_field))
            pos += size

        meta_box = next((box for box in top_level_boxes if box[2] == b"meta"), None)
        mdat_box = next((box for box in top_level_boxes if box[2] == b"mdat"), None)
        if meta_box is None or mdat_box is None or mdat_box[0] + mdat_box[1] != file_size or meta_box[0] > mdat_box[0]:
            raise ValueError("Unsupported AVIF file layout for metadata.")
        source.seek(meta_box[0])
        meta = source.read(meta_box[1])

    provisional_meta = _add_avif_exif_item(meta, 0, len(exif), 0)
    offset_delta = len(provisional_meta) - len(meta)
    exif_offset = mdat_box[0] + mdat_box[1] + offset_delta
    updated_meta = _add_avif_exif_item(meta, exif_offset, len(exif), offset_delta)

    fd, temp_path = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "wb") as destination, open(path, "rb") as source:
            for pos, size, box_type, header_size, size_field in top_level_boxes:
                source.seek(pos)
                if box_type == b"ftyp":
                    ftyp = bytearray(source.read(size))
                    # 前端元数据读取器按 avif 主品牌识别；avis 是兼容序列品牌，改主品牌即可
                    if ftyp[8:12] == b"avis" and b"avif" in ftyp[16:]:
                        ftyp[8:12] = b"avif"
                    destination.write(ftyp)
                elif box_type == b"meta":
                    destination.write(updated_meta)
                elif box_type == b"moov":
                    destination.write(_adjust_avif_chunk_offsets(source.read(size), offset_delta))
                elif box_type == b"mdat":
                    new_size = size + len(exif)
                    if size_field == 1:
                        destination.write(struct.pack(">I4sQ", 1, b"mdat", new_size))
                    elif size_field == 0:
                        destination.write(struct.pack(">I4s", 0, b"mdat"))
                    elif new_size <= 0xFFFFFFFF:
                        destination.write(struct.pack(">I4s", new_size, b"mdat"))
                    else:
                        raise ValueError("AVIF media-data box exceeds its 32-bit size field.")
                    source.seek(pos + header_size)
                    _copy_file_bytes(source, destination, size - header_size)
                    destination.write(exif)
                else:
                    _copy_file_bytes(source, destination, size)
        os.chmod(temp_path, os.stat(path).st_mode)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


# ====================================================================== 编码入口
def _encode_avif_file(image, crf, output_path):
    frame = _avif_frame(image)
    with av.open(output_path, mode="w", format="avif") as container:
        stream = container.add_stream("libsvtav1", rate=Fraction(1, 1))
        stream.width = image.size[0]
        stream.height = image.size[1]
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": str(crf), "preset": "8"}
        _set_avif_color_properties(stream.codec_context)
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


def encode_avif(image, quality, metadata=None):
    """PIL 图 + quality（0-100）→ 可直接落盘的 AVIF 字节（可选写入 EXIF 元数据）。

    `metadata` 为 `None`（如 `--disable-metadata`）时不注入任何元数据；编码失败（缺 `av`、
    RGBA 等）直接抛异常。
    """
    crf = quality_to_crf(quality)
    with tempfile.TemporaryDirectory(prefix="comfy_avif_") as tmp:
        path = os.path.join(tmp, "out.avif")
        _encode_avif_file(image, crf, path)
        if metadata:
            inject_avif_metadata(path, metadata)
        with open(path, "rb") as f:
            return f.read()
