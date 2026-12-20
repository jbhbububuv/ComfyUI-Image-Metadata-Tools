"""二采保存节点：`SaveImageAndLatentDual`（两张图 + 两个 latent，文件名带「一采/二采」后缀）。

**在 `SaveImageAndLatent` 的基础上加一组数据入参**，因此直接继承它：
目录/前缀/格式/质量与动态参数（`INPUT_TYPES` 的 required 段与动态参数段）整套复用，
写入逻辑复用父类 `_save_latent` / `_save_images` 的 `suffix` 参数——本文件只做
「两组数据分别带后缀 + 各组只记录自己的 `latent_path`」这层编排。

命名（共同前缀 `A`、序号 `00012`）：

    A_00012_一采.png     A_00012_二采.png
    latent\\A_00012_一采.latent    latent\\A_00012_二采.latent

即**同一个序号**下按 `_一采` / `_二采` 区分，方便按序号成对取用；序号仍由
`core.joint_next_index` 联合取号，与单采节点、与其它保存节点写出的文件连续。

**两组输入完全相同则只存一份**：关闭二采后，一采的图像/latent 常被直接透传到二采入参，
这时两组数据是同一份东西，再写成 `_一采` / `_二采` 两个文件纯属重复。此时按组分别判定
（图像、latent 各看各的）：相同的那一组只写一个文件且**不加后缀**，文件名与普通保存节点
完全一致（`A_00012_.png` / `A_00012_.latent`）。

**任一组没连线时同理不加后缀**：只跑一采（或只接了一采）时根本没有「两采对照」可言，
文件名保持 `A_00012_.png`，与普通保存节点一致——后缀只在**真正写出两份**时才有意义。

**二采两组入参类型为任意（`*`）——旁路透传防护**：二采常靠「分组旁路（Bypass）」关闭，
旁路后上游对象会沿连线直接透传（如 `MODEL`，或一采的 `LATENT`）。若入参声明成
`IMAGE` / `LATENT`，前端会在排队时判「无效连接」直接拒绝执行。故二采两组入参声明为 `*`，
运行时由 `_coerce_images` / `_coerce_latent` 按**真实类型**收敛：只认 IMAGE 张量 / LATENT
（含 `samples` 张量的 dict），认不出的按「未连线」处理（告警、不写该采、输出为空，
不把垃圾对象继续传给下游）。
"""
import logging
import os

import torch

from ..core import (
    joint_next_index,
    merge_record_any,
    normalize_filename_prefix,
    normalize_filename_suffix,
    relative_subfolder,
    resolve_save_dir,
)
from .save import SaveImageAndLatent


# 文件名后缀：一采 = 首轮采样结果，二采 = 二轮（重绘/细化）采样结果
SUFFIX_FIRST = "一采"
SUFFIX_SECOND = "二采"


def _combine_suffix(base, tag):
    """把用户填写的后缀与 `一采`/`二采` 标记拼成一个后缀（任一为空就用另一个）。"""
    if base and tag:
        return f"{base}_{tag}"
    return base or tag


def _same_tensor(a, b):
    """两个张量是否完全相同：先比对象，再比形状与值。"""
    if a is None or b is None or a is b:
        return a is b and a is not None
    if not isinstance(a, torch.Tensor) or not isinstance(b, torch.Tensor):
        return False
    if tuple(a.shape) != tuple(b.shape):
        return False
    try:
        return bool(torch.equal(a, b))
    except Exception:  # 不同 dtype/设备组合下 torch.equal 可能抛错 → 视为不同
        return False


def _same_images(a, b):
    """两组 IMAGE 输入是否同一份数据（同一对象，或 batch 内逐张张量相同）。"""
    if a is None or b is None:
        return False
    if a is b:
        return True
    try:
        if len(a) != len(b):
            return False
        return all(_same_tensor(x, y) for x, y in zip(a, b))
    except TypeError:  # 非序列（如单个张量）按不同处理
        return False


def _same_samples(a, b):
    """两组 LATENT 是否同一份数据：`.latent` 只存 `samples["samples"]`，比它即可。"""
    if a is None or b is None:
        return False
    if a is b:
        return True
    try:
        return _same_tensor(a.get("samples"), b.get("samples"))
    except AttributeError:  # 不是 dict（异常输入）→ 按不同处理
        return False


def _prompt_differs(prompt_1, prompt_2):
    """二采提示词是否与一采不同（留空/纯空白 = 沿用一采，不算不同）。"""
    if not isinstance(prompt_2, str) or not prompt_2.strip():
        return False
    return (prompt_1 or "") != prompt_2


def _warn_passthrough(name, value, expected):
    logging.warning(
        "[Image-Metadata-Tools] SaveImageAndLatentDual 的 %s 收到非 %s 对象（%s），已按未连接处理；"
        "通常是被旁路(Bypass)的节点把上游对象直接透传了过来。",
        name, expected, type(value).__name__,
    )


def _coerce_images(value, name):
    """二采图像入参声明为任意类型（`*`），运行时收敛成 IMAGE；认不出 → 按未连接（None）。"""
    if value is None or isinstance(value, torch.Tensor):
        return value
    _warn_passthrough(name, value, "IMAGE")
    return None


def _coerce_latent(value, name):
    """二采 latent 入参声明为任意类型（`*`），运行时收敛成 LATENT；认不出 → 按未连接（None）。"""
    if value is None:
        return None
    if isinstance(value, dict) and isinstance(value.get("samples"), torch.Tensor):
        return value
    _warn_passthrough(name, value, "LATENT")
    return None


class SaveImageAndLatentDual(SaveImageAndLatent):
    """保存一采 / 二采两组图像与 latent，两组共用同一序号、文件名加「一采」「二采」后缀。

    - 四个数据入参**全部可选**：哪一组没连线就跳过哪一组（图与 latent 各自独立判断）；
    - **两组共用序号**：一采图/二采图/一采 latent/二采 latent 都落在同一个序号上；
    - **两组输入完全相同（关闭二采后一采透传到二采）时按组只存一份**：图像相同则只写
      一个图片文件、latent 相同则只写一个 latent 文件，且**不加 `_一采`/`_二采` 后缀**
      （文件名与普通保存节点一致）；两组各自判定，互不影响；
    - **只连了一组时也按单份命名**（不加后缀）：只有真正写出两份时才用 `_一采`/`_二采` 区分；
    - **可选文件名后缀 `suffix`**（继承自父类，追加在最末尾）：图片与 latent 共用。只写一份时
      `<前缀>_<序号>_<后缀>.<扩展名>`；写出两份时 `<前缀>_<序号>_<后缀>_一采.<扩展名>` /
      `..._<后缀>_二采.<扩展名>`（用户后缀在前、一采/二采标记在后）；留空则与以前命名完全一致；
    - **可选负面提示词 `negative_prompt`**（继承自父类，追加在最末尾、`suffix` 之后）：写入
      两份图片元数据的 `record_any.negative_prompt`（一采/二采共用，留空不写入）；
    - **二采提示词可选**（`prompt_pass2`）：留空 = 二采图片元数据沿用一采提示词；
      填写后只改二采图片的 `record_any.prompt`。**两组提示词不同时不合并图片**
      （即使图像完全相同也各写一份，否则二采提示词会丢）；二采图像缺席/被忽略时
      `prompt_pass2` 不生效（不会拿去覆盖单份保存的一采图元数据）；
    - **二采两组入参类型为任意（`*`）**：二采被旁路（Bypass）时上游对象（`MODEL` / `LATENT`…）
      会被透传进来，声明成 `IMAGE` / `LATENT` 会导致前端报「无效连接」拒绝排队。运行时
      按真实类型收敛：`images_pass2` 只认 IMAGE 张量、`samples_pass2` 只认 LATENT
      （含 `samples` 张量的 dict），认不出的按「未连线」处理（告警、不写该采、输出 `None`/空串）；
    - 每组图像元数据里的 `record_any.latent_path` 只指向**自己那一采**的 latent，
      这样按图反查 latent（`find_orphan_latents` / `delete_image_and_latent`）才是一对一；
    - 其余语义（保存目录、动态参数、prompt 透传、`--disable-metadata`）与单采节点完全一致。
    """

    @classmethod
    def INPUT_TYPES(cls):
        # 直接复用单采节点的 required（目录/前缀/格式/质量）与动态参数段，
        # 只把 `images` / `samples` 换成「一采 / 二采」两组入参。
        data = super().INPUT_TYPES()
        optional = dict(data.get("optional") or {})
        optional.pop("images", None)
        optional.pop("samples", None)
        # 父类新增的 `suffix` / `negative_prompt` 不在中间插入：本节点统一把它们追加到最末尾
        # （`prompt_pass2` 之后），否则旧工作流的 `widgets_values` 位置会错位（位置化序列化）。
        optional.pop("suffix", None)
        optional.pop("negative_prompt", None)

        rebuilt = {
            "images_pass1": (
                "IMAGE",
                {
                    "tooltip": "一采图像（batch 内逐张保存）。留空 = 不保存一采图像；此时 images_pass1 输出为 None、image_path_pass1 输出为空串。",
                },
            ),
            "samples_pass1": (
                "LATENT",
                {
                    "tooltip": "一采 latent，写出两份时保存为 <前缀>_<序号>_一采.latent（单份保存时不加一采/二采后缀）。留空 = 不保存一采 latent；此时 latent_path_pass1 输出为空串。",
                },
            ),
            "images_pass2": (
                "*",
                {
                    "tooltip": "二采图像（类型放宽为任意 *：二采被旁路时上游可能透传 MODEL 等对象，避免「无效连接」）。运行时只认 IMAGE 张量，其它对象按未连接处理并告警；留空 = 不保存二采图像；此时 images_pass2 输出为 None、image_path_pass2 输出为空串。与一采图像完全相同时只保存一份且不加后缀。",
                },
            ),
            "samples_pass2": (
                "*",
                {
                    "tooltip": "二采 latent（类型放宽为任意 *：二采被旁路时上游可能透传 MODEL 等对象，避免「无效连接」）。运行时只认 LATENT（含 samples 张量的 dict），其它对象按未连接处理并告警；留空 = 不保存二采 latent；此时 latent_path_pass2 输出为空串。与一采 latent 完全相同时只保存一份且不加后缀。",
                },
            ),
        }
        rebuilt.update(optional)  # 其余（prompt / metadata / 动态参数）保持原顺序
        # 二采提示词**追加在末尾**：`widgets_values` 按位置序列化，插在中间会让旧工作流的值错位
        rebuilt["prompt_pass2"] = (
            "STRING",
            {
                "default": "",
                "tooltip": "二采提示词（可选）。留空 = 二采图片元数据沿用一采提示词；填写后仅二采图片的 record_any.prompt 用它。与一采提示词不同时，即使两组图片完全相同也分别写出两份。",
            },
        )
        rebuilt["suffix"] = (
            "STRING",
            {
                "default": "",
                "tooltip": "文件名后缀（可选，图片与 latent 共用）。只写一份时：<前缀>_<序号>_<后缀>.<扩展名>；写出两份时：<前缀>_<序号>_<后缀>_一采 / _二采.<扩展名>（留空则命名与以前一致）。非法文件名字符会替换为下划线，首尾空白、下划线与点会去掉。",
            },
        )
        # 负面提示词同样追加在最末尾（在 suffix 之后），不移动旧工作流的 prompt_pass2 / suffix 位置
        rebuilt["negative_prompt"] = (
            "STRING",
            {
                "default": "",
                "tooltip": "负面提示词（可选，一采/二采共用）：写入两份图片元数据的 record_any.negative_prompt；留空则不写入。",
            },
        )
        data["optional"] = rebuilt
        return data

    RETURN_TYPES = ("IMAGE", "IMAGE", "STRING", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "images_pass1", "images_pass2",
        "latent_path_pass1", "latent_path_pass2",
        "image_path_pass1", "image_path_pass2",
        "prompt",
    )
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "image/save"

    def save(self, images_pass1=None, images_pass2=None,
             samples_pass1=None, samples_pass2=None,
             image_save_path="", latent_save_path="", common_prefix="ComfyUI",
             format="png", quality=80, prompt="", prompt_pass2="", metadata=None,
             api_prompt=None, extra_pnginfo=None, field_schema="", suffix="",
             negative_prompt="", **kwargs):
        quality = max(0, min(100, int(quality)))
        raw_prefix = (common_prefix or "").strip()
        prefix = normalize_filename_prefix(common_prefix)
        if prefix != raw_prefix:
            logging.warning(
                "[Image-Metadata-Tools] SaveImageAndLatentDual 的 common_prefix 含非法文件名字符，"
                "已规范化：%.80r → %.80r", raw_prefix, prefix,
            )
        raw_suffix = suffix.strip() if isinstance(suffix, str) else ""
        suffix = normalize_filename_suffix(suffix)
        if suffix != raw_suffix:
            logging.warning(
                "[Image-Metadata-Tools] SaveImageAndLatentDual 的 suffix 含非法文件名字符或多余首尾符号，"
                "已规范化：%.80r → %.80r", raw_suffix, suffix,
            )
        img_dir = resolve_save_dir(image_save_path, self.output_dir)
        lat_dir = resolve_save_dir(latent_save_path, self.output_dir)

        # 二采两组入参声明为任意类型（`*`）：整组旁路时上游会把 MODEL / LATENT 等对象
        # 透传进来。先按真实类型收敛——认不出的当成未连线，后续「单份 / 两份」「是否加后缀」
        # 的逻辑自然走「二采缺席」分支，且不会把垃圾对象继续传给输出。
        images_pass2 = _coerce_images(images_pass2, "images_pass2")
        samples_pass2 = _coerce_latent(samples_pass2, "samples_pass2")

        # 两组共用同一个序号（与保存内容解耦：任一组缺席不影响取号）
        counter = joint_next_index(img_dir, lat_dir, prefix)

        # 公共部分：上游记录节点 < 本节点动态参数 < 专用入参 prompt / negative_prompt。
        # 在任何文件落盘之前完成解析/合并，避免解析失败时留下孤儿文件。
        base_record = merge_record_any(api_prompt, field_schema, kwargs, "SaveImageAndLatentDual")
        if isinstance(prompt, str) and prompt.strip():
            base_record["prompt"] = prompt
        if isinstance(negative_prompt, str) and negative_prompt.strip():
            base_record["negative_prompt"] = negative_prompt

        # 只为实际写出的目录建目录
        if images_pass1 is not None or images_pass2 is not None:
            os.makedirs(img_dir, exist_ok=True)
        if samples_pass1 is not None or samples_pass2 is not None:
            os.makedirs(lat_dir, exist_ok=True)

        # 关闭二采时一采结果会直接透传到二采入参：两组是同一份数据 → 按组只存一份、不加后缀。
        # 但两组提示词不同时图片元数据也不同，必须各写一份（否则二采提示词会丢）。
        # 任一组没连线（只跑了一采 / 只接了一采）同理：没有「成对」可言，按普通保存节点写单份。
        # 二采提示词只在「确实要保存二采图像」时才有意义：二采图缺席（没连 / 被旁路后按未连接
        # 处理）时不能拿它去覆盖二采那份元数据——单份保存退回 record_2 时会把二采词写进一采图。
        prompt_differs = images_pass2 is not None and _prompt_differs(prompt, prompt_pass2)
        both_images = images_pass1 is not None and images_pass2 is not None
        both_latents = samples_pass1 is not None and samples_pass2 is not None
        single_image = not both_images or (_same_images(images_pass1, images_pass2)
                                          and not prompt_differs)
        single_latent = not both_latents or _same_samples(samples_pass1, samples_pass2)

        if single_latent:
            if samples_pass1 is not None:
                latent_1 = self._save_latent(
                    samples_pass1, lat_dir, prefix, counter, api_prompt, extra_pnginfo,
                    suffix=suffix,
                )
                # 只写一份时二采路径指向同一文件（二采没连线则不给路径，与输出语义一致）
                latent_2 = latent_1 if samples_pass2 is not None else None
            else:
                latent_1 = None
                latent_2 = self._save_latent(
                    samples_pass2, lat_dir, prefix, counter, api_prompt, extra_pnginfo,
                    suffix=suffix,
                )
        else:
            latent_1 = self._save_latent(
                samples_pass1, lat_dir, prefix, counter, api_prompt, extra_pnginfo,
                suffix=_combine_suffix(suffix, SUFFIX_FIRST),
            )
            latent_2 = self._save_latent(
                samples_pass2, lat_dir, prefix, counter, api_prompt, extra_pnginfo,
                suffix=_combine_suffix(suffix, SUFFIX_SECOND),
            )

        # 各采只写自己的 latent_path：按图反查 latent 时一采图 ↔ 一采 latent
        record_1 = dict(base_record)
        if latent_1 is not None:
            record_1["latent_path"] = latent_1
        record_2 = dict(base_record)
        if latent_2 is not None:
            record_2["latent_path"] = latent_2
        if prompt_differs:
            # 二采提示词显式填写且与一采不同：只覆盖二采图片；留空则沿用一采那份（base_record 里已有）
            record_2["prompt"] = prompt_pass2

        if single_image and images_pass1 is not None:
            # 只写一份图（不加后缀）：一采在场就用一采那份；元数据优先一采，
            # 一采 latent 缺席时才用二采那份（此时 latent_path 指向二采 latent）。
            results, first_image_1 = self._save_images(
                images_pass1, img_dir, prefix, counter, format, quality,
                record_1 if latent_1 is not None else record_2,
                metadata, api_prompt, extra_pnginfo, suffix=suffix,
            )
            # 二采路径输出指向同一文件（避免下游断链）；二采没连线则不给路径
            first_image_2 = first_image_1 if images_pass2 is not None else None
        elif single_image:
            # 只接了一采没有、只有二采：以二采那份（含其元数据）写单份
            results, first_image_2 = self._save_images(
                images_pass2, img_dir, prefix, counter, format, quality,
                record_2, metadata, api_prompt, extra_pnginfo, suffix=suffix,
            )
            first_image_1 = None
        else:
            results, first_image_1 = self._save_images(
                images_pass1, img_dir, prefix, counter, format, quality,
                record_1, metadata, api_prompt, extra_pnginfo,
                suffix=_combine_suffix(suffix, SUFFIX_FIRST),
            )
            second_results, first_image_2 = self._save_images(
                images_pass2, img_dir, prefix, counter, format, quality,
                record_2, metadata, api_prompt, extra_pnginfo,
                suffix=_combine_suffix(suffix, SUFFIX_SECOND),
            )
            results += second_results

        return {
            "ui": {
                "images": results,
                "latents": [
                    {"filename": os.path.basename(path),
                     "subfolder": relative_subfolder(lat_dir, self.output_dir),
                     "type": self.type}
                    for path in dict.fromkeys(p for p in (latent_1, latent_2) if p is not None)
                ],
            },
            "result": (
                images_pass1,
                images_pass2,
                latent_1 or "",
                latent_2 or "",
                first_image_1 or "",
                first_image_2 or "",
                prompt or "",
            ),
        }
