# 验证「包结构 / 职责划分 / 代码复用」本身，而不是节点行为。
#
# 结构目标（用户需求）：**为节省上下文，把过大文件按职责/大分类拆开**；允许**简单分层**，
# 且**以职责连贯为先**（不为凑行数把同类逻辑切碎）。落地为两个子包的简单分层：
#
#   __init__.py        包入口，只装配
#   core/              共享层：7 个职责模块 + 装配入口（不定义节点、不碰注册表）
#   nodes/             节点层：8 个职责模块 + 装配入口 + 注册装配
#   webp_config.py     libwebp 路径配置
#
# 本脚本把该结构约束**固化**下来，防日后又被写回一个大文件（或反过来拆得过分碎）：
#   1. 模块清单恰好为上表所列，每个文件都 ≤ 500 行，且**反向断言**不得出现别的子包
#      （含已被删掉的单文件 core.py / nodes.py 与 node_defs/ 子包）；
#   2. 分层约束：core/ 内不出现节点概念与注册表，core/ 内部依赖只按白名单单向流动，
#      nodes/ 只依赖 core/（同层依赖仅限「保存节点复用父类」与注册装配、包入口）；
#   3. 注册清单逐项锁定（32 个注册名 + 显示名 + 分类），保证结构变更没改变对外契约；
#   4. 旧访问路径 nodes.<符号> / 包级 _extract_record_any 仍然可用；
#   5. 复用点落地：重复实现已收敛到单点（无第二处 PngInfo / subprocess / webp_config /
#      re.escape / os.listdir / Image.fromarray）；
#   6. 复用函数与它们替代掉的内联写法**行为等价**（PngInfo 键、元数据字典、文件名、张量转 PIL）；
#   7. 每个模块的外部依赖都真的 import 了（拆文件最易漏 import 的静态兜底）。
import ast
import importlib.util
import json
import os
import sys

import numpy as np

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY_ROOT = os.path.dirname(os.path.dirname(PKG_DIR))

sys.path.insert(0, COMFY_ROOT)

spec = importlib.util.spec_from_file_location(
    "cimt", os.path.join(PKG_DIR, "__init__.py"),
    submodule_search_locations=[PKG_DIR],
)
pkg = importlib.util.module_from_spec(spec)
sys.modules["cimt"] = pkg
spec.loader.exec_module(pkg)

import torch  # noqa: E402
from PIL import Image  # noqa: E402

core = pkg.core
nodes = sys.modules["cimt.nodes"]

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def read(rel):
    with open(os.path.join(PKG_DIR, rel), encoding="utf-8") as f:
        return f.read()


def line_count(rel):
    return len(read(rel).splitlines())


def code_facts(rel):
    """用 AST 取「真实代码」里的事实：导入的模块名 / 引用的名字。

    刻意不看注释与文档字符串——否则「文档里提到 core」会被误判成依赖。
    """
    tree = ast.parse(read(rel))
    modules, names = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return modules, names


def defines_class(rel):
    return any(isinstance(n, ast.ClassDef) for n in ast.walk(ast.parse(read(rel))))


def class_names(rel):
    return {n.name for n in ast.walk(ast.parse(read(rel))) if isinstance(n, ast.ClassDef)}


def bound_names(rel):
    """模块里所有「被绑定的名字」：任何 import（含函数内）+ 定义 + 赋值 + 异常变量。"""
    tree = ast.parse(read(rel))
    bound = set(dir(__builtins__) if not isinstance(__builtins__, dict) else __builtins__)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bound.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                bound.add(a.asname or a.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args
                for a in (*args.posonlyargs, *args.args, *args.kwonlyargs):
                    bound.add(a.arg)
                if args.vararg:
                    bound.add(args.vararg.arg)
                if args.kwarg:
                    bound.add(args.kwarg.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
    return bound


# ---------------------------------------------------------------- 1. 结构与行数预算
print("== 1. 模块清单与行数预算 ==")

CORE_MODULES = ["naming", "values", "meta", "dynamic", "webp", "avif", "storage"]
NODE_MODULES = ["record", "view", "save", "save_avif", "save_dual", "switch", "text", "register"]
EXPECTED_FILES = (
    ["__init__.py", "webp_config.py", "core/__init__.py", "nodes/__init__.py"]
    + [f"core/{m}.py" for m in CORE_MODULES]
    + [f"nodes/{m}.py" for m in NODE_MODULES]
)
missing = [p for p in EXPECTED_FILES if not os.path.isfile(os.path.join(PKG_DIR, p))]
check("core/ 与 nodes/ 的职责文件全部就位", not missing, str(missing))

# 反向断言：只允许 core/ 与 nodes/ 两个子包
subpackages = sorted(
    os.path.relpath(os.path.join(dirpath, fn), PKG_DIR).replace("\\", "/")
    for dirpath, _dirs, files in os.walk(PKG_DIR)
    if "__pycache__" not in dirpath and ".git" not in dirpath
    for fn in files
    if fn == "__init__.py" and os.path.normpath(dirpath) != os.path.normpath(PKG_DIR)
)
check("子包恰好只有 core/ 与 nodes/（分层不再增加）",
      subpackages == ["core/__init__.py", "nodes/__init__.py"], str(subpackages))

flat_left = [f for f in ("core.py", "nodes.py") if os.path.isfile(os.path.join(PKG_DIR, f))]
check("旧的单文件 core.py / nodes.py 已彻底移除", not flat_left, str(flat_left))

pkg_modules = sorted(
    os.path.relpath(os.path.join(dirpath, fn), PKG_DIR).replace("\\", "/")
    for dirpath, _dirs, files in os.walk(PKG_DIR)
    if "__pycache__" not in dirpath and ".git" not in dirpath
    and os.path.relpath(dirpath, PKG_DIR).replace("\\", "/")
    not in ("tools", "web", "locales", "docs")
    for fn in files
    if fn.endswith(".py")
)
check("包内 python 模块恰好为清单所列",
      sorted(pkg_modules) == sorted(EXPECTED_FILES),
      f"多={sorted(set(pkg_modules) - set(EXPECTED_FILES))} 少={sorted(set(EXPECTED_FILES) - set(pkg_modules))}")

# 行数预算：单个文件 ≤ 500 行（用户允许适当超，但当前都在预算内；超了就说明职责还能再分）
LINE_BUDGET = 500
over = [(p, line_count(p)) for p in EXPECTED_FILES if line_count(p) > LINE_BUDGET]
check(f"每个文件都不超过 {LINE_BUDGET} 行", not over, str(over))

biggest = max(EXPECTED_FILES, key=line_count)
check("最大单文件小于拆分前的大文件（原 core.py 752 / nodes.py 1147 行）",
      line_count(biggest) < 752,
      f"最大 {biggest} = {line_count(biggest)} 行")

# ---------------------------------------------------------------- 2. 分层约束
print("\n== 2. 分层与依赖方向 ==")

core_files = [f"core/{m}.py" for m in CORE_MODULES]
node_files = [f"nodes/{m}.py" for m in NODE_MODULES]

upward = [p for p in core_files if any("nodes" in m for m in code_facts(p)[0])]
check("core/ 不依赖 nodes/（共享层不知道节点层存在）", not upward, str(upward))

reg_in_core = [p for p in core_files if "NODE_CLASS_MAPPINGS" in code_facts(p)[1]]
check("core/ 不碰节点注册表", not reg_in_core, str(reg_in_core))

cls_in_core = [p for p in core_files if defines_class(p)]
check("core/ 不定义任何类", not cls_in_core, str(cls_in_core))

node_in_core = [p for p in core_files if "INPUT_TYPES" in code_facts(p)[1]]
check("core/ 不定义节点入参（无 INPUT_TYPES）", not node_in_core, str(node_in_core))

# core/ 内部依赖白名单（单向，防回环）
CORE_ALLOWED = {
    "core/values.py": set(),
    "core/naming.py": set(),
    "core/storage.py": set(),
    "core/meta.py": {".values"},
    "core/dynamic.py": {".meta", ".naming", ".values"},
    "core/webp.py": {".meta", "..webp_config"},
    "core/avif.py": set(),
}
bad_edge = []
for rel, allowed in CORE_ALLOWED.items():
    rel_imports = {m for m in code_facts(rel)[0] if m.startswith(".")}
    if rel_imports - allowed:
        bad_edge.append(f"{rel}: {sorted(rel_imports - allowed)}")
check("core/ 内部依赖只按白名单单向流动", not bad_edge, str(bad_edge))

# nodes/ 只依赖 core/；同层依赖只允许「二采节点继承统合节点」「注册装配」与「包入口」
NODES_ALLOWED = {
    "nodes/record.py": {"..core"},
    "nodes/view.py": {"..core"},
    "nodes/save.py": {"..core"},
    "nodes/save_avif.py": {"..core"},
    "nodes/save_dual.py": {"..core", ".save"},
    "nodes/switch.py": {"..core"},
    "nodes/text.py": set(),
    "nodes/register.py": {"..core", ".record", ".save", ".save_avif", ".save_dual", ".switch",
                          ".text", ".view"},
    "nodes/__init__.py": {"..", "..core", "..webp_config", ".record", ".register",
                          ".save", ".save_avif", ".save_dual", ".switch", ".text", ".view"},
}
bad_node_edge = []
for rel, allowed in NODES_ALLOWED.items():
    rel_imports = {m for m in code_facts(rel)[0] if m.startswith(".")}
    if rel_imports - allowed:
        bad_node_edge.append(f"{rel}: {sorted(rel_imports - allowed)}")
check("nodes/ 只依赖 core/（同层依赖仅二采继承、注册装配与包入口）", not bad_node_edge, str(bad_node_edge))

EXPECTED_NODE_CLASSES = {
    "RecordImageMetadata", "ViewImageMetadata", "SaveImageWebP", "SaveImageAVIF", "SaveImagePNG",
    "SaveLatentFile", "SaveImageAndLatent", "SaveImageAndLatentDual",
    "ConvertImageToWorkflow", "PreviewTextPassthrough", "RandomPromptPicker",
    "LazySwitchMulti", "RecordMetadataFields", "RecordMetadataFieldsSummary",
}
got_classes = set()
for rel in node_files:
    got_classes |= class_names(rel)
check("14 个节点类全部落在 nodes/ 的职责模块里",
      EXPECTED_NODE_CLASSES <= got_classes,
      str(sorted(EXPECTED_NODE_CLASSES - got_classes)))

assigning = [p for p in node_files if "NODE_CLASS_MAPPINGS =" in read(p)]
check("注册表只在 nodes/register.py 里装配", assigning == ["nodes/register.py"], str(assigning))

init_src = read("__init__.py")
check("包入口只做装配（无节点类、无 INPUT_TYPES）",
      not defines_class("__init__.py") and "INPUT_TYPES" not in code_facts("__init__.py")[1])
check("包入口只从 core/ 与 nodes/ 取值",
      "from .core import" in init_src and "from .nodes import" in init_src)

# ---------------------------------------------------------------- 3. 对外注册契约锁定
print("\n== 3. 注册契约锁定 ==")

EXPECTED_MAPPING = {
    "ConvertImageToWorkflow": ("图片转工作流", "image/workflow"),
    "ConvertImageToWorkflow@tools": ("图片转工作流", "metadata_tools"),
    "ImageMetadataViewer": ("（旧）查看图片元数据", "image/metadata"),
    "ImageToWorkflow": ("（旧）图片转工作流", "image/workflow"),
    "PreviewTextPassthrough": ("预览文本（透传）", "text/preview"),
    "PreviewTextPassthrough@tools": ("预览文本（透传）", "metadata_tools"),
    "RandomPromptPicker": ("随机取词（提示词抽样）", "text/random"),
    "RandomPromptPicker@tools": ("随机取词（提示词抽样）", "metadata_tools"),
    "RecordAnyToMetadata": ("（旧）记录图片元数据", "image/metadata"),
    "RecordImageMetadata": ("记录图片元数据", "image/metadata"),
    "RecordImageMetadata@tools": ("记录图片元数据", "metadata_tools"),
    "RecordMetadataFields": ("记录多字段元数据（可增删参数）", "image/metadata"),
    "RecordMetadataFields@tools": ("记录多字段元数据（可增删参数）", "metadata_tools"),
    "SaveImageAndLatent": ("保存图片与 Latent（含元数据）", "image/save"),
    "SaveImageAndLatent@tools": ("保存图片与 Latent（含元数据）", "metadata_tools"),
    "SaveImageAndLatentDual": ("保存图片与 Latent（二采·含元数据）", "image/save"),
    "SaveImageAndLatentDual@tools": ("保存图片与 Latent（二采·含元数据）", "metadata_tools"),
    "SaveImageAVIF": ("保存 AVIF（有损·含元数据）", "image/save"),
    "SaveImageAVIF@tools": ("保存 AVIF（有损·含元数据）", "metadata_tools"),
    "SaveImagePNG": ("保存 PNG（输出路径）", "image/save"),
    "SaveImagePNG@tools": ("保存 PNG（输出路径）", "metadata_tools"),
    "SaveImageWebP": ("保存 WebP（有损·含元数据）", "image/save"),
    "SaveImageWebP@tools": ("保存 WebP（有损·含元数据）", "metadata_tools"),
    "SaveLatentFile": ("保存 Latent（输出路径）", "image/save"),
    "SaveLatentFile@tools": ("保存 Latent（输出路径）", "metadata_tools"),
    "LazySwitchMulti": ("多路懒开关", "utils/switch"),
    "LazySwitchMulti@tools": ("多路懒开关", "metadata_tools"),
    "SaveLatentWithPath": ("（旧）保存 Latent（输出路径）", "image/save"),
    "SavePNGWithPath": ("（旧）保存 PNG（输出路径）", "image/save"),
    "SaveWebP_Lossy": ("（旧）保存 WebP（有损·含元数据）", "image/save"),
    "ViewImageMetadata": ("查看图片元数据", "image/metadata"),
    "ViewImageMetadata@tools": ("查看图片元数据", "metadata_tools"),
}

got_names = set(pkg.NODE_CLASS_MAPPINGS)
check("注册名集合与拆分前完全一致（32 个）", got_names == set(EXPECTED_MAPPING),
      f"多={sorted(got_names - set(EXPECTED_MAPPING))} 少={sorted(set(EXPECTED_MAPPING) - got_names)}")
check("注册表与显示名表键一致",
      set(pkg.NODE_CLASS_MAPPINGS) == set(pkg.NODE_DISPLAY_NAME_MAPPINGS))

bad = []
for name, (display, category) in EXPECTED_MAPPING.items():
    cls = pkg.NODE_CLASS_MAPPINGS.get(name)
    if cls is None:
        bad.append(f"{name}: 缺失")
        continue
    if pkg.NODE_DISPLAY_NAME_MAPPINGS.get(name) != display:
        bad.append(f"{name}: 显示名 {pkg.NODE_DISPLAY_NAME_MAPPINGS.get(name)!r}")
    if getattr(cls, "CATEGORY", None) != category:
        bad.append(f"{name}: 分类 {getattr(cls, 'CATEGORY', None)!r}")
check("显示名与分类逐项一致（含旧名别名与 @tools 别名）", not bad, str(bad[:5]))

check("nodes 与包入口拿到的是同一批映射",
      nodes.NODE_CLASS_MAPPINGS is pkg.NODE_CLASS_MAPPINGS)

# ---------------------------------------------------------------- 4. 旧访问路径
print("\n== 4. 旧访问路径 ==")

LEGACY_SYMBOLS = [
    # 包级
    "_extract_record_any", "extract_record_any", "NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS",
    # 值处理
    "_publish_safe", "_to_json_str", "_is_link", "_is_blank", "_tensor_to_pil",
    # 容器
    "_build_record_any", "_parse_field_entry",
    # 元数据载体
    "_build_xmp_packet", "_parse_xmp_metadata", "_gather_image_metadata",
    # 动态参数
    "DYNAMIC_FIELD_SLOTS", "_dynamic_field_inputs", "_validate_dynamic_entries",
    "_parse_dynamic_schema", "_dynamic_getter_from_inputs", "_collect_dynamic_fields",
    "_extract_legacy_field_rows",
    # libwebp
    "_run", "_encode_lossy", "_attach_metadata", "webp_config",
    # 目录/取号
    "_resolve_save_dir", "_max_index_in_dir", "_joint_next_index",
    # 命名与探针
    "_SUMMARY_CATEGORY", "_SUMMARY_SUFFIX", "_LEGACY_ALIASES", "_V3_AVAILABLE",
    # 节点类
    "RecordImageMetadata", "ViewImageMetadata", "SaveImageWebP", "SaveImageAVIF", "SaveImagePNG",
    "SaveLatentFile", "SaveImageAndLatent", "SaveImageAndLatentDual", "ConvertImageToWorkflow",
    "PreviewTextPassthrough", "RandomPromptPicker",
    # 共享层直通名（外部脚本在用）
    "pick_own_metadata",
]
lost = [s for s in LEGACY_SYMBOLS if not hasattr(nodes, s)]
check("旧访问路径 nodes.<符号> 全部保留", not lost, str(lost))
check("包入口保留旧私有名 _extract_record_any", hasattr(pkg, "_extract_record_any"))
check("nodes 与 core 的核心函数是同一对象",
      nodes._collect_dynamic_fields is core.collect_dynamic_fields
      and nodes._extract_record_any is core.extract_record_any
      and nodes._gather_image_metadata is core.gather_image_metadata
      and nodes.pick_own_metadata is core.pick_own_metadata)
check("V3 节点在 nodes 与注册表中是同一个类",
      nodes.RecordMetadataFields is pkg.NODE_CLASS_MAPPINGS["RecordMetadataFields"])

# ---------------------------------------------------------------- 5. 复用点收敛
print("\n== 5. 复用点收敛 ==")

nodes_src = {p: read(p) for p in node_files}
core_src = {p: read(p) for p in core_files}

add_text_in_nodes = [p for p, s in nodes_src.items() if ".add_text(" in s or "PngImagePlugin" in s]
check("PngInfo 文本块只在 core/meta.py 一处构建",
      not add_text_in_nodes and core_src["core/meta.py"].count("add_text(") == 4,
      f"nodes 里={add_text_in_nodes}, core/meta.py={core_src['core/meta.py'].count('add_text(')} 处")

hard = [(p, k) for p, s in nodes_src.items()
        for k in ("subprocess", "BIN_DIR", "libwebp-") if k in s]
check("libwebp 调用与工具路径只在 core/webp.py 一处（nodes 只暴露 webp_config 模块名）",
      not hard and "from .. import webp_config" in read("nodes/__init__.py"), str(hard))

dup = [(p, k) for p, s in list(nodes_src.items()) + list(core_src.items())
       for k in ("re.escape(", "os.listdir(") if k in s]
check("取号/输入枚举只在 core/storage.py 一处",
      sorted({p for p, _ in dup}) == ["core/storage.py"], str(dup))

dup2 = [(p, k) for p, s in nodes_src.items()
        for k in ("Image.fromarray(", "np.clip(") if k in s]
check("张量转 PIL 只在 core/values.py 一处（nodes 不碰数组归一化）",
      not dup2 and "Image.fromarray(" in core_src["core/values.py"], str(dup2))

check("三个保存节点都复用 core.merge_record_any（record_any 合并顺序单点）",
      nodes_src["nodes/save.py"].count("merge_record_any(") == 3,
      f"出现 {nodes_src['nodes/save.py'].count('merge_record_any(')} 次")
check("二采节点也复用 core.merge_record_any（同一条合并顺序）",
      nodes_src["nodes/save_dual.py"].count("merge_record_any(") == 1,
      f"出现 {nodes_src['nodes/save_dual.py'].count('merge_record_any(')} 次")
check("二采节点复用父类写入方法（不重复实现落盘/元数据组装）",
      "def _save_images" not in nodes_src["nodes/save_dual.py"]
      and "def _save_latent" not in nodes_src["nodes/save_dual.py"]
      and "def save_torch_file" not in nodes_src["nodes/save_dual.py"])

check("文件名后缀规范化只在 core/storage.py 一处（两保存节点都调用 normalize_filename_suffix）",
      core_src["core/storage.py"].count("def normalize_filename_suffix(") == 1
      and "normalize_filename_suffix(" in nodes_src["nodes/save.py"]
      and "normalize_filename_suffix(" in nodes_src["nodes/save_dual.py"],
      f"save.py={nodes_src['nodes/save.py'].count('normalize_filename_suffix(')} "
      f"save_dual.py={nodes_src['nodes/save_dual.py'].count('normalize_filename_suffix(')}")

hardcoded_sub = [p for p, s in nodes_src.items() if '"subfolder": ""' in s]
check("预览取图路径的 subfolder 统一由 core.relative_subfolder 计算（不再写死空串）",
      not hardcoded_sub
      and nodes_src["nodes/save.py"].count("relative_subfolder(") == 2
      and nodes_src["nodes/save_dual.py"].count("relative_subfolder(") == 1,
      f"写死={hardcoded_sub} save={nodes_src['nodes/save.py'].count('relative_subfolder(')} "
      f"dual={nodes_src['nodes/save_dual.py'].count('relative_subfolder(')}")

# ---------------------------------------------------------------- 6. 复用函数行为等价
print("\n== 6. 复用函数与内联写法等价 ==")

prompt = {"1": {"class_type": "KSampler"}}
extra = {"workflow": {"nodes": []}}
record_any = {"模型": "SDXL"}


def png_text_pairs(png_info):
    """从 PngInfo 取出 (键 → 值)。

    Pillow 把文本块存成 `chunks=[(cid, data, …)]`：`tEXt` 是 `b'key\\x00value'`，
    含非 latin-1 字符时自动改用 `iTXt`（`b'key\\x00…\\x00value'`）——两者都取「首段为键、
    末段为值」即可，本包的中文元数据走的正是 iTXt 分支。
    """
    pairs = {}
    for cid, data, *_rest in png_info.chunks:
        assert cid in (b"tEXt", b"iTXt"), cid
        fields = data.split(b"\x00")
        pairs[fields[0].decode("utf-8")] = fields[-1].decode("utf-8", "replace")
    return pairs


info = core.build_png_info(prompt, extra, "自定义", record_any)
expect_keys = {"prompt", "workflow", "custom_metadata", "record_any"}
check("build_png_info 的 tEXt 键与手写一致",
      set(png_text_pairs(info)) == expect_keys, str(set(png_text_pairs(info))))
check("build_png_info 值是 JSON 字符串",
      json.loads(png_text_pairs(info)["prompt"]) == prompt)
check("build_png_info(disabled=True) 返回 None", core.build_png_info(prompt, disabled=True) is None)
check("build_png_info 无 record_any 时不写该键",
      set(png_text_pairs(core.build_png_info(prompt))) == {"prompt"})

d = core.collect_metadata_dict(prompt, extra, "自定义", record_any)
check("collect_metadata_dict 键布局与手写一致", set(d) == expect_keys, str(set(d)))
check("collect_metadata_dict 空 record_any 不产生该键",
      "record_any" not in core.collect_metadata_dict(prompt, None, None, {}))
check("collect_metadata_dict 与 build_png_info 用同一套键规则",
      set(core.collect_metadata_dict(prompt, extra, "自定义", record_any))
      == set(png_text_pairs(core.build_png_info(prompt, extra, "自定义", record_any))))

check("numbered_filename 与核心命名一致",
      core.numbered_filename("abc", 1, "webp") == "abc_00001_.webp")
check("numbered_filename 带后缀时插在序号后、扩展名前",
      core.numbered_filename("A", 12, "png", "一采") == "A_00012_一采.png")

check("relative_subfolder 与核心 subfolder 语义一致（相对 output、根目录为「」）",
      core.relative_subfolder(os.path.join(PKG_DIR, "core"), PKG_DIR) == "core"
      and core.relative_subfolder(PKG_DIR, PKG_DIR) == "")
check("relative_subfolder 对 output 之外的目录回退空串（不给带 .. 的路径）",
      core.relative_subfolder(COMFY_ROOT, PKG_DIR) == "",
      core.relative_subfolder(COMFY_ROOT, PKG_DIR))

t = torch.rand((5, 7, 3))
mine = core.tensor_to_pil(t)
inline = Image.fromarray(np.clip(255. * t.cpu().numpy(), 0, 255).astype(np.uint8))
check("tensor_to_pil 与核心 SaveImage 的内联写法逐字节一致", mine.tobytes() == inline.tobytes())
t4 = torch.rand((4, 4, 4))
check("tensor_to_pil 4 通道 → RGBA",
      core.tensor_to_pil(t4).mode == Image.fromarray(
          np.clip(255. * t4.cpu().numpy(), 0, 255).astype(np.uint8)).mode)

check("动态参数合并在 core 里只有一条实现路径",
      core.merge_record_any(
          {"n": {"class_type": "RecordImageMetadata",
                 "inputs": {"any_value": "U", "field_name": "上游"}}},
          "", {}) == {"上游": "U"})
check("merge_record_any 的本节点动态参数覆盖同名上游字段",
      core.merge_record_any(
          {"n": {"class_type": "RecordImageMetadata",
                 "inputs": {"any_value": "U", "field_name": "上游"}}},
          '[{"name":"上游","slot":1}]', {"value_1": "本节点"}) == {"上游": "本节点"})

# ---------------------------------------------------------------- 7. 语法与可导入性
print("\n== 7. 语法与可导入性 ==")

bad_syntax = []
for dirpath, _dirs, files in os.walk(PKG_DIR):
    if os.path.basename(dirpath) in ("__pycache__", ".git", "web", "locales"):
        continue
    for fn in files:
        if not fn.endswith(".py"):
            continue
        full = os.path.join(dirpath, fn)
        try:
            ast.parse(open(full, encoding="utf-8").read())
        except SyntaxError as exc:
            bad_syntax.append(f"{os.path.relpath(full, PKG_DIR)}: {exc}")
check("本包所有 .py 语法正确（含 tools/）", not bad_syntax, str(bad_syntax[:3]))

mods = ["cimt.core", "cimt.nodes"] + \
    [f"cimt.core.{m}" for m in CORE_MODULES] + [f"cimt.nodes.{m}" for m in NODE_MODULES]
not_loaded = [m for m in mods if m not in sys.modules]
check("包加载后全部子模块都已在 sys.modules（无惰性/循环缺口）",
      not not_loaded, str(not_loaded))

check("core 的 __all__ 与实际属性对齐",
      all(hasattr(core, n) for n in core.__all__),
      str([n for n in core.__all__ if not hasattr(core, n)]))
check("nodes 的 __all__ 与实际属性对齐",
      all(hasattr(nodes, n) for n in nodes.__all__),
      str([n for n in nodes.__all__ if not hasattr(nodes, n)]))
check("WEB_DIRECTORY 仍指向 ./web", pkg.WEB_DIRECTORY == "./web")

# 拆文件最易漏 import：对每个模块检查「用到的外部名是否真的被绑定」
EXTERNAL_NAMES = {
    "json", "os", "re", "logging", "random", "subprocess", "tempfile", "np", "torch",
    "Image", "PngInfo", "ExifTags", "folder_paths", "args", "comfy", "v3io",
    "av", "struct", "Fraction", "ColorPrimaries", "ColorTrc", "ColorRange",
}
missing_imports = []
for rel in EXPECTED_FILES:
    bound = bound_names(rel)
    used = {n.id for n in ast.walk(ast.parse(read(rel))) if isinstance(n, ast.Name)}
    for name in sorted(EXTERNAL_NAMES & used):
        if name not in bound:
            missing_imports.append(f"{rel}: {name}")
check("每个模块用到外部依赖都已 import（拆分漏 import 的静态兜底）",
      not missing_imports, str(missing_imports))

# ---------------------------------------------------------------- 防御回归
deep = 40
for _ in range(deep):
    deep = [deep]
try:
    safe_deep = core.publish_safe(deep)
    deep_ok = "已省略" in str(safe_deep)
except RecursionError:
    deep_ok = False
check("publish_safe 对深层嵌套截断而不抛 RecursionError", deep_ok)
check("publish_safe 浅层结构语义不变",
      core.publish_safe({"a": [1, 2], "b": (3,)}) == {"a": [1, 2], "b": [3]})

log_leak = [rel for rel in ("core/dynamic.py", "nodes/save.py", "nodes/save_dual.py")
            if "%r → %r" in read(rel) or "参数 %r" in read(rel)]
check("用户字符串进入告警日志前统一截断", not log_leak, str(log_leak))

# ---------------------------------------------------------------- 汇总
print()
if failures:
    print(f"{len(failures)} 项失败：")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("ALL OK")
