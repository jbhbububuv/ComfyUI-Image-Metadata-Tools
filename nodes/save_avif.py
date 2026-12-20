"""AVIF 保存节点：PyAV + SVT-AV1 有损压缩，元数据写入 EXIF（与内置 AVIF 同格式）。

对标 `save.py` 的 `SaveImageWebP`：`images` + `filename_prefix` + `quality` 必选、
`metadata` + 动态参数可选、隐藏 `prompt` / `extra_pnginfo`；输出透传 `images`。
`quality`（0-100，越大越好）由 `core.avif.quality_to_crf` 映射为 CRF（1-63）。
"""
import os

import folder_paths

from ..core import (
    collect_metadata_dict,
    dynamic_field_inputs,
    encode_avif,
    merge_record_any,
    metadata_disabled,
    numbered_filename,
    tensor_to_pil,
)


class SaveImageAVIF:
    """保存 AVIF（有损），元数据写进 EXIF 的 `键:JSON` 字符串标签。

    与核心 `SaveImageAdvanced` 的 avif 分支同一路线：PyAV + SVT-AV1、yuv420p、
    sRGB；元数据键布局与 PNG / WebP 保存节点一致（`prompt` + `extra_pnginfo` 各键 +
    `custom_metadata` + `record_any`），超长/非安全键名合并进 `metadata_extra`。
    仅支持 RGB / 灰度图（SVT-AV1 不支持透明通道，RGBA 会抛出中文报错）。
    """

    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"
        self.prefix_append = ""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"tooltip": "要保存的图像。"}),
                "filename_prefix": (
                    "STRING",
                    {"default": "ComfyUI",
                     "tooltip": "保存文件名前缀，可包含 %date:yyyy-MM-dd% 或 %batch_num% 等占位符。"},
                ),
                "quality": (
                    "INT",
                    {"default": 80, "min": 0, "max": 100, "step": 1,
                     "tooltip": "AVIF 有损压缩质量 (0-100)，映射为 CRF 1-63（100→1、0→63）。"},
                ),
            },
            "optional": {
                "metadata": ("STRING", {"default": "", "tooltip": "自定义元数据，可接 RecordImageMetadata 的 record_any_json 输出。"}),
                **dynamic_field_inputs(),
            },
            "hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"},
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "save_images"
    OUTPUT_NODE = True
    CATEGORY = "image/save"

    def save_images(self, images, filename_prefix="ComfyUI", quality=80,
                    metadata=None, prompt=None, extra_pnginfo=None,
                    field_schema="", **kwargs):
        quality = max(0, min(100, int(quality)))
        # 上游记录节点（从 prompt 拾取）+ 本节点动态参数（更靠近交互，覆盖同名）；
        # --disable-metadata 时不组装元数据（不写 EXIF 项）
        record_any = None if metadata_disabled() else merge_record_any(
            prompt, field_schema, kwargs, "SaveImageAVIF")
        metadata_dict = None if record_any is None else collect_metadata_dict(
            prompt, extra_pnginfo, metadata, record_any)

        filename_prefix += self.prefix_append
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[0]
        )

        results = []
        for batch_number, image in enumerate(images):
            filename_with_batch = filename.replace("%batch_num%", str(batch_number))
            file = numbered_filename(filename_with_batch, counter, "avif")
            avif_bytes = encode_avif(tensor_to_pil(image), quality, metadata_dict)
            with open(os.path.join(full_output_folder, file), "wb") as f:
                f.write(avif_bytes)

            results.append({"filename": file, "subfolder": subfolder, "type": self.type})
            counter += 1

        return {"ui": {"images": results}, "result": (images,)}
