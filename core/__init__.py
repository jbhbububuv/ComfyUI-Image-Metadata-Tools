"""共享层：`core/` 包的装配入口（节点层一律 `from ..core import ...`）。

    naming.py   注册名/分类常量 + V3 运行期探针
    values.py   通用值处理（安全序列化、空值判定、张量转 PIL）
    meta.py     record_any 容器 + 元数据载体（XMP / PNG tEXt / AVIF EXIF 读取 / 本包键过滤）
    dynamic.py  动态参数载荷 + 记录节点的 prompt 拾取
    webp.py     libwebp 调用（唯一读 webp_config 的地方）
    avif.py     AVIF 编码 + EXIF 注入（唯一用 PyAV/av 的地方）
    storage.py  目录语义、联合取号、文件名、输入目录枚举

约束（`tools/verify_package_layout.py` 强制）：

- 本层**不定义节点类、不读也不写 `NODE_CLASS_MAPPINGS`、不定义 `INPUT_TYPES`**，
  因此可被任何模块安全导入；
- 依赖只在本层内部向下流动（`values ← meta ← dynamic`、`meta ← webp`，
  `avif` / `naming` / `storage` 为叶子），节点层只能单向依赖本层。
"""
from .avif import (
    encode_avif,
    inject_avif_metadata,
    quality_to_crf,
)
from .dynamic import (
    DYNAMIC_FIELD_SLOTS,
    DYNAMIC_NAME_MAX,
    collect_dynamic_fields,
    collect_node_fields,
    dynamic_field_inputs,
    extract_legacy_field_rows,
    extract_record_any,
    getter_from_inputs,
    merge_record_any,
    parse_dynamic_schema,
    validate_entries,
)
from .meta import (
    FIELD_ENTRY_RE,
    OWN_METADATA_KEYS,
    build_png_info,
    build_record_any,
    build_xmp_packet,
    collect_metadata_dict,
    gather_image_metadata,
    parse_avif_exif,
    parse_field_entry,
    parse_xmp_metadata,
    pick_own_metadata,
)
from .naming import (
    DEPRECATED_PREFIX,
    FIELDS_CLASS_TYPE,
    LEGACY_ALIASES,
    LEGACY_FIELD_PREFIX,
    RECORD_CLASS_TYPES,
    SUMMARY_CATEGORY,
    SUMMARY_SUFFIX,
    V3_AVAILABLE,
    metadata_disabled,
    v3io,
)
from .storage import (
    joint_next_index,
    list_input_files,
    max_index_in_dir,
    normalize_filename_prefix,
    normalize_filename_suffix,
    numbered_filename,
    relative_subfolder,
    resolve_save_dir,
)
from .values import is_blank, is_link, publish_safe, tensor_to_pil, to_json_str
from .webp import (
    attach_metadata,
    encode_lossy,
    encode_webp,
    get_cwebp_path,
    get_webpmux_path,
    run,
)


__all__ = [
    # 命名常量
    "SUMMARY_CATEGORY",
    "SUMMARY_SUFFIX",
    "LEGACY_ALIASES",
    "DEPRECATED_PREFIX",
    "RECORD_CLASS_TYPES",
    "FIELDS_CLASS_TYPE",
    "LEGACY_FIELD_PREFIX",
    # 兼容探针
    "V3_AVAILABLE",
    "v3io",
    "metadata_disabled",
    # 通用值处理
    "publish_safe",
    "to_json_str",
    "is_link",
    "is_blank",
    "tensor_to_pil",
    # record_any 容器
    "FIELD_ENTRY_RE",
    "parse_field_entry",
    "build_record_any",
    # 元数据载体
    "OWN_METADATA_KEYS",
    "build_xmp_packet",
    "parse_xmp_metadata",
    "parse_avif_exif",
    "gather_image_metadata",
    "pick_own_metadata",
    "collect_metadata_dict",
    "build_png_info",
    # 动态参数
    "DYNAMIC_FIELD_SLOTS",
    "DYNAMIC_NAME_MAX",
    "dynamic_field_inputs",
    "validate_entries",
    "parse_dynamic_schema",
    "getter_from_inputs",
    "collect_dynamic_fields",
    "collect_node_fields",
    "extract_legacy_field_rows",
    # prompt 拾取
    "extract_record_any",
    "merge_record_any",
    # libwebp 调用
    "run",
    "encode_lossy",
    "attach_metadata",
    "encode_webp",
    "get_cwebp_path",
    "get_webpmux_path",
    # AVIF 编码与元数据注入
    "quality_to_crf",
    "encode_avif",
    "inject_avif_metadata",
    # 目录与取号
    "resolve_save_dir",
    "relative_subfolder",
    "max_index_in_dir",
    "joint_next_index",
    "normalize_filename_prefix",
    "normalize_filename_suffix",
    "numbered_filename",
    "list_input_files",
]
