"""查看类节点：读取图片元数据、把图片里的工作流转回 JSON。"""
import json
import os

import folder_paths
from PIL import Image

from ..core import (
    gather_image_metadata,
    list_input_files,
    numbered_filename,
    parse_avif_exif,
    parse_xmp_metadata,
    pick_own_metadata,
    publish_safe,
    to_json_str,
)


# ======================================================================== 查看类节点
class ViewImageMetadata:
    """读取图片文件的全部元数据（info 文本块 / EXIF / XMP 等），显示并可选输出为字符串。

    支持 PNG（tEXt 文本块）、WebP（XMP）、AVIF（EXIF；与内置 AVIF 同格式的 `键:JSON` 标签）。
    可开启 `own_only`「仅显示本包数据」：只输出本包自己添加的 `record_any` /
    `custom_metadata`，滤掉 ComfyUI 自动写进 PNG/WebP/AVIF 的 `prompt`（API 工作流）、
    `workflow`（前端图）、`client_id` 等 `extra_pnginfo` 项以及 EXIF 等外部信息。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": (
                    list_input_files(["image"]),
                    {"image_upload": True, "tooltip": "选择要查看元数据的图片文件。"},
                ),
                "format": (
                    ["json", "text"],
                    {
                        "default": "json",
                        "tooltip": "输出格式：json=结构化 JSON；text=便于人读的文本。",
                    },
                ),
            },
            "optional": {
                "field_name": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "留空显示全部；填写字段名则只展示该字段（无则输出空）。",
                    },
                ),
                # ⚠️ 新入参只能追加在既有入参之后（widgets_values 位置化）
                "own_only": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "只显示本包添加的数据（record_any / custom_metadata），"
                                   "滤掉图片里由 ComfyUI 自动保存的 prompt（API 工作流）、"
                                   "workflow（前端图）、client_id 等 extra_pnginfo 项及 EXIF。",
                    },
                ),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("metadata",)
    FUNCTION = "get_metadata"
    CATEGORY = "image/metadata"

    def get_metadata(self, image, format="json", field_name="", own_only=False):
        from PIL import ExifTags

        file_path = folder_paths.get_annotated_filepath(image)
        field_name = (field_name or "").strip()

        # 「仅本包数据」：只保留本包写入的 record_any / custom_metadata
        if own_only:
            own = pick_own_metadata(gather_image_metadata(file_path))
            if field_name:
                for key, value in own.items():
                    if key.lower() == field_name.lower():
                        return (to_json_str(value) or str(value),)
                return ("",)
            if format == "text":
                if not own:
                    return (f"文件: {file_path}\n\n（没有本包添加的元数据）",)
                parts = [f"文件: {file_path}", "\n[本包添加的元数据]"]
                for key, value in own.items():
                    parts.append(
                        f"\n  {key}: {json.dumps(value, ensure_ascii=False, default=str)}"
                    )
                return ("".join(parts),)
            return (json.dumps(own, ensure_ascii=False, indent=2, default=str),)

        # 指定字段名：只展示该字段（大小写不敏感），未找到则输出空
        if field_name:
            flat = gather_image_metadata(file_path)
            for key in flat:
                if str(key).lower() == field_name.lower():
                    return (to_json_str(flat[key]) or str(flat[key]),)
            return ("",)

        with Image.open(file_path) as img:
            info = dict(img.info)
            text = dict(getattr(img, "text", None) or {})

            exif = {}
            raw_exif = None
            try:
                raw_exif = img.getexif()
                for tag_id, value in raw_exif.items():
                    name = ExifTags.TAGS.get(tag_id, str(tag_id))
                    exif[name] = publish_safe(value)
            except Exception:
                pass
            # AVIF 的元数据就在 EXIF 的 `键:JSON` 标签里 → 按 WebP XMP 的方式展开进 info
            avif_parsed = parse_avif_exif(raw_exif) if (img.format or "").upper() == "AVIF" else {}

        # 解析 WebP/PNG 的 XMP 块：把内嵌 JSON 展开成结构化字段，代替原始 bytes
        xmp_parsed = parse_xmp_metadata(info.get("xmp") or info.get("metadata"))
        if isinstance(xmp_parsed, dict):
            for key, value in xmp_parsed.items():
                info[str(key)] = value
        for key, value in avif_parsed.items():
            info.setdefault(str(key), value)
        info.pop("xmp", None)
        info.pop("metadata", None)
        info.pop("exif", None)  # 原始 EXIF 字节已展开到 exif 段 / info 的解析键，不重复输出

        # info、text 与解析出的字段里的二进制/大值做安全序列化
        info = {k: publish_safe(v) for k, v in info.items()}
        text = {k: publish_safe(v) for k, v in text.items()}

        metadata = {
            "file": file_path,
            "info": info,
            "text": text,
            "exif": exif,
        }

        if format == "text":
            parts = [f"文件: {file_path}"]
            for group_name in ("info", "text", "exif"):
                group = metadata[group_name]
                if not group:
                    continue
                parts.append(f"\n[{group_name}]")
                for key, value in group.items():
                    parts.append(f"\n  {key}: {value}")
            return ("".join(parts),)

        return (json.dumps(metadata, ensure_ascii=False, indent=2, default=str),)


class ConvertImageToWorkflow:
    """从 webp/png/avif 图片元数据提取工作流（graph/API prompt），并将工作流输出到 output 目录。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": (
                    list_input_files(["image"], extensions=("png", "webp", "avif")),
                    {"image_upload": True, "tooltip": "选择含工作流元数据的 webp/png/avif 图片。"},
                ),
                "filename_prefix": (
                    "STRING",
                    {
                        "default": "workflow",
                        "tooltip": "保存到输出目录的 .json 文件名前缀。",
                    },
                ),
            }
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("workflow", "prompt")
    FUNCTION = "convert"
    OUTPUT_NODE = True
    CATEGORY = "image/workflow"

    def convert(self, image, filename_prefix):
        file_path = folder_paths.get_annotated_filepath(image)
        meta = gather_image_metadata(file_path)

        prompt = meta.get("prompt")
        workflow = meta.get("workflow")

        workflow_str = to_json_str(workflow) or to_json_str(prompt)
        prompt_str = to_json_str(prompt)

        # 没有任何工作流元数据时**不写空文件**（只把空串透传给输出）。
        saved = []
        if workflow_str:
            full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
                filename_prefix, folder_paths.get_output_directory()
            )
            file = numbered_filename(filename, counter, "json")
            with open(os.path.join(full_output_folder, file), "w", encoding="utf-8") as f:
                f.write(workflow_str)
            saved = [{"filename": file, "subfolder": subfolder, "type": "output"}]

        return {
            # ComfyUI 的 ui 汇总会逐个遍历每个值，标量字符串会被拆成字符数组 → 这里与其它
            # OUTPUT_NODE 一样包成列表。
            "ui": {"workflow_text": [workflow_str] if workflow_str else [], "saved": saved},
            "result": (workflow_str, prompt_str),
        }
