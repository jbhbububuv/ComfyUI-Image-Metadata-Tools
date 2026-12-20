"""保存类节点：WebP / AVIF / PNG / Latent 的单一职责节点 + 统合节点 `SaveImageAndLatent`。

四个节点同属「保存」职责，共用 `..core` 的元数据组装（`collect_metadata_dict` /
`build_png_info`）、`record_any` 合并顺序（`merge_record_any`）、libwebp 编码（`encode_webp`）、
AVIF 编码（`encode_avif`，PyAV + EXIF）与文件命名（`numbered_filename`）；统合节点额外做
「图片与 latent 联合取号 + 三个数据入参可选」。
"""
import json
import logging
import os

import folder_paths
import torch

import comfy.utils

from ..core import (
    build_png_info,
    collect_metadata_dict,
    dynamic_field_inputs,
    encode_avif,
    encode_webp,
    get_cwebp_path,
    get_webpmux_path,
    joint_next_index,
    merge_record_any,
    metadata_disabled,
    normalize_filename_prefix,
    normalize_filename_suffix,
    numbered_filename,
    relative_subfolder,
    resolve_save_dir,
    tensor_to_pil,
)


# ======================================================================== 保存类节点
class SaveImageWebP:
    """调用 cwebp.exe 有损压缩保存为 WebP，并使用 webpmux.exe 注入元数据。

    元数据键布局与核心 PNG 保存一致（`prompt` + `extra_pnginfo` 各键 + `record_any`）。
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
                     "tooltip": "保存文件名前缀，可包含 %date:yyyy-MM-dd% 等格式化占位符。"},
                ),
                "quality": (
                    "INT",
                    {"default": 80, "min": 0, "max": 100, "step": 1,
                     "tooltip": "cwebp 有损压缩质量 (0-100)。"},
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
        cwebp_path = get_cwebp_path()
        quality = max(0, min(100, int(quality)))
        # 上游记录节点（从 prompt 拾取）+ 本节点动态参数（更靠近交互，覆盖同名）；
        # --disable-metadata 时不组装元数据，也不要求 webpmux
        record_any = None if metadata_disabled() else merge_record_any(
            prompt, field_schema, kwargs, "SaveImageWebP")
        metadata_str = None if record_any is None else json.dumps(
            collect_metadata_dict(prompt, extra_pnginfo, metadata, record_any),
            ensure_ascii=False, default=str,
        )
        webpmux_path = None if metadata_str is None else get_webpmux_path()

        filename_prefix += self.prefix_append
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[0]
        )

        results = []
        for batch_number, image in enumerate(images):
            filename_with_batch = filename.replace("%batch_num%", str(batch_number))
            file = numbered_filename(filename_with_batch, counter, "webp")
            webp_bytes = encode_webp(tensor_to_pil(image), quality, cwebp_path, metadata_str, webpmux_path)
            with open(os.path.join(full_output_folder, file), "wb") as f:
                f.write(webp_bytes)

            results.append({"filename": file, "subfolder": subfolder, "type": self.type})
            counter += 1

        return {"ui": {"images": results}, "result": (images,)}


class SaveImagePNG:
    """复用核心 SaveImage 的 PNG 保存逻辑，额外输出保存路径字符串。

    支持动态参数（`field_schema` + `value_1..N`）：动态字段与从 prompt 拾取到的上游记录
    节点字段合并后写入 PNG 的 `record_any` 文本块；**本节点动态字段覆盖同名上游字段**。
    """

    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"
        self.prefix_append = ""
        self.compress_level = 4

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"tooltip": "要保存的图像。"}),
                "filename_prefix": (
                    "STRING",
                    {
                        "default": "ComfyUI",
                        "tooltip": "保存文件名前缀，可含 %date:yyyy-MM-dd% 或 %batch_num% 等占位符。",
                    },
                ),
            },
            "optional": {
                **dynamic_field_inputs(),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("full_path",)
    FUNCTION = "save_images"
    OUTPUT_NODE = True
    CATEGORY = "image/save"

    def save_images(self, images, filename_prefix="ComfyUI", prompt=None, extra_pnginfo=None,
                    field_schema="", **kwargs):
        # 上游记录节点（从 prompt 拾取）+ 本节点动态参数（更靠近交互，覆盖同名）
        record_any = merge_record_any(prompt, field_schema, kwargs, "SaveImagePNG")

        filename_prefix += self.prefix_append
        full_output_folder, filename, counter, subfolder, filename_prefix = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[0]
        )
        results = list()
        first_full_path = None
        for batch_number, image in enumerate(images):
            pnginfo = build_png_info(prompt, extra_pnginfo, None, record_any,
                                     disabled=metadata_disabled())
            filename_with_batch_num = filename.replace("%batch_num%", str(batch_number))
            file = numbered_filename(filename_with_batch_num, counter, "png")
            full_path = os.path.join(full_output_folder, file)
            tensor_to_pil(image).save(full_path, pnginfo=pnginfo, compress_level=self.compress_level)
            if first_full_path is None:
                first_full_path = full_path
            results.append({"filename": file, "subfolder": subfolder, "type": self.type})
            counter += 1

        return {"ui": {"images": results}, "result": (first_full_path,)}


class SaveLatentFile:
    """复用核心 SaveLatent 的 .latent 保存逻辑，额外输出保存路径字符串。"""

    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "samples": ("LATENT",),
                "filename_prefix": (
                    "STRING",
                    {"default": "latents/ComfyUI", "tooltip": "保存文件名前缀。"},
                ),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("full_path",)
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "image/save"

    def save(self, samples, filename_prefix="latents/ComfyUI", prompt=None, extra_pnginfo=None):
        full_output_folder, filename, counter, subfolder, filename_prefix = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir
        )
        prompt_info = ""
        if prompt is not None:
            prompt_info = json.dumps(prompt)

        metadata = None
        if not metadata_disabled():
            metadata = {"prompt": prompt_info}
            if extra_pnginfo is not None:
                for x in extra_pnginfo:
                    metadata[x] = json.dumps(extra_pnginfo[x])

        file = numbered_filename(filename, counter, "latent")
        results = [{"filename": file, "subfolder": subfolder, "type": "output"}]

        file = os.path.join(full_output_folder, file)
        output = {
            "latent_tensor": samples["samples"].contiguous(),
            "latent_format_version_0": torch.tensor([]),
        }
        comfy.utils.save_torch_file(output, file, metadata=metadata)
        return {"ui": {"latents": results}, "result": (file,)}


COMPRESS_LEVEL = 4


class SaveImageAndLatent:
    """统合节点：记录元数据 + 保存 .latent + 保存图片（PNG / WebP 二选一），两文件联合编号。

    - **三个数据入参全部可选**：`images` / `samples` / `prompt` 未连线时跳过对应逻辑
      （不传图不存图、不传 latent 不存 latent、prompt 为空不写入）；
    - 图片格式 `format`：`png`（PngInfo 文本块）/ `webp`（cwebp+webpmux XMP）/
      `avif`（PyAV SVT-AV1，元数据写 EXIF，与核心内置 AVIF 同格式；`quality` 映射 CRF）；
    - **序号与保存内容解耦**：序号始终 = 1 + max(图片目录既有最大序号, latent目录既有最大序号)，
      即使本次只保存其中一种，序号也**高于两目录的既有最大序号**（交叉补存不错位）；
    - 保存目录语义与其它保存节点一致（见 `core.resolve_save_dir`）；
    - 保存 latent 时自动把实际路径写入图片元数据的 `record_any.latent_path`；
    - 可选 `prompt` 入参：写入 `record_any.prompt`，并经输出 `prompt` 原样透传；
    - 可选 `negative_prompt` 入参：写入 `record_any.negative_prompt`（留空不写入）；
    - 可选 `suffix` 入参：图片与 latent 共用的文件名后缀
      （`<前缀>_<序号>_<后缀>.<扩展名>`，留空 = 不加）；会被规范化为合法文件名片段。
    """

    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"
        self.compress_level = COMPRESS_LEVEL

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image_save_path": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "图片保存目录：相对路径相对 ComfyUI 输出目录(output)，留空=直接保存在 output 中；绝对路径直接使用；不存在会自动创建。",
                    },
                ),
                "latent_save_path": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "latent 保存目录：语义与 image_save_path 一致（相对 output；留空=直接保存在 output 中）。",
                    },
                ),
                "common_prefix": (
                    "STRING",
                    {
                        "default": "ComfyUI",
                        "tooltip": "两目录共用的文件名前缀；文件名=<前缀>_<5位序号>_.<扩展名>。",
                    },
                ),
                "format": (
                    ["png", "webp", "avif"],
                    {
                        "default": "png",
                        "tooltip": "图片保存格式：png（PngInfo 文本块）/ webp（cwebp+webpmux XMP）/ avif（内置同款 PyAV SVT-AV1，元数据写入 EXIF）。",
                    },
                ),
                "quality": (
                    "INT",
                    {
                        "default": 80,
                        "min": 0,
                        "max": 100,
                        "step": 1,
                        "tooltip": "有损压缩质量(0-100)，format=webp / avif 时生效（avif 映射为 CRF 1-63；100→1、0→63）。",
                    },
                ),
            },
            "optional": {
                "images": (
                    "IMAGE",
                    {
                        "tooltip": "要保存的图像（batch 内逐张保存）。可留空（不连线）= 不保存图片；此时 images 输出为 None、image_path 输出为空串。",
                    },
                ),
                "samples": (
                    "LATENT",
                    {
                        "tooltip": "要保存的潜空间样本，保存为 .latent。可留空（不连线）= 不保存 latent；此时 latent_path 输出为空串。",
                    },
                ),
                "prompt": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "要记录的提示词文本，写入图片元数据的 record_any.prompt（与「记录图片元数据」节点的 prompt 入参同义）。单行输入，可手输或由上游连线；留空则不写入。经输出 prompt 原样透传。",
                    },
                ),
                "metadata": (
                    "STRING",
                    {"default": "", "tooltip": "自定义元数据，可接 RecordImageMetadata 的 record_any_json 输出（存为 custom_metadata）。"},
                ),
                **dynamic_field_inputs(),
                "suffix": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "文件名后缀（可选，图片与 latent 共用）：文件名=<前缀>_<5位序号>_<后缀>.<扩展名>；留空=不加后缀（<前缀>_<序号>_.<扩展名>）。非法文件名字符会替换为下划线，首尾空白、下划线与点会去掉。",
                    },
                ),
                "negative_prompt": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "负面提示词（可选）：写入图片元数据的 record_any.negative_prompt（与 prompt 入参同义，可手输或由上游连线）；留空则不写入。",
                    },
                ),
            },
            # 注意：隐藏输入的**键名不是** `prompt` —— 本节点已有一个可见的 `prompt` 入参，
            # 而 execution.py 会把隐藏输入按键名写回同一字典（后者覆盖前者），会吃掉用户输入。
            # 隐藏输入靠**值**（"PROMPT"）取数据，键名可自由取，故改名为 api_prompt。
            "hidden": {
                "api_prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("images", "latent_path", "image_path", "prompt")
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "image/save"

    def save(self, images=None, samples=None, image_save_path="", latent_save_path="",
             common_prefix="ComfyUI", format="png", quality=80,
             prompt="", metadata=None, api_prompt=None, extra_pnginfo=None,
             field_schema="", suffix="", negative_prompt="", **kwargs):
        quality = max(0, min(100, int(quality)))
        raw_prefix = (common_prefix or "").strip()
        prefix = normalize_filename_prefix(common_prefix)
        if prefix != raw_prefix:
            logging.warning(
                "[Image-Metadata-Tools] SaveImageAndLatent 的 common_prefix 含非法文件名字符，已规范化：%.80r → %.80r",
                raw_prefix, prefix,
            )
        raw_suffix = suffix.strip() if isinstance(suffix, str) else ""
        suffix = normalize_filename_suffix(suffix)
        if suffix != raw_suffix:
            logging.warning(
                "[Image-Metadata-Tools] SaveImageAndLatent 的 suffix 含非法文件名字符或多余首尾符号，"
                "已规范化：%.80r → %.80r", raw_suffix, suffix,
            )
        img_dir = resolve_save_dir(image_save_path, self.output_dir)
        lat_dir = resolve_save_dir(latent_save_path, self.output_dir)

        # 写入前先联合取号（避免把本次将要写出的文件算进最大序号）。
        # ⚠️ 与保存内容解耦：无论本次存图/存 latent/都不存，序号都取
        # 1 + max(图片目录最大序号, latent目录最大序号)，保证交叉补存不错位。
        counter = joint_next_index(img_dir, lat_dir, prefix)

        # 只为实际写出的目录建目录
        if images is not None:
            os.makedirs(img_dir, exist_ok=True)
        if samples is not None:
            os.makedirs(lat_dir, exist_ok=True)

        # 先解析/合并元数据（任何解析告警都发生在落盘之前，避免失败时留下孤儿 latent）
        record_any = merge_record_any(api_prompt, field_schema, kwargs, "SaveImageAndLatent")
        latent_full = self._save_latent(samples, lat_dir, prefix, counter, api_prompt,
                                        extra_pnginfo, suffix=suffix)
        # 上游记录节点 < 本节点动态参数 < 专用入参（latent_path / prompt / negative_prompt）
        if latent_full is not None:
            record_any["latent_path"] = latent_full
        if isinstance(prompt, str) and prompt.strip():
            # 与 RecordImageMetadata 的 prompt 入参同义；显式输入优先于图中提取到的同名键
            record_any["prompt"] = prompt
        if isinstance(negative_prompt, str) and negative_prompt.strip():
            record_any["negative_prompt"] = negative_prompt
        results, first_image_full = self._save_images(
            images, img_dir, prefix, counter, format, quality,
            record_any, metadata, api_prompt, extra_pnginfo, suffix=suffix)

        return {
            "ui": {
                "images": results,
                "latents": (
                    [{"filename": os.path.basename(latent_full),
                      "subfolder": relative_subfolder(lat_dir, self.output_dir),
                      "type": self.type}]
                    if latent_full is not None else []
                ),
            },
            "result": (
                images if images is not None else None,
                latent_full or "",
                first_image_full or "",
                prompt or "",
            ),
        }

    def _save_latent(self, samples, lat_dir, prefix, counter, api_prompt, extra_pnginfo,
                     suffix=""):
        """保存 .latent（与首张图同号）；未连线则跳过并返回 None。

        `suffix` 非空时文件名形如 `<前缀>_<序号>_<suffix>.latent`（二采节点用于一采/二采）。
        """
        if samples is None:
            return None
        latent_full = os.path.join(lat_dir, numbered_filename(prefix, counter, "latent", suffix))
        lat_meta = None
        if not metadata_disabled():
            lat_meta = {}
            if api_prompt is not None:
                lat_meta["prompt"] = json.dumps(api_prompt)
            if extra_pnginfo is not None:
                for key, value in extra_pnginfo.items():
                    lat_meta[str(key)] = json.dumps(value)
        comfy.utils.save_torch_file(
            {
                "latent_tensor": samples["samples"].contiguous(),
                "latent_format_version_0": torch.tensor([]),
            },
            latent_full,
            metadata=lat_meta,
        )
        return latent_full

    def _save_images(self, images, img_dir, prefix, counter, fmt, quality,
                     record_any, custom_metadata, api_prompt, extra_pnginfo, suffix=""):
        """逐图保存（未连线则跳过），返回 (ui 结果列表, 首张图完整路径)。

        `record_any` 在本方法内组装成图片元数据（各采的 `latent_path` 不同，故由调用方传入
        各自的那份）；`suffix` 非空时文件名形如 `<前缀>_<序号>_<suffix>.<扩展名>`。
        """
        if images is None:
            return [], None
        ext = fmt if fmt in ("webp", "avif") else "png"
        cwebp_path = get_cwebp_path() if ext == "webp" else None
        disabled = metadata_disabled()
        webpmux_path = get_webpmux_path() if ext == "webp" and not disabled else None
        # 元数据字典：WebP 序列化成 JSON 进 XMP；AVIF 原样交给 EXIF 注入（键值对逐项写入）
        metadata_dict = metadata_str = None
        if ext != "png" and not disabled:
            metadata_dict = collect_metadata_dict(api_prompt, extra_pnginfo, custom_metadata, record_any)
            if ext == "webp":
                metadata_str = json.dumps(metadata_dict, ensure_ascii=False, default=str)

        results = []
        first_image_full = None
        # 前端用 `filename + subfolder + type` 拼 `/view` URL：子目录必须相对 output，
        # 否则文件写对了、预览却 404（`get_save_image_path` 的语义与本函数的约定一致）。
        subfolder = relative_subfolder(img_dir, self.output_dir)
        for batch_number, image in enumerate(images if images is not None else ()):
            file = numbered_filename(prefix, counter + batch_number, ext, suffix)
            full_path = os.path.join(img_dir, file)
            pil_image = tensor_to_pil(image)

            if ext == "png":
                pnginfo = build_png_info(api_prompt, extra_pnginfo, custom_metadata, record_any,
                                         disabled=disabled)
                pil_image.save(full_path, pnginfo=pnginfo, compress_level=self.compress_level)
            elif ext == "webp":
                webp_bytes = encode_webp(
                    pil_image, quality, cwebp_path, metadata_str, webpmux_path,
                )
                with open(full_path, "wb") as f:
                    f.write(webp_bytes)
            else:  # avif
                avif_bytes = encode_avif(pil_image, quality, metadata_dict)
                with open(full_path, "wb") as f:
                    f.write(avif_bytes)

            if first_image_full is None:
                first_image_full = full_path
            results.append({"filename": file, "subfolder": subfolder, "type": self.type})

        return results, first_image_full
