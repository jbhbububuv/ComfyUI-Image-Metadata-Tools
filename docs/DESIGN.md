# 架构设计（ComfyUI-Image-Metadata-Tools）

技术向文档，说明本包的模块职责、元数据规范、数据流与设计取舍。

## 1. 目标

- 把「任意输入」记录为图像元数据（`RecordImageMetadata`）。
- 用 `cwebp.exe` 有损压缩存入 WebP，并用 `webpmux.exe` 注入与 PNG(SaveImage) 一致的元数据  
  （`SaveImageWebP`）。
- 用 PyAV + SVT-AV1 有损压缩存入 AVIF（与核心内置 `SaveImageAdvanced` 的 avif 分支同路线），  
  元数据写入 EXIF 的 `键:JSON` 标签（`SaveImageAVIF`）。
- 查看任意图片的元数据（`ViewImageMetadata`），并把它转回工作流写到 output  
  （`ConvertImageToWorkflow`）。
- 复用核心 `SaveImage` / `SaveLatent`，额外输出保存路径（`SaveImagePNG` / `SaveLatentFile`）。
- 统合保存：一个节点同时写出图片（PNG/WebP/AVIF 三选一）与 `.latent`，两文件**联合编号**，  
  并把 latent 路径自动写入图片元数据（`SaveImageAndLatent`）。
- 内联文本预览：预览第二个字符串、透传第一个字符串，**不设 OUTPUT_NODE** 以避免作为终端节点强制上游执行  
  （`PreviewTextPassthrough`，用于 lazy switch + LLM 思考内容场景）。

## 2. 模块划分

**两个子包的简单分层**（依赖只向下流动，`tools/verify_package_layout.py` 用 AST 断言这几条约束，
并**反向断言子包只有 `core/` 与 `nodes/`**）：

```
__init__.py            只装配：节点映射 + WEB_DIRECTORY + 核心 SaveImage 补丁
    └── nodes/         节点层：record / view / save / save_avif / save_dual / switch / text + register（注册装配）+ __init__（聚合与旧名兼容）
            └── core/  共享层：naming / values / meta / dynamic / webp / avif / storage + __init__（聚合）
                              不 import nodes/、不碰注册表、不定义 class 与 INPUT_TYPES
webp_config.py         libwebp 路径配置（只由 core/webp.py 读）
```

| 模块 | 职责 |
| --- | --- |
| `__init__.py` | 装配节点映射、`WEB_DIRECTORY`，并对核心 `SaveImage` 打补丁以注入 `record_any` |
| `core/__init__.py` | 共享层装配：把各模块公开名聚合成一个入口（节点层一律 `from ..core import ...`） |
| `core/naming.py` | 注册名/分类常量 + V3 运行期探针（`V3_AVAILABLE`/`v3io`）+ `metadata_disabled()` |
| `core/values.py` | 值处理叶子：`publish_safe` / `to_json_str` / `is_link` / `is_blank` / `tensor_to_pil` |
| `core/meta.py` | `record_any` 容器 + 元数据载体（XMP、PNG tEXt、**AVIF EXIF** `parse_avif_exif`、读取 `gather_image_metadata`、本包键过滤）+ 复用点 `collect_metadata_dict`/`build_png_info` |
| `core/dynamic.py` | 动态参数载荷 + 记录节点的 prompt 拾取（共用同一套字段收集） |
| `core/webp.py` | libwebp 调用；唯一接触 `webp_config` 的地方 |
| `core/avif.py` | AVIF 编码（PyAV + SVT-AV1，`quality_to_crf`/`encode_avif`）+ EXIF 注入（`_avif_exif`/`inject_avif_metadata` 改 BMFF box）；唯一用 `av` 的地方 |
| `core/storage.py` | 目录语义、联合取号、输出文件名、输入目录枚举 |
| `nodes/__init__.py` | 节点层装配 + 旧私有名兼容段（保留 `nodes.<符号>` 历史访问路径，`tools/verify_*.py` 与外部脚本在用） |
| `nodes/record.py` | 记录类：`RecordImageMetadata` + V3 `RecordMetadataFields`（+ `@tools` 别名 + `V3_ENTRIES`） |
| `nodes/view.py` | 查看类：`ViewImageMetadata` + `ConvertImageToWorkflow` |
| `nodes/save.py` | 保存类：`SaveImageWebP` / `SaveImagePNG` / `SaveLatentFile` / `SaveImageAndLatent`（写入方法带 `suffix` 参数，供二采节点复用；`_save_images` 按 format 分派 PNG/WebP/AVIF） |
| `nodes/save_avif.py` | AVIF 保存节点：`SaveImageAVIF`（对标 `SaveImageWebP`：quality + metadata + 动态参数 + 隐藏 prompt/extra_pnginfo） |
| `nodes/save_dual.py` | 二采保存：`SaveImageAndLatentDual`（继承 `SaveImageAndLatent`，两图两 latent、`_一采`/`_二采` 后缀） |
| `nodes/switch.py` | 多路懒开关：`LazySwitchMulti`（每组二选一、共用布尔、`lazy` + `check_lazy_status`） |
| `nodes/text.py` | 文本类：`PreviewTextPassthrough` / `RandomPromptPicker` |
| `nodes/register.py` | 注册装配：原名 + 旧名别名 + `@tools` 汇总别名（注册表只在这里装配） |
| `webp_config.py` | libwebp 路径解析（`WEBP_BIN_DIR` → `PATH` → Windows 常见目录，结果存于 `BIN_DIR`） |
| `web/metadata_tools.js` / `dynamic_fields.js` | 前端扩展：质量条件显隐 / 动态参数编辑器 |
| `locales/zh/` | 中文本地化（节点显示名、入参出参译名、分类名） |
| `tools/` | 非节点脚本：清理工具 + 验证脚本 |
| `docs/DESIGN.md` | 本文档 |
| `README.md` / `LICENSE` / `requirements.txt` | 用户手册 / MIT 许可证 / Python 依赖（PyAV、Pillow） |

行数预算（结构验证脚本强制）：**每个文件 ≤ 500 行**（当前最大 `nodes/save.py` 500 行）。
历史：1532 行单文件 → `core/`(9)+`node_defs/`(11)+薄兼容层共 4 层 23 文件（因「过度分层」被合并回
单层 `core.py`+`nodes.py`）→ 本轮因单文件过大（752 + 1147 行）按职责拆回**两个子包**，
但每个子包只保留职责连贯的几个模块（`core/` 7 个 + `nodes/` 8 个），不再有纯转发层。

> 文档中出现的下划线私有名（如 `_build_record_any` / `_extract_record_any`）是重构前的写法。重构后它们的正式位置
> 在 `core/` 对应模块里（见上表）；`nodes/__init__.py` 末尾的旧私有名兼容段仍以同名再导出这些符号，故旧引用不会失效，
> 但**新代码请直接用无下划线的公开名**。

## 3. 元数据模型

### 3.1 顶层结构（两类载体统一）

```json
{
  "prompt": "<完整 API 工作流 -> 还原工作流用>",
  "workflow": "<前端图 graph，来自 extra_pnginfo.workflow>",
  "client_id": "<extra_pnginfo 其它键各成项>",
  "custom_metadata": "<SaveWebP.metadata 输入，若接线>",
  "record_any": {"default": [...], "latent_path": "...", "prompt": "...", "<field_name>": "..."}
}
```

### 3.2 `record_any` 容器

所有 RecordAny 内容收拢到单个顶层键，避免占用 `prompt`；不冲突、便于整取整存。

- 无名值 → `default` 列表；
- `field_name` 命名值、`latent_path`、`prompt` → 字典键；
- 空值与 ComfyUI 节点引用（`["id", n]`）一律跳过。

构建逻辑收敛在 `core/meta.py` 的 `build_record_any()`，自动注入读取用
`core/dynamic.py` 的 `extract_record_any(prompt)`（遍历隐藏 APT prompt 找到 `RecordImageMetadata` 节点，兼容旧名 `RecordAnyToMetadata`）。

### 3.3 载体差异

- WebP 无 PNG tEXt 文本块 → 写标准 XMP 块（`core/meta.py` 的 `build_xmp_packet` 专有命名空间 `http://comfyui.webp.metadata/`，元素 `<comfy:metadata>`，CDATA 内为元数据 JSON；JSON 里若含 `]]>` 会拆段转义成 `]]]]><![CDATA[>`，读取端把多段 CDATA 拼回）。
- PNG 用 `PngInfo` tEXt 文本块（`core/meta.py` 的 `build_png_info` 统一生成）。
- AVIF 没有 tEXt/XMP 等价物 → 沿用核心内置 AVIF 的 **EXIF `键:JSON` 标签**：`prompt` 固定写 tag `0x0110`，其余键从 `0x010F` 递减、值形如 `"<键>:<JSON>"`；可用字符串标签只有 `0x0110..0x010B` 6 格（`0x010A` 以下是数值标签，写字符串会报错），放不下的键 / 非 ASCII 安全键名 / 用户键 `metadata_extra` 合并进最后一格的 `metadata_extra` 溢出包；读取端 `parse_avif_exif` 只认「安全键名 + 冒号后合法 JSON」并展开溢出包。仅 RGB/灰度（SVT-AV1 不支持 alpha）；`quality` 0-100 经 `quality_to_crf` 线性映射 CRF 1-63（100→1、80→13、0→63）。

读取方 `core/meta.py` 的 `gather_image_metadata()` 统一汇总：PNG 的 `info`/`text` 块 + WebP 的 XMP(CDATA JSON) + AVIF 的 EXIF + 普通 EXIF；键一律 `lower()`，XMP JSON 子键 / AVIF EXIF 解析字段以 `setdefault` 合并，避免覆盖顶层同名键。

### 3.4 哪些键算「本包数据」（`own_only` 的依据）

顶层元数据里混着两类来源，必须能区分——`ViewImageMetadata` 的「仅显示本包数据」就靠这条边界：

| 来源 | 键 | 说明 |
| --- | --- | --- |
| **本包添加** | `record_any` | 记录节点（`RecordImageMetadata` / `RecordMetadataFields`）与各保存节点写入 |
| **本包添加** | `custom_metadata` | 记录节点的 `record_any_json` 接到保存节点 `metadata` 入参时写入 |
| ComfyUI 自动保存 | `prompt` | API 工作流（`execution.py` 注入的隐藏 `PROMPT`） |
| ComfyUI 自动保存 | `workflow` + `client_id` 等 | `extra_pnginfo` 的各个键（前端图 / 客户端标识…） |
| 外部 | EXIF、其它工具写的文本块 | 与本包无关 |

- 边界只在 `core/meta.py` 声明一处：`OWN_METADATA_KEYS = ("record_any", "custom_metadata")`。
- 过滤器 `core.pick_own_metadata(mapping)`：键名大小写不敏感，值若为 JSON 字符串（PNG tEXt 的写法）
  就地解析成对象，WebP 的 XMP 路径本来就是 dict。
- 这样 WebP 与 PNG 表现一致：打开 `own_only` 后，从 WebP 读出的**就是元数据节点输入的那部分**，
  不会把 ComfyUI 自动保存的工作流一起带出来。

## 4. 数据流

写（WebP）：

```
IMAGE → core.tensor_to_pil → cwebp -q 有损 → raw.webp
hidden PROMPT + EXTRA_PNGINFO + metadata + core.extract_record_any
      → core.collect_metadata_dict → json.dumps → core.build_xmp_packet
raw.webp + xmp → core.encode_webp（cwebp + webpmux -set xmp）→ final.webp → <output>/
```

写（AVIF）：

```
IMAGE → core.tensor_to_pil → core.encode_avif → PyAV SVT-AV1（yuv420p / sRGB）→ 临时 .avif
hidden PROMPT + EXTRA_PNGINFO + metadata + record_any → core.collect_metadata_dict
  → core.avif._avif_exif → inject_avif_metadata（BMFF 追加 Exif item、修 moov 偏移与 mdat 大小）→ final.avif
```

写（统合 `SaveImageAndLatent`）：

```
IMAGE + LATENT → 解析两目录 + 联合取号 N=core.joint_next_index(img_dir, lat_dir, prefix)
  → os.makedirs → 存 .latent（save_torch_file，序号 N）
  → 组装 metadata_dict + record_any（core.merge_record_any + latent_path=latent 实路径）
  → 逐图：PNG 走 PngInfo / WebP 走 core.encode_webp / AVIF 走 core.encode_avif
  → img_dir/<prefix>_<N+i:05>_.<ext>（core.numbered_filename）
  → 返回 IMAGE + latent_path + image_path
```

读（查看 / 转工作流）：

```
image 文件 → core.gather_image_metadata → info.text/exif + 解析 XMP
  → ViewImageMetadata（json/text / 按 field_name 过滤 /
      own_only 只留本包键，见 core.pick_own_metadata）
  → ConvertImageToWorkflow（workflow 优先 graph，回退 API prompt → 写 output/<prefix>_<n>.json）
```

## 5. 与核心节点的关系

- `SaveImageWebP`：完全自定义的编码 + 元数据注入（依赖 libwebp 外部工具）。
- `SaveImageAVIF`：与核心 `SaveImageAdvanced` 的 avif 分支同一路线（PyAV `libsvtav1` + `yuv420p`/sRGB，EXIF 注入沿用同一 BMFF 改写算法），独立成节点以提供 `quality`、`metadata`、动态参数与 `record_any` 自动拾取；`metadata_disabled()` 时不写 EXIF。
- `SaveImagePNG` / `SaveLatentFile`：复用核心 `SaveImage` / `SaveLatent` 的保存与  
  metadata 写入逻辑，在此基础上额外输出 `full_path`；PNG 另自动补 `record_any` 文本块。
- `SaveImageAndLatent`：不复用 `folder_paths.get_save_image_path`（它含「禁止写到 output 目录之外」  
  的安全检查，与本节点允许任意绝对目录冲突，且其计数按单前缀，无法做到图片/latent 联合编号）。  
  改为自实现 `core/storage.py` 的 `resolve_save_dir` / `max_index_in_dir` / `joint_next_index`，匹配语义镜像核心以保持一致。  
  与本包对核心 `SaveImage` 的补丁互不影响（补丁只包装核心类）。
- `SaveImage` 补丁（`__init__.py`）：包装核心 `save_images`，向其 `extra_pnginfo` 副本注入  
  `record_any`，使未接本包节点的核心 SaveImage 也能保存自定义元数据。通过  
  `sys.modules.get("nodes")` 定位**核心**模块（本包的 `nodes/` 以 `cimt.nodes` 注册，不占裸名 `nodes`，  
  故不会冲突）；`_record_any_patched` 标志保证只打一次补丁。

## 6. 安全与健壮性

- `core.publish_safe`：任意值落入元数据前统一序列化；torch.Tensor 只存形状/类型摘要，  
  PIL.Image 存模式/尺寸，未知对象存类型 + 截断 repr，避免写入海量二进制导致失控。
- 所有未知 / 大值经 `publish_safe` 递归处理（含非有限浮点 `NaN/Inf` 转字符串，否则 `json.dumps` 会写出非法 JSON）；XMP 用 CDATA 避免 XML 转义问题，CDATA 内的 `]]>` 拆段转义。
- 空值、节点引用在构图时即被过滤，避免把无意义 link 引用写入元数据。

## 7. 设计取舍与已知限制

1. WebP 无法被 ComfyUI 回读元数据：WebP 无 tEXt，`prompt` 只存在于 XMP；这是格式固有取舍。  
   还原走 `workflow` 键（graph）而非 `prompt`。
2. cwebp 行为：此 Windows 构建经 WIC 读图，`-metadata` 无法复制元数据；有损是默认（`-lossless`  
   才无损），故调用不带 `-lossy`/`-metadata`，压缩与元数据分两步（cwebp + webpmux）。
3. 连线值无法自动注入：`latent_path`/`prompt`/`any_value` 若是节点连线输出，静态 APT prompt 里只是  
   引用，`core.extract_record_any` 会跳过；要记录运行时值，须手动接线 `record_any_json → metadata`。
4. 需重启生效：ComfyUI 不热重载自定义节点；改 `core/`/`nodes/`/`__init__.py` 后要重启才有新行为。
5. `SaveImageAndLatent` 不支持 `%batch_num%`：它自带联合编号（latent 与首图同号、其余图递增），  
   `%batch_num%` 是后端 token 语义不同；`%date:...%` 等由前端替换的占位符可正常使用。
6. `SaveImageAndLatent` 允许写到 output 目录之外：绝对路径直接使用是有意设计（相对路径仍拼到 output 下），  
   写入前会 `os.makedirs` 创建目录。
7. `PreviewTextPassthrough` 依赖透传输出被消费：因刻意不设 `OUTPUT_NODE`，它只有在其透传输出被下游  
   消费（即成为某个真正输出节点的祖先）时才会执行；若输出悬空，则永不执行、不刷新预览。  
   `execution.py` 只把 `OUTPUT_NODE is True` 的类作为执行根，故本节点天然参与 lazy 求值、不强制上游。
8. AVIF 继承内置 AVIF 的固有限制：仅支持 RGB / 灰度（SVT-AV1 不支持透明通道，RGBA 抛中文 `ValueError`）；
   元数据只能放进 EXIF 的 6 个字符串标签，键太多/键名非安全 ASCII 时靠 `metadata_extra` 溢出包
   （溢出包内的键统一小写化，与 `gather_image_metadata` 一致）；不写 XMP。`quality` 0-100 映射 CRF 1-63。

## 8. 扩展指引

- 新增节点：类写进 `nodes/` 里对应职责模块（记录 `record.py` / 查看 `view.py` / 保存 `save.py` 或 `save_avif.py` / 文本 `text.py`）的末尾，类名即注册名；
  再在注册装配段的 `_BASE_NODES` 里登记、在 `_DISPLAY_NAMES` 里给显示名（`@tools` 汇总别名会自动生成）。
  如需写元数据，让它接收隐藏 `PROMPT`/`EXTRA_PNGINFO`，并用 `core.extract_record_any` + 载体函数写出。
- 新增共享逻辑：写进 `core/` 里最贴职责的模块，**出现第二处调用才提取**。注意依赖只能向下：
  `core/` 不得 import `nodes/`，共享常量一律放 `core/naming.py`，否则会形成循环导入。
- 新增元数据字段：优先放进 `record_any` 容器（改 `core.build_record_any`），保持顶层结构稳定。
- 调整 XMP 命名空间 / 元素名：只改 `core/meta.py` 的 `build_xmp_packet` 与 `parse_xmp_metadata` 两处。
- 调整 AVIF EXIF 标签布局 / 溢出包：写入只改 `core/avif.py::_avif_exif`、读取只改 `core/meta.py::parse_avif_exif`
  （`tools/find_orphan_latents.py::_parse_avif_exif` 需同步，它是清理工具不依赖包加载的独立副本）。
- 换 libwebp 位置：设环境变量 `WEBP_BIN_DIR` 或把其 bin 目录加入 `PATH`；`webp_config.py` 依次按
  「环境变量 → `PATH` → Windows 常见安装目录」自动解析 `BIN_DIR`，该配置只由 `core/webp.py` 读取。

## 9. 命名与向后兼容

本包原名 `ComfyUI-WebP-Metadata`，职责扩展后统一重命名为 `ComfyUI-Image-Metadata-Tools`，节点也一并统一命名：

| 新名                       | 旧名（保留为别名）             |
| ------------------------ | --------------------- |
| `RecordImageMetadata`    | `RecordAnyToMetadata` |
| `ViewImageMetadata`      | `ImageMetadataViewer` |
| `SaveImageWebP`          | `SaveWebP_Lossy`      |
| `SaveImagePNG`           | `SavePNGWithPath`     |
| `SaveLatentFile`         | `SaveLatentWithPath`  |
| `ConvertImageToWorkflow` | `ImageToWorkflow`     |

- 旧名由 `core/naming.py` 的 `LEGACY_ALIASES` + `nodes/register.py` 的 `_make_deprecated_alias()` 生成
  `DEPRECATED` 子类并注册，旧工作流的 `class_type` 因此不会失效（在菜单里显示为「（旧）…」并带 deprecated 标记）。
- `core.extract_record_any()` 同时匹配 `RecordImageMetadata` 与旧名 `RecordAnyToMetadata`。

## 10. 保存目录语义（与核心对齐）

`SaveImageAndLatent` 的 `image_save_path` / `latent_save_path` 与本包其它保存节点、以及核心  
`folder_paths.get_save_image_path` 保持同一套语义：相对路径相对 ComfyUI 输出目录（`output`），  
留空即直接保存在 `output` 根，绝对路径原样使用（`core.resolve_save_dir` 单点实现）。

当初的默认值 `output` / `latents` 会被解析成 `output/output`、`output/latents`，既有歧义又与本包  
其它节点不一致，故改为留空。改默认值不影响已保存的工作流——工作流里存的是当时显式写入的控件值。

**预览取图路径同理**：节点回传的 `ui.images` / `ui.latents` 里 `subfolder` 必须**相对 `output`**——  
前端用 `filename + subfolder + type` 拼 `/view` 取图，填成空串（或写死 `""`）时目录里明明有文件，  
预览却取不到（表现为 404 / 空白缩略图）。`core.relative_subfolder` 单点计算，只返回两种值：  

- 目录在 `output` 之下 → 相对名（统一 `/` 分隔，与 URL 一致）；
- 目录就是 `output` 本身、或在 `output` 之外（含 Windows 跨盘符 `relpath` 抛 `ValueError`）→ 空串。

「宁可空、也不给带 `..` 的路径」是有意的：前端不会对 `subfolder` 做校验，送进去只会得到一个  
畸形的取图请求。回归点：`verify_optional_inputs.py` §8 / `verify_dual_pass.py` §13 断言  
`filename + subfolder` 能拼回真实文件，`verify_package_layout.py` §5 断言 `nodes/` 里**不再出现  
写死的 `"subfolder": ""`**、§6 断言该函数的行为边界。

## 11. 隐藏输入键名的坑（重要）

`execution.py` 在 V1（经典 `INPUT_TYPES`）路径下，会把隐藏输入按声明时的键名写回同一个  
`input_data_all` 字典：

```python
for x in h:
    if h[x] == "PROMPT":
        input_data_all[x] = [dynprompt.get_original_prompt() ...]
```

即「值决定取什么数据、键名只是落点」，而写入发生在可见入参之后 → 后写覆盖先写。  
所以只要节点想要一个可见的 `prompt` 文本入参，隐藏输入就不能再叫 `prompt`，否则用户输入会被  
API 工作流字典静默顶掉。`SaveImageAndLatent` 因此声明为：

```python
"hidden": {"api_prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"}
```

服务端两处消费点都只按键名取值、不关心键名内容（`execution.py` 的注入、`comfy_execution/graph.py`  
的 `get_input_info`），前端亦不依赖该键名（`web/assets` 里没有 `PROMPT` 字面量），故改名安全。

另外（输入声明约定）：不想要文本框时可用 `{"forceInput": True}` —— 前端只渲染连线口、不生成控件；  
未连线时该键不会出现在 prompt 里，函数自然走 Python 默认值（所以仍要保留 `default`）。  
本包各 `prompt` 入参都保留单行输入框（不写 `multiline`）：既能手输，也能被上游连线替换。

## 12. 本地化

本地化走核心机制，文件放 `locales/<lang>/`（不是 `web/locale/`）：  
`app/custom_node_manager.py` 扫描 `custom_nodes/*/locales/*/`，把 `main.json`、`nodeDefs.json`、  
`commands.json`、`settings.json` 合并后由 `GET /i18n` 返回；前端 `src/i18n.ts` 取键：

| 内容    | 键                                              |
| ----- | ---------------------------------------------- |
| 节点显示名 | `nodeDefs.<类名>.display_name`                   |
| 节点描述  | `nodeDefs.<类名>.description`                    |
| 入参名   | `nodeDefs.<类名>.inputs.<入参>.name`               |
| 出参名   | `nodeDefs.<类名>.outputs.<索引>.name`              |
| 分类    | `main.json` 的 `nodeCategories.<段>`（按 `/` 逐段翻译） |

- `<类名>` 经 `normalizeI18nKey` 仅把 `.` 换成 `_`，故本包类名可原样使用。
- 语言为 `en` 时前端直接采用后端文本（`resolveNodeDefPath` 对 `en` 提前返回），  
  所以 `en` 不需要也不应该放译名；中文译名放 `zh`。
- 支持语言：`en/es/fr/ja/ko/ru/zh`（无 `zh-TW`）；`Comfy.Locale` 默认跟随浏览器语言。
- 入参 `tooltip` 由后端提供（各语言共用），不在 locale 里重复定义。

## 13. 扩展指引（补充）

- 新增节点后，记得同步 `locales/zh/nodeDefs.json`（节点名 + 每个入参/出参；
  **原名与 `@tools` 别名两份都要写**），否则新控件仍显示英文键名。
- 需要「可见入参 + 隐藏同名语义」时，参考第 11 节：隐藏键改名，别和可见入参撞名。

## 14. 动态参数（可增删入参）与前端条件显隐

### 14.1 数据模型：一条清单 + 一组值槽

所有「元数据节点」（`RecordImageMetadata` / `RecordMetadataFields` / `SaveImageAndLatent` /  
`SaveImageWebP` / `SaveImageAVIF` / `SaveImagePNG`）共用同一套动态参数入参，由 `_dynamic_field_inputs()` 单点生成：

| 入参                     | 形态                | 作用                                         |
| ---------------------- | ----------------- | ------------------------------------------ |
| `field_schema`         | `STRING`（默认 `""`） | 有序参数清单 JSON：`[{"name":"参数名","slot":1}, …]` |
| `value_1` … `value_12` | `STRING`（默认 `""`） | 参数值槽位；清单里的 `slot` 指向其中之一                   |

要点：

- 一条参数 = 一个名字 + 一个值槽。名字只存在于 `field_schema`；值走真正的输入槽，  
  因此既能手输、又能从上游连线，也天然进入 `widgets_values`（工作流保存）与 API prompt。
- 入参必须追加在末尾。`widgets_values` 是按 widget 顺序位置化存取的（`serialiseWidgetValues`  
  跳过 `serialize === false` 的 widget，其余按顺序 push），所以新入参只能排在既有入参之后，  
  否则旧工作流还原时既有值会整体错位。`tools/verify_dynamic_fields.py` 有专门断言  
  （「动态入参追加在最末尾」+「既有入参顺序未被改动」）。
- 槽位数量 = `DYNAMIC_FIELD_SLOTS`（12）。槽号从 1 起，前端取最小空闲号；删除行即回收该号。
- 手写降级形态（`core.parse_dynamic_schema` 全部支持，便于手改 JSON 与旧数据迁移）：  
  `{"名":"值"}`（直接成容器）、`[["名","值"], …]`、每行 `名=值`（容忍 `名: 值`，复用 `core.parse_field_entry`）。
- 取值优先级（`core.collect_dynamic_fields` → 各节点）：
  | 场景                     | 优先级（低 → 高）                                                 |
  | ---------------------- | ---------------------------------------------------------- |
  | `RecordImageMetadata`  | 动态参数 < `any_value`+`field_name` / `latent_path` / `prompt` |
  | `RecordMetadataFields` | 旧 `fields.field_N` 行 < 动态参数                                |
  | 保存节点                   | prompt 里拾取到的上游记录节点字段 < 本节点动态参数 < `latent_path` / `prompt`  |
- 同名冲突：清单内靠后的条目覆盖靠前的（与旧「行号靠后者覆盖」一致）。
- `RecordMetadataFields` 的 V3 形态：schema 里同样是 `field_schema` + `value_1..12`  
  （`core.dynamic_field_inputs()`），并设 `accept_all_inputs=True` —— 旧 Autogrow 工作流  
  （含直接提交的 API 格式 prompt）里的 `fields.field_N = "字段名=值"` 仍会被收进 kwargs 解析  
  （`core.extract_legacy_field_rows`）。Autogrow 已不再使用（模板行是 `forceInput`，没有手填框，  
  与「输入参数名 → 出现参数值输入框」的交互相悖）。
- 降级：`from comfy_api.latest import io` 失败（旧版 ComfyUI）时 `core.V3_AVAILABLE=False`，  
  不定义 V3 类、不注册，V1 节点不受影响。


### 14.2 前端编辑器 `web/dynamic_fields.js`（节点 ↔ 参数项的联动）

一行参数 = 一个「参数名」输入框（DOM，本扩展提供） + 一个「参数值」原生槽 `value_N`。  
两者用槽号绑定，编辑器只维护清单，不搬运数据。

联动逻辑

1. 节点底部永远有一个待输入行（空参数名）。在其中键入非空名字 →
   - 固化该行：分配最小空闲槽号 N；
   - 把同槽位的原生 `value_N` 由隐藏改为显示 —— 即需求里的「随后自动新增一条与该参数名对应的参数值输入项」；
   - 立刻追加一个新的空参数名行 —— 即「同时再追加一个新的空参数名输入项」，形成可循环添加。
2. 固化后，该行的「参数名」输入框正下方就是它自己的 `value_N`（原生文本框，可手输、也可拖线；  
   槽位被连线后 ComfyUI 原生会把该 widget 变暗，此时值来自上游）。

界面与数据同步

- 任何改名 / 新增 / 删除都会立即把清单写回 `field_schema`（`writeSchema`）——这是工作流保存  
  与 API prompt 的唯一来源，不存在第二份状态。空名行（`slot === 0`）不写入清单。
- **固化行必须登记进 `state.rows`**（`promoteRow`）：漏登记会让 `writeSchema` 写不出条目，  
  且 `takeFreeSlot` 把已占用的槽当空闲而重复分配——表现为「只能添加一条，之后再输参数名没反应」。
- 行 DOM 与原生 widget 的相对顺序由 `reorderRows()` 维护：把「参数名行」插到它自己的  
  `value_N` 之前。⚠️ 重排是**无损**的——只移动 `serialize:false` 的 DOM 行，配不到 `value_N` 的行  
  补回数组末尾；绝不改变任何会被序列化的 widget 的相对顺序，否则位置化的 `widgets_values` 还原会错位。
- **布局全部交给前端自动布局**：`LGraphNode._arrangeWidgets()` 严格按 `node.widgets` 数组顺序  
  自上而下排布（原生 widget 高 `NODE_WIDGET_HEIGHT + 4`，DOM widget 取 `computeLayoutSize()`；  
  传统 canvas 下节点会自行 `setSize` 长高）。本扩展只做三件事——把行 widget 挪到对应  
  `value_N` 之前、让行高等于原生行高（取自 `LiteGraph.NODE_WIDGET_HEIGHT`）、**给行 widget 显式
  `margin: 0`**。**绝不自算尺寸/坐标**（不调 `computeSize`/`setSize`）：手动尺寸会与自动布局打架，  
  正是「参数行跑到参数名上方」的成因。改完只调 `node.arrange()` + `canvas.setDirty(true, true)`。
- ⚠️ **DOM 行的 `margin` 必须归零**：前端把 DOM widget 渲染在 `node.pos + margin + widget.y`、
  尺寸取 `computedHeight - 2*margin`（`GraphView` 的 `DomWidgets` 更新逻辑），而
  `DOMWidgetImpl.DEFAULT_MARGIN = 10`（原生 widget 是另一套 `BaseWidget.margin = 15`）。
  若沿用默认 10，行高 24 的行会被下移 10px、只占 4px 的装饰区，内容溢出压住下一行
  （实测偏差 +10px：行元素中心落在「槽位顶 + 22」而非「+ 12」）。归零后行元素**正好占满自己的
  24px 槽位**，水平内缩改由 `ROW_INSET = 16`（= 原「DOM 边距 10 + 内边距 6」，位置不变）提供。
- 行 DOM widget 名带自增序号（`dfmt_row_<seq>`）。DOM widget 的状态按  
  `graphId:nodeId:name` 登记（`stores/domWidgetStore`），重名会互相覆盖，所以不能复用名字。
- 删除行（`×`）：`disconnectInput` 断开该槽连线 → 清空并隐藏 `value_N` → 移除 DOM 行 →  
  重写清单 → 重排 → 触发自动布局。
- 回归网：`tools/verify_dynamic_fields_js.mjs` 用最小 DOM/LiteGraph 桩无头驱动本扩展，  
  断言「固化后清单生效、可连续添加、行始终紧贴各自 `value_N`、原生 widget 相对顺序不变、  
  未被调用 `computeSize`/`setSize`、**行 `margin` 为 0 且行高 = 原生行高、行样式的高度与内缩**」——  
  上面三类坑（漏登记、重排丢 widget、DOM 默认边距把行顶下去）光靠 `node --check`  
  与 Python 侧测试都发现不了。

参数数量变化时的校验与保存规则

| 情况             | 规则                                                                  |
| -------------- | ------------------------------------------------------------------- |
| 参数名去空白后为空      | 该行不写入元数据（输入框描红提示），但保留在编辑器里（值不丢），后端 `core.validate_entries` 同样丢弃 |
| 参数名 > 64 字符    | 输入框 `maxlength` 硬截断；后端 `core.DYNAMIC_NAME_MAX` 再截断并 `logging.warning`   |
| 参数名重复          | 允许；输入框描黄提示，保存时靠后的行覆盖靠前的行                                            |
| 行数达到槽位上限（12）   | 不再追加空行，待输入行显示「已达上限」                                                 |
| 参数值为空          | 该参数不写入元数据（`core.collect_dynamic_fields` 跳过空值）                           |
| 槽号非法 / 越界 / 重复 | 前端加载时重新分配空闲槽（并把字面值迁进槽位）；后端丢弃该条目并告警                                  |
| 载荷是手写行文本（`名=值`）  | 前端**就地接管**成参数行（字面值搬进 `value_N`），再规范成清单；后端同样按行文本解析                   |
| 载荷认不出（非四种形态）     | 前端**不接管**：不隐藏 `field_schema`、**不回写 `[]`**，原文一字不动（`console.warn`）；后端记 `warning` 并返回空容器，绝不抛异常 |
| 编辑失败（异常）       | `catch` 里不隐藏任何原生入参，保留「手工填 `field_schema`」的降级通路                      |

`field_schema` 与未被使用的 `value_N` 都用 `widget.hidden`（`BaseWidget` 会同步 `options.hidden`）  
隐藏：`isWidgetVisible` 与 `_arrangeWidgets`（`getLayoutWidgets()` 过滤 `w.hidden`）都会跳过它们。  
被使用槽位的输入点在 canvas 渲染下本来就是「悬停/可接管/已连线」才画（`LGraphNode` 绘制分支），  
所以不会被 12 个备用槽位撑出一排圆点。

**`parseSchema` 的三态（数据安全约束，勿简化）**：返回 `[]`（空载荷）/ 条目数组 / **`null`**。  
`null` 的语义是「**有内容但认不出**」（不是 JSON 且解不出任何 `名=值` 行，或 JSON 合法却一条  
可用条目都没有，如 `[1,2,3]`）。`syncFromSchema` 见到 `null` **直接返回**：不隐藏 `field_schema`、  
不调 `writeSchema`，让节点停在「原生形态」，用户仍能看见并手改原文。  

反过来做的后果是实测过的：旧实现解析失败返回 `[]`，随后无条件 `writeSchema()` 把它回写成 `"[]"`，  
于是手写的 `model=SDXL\nseed=42` 被清空——而 `field_schema` 平时是隐藏的，**用户完全看不见内容没了**，  
`[]` 还会随工作流与 API prompt 一起提交。回归用例：`verify_dynamic_fields_js.mjs` 的 X 节  
（行文本就地接管 / 认不出保持原样 / `[1,2,3]` 不回写 / `{"名":"值"}` 形态回归）。

### 14.3 `SaveImageAndLatent` 的 quality 条件显隐

V3 schema 没有条件显隐控件机制（`_io.py` 无 `visible_when` 类字段），走前端扩展：

- `__init__.py` 有 `WEB_DIRECTORY = "./web"`，ComfyUI 会把 `web/` 下 JS 作为 ESM 扩展加载  
  （`server.py` 的 `/extensions` 递归列出 `**/*.js`）。
- `web/metadata_tools.js`：`onNodeCreated` / `onConfigure` / `onDrawBackground`（幂等兜底）  
  三处都调 `applyQualityVisibility`：`format` 值不在有损格式集合 `QUALITY_FORMATS = {webp, avif}`（即 `png`）时隐藏 `quality`。
- 隐藏机制：前端 1.53+ 原生支持 `widget.hidden` —— `isWidgetVisible(widget)` 为  
  `!collapsed && !widget.hidden && !(advanced && !showAdvanced)`，布局与绘制都会过滤。  
  官方 3D 扩展的做法是 `widget.hidden` 与 `widget.options.hidden` 双设，本包照做。
- ⚠️ 必须按归一化后的节点名匹配：菜单「元数据工具」分类下的入口注册名是  
  `SaveImageAndLatent@tools`（汇总分类别名，§15），旧工作流里还可能是旧注册名  
  （`SaveWebP_Lossy` 等）。只比较原名会漏掉别名，表现为「quality 一直显示、切 format 不生效」。  
  `normalizeNodeName()` 先剥 `@tools` 后缀、再查 `LEGACY_ALIASES` 映射，`dynamic_fields.js`  
  与 `metadata_tools.js` 共用同一套判定。
- 显隐只影响界面；后端 `save()` 对 `quality` 的行为不变（png 时忽略该值；avif 映射为 CRF 1-63）。

## 15. 汇总分类 metadata_tools（同一实现的第二入口）

ComfyUI 的节点 `CATEGORY` 是单一属性，前端按 `nodeDef.category` 字符串（`/` 分段）构建菜单树，  
没有多分类机制。要在不改变现有分类的前提下把本包 13 个节点汇总到一个新分类，采用「别名子类」：

- V1：`type(名 + "_SummaryAlias", (原类,), {"CATEGORY": "metadata_tools"})`——仅覆盖类属性  
  `CATEGORY`，其余（`INPUT_TYPES`/执行方法/`__init__`）全部继承，与原节点同一实现。
- V3：`RecordMetadataFieldsSummary(RecordMetadataFields)` 覆盖 `define_schema()`（经共享的  
  `_fields_schema()` 构建函数，仅换 `node_id`/`category`）。⚠️ 关键陷阱：V3 的 `GET_SCHEMA()` 会把  
  `schema.category` 缓存到 `cls._CATEGORY`，而 `CATEGORY` classproperty 先查 `cls._CATEGORY`——  
  该查找走 MRO，父类一旦先触发 `GET_SCHEMA`（server 构建 object_info 时读 `OUTPUT_NODE` 即会），  
  别名子类就会读到父类的非 None 缓存，永远拿到父类的 category。规避：别名类体预置  
  `_CATEGORY = _SUMMARY_CATEGORY`，抢先短路缓存逻辑（`tools/verify_summary_category.py` 有  
  专门的污染顺序回归测试）。
- 注册名：`<原名>@tools`（如 `SaveImageAndLatent@tools`），显示名与原名一致；注册进  
  `NODE_CLASS_MAPPINGS` / `NODE_DISPLAY_NAME_MAPPINGS`，V1 的 `@tools` 路径完全合法。
- i18n：中文 UI 下前端按 `nodeDefs.<classType>` 查译名，查不到就退化为英文键名，因此  
  `locales/zh/nodeDefs.json` 里为每个 `@tools` 键复制了原节点条目；顶级分类段名  
  `metadata_tools` → 「元数据工具」译在 `main.json`（前端把 category 按 `/` 分段逐段查  
  `nodeCategories.<段>`）。
- record_any 自动拾取：`core.extract_record_any` 对 `class_type` 先剥 `@tools` 后缀再按原名识别，  
  从汇总分类添加的记录节点与保存节点行为与原名完全一致。
- 取舍：`object_info` 节点数翻倍（13 → 26）、前端搜索会出现同名条目（结果带分类标注），  
  属可接受代价；若日后删除别名，用 `@tools` 节点保存的旧工作流会失效（与旧名别名同性质）。

## 16. SaveImageAndLatent 的可选输入与序号解耦

`images` / `samples` / `prompt` 三个数据入参全部可选（其余 widget 入参仍必填）：

- 未连线 = 跳过对应保存逻辑：不传 `images` 不存图（`images` 输出为 `None`、  
  `image_path` 为空串）、不传 `samples` 不存 latent（`latent_path` 为空串）、  
  `prompt` 为空不写入。三者都不连线时节点仍执行（OUTPUT_NODE 是执行根），  
  什么都不保存、仅透传 `prompt`。V1 机制下 optional 输入未连线时 `save()` 收  
  Python 默认值 `None`，以 `is not None` 分流。
- 序号与保存内容解耦（关键设计）：取号 `core.joint_next_index` 无条件扫描图片与  
  latent 两目录，序号恒为 `1 + max(两目录最大序号)`——即使本次只保存图片，序号也  
  高于 latent 目录的既有最大序号（反之亦然）。理由：允许「这次只存图、下次只存  
  latent」的交叉补存工作流；若序号只看本次保存的一侧，两类文件会在同一序号上  
  互相覆盖。都保存时两者同号（对齐语义仅在双存时有意义）。
- 空 `record_any` 不写键：可选化后 `record_any` 可能为空 dict（无 latent 路径、  
  无 prompt、图中也无记录节点），此时 PNG 的 `record_any` 文本块与 WebP XMP 中  
  不再写出 `"{}"`；`save()` 的 `os.makedirs` 也只为实际写出的目录执行。
- 取号仍在任何写入之前（先取号后建目录），保证本次写出的文件不会被算进最大序号。
- **自定义文件名后缀 `suffix`（可选，追加在动态参数之后）**：图片与 latent 共用，先经
  `core.normalize_filename_suffix` 规范化——非法文件名字符（`< > : " / \ | ? *` 与控制字符）
  替换为 `_`，去掉首尾空白/下划线/点，空串 = 不加后缀；发生改写时打 `logging.warning`。
  文件名变成 `<前缀>_<序号>_<后缀>.<扩展名>`，仍命中 `max_index_in_dir` 的
  `^(前缀)_(数字)(?:_|\.|$)`，因此带后缀文件照常参与联合取号。入参必须追加在 optional 最末尾：
  它排在动态参数块之后，旧工作流 `widgets_values`（位置化序列化）不会错位；
  `verify_dynamic_fields.py` 的 `TRAILING_EXTRA` 白名单里登记了
  `SaveImageAndLatent: ["suffix", "negative_prompt"]`。
- **负面提示词 `negative_prompt`（可选，默认空）**：与 `prompt` 同处理——非空（去掉空白后仍有内容）
  才写入 `record_any.negative_prompt`，留空不写该键；优先级与 `prompt` 一致（上游记录节点字段 <
  本节点动态参数 < 专用入参，即与同名动态字段冲突时专用入参胜出）。追加在 `suffix` 之后（optional
  最末尾），因此旧工作流的 `suffix` 位置也不受影响；只作用于图片元数据（latent 不含提示词），
  不改变输出端口。

## 16.1 SaveImageAndLatentDual（二采：两图两 latent）

二采工作流一次产出「一采 + 二采」两组数据，需要把两张图与两个 latent 一次存完，且**成对可辨**。

- **复用方式：继承而非复制**。`SaveImageAndLatentDual` 是 `SaveImageAndLatent` 的子类：
  `INPUT_TYPES()` 直接取父类结果，只把 `images` / `samples` 换成两组数据入参（其余
  目录/前缀/格式/质量/动态参数/隐藏输入原样沿用）；写入则复用父类 `_save_latent` /
  `_save_images`（两者都加了 `suffix` 参数）。好处是「可选输入 + 联合取号 + 元数据组装 +
  prompt 拾取」只有一份实现，二采节点不会与单采节点行为漂移。
  代价是 `nodes/` 内出现一条同层依赖（`save_dual.py` → `save.py`），结构验证脚本里已把它
  列为**唯一允许**的同层依赖；之所以不塞进 `save.py`，是因为该文件已近 470 行，再加一个
  节点类会破 500 行预算。
- **命名：后缀放在序号之后**
  `<前缀>_<5位序号>_一采.<扩展名>` / `…_二采.<扩展名>`（夹在 `_` 与扩展名之间）。
  这么排的直接好处：`core.max_index_in_dir` 的正则 `^(前缀)_(数字)(?:_|\.|$)` 对带后缀的
  文件名照样命中，**联合取号自动继续**（写出一批 `…_00012_一采/二采` 后，下次自然取 13）。
  若把后缀放在序号之前（`A_一采_00012.png`）则取号会退化到 1，与其它文件撞号。
- **自定义后缀 `suffix`（继承父类，置于可选入参最末尾）**：二采节点从父类拿到 `suffix` 后
  先弹出、追加到 `prompt_pass2` 之后——若原样留在 `prompt_pass2` 前面会移动旧工作流里
  `prompt_pass2` 的 `widgets_values` 位置（位置化序列化）。只写一份时直接用
  `<前缀>_<序号>_<后缀>.<扩展名>`；写出两份时由 `_combine_suffix` 拼成
  `<前缀>_<序号>_<后缀>_一采` / `…_<后缀>_二采`（用户后缀在前、一采/二采标记在后）。
  `TRAILING_EXTRA` 登记为 `SaveImageAndLatentDual: ["prompt_pass2", "suffix", "negative_prompt"]`。
- **负面提示词 `negative_prompt`（继承父类，追加在 `suffix` 之后、最末尾）**：父类新增该入参后，
  二采节点同样先弹出再追加到 `prompt_pass2` / `suffix` 之后，保持旧工作流这两个值的
  `widgets_values` 位置不动。语义与 §16 相同：非空时写入 `base_record["negative_prompt"]`，
  两份图片（一采/二采）共享；留空不写入。不受 `prompt_pass2` 影响（负面提示词只有一个，两采共用），
  也不参与「相同输入只存一份」的合并判定（两边读同一个值，不会出现不一致）。
- **两组共用同一序号**：`counter` 只取一次（`joint_next_index`），一采/二采的图片与 latent
  都写在这个序号上，成对好找；batch 时按 `batch_number` 递增，即「一采第 i 张」与
  「二采第 i 张」同号；每采的 latent 仍是一个文件（对应该采首个序号），与单采节点一致。
- **两组输入完全相同 → 按组只存一份且不加后缀**：关闭二采后，一采的图 / latent 常被直接
  透传到二采入参（同一对象），再写出一对 `_一采` / `_二采` 文件纯属重复。判定用
  `_same_images` / `_same_samples`（`_same_images`：同一对象，或 batch 长度相等且逐张
  `torch.equal`；`_same_samples`：`.latent` 只存 `samples["samples"]`，比该张量即可），
  **两组各自判定**：相同的那一组走 `suffix=""`，文件名与普通保存节点一致（`A_00012_.png`）；
  另一边不同则照旧带后缀。
  - 只写一份图时，元数据取**一采那份**（`record_any.latent_path` 指一采 latent）；
    一采 latent 缺席才退回二采那份。
  - 两采的路径输出都指向同一文件（避免下游拿到空串断链）；`ui.latents` 用
    `dict.fromkeys` 去重，预览里不会出现两条同名记录。
  - **只连一组时同样不加后缀**：`single_image = not both_images or (_same_images(...) and
    不是提示词不同)`，latent 同理。理由：后缀的语义是「同一序号下的两采对照」，只有一份时
    没有对照可言，带 `_一采` 反而与普通保存节点不一致（用户关掉二采就是想要普通命名）。
    此时在场那一采照常输出自己的路径，缺席那采输出空（`None` / 空串）。
  - 单份写入的「数据源」按在场那一采取：一采在 → 用一采图 + 一采那份元数据（一采 latent
    缺席才退回二采那份）；只有二采在 → 用二采图 + `record_2`。
- **二采提示词 `prompt_pass2`（可选，默认空）**：一采/二采提示词可能不同（二采换 prompt 重绘），
  但父类的 `prompt` 只有一个，两采共用 `base_record` 会把一采提示词写进二采图。做法是给二采
  单独留一个提示词入参：留空（或纯空白）→ 二采图沿用一采那份（`base_record` 里已有，无需复制）；
  填写且与一采不同 → 只覆盖 `record_2["prompt"]`，一采图不受影响。
  - **与「只存一份」的交互**：两组提示词不同时 `single_image` 强制为 False（图片元数据不同，
    合并会丢掉二采提示词）；latent 不含提示词，去重规则不变。
  - **入参位置**：`prompt_pass2` 追加在最末尾（动态参数块之后）。`widgets_values` 按位置序列化，
    插在 `prompt` 之后会让旧工作流的 `field_schema`/`value_N` 值整体错位；追加在末尾则旧值不动，
    旧工作流打开时新控件取默认值。`tools/verify_dynamic_fields.py` 用 `TRAILING_EXTRA` 白名单
    守住「动态块是一段连续尾巴、白名单入参只在其后」。
- **元数据按采归属**：一采图的 `record_any.latent_path` 指向一采 latent，二采图指向二采 latent
  （父类只写一个 `latent_path`，这里按采各建一份 `record_any`）。理由：`find_orphan_latents` /
  `delete_image_and_latent` 都靠这个键建立「图 → latent」引用；两采共写同一路径会让按图反查
  失真（删一采图时误判二采 latent 已无引用）。公共字段（上游记录节点字段、本节点动态参数、
  `prompt`、`custom_metadata`）两采共享。
- **二采入参类型为任意 `*`（旁路透传防护）**：二采工作流常用分组旁路（Bypass）关闭二采——
  被旁路的节点会把上游对象沿连线直接透传出来（如采样器的 `MODEL`，或 decode 的 `LATENT`）。
  若 `images_pass2` / `samples_pass2` 仍声明成 `IMAGE` / `LATENT`，前端在排队时就报「无效连接」，
  整个工作流都跑不了。做法是**只把二采两组入参放宽为 `*`**（一采保持严格类型，仍由前端挡错线），
  运行时由 `_coerce_images` / `_coerce_latent` 按真实类型收敛：IMAGE 只认张量、LATENT 只认
  「dict 且 `samples` 是张量」；认不出的**按未连线处理**（`logging.warning` 带上入参名与类型名，
  不写该采、不建目录、输出 `None`/空串）。三个连带效果：
  - 后续「单份/两份、是否加后缀」逻辑无需再改——收敛后的 `None` 自动走「二采缺席」分支；
  - 输出 `images_pass2` 返回的也是收敛后的值，**不把垃圾对象继续往输出传**（输出声明是 IMAGE）；
  - `prompt_pass2` 的生效条件收紧为 `images_pass2 is not None and ...`：否则二采图缺席时
    单份保存退回 `record_2` 会把二采提示词写进一采图元数据。
  不采用「改 `VALIDATE_INPUTS` 放行 / 用 `Optional` 类型」等写法：`*` 是 ComfyUI 原生通配，
  前端连线校验与后端执行校验都认，且语义最直白（「什么都收，运行时自己挑」）。
- **入参全部可选**：四组（`images_pass1`、`samples_pass1`、`images_pass2`、`samples_pass2`）
  各自独立判空，适用于「只补存缺失那一采」的场景；都不连时什么都不写、序号也不消耗
  （与 §16 的解耦规则一致）。
- **键名 ASCII、显示名中文**：入参键用 `images_pass1` 这类 ASCII 名（API prompt 手写、
  外部脚本引用都不必处理中文键），界面上由 `locales/zh/nodeDefs.json` 显示为
  「一采 图像」/「二采 Latent」。**注意 locales 要连 `@tools` 别名那份一起写**，否则
  汇总分类入口下显示英文（与 §12 的既有规则相同）。
- **前端**：`web/metadata_tools.js` 的 quality 显隐改为按节点名集合
  （`QUALITY_FORMAT_NODES = {SaveImageAndLatent, SaveImageAndLatentDual}`）判断，仍先
  `normalizeNodeName()` 剥 `@tools`；`web/dynamic_fields.js` 的 `TARGET_ROOTS` 加
  `SaveImageAndLatentDual`，动态参数行才在二采节点上渲染。

## 17. PreviewTextPassthrough 的文本预览（前端 onExecuted）

问题：`PreviewTextPassthrough` 不设 `OUTPUT_NODE`，返回 `{"ui": {"text": [...]}}`，  
但前端没有任何显示——即使节点被执行了。

机制查证（三层，缺一不可）：

1. 后端：`execution.py` 只判断 `if len(output_ui) > 0:` 就发送 `executed` 消息，  
   与 OUTPUT_NODE 无关——非 OUTPUT_NODE 节点的 ui 输出也会下发 ✓；
2. 前端分发：核心扩展回调层对每条 `executed` 消息无条件调用  
   `node.onExecuted(detail.output)`（`getNodeByExecutionId` 后直接调用，无 output_node 过滤）；
3. 节点回调：但 `onExecuted` 是前端节点 prototype 的钩子，必须由节点包自己注册——  
   后端返回 ui 只是把数据送到前端，不写 JS 就没有任何渲染。这就是"实际没有预览"的根因。

修复（`web/metadata_tools.js` 功能 2）：给 `PreviewTextPassthrough` 注册  
`onExecuted`（读 `message.text`，形态为 string 数组），参照 pysssss  
`ComfyUI-Custom-Scripts` 的 ShowText 同款实现——在节点底部动态创建  
只读多行 STRING widget：

- `ComfyWidgets["STRING"](node, name, ["STRING", { multiline: true }], app).widget`  
  创建 widget，然后 `inputEl.readOnly = true` + `opacity 0.6` + 斜体，  
  语义上明确"这是输出不是输入"；
- 每次执行先按 `PREVIEW_PREFIX`（`preview_text_`）前缀移除旧预览 widget  
  （调 `onRemove?.()`），再为每段文本新建一行，支持多段输出；
- `serialize = false`：预览不持久化，不进入 workflow 的 widgets_values  
  （避免 serialize/configure 错位），重载工作流后执行一次即恢复——符合"预览"语义；
- `computeSize` + `onResize` + `setDirtyCanvas(true, false)` 在 rAF 中自适应行数；
- 选 widget 方案而非 canvas 自绘（onDrawForeground）：ShowText 已在生产中验证过  
  该形态，且 widget 自带滚动/复制文本能力，维护成本更低。
- 核心前端本身对 `PreviewAny`/`SaveText` 有内置的文本预览扩展（`addTextPreviewWidgets`），  
  但仅对这两个节点生效，自定义节点需自行注册。

### 17.1 为什么不复用核心的「Preview as Text」（PreviewAny）

核心 `comfy_extras/nodes_preview_any.py` 的 `PreviewAny`（前端中文名「预览为文本」）  
与本节点定位不同，不可替代：

1. OUTPUT_NODE 语义冲突：`PreviewAny` 是 `OUTPUT_NODE = True` 的终端节点，总是作为  
   执行根被调度、强制拉起上游——这正是本节点刻意规避的行为（lazy switch 下思考分支  
   未选中时不执行、LLM 不被激活）。
2. 前端内置预览按节点名硬编码：前端 1.53 对 `PreviewAny`/`SaveText` 内置了文本  
   预览扩展（`addTextPreviewWidgets`/`updateTextPreviewWidgets`，WidgetTextPreview  
   组件 + Markdown 切换），但 `beforeRegisterNodeDef` 里按 `nodeData.name` 白名单判断，  
   自定义节点名享受不到；这些 helper 也未作为公共 API 导出，无法 import 复用。
3. 可复用的部分已复用：ui 消息协议 `{"ui": {"text": [str]}}` 与 `PreviewAny` 完全  
   一致（数据通路层面）；显示层参照 pysssss ShowText 的成熟形态（只读多行 widget，  
   约 60 行自写 JS），等效于内置预览的只读版本。

若不介意「强制执行上游」，工作流里直接用内置「预览为文本」节点即可；需要内联 +  
透传 + 不拉起上游时用本节点。

## 18. RandomPromptPicker：从提示词随机取词

`RandomPromptPicker`（`text/random`）是把下面这段逻辑节点化：

```python
a = input()                                            # 整段提示词
b = a.split(input(symbol))                             # 按分隔符切分
b = list(set(b))                                       # 去重
return ",".join(random.sample(b, randint(input(min), input(max))))
```

语义完全一致：切分 → 去重 → 在 `[min, max]` 内随机取条数 → `random.sample` → 拼接。  
四处刻意的偏离，全部是为了「不被异常打断 / 结果可复现」：

1. 去重保序（`dict.fromkeys` 而非 `set`）  
   抽样结果是随机子集，二者得到的集合完全相同；差别只在池子的顺序。  
   `set` 的迭代顺序依赖字符串哈希，而 `PYTHONHASHSEED` 默认随机化，跨进程不稳定 ——  
   池序变了，`random.sample` 在相同 seed 下选出的元素也会变，「同 seed 同结果」不成立。  
   保序去重（首次出现的位置）使池序只由输入决定，seed 才能真正复现。  
   `tools/verify_random_picker.py` 用跨进程 + 不同 `PYTHONHASHSEED` 断言锁住该性质  
   （写回 `list(set(b))` 该断言即失败）。
2. 数量夹取，不抛异常  
   原式在 `randint(min, max) > len(b)` 时 `random.sample` 抛 `ValueError`，节点会直接报红。  
   这里先把 `min/max` 排序、取非负，再夹到 `[0, len(pool)]`：写反自动交换、越界取满、  
   负数与 0 得到空串 + `count=0`。
3. `seed` + `control_after_generate`  
   ComfyUI 按节点输入值缓存输出：没有任何输入变化的纯随机节点，第二次进队列不会重新执行，  
   输出与上次逐字节相同（表现为「随机节点卡住了」）。给 `seed` 加  
   `control_after_generate`（前端据此生成 fixed/increment/decrement/randomize 控件，  
   默认 `randomize`）即可让 seed 每次排队都变、缓存随之失效。  
   语义与核心采样器一致：`seed >= 0` → `random.Random(seed)` 可复现，`seed < 0` → 系统熵真随机。  
   这也是本节点唯一的「非纯函数」设计点，属有意为之。
4. **`dynamicPrompts: False`**  
   `text` 是多行 STRING，前端默认为其提供「动态提示词」开关（`{a|b}` / `${...}` 替换）。  
   本节点自己就是随机抽样，且用户文本里的花括号应原样保留，故显式关掉。

其它约定：分隔符按**整串**匹配（`str.split(symbol)`，非正则），留空则退化为 `str.split()`  
（按任意空白切分，对换行/制表符/连续空格友好）；`trim` 去每条首尾空白，**空条目始终丢弃**；  
池子为空时输出空串并打一条 `warning`（`logging.warning`，可在 ComfyUI 控制台看到），不抛异常。

不设 `OUTPUT_NODE`：本节点是纯函数节点，必须接到下游才会执行（与核心 `Text` 类节点一致）。

## 19. LazySwitchMulti：多路懒开关（组数可配 + 懒执行）

需求形态：`input_1_1 / input_1_2 → output_1`、`input_2_1 / input_2_2 → output_2` ……，
每组在两条输入里二选一，**所有组共用同一个布尔开关**，组数可配（1~8）。

### 19.1 懒执行机制（照 KJNodes 的 `LazySwitchKJ`）

数据入参声明成 **通配类型 `"*"`（= `comfy.comfy_types.node_typing.IO.ANY`）+ `{"lazy": True}`**，
并实现 `check_lazy_status`。`execution.py:525-546` 的逻辑是：

1. 有 `check_lazy_status` 的节点先把 `input_data_all` 传进去，拿到「还需要的入参名」；
2. 过滤条件 `x not in input_data_all or x in missing_keys` → 命中的做
   `execution_list.make_input_strong_link(unique_id, x)`，节点返回 `PENDING`；
3. 被强连的上游算完后重跑本节点，这次它的值已在 `input_data_all` 里 → 不再请求。

**关键判据（多路场景必须分清，KJ 单输出节点不容易碰到）**

`get_input_data`（`execution.py:165`）只遍历 **prompt 里真实存在的键**，于是：

| 入参状态 | `input_data_all` | `check_lazy_status` 的 kwargs |
| --- | --- | --- |
| 连了线、上游还没算 | `(None,)` | 键存在、值为 `None` |
| 连了线、已算出 | `(value,)` | 键存在、值为 `value` |
| **压根没连线** | **键不存在** | **键不存在** |

所以「请求某一路」的安全判据是 **`name in kwargs and kwargs[name] is None`**。
若把「没连线」的也返回，过滤条件 `x not in input_data_all` 会命中它，进而
`make_input_strong_link` 抛
`NodeInputError: Node X says it needs input Y, but there is no input to that node at all`
（`comfy_execution/graph.py:135-141`）。

### 19.2 比 KJ 多一层：跳过「输出没人用」的组

KJ 的懒开关只有一个输出，节点一执行就说明输出被需要，所以「拉选中那一路」永远合理。
多路节点则会出现「第 2 组输入接满了，但 `output_2` 没连任何东西」的组合——照 KJ 的写法会把
第 2 组的上游白跑一遍。

做法：用隐藏输入 `dynprompt` + `unique_id` 扫整个 prompt，收集所有指向本节点某个输出口的连线
（`[本节点 id, 输出序号]`），得到「被消费的输出口集合」，**没被消费的组直接不请求**：

```python
"hidden": {"unique_id": "UNIQUE_ID", "dynprompt": "DYNPROMPT"}
```

- 保守策略：拿不到 `dynprompt`（或适配层结构不同、抛异常）→ 视为「所有组都被消费」，行为退回 KJ；
- 缓存签名只取 `node["inputs"]`（`comfy_execution/caching.py:121-124`），隐藏输入不进 hash，
  所以多这一个隐藏输入不会让缓存失效；
- 副作用：声明了 `UNIQUE_ID` 会让本节点的缓存键带上自身 id（`caching.py:119`），仅影响跨节点复用，无实际代价。

⚠️ 由此得到一个必须写进文档的行为：**「接了输入但输出没人用」的组不会执行**。

### 19.3 组数可配 = 后端声明上限 + 前端裁剪

`INPUT_TYPES` 是类级静态声明，`/object_info` 不会随控件值变化，所以「按 `groups` 动态改变入参名」
没法纯后端实现。评估过三条路：

| 方案 | 结论 |
| --- | --- |
| `io.Autogrow`（V3 动态入参） | ✗ 只支持**输入**（`ComfyTypeI` + `DynamicInput`），输出不能自动增长；且模板只能按**单一前缀**生成 `prefix0..N`，做不了「成对的 `input_<组>_1/_2`」（两个 autogrow 会各自增减、数目不同步） |
| V3 `DynamicOutput` | ✗ `comfy_api/latest/_io.py:1078` 只是个 ABC，没有 autogrow 实现，等于不支持 |
| **后端声明上限 + 前端裁剪** | ✓ 采用 |

具体做法：`INPUT_TYPES` 把 `MAX_GROUPS`(=8) 组插槽**全部声明**出来（`input_1_1 … input_8_2`、
`RETURN_TYPES` 8 个 `output_N`），`web/lazy_switch.js` 按 `groups` 的值把多余的**从尾部**裁掉、
改大时再按同一公式补回来。

- **为什么声明满**：litegraph 的 `configure` 按**名字**回填连线，插槽不存在 → 旧工作流载入后丢连线。
- **为什么只动尾部**：插槽序号即下游引用的输出序号，中间增删会让下游连到错的口。
- **为什么裁剪前先 `graph.removeLink`**：直接 `splice` 会在源节点的 `links` 里留下悬空 link。
- **为什么补回来的名字还用下标算**：`input_<floor(i/2)+1>_<i%2+1>` 保证了裁剪/补齐后名字与
  `INPUT_TYPES` 完全同名同序，API prompt 的键才对得上后端。
- 载入工作流时 `onConfigure` 再对齐一次（正常是空操作）；`computeSize` 之后要把宽度取回
  `max(算出来的, 原宽度)`，否则用户手动拉宽的节点会被缩回去。

后端 `switch()` 只按 `groups` 取前 N 组、其余补 `None` 到 `RETURN_TYPES` 长度——多返回不会有问题
（`merge_result_data` 以**实际返回值个数**为准，`execution.py:332-335`），但补齐能让输出列表长度稳定。

### 19.4 验证

- `tools/verify_lazy_switch.py`（67 项）：结构/语义/懒执行（直接用核心 `get_input_data` +
  真实 `DynamicPrompt` 展开真实 prompt，覆盖「未连线不请求」「未消费不拉」「无 dynprompt 保守」）+
  **真实执行引擎端到端**：把「一执行就抛异常」的桩节点接在未被选中的分支上，`PromptExecutor`
  仍然 `success=True`，接在被选中的分支上则失败——这是懒执行最硬的证据。
- `tools/verify_lazy_switch_js.mjs`（26 项）：用最小 LGraphNode 桩真跑前端脚本，覆盖收敛、
  增减、断线、命名、钳制、载入对齐、别名接管、不误伤其它节点、宽度保留。

## 20. AVIF 支持（与 ComfyUI 内置 AVIF 同路线）

需求：在内置 AVIF 基础上，为本包保存节点补齐本模块的其它能力（`quality`/`metadata`/动态参数/
`record_any` 自动拾取/命名与取号/`latent_path` 记录/查看回读/清理工具读取）。

- **编码路线照抄核心 `SaveImageAdvanced` 的 avif 分支**：PyAV（`av`，核心 requirements 自带）+
  `libsvtav1`，`pix_fmt=yuv420p`，`options={"crf": str(crf), "preset": "8"}`，帧率 `Fraction(1,1)`，
  sRGB 三属性（BT.709 / IEC61966-2-1 / colorspace=1）与 MPEG range，与核心逐项一致。
  选它而不是 Pillow AVIF：不额外依赖 `pillow-avif-plugin`，且产出的文件与内置 AVIF 节点/读取器互通。
- **`quality` 0-100 → CRF 1-63**：本包节点的 `quality` 语义是「越大越好」（WebP 同款），
  AVIF 的 CRF 越小越好 → `quality_to_crf(q) = clamp(round((100-q)*63/100), 1, 63)`：
  100→1、80→13、50→32、0→63；非数字/None 回退默认 80。前端 `metadata_tools.js` 的
  `QUALITY_FORMATS = {"webp", "avif"}` 控制 `quality` 控件只在有损格式显示（png 隐藏）。
- **元数据载体（与核心同一 EXIF `键:JSON` 格式）**：核心 `_avif_exif` 把 `prompt` 写在 tag `0x0110`、
  其余键从 `0x010F` 递减写 `"<键>:<JSON>"`，可用字符串标签只有 6 格（`0x010A` 以下是数值标签，
  Pillow 写字符串直接报 `error required argument is not an integer`），键多于 5 个时核心会崩。
  本包 `core/avif.py::_avif_exif` 保留同一布局并在溢出时把余下键（以及非安全 ASCII 键名、用户键
  `metadata_extra`）收进最后一个标签 `0x010B` 的 `metadata_extra:<JSON 对象>`；`parse_avif_exif`
  展开回原键（键名小写化，与 `gather_image_metadata` 一致），所以**核心前端读取器可读**、
  本包也能无损回读任意多个键。注入走 `inject_avif_metadata`：BMFF box 改写，在 `meta` box 里追加
  `infe(Exif)`/`iloc`/`iref(cdsc)` item 并修正 `moov` chunk 偏移与 `mdat` 大小，`ftyp` 主品牌
  `avis`→`avif`（临时文件 + `os.replace`，不把整份媒体读进内存）。
  ⚠️ 不用 XMP：内置 AVIF 不写 XMP，前端的 AVIF 读取器只认 EXIF 标签；若另写 XMP，核心读不到。
- **读取统一**：`core/meta.py::parse_avif_exif` 只接受「安全键名 + 冒号后为合法 JSON」的字符串标签
  （相机 EXIF 如 `Make: Canon` / `Lens:EF 24-70` 不会误入），由 `_read_avif_exif`（读 `img.getexif()`，
  失败回退 `Image.Exif().load(img.info["exif"])`）喂给 `gather_image_metadata`。`ViewImageMetadata`
  全量模式把解析键展开进 `info` 并去掉裸 `exif` 字节（`exif` 段保留原始标签）；`own_only` 仍按
  `OWN_METADATA_KEYS = ("record_any", "custom_metadata")` 过滤。`ConvertImageToWorkflow` 的下拉白名单
  `extensions=("png", "webp", "avif")`（`folder_paths.filter_files_content_types` 用
  `mimetypes.guess_type(strict=False)`，`avif` → `image/avif` 可被识别）。
- **节点接入**：`SaveImageAVIF`（`nodes/save_avif.py`）对标 `SaveImageWebP`；`SaveImageAndLatent` /
  `SaveImageAndLatentDual` 的 `format` 增加 `"avif"`（`nodes/save.py::_save_images` 分派
  `encode_avif`；`--disable-metadata` 时 `metadata_dict` 保持 `None`，不写 EXIF）；动态参数编辑器
  `web/dynamic_fields.js` 的 `TARGET_ROOTS` 加 `SaveImageAVIF`；`locales/zh/nodeDefs.json` 同时补
  `SaveImageAVIF` 与 `SaveImageAVIF@tools`。
- **清理工具**：`tools/find_orphan_latents.py::_parse_avif_exif`（独立副本，脚本不加载包）把 AVIF EXIF
  的 `record_any` 合并进 `_pil_metadata` 的 `texts`（值可以是 dict），`_read_record_any` 兼容 dict 值；
  `delete_image_and_latent.py` 复用同一 `_read_latent_path`，自动获得 AVIF 支持。
- **验证**：`tools/verify_avif.py` 67 项（质量映射/编码/EXIF 溢出与往返/SaveImageAVIF/统合与二采/
  查看与转工作流/清理工具）；`verify_package_layout.py` 锁定 19 个模块、14 个节点类、32 个注册名；
  `verify_summary_category.py`、`verify_dynamic_fields.py` 同步覆盖 `SaveImageAVIF` 与 `QUALITY_FORMATS`。
