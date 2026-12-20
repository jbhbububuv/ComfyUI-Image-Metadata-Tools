# ComfyUI-Image-Metadata-Tools

为 ComfyUI 提供的自定义节点包：把「任意输入」记录为图像元数据，保存带元数据的
WebP / PNG / AVIF / Latent，把图片转回工作流，并附带内联文本预览、提示词随机取词等文本工具。

## 节点

### 1. RecordImageMetadata（记录图片元数据）
- **输入**
  - `image`（IMAGE，必填）：透传到保存节点的图像。
  - `any_value`（任意类型，可空）：一个值；配合 `field_name` 命名，否则归入 `default` 列表。
  - `field_name`（STRING，可空）：为 `any_value` 指定字段名，留空则进 `default`。
  - `latent_path`（STRING，可空）：潜空间保存路径，可接 `SaveLatentFile` 的 `full_path`。
  - `prompt`（STRING，可空）：记录一个名为 `prompt` 的字段。
- **输出**
  - `image`：原样透传。
  - `record_any_json`（STRING）：容器元数据的 JSON 字符串。
- **动态参数**：本节点还支持**任意多个**「参数名 = 参数值」条目（输入参数名即生成对应的参数值输入项，
  参数值可手输也可连线），见 §9。同名时**专用入参（`any_value`+`field_name`）优先于动态参数**。
- **元数据结构**：RecordAny 全部内容放在**一个顶层字段 `record_any`** 下，不占用工作流 `prompt` 键。
  有名字的以字典键存储、无名字的以 `default` 列表存储；空值与节点引用不会记录：
  ```json
  "record_any": {
    "default": ["无名值1"],
    "latent_path": "C:/out/lat_00000_.latent",
    "prompt": "一只猫",
    "myTag": "任意命名值"
  }
  ```

说明：即使不接输出，`SaveImageWebP` / `SaveImagePNG` 也会**自动**从工作流 `prompt` 里解析该节点并重建
`record_any` 容器写入元数据，无需手动连线。若值来自其它节点的运行时输出（连线），保存节点无法解析到具体值，
需将它接入保存节点的 `metadata` 输入（存为 `custom_metadata`）。经核心 `SaveImage`(PNG) 保存时，本包会在加载时
**打补丁**让内置 SaveImage 也同样注入 `record_any` 文本块，使其与 `prompt`/`workflow` 一同保存。

### 2. SaveImageWebP（保存 WebP，有损·含元数据）
- **输入**
  - `images`（IMAGE，必填）。
  - `filename_prefix`（STRING，默认 `ComfyUI`）：可含 `%date:yyyy-MM-dd%`、`%batch_num%` 等占位符。
  - `quality`（INT，0-100，默认 80）：cwebp 有损压缩质量。
  - `metadata`（STRING，可空）：自定义元数据，可接 `RecordImageMetadata` 的 `record_any_json`。
  - **动态参数**（可增删）：见 §9；本节点自己的动态参数**覆盖**从 prompt 拾取到的同名上游字段。
- **行为**：用 `cwebp.exe -q <quality>` 做有损压缩，再用 `webpmux.exe -set xmp`
  把元数据写入 WebP 的 XMP 块。元数据结构与 PNG(SaveImage) 一致：`prompt` + 每个 `extra_pnginfo`
  键各自成为顶层字段（如 `workflow`、`client_id`）、`custom_metadata`，以及**自动**从 `prompt` 解析出的
  `record_any`（RecordAny 容器：无名→default 列表，有名→字典键）。保存到 ComfyUI 输出目录并在前端展示。

### 2.1 SaveImageAVIF（保存 AVIF，有损·含元数据）
- **输入**
  - `images`（IMAGE，必填）。
  - `filename_prefix`（STRING，默认 `ComfyUI`）：可含 `%date:yyyy-MM-dd%`、`%batch_num%` 等占位符。
  - `quality`（INT，0-100，默认 80）：AVIF 有损压缩质量，映射为 CRF 1-63（100→1、80→13、0→63，越小越清晰）。
  - `metadata`（STRING，可空）：自定义元数据，可接 `RecordImageMetadata` 的 `record_any_json`。
  - **动态参数**（可增删）：见 §9；本节点自己的动态参数**覆盖**从 prompt 拾取到的同名上游字段。
- **行为**：与 ComfyUI 内置 `SaveImageAdvanced` 的 avif 分支同一路线——PyAV（`av`，ComfyUI 自带依赖）
  + `libsvtav1` 编码，`yuv420p` + sRGB（BT.709）；**仅支持 RGB / 灰度图**（SVT-AV1 不支持透明通道，
  RGBA 输入会报中文错误）。元数据沿用内置 AVIF 的 **EXIF `键:JSON` 标签格式**：`prompt` 固定写
  tag `0x0110`，其余键从 `0x010F` 递减、值形如 `"<键>:<JSON>"`；可用字符串标签只有 6 格，放不下的键
  （或非 ASCII 安全键名）合并进最后一格的 `metadata_extra` 溢出包，本包读取端会展开回原键。
  元数据键布局与 PNG / WebP 保存节点一致（`prompt` + 每个 `extra_pnginfo` 键 + `custom_metadata` +
  自动从 `prompt` 解析的 `record_any`）。保存到 ComfyUI 输出目录并在前端展示。

### 3. ViewImageMetadata（查看图片元数据）
- **输入**
  - `image`：下拉选择输入目录里的图片文件（支持上传）。
  - `format`：`json`（默认，结构化 JSON）或 `text`（便于人读的分段文本）。
  - `field_name`（STRING，可空）：留空显示全部；填写字段名则**只展示该字段**（大小写不敏感，未找到输出空串）。
    只匹配顶层键；要取 `record_any` 容器内的子键，先取 `record_any` 再在结果里找。
  - `own_only`（BOOLEAN，默认 `false`）：**仅显示当前节点包添加的数据**。
    - 打开后只输出本包写的 `record_any`（记录节点 / 保存节点写入）与 `custom_metadata`
      （记录节点的 `record_any_json` 接到保存节点的 `metadata` 入参时写入）；
    - **滤掉 ComfyUI 自动保存的内容**——`prompt`（API 工作流）、`workflow`（前端图）、
      `client_id` 等 `extra_pnginfo` 项，以及 EXIF、其它工具写的块。对 WebP 尤其有用：
      它读出的就是「元数据节点输入的那部分」，不会混进原来的工作流；
    - 图片里没有本包数据时，`json` 输出 `{}`，`text` 输出「（没有本包添加的元数据）」；
    - 与 `field_name` 可叠加（在该过滤结果里再挑单个键），也可配合 `format=text` 得到精简列表；
    - 该值来自 PNG 文本块时的一串 JSON 会被**解析成对象**再展示，不再是转义字符串。
- **行为**：读取所选图片的全部元数据——`info` 文本块（含 SD 的 `prompt`/`parameters` 等）、
  `text`（iTXt/tEXt）、`exif`（转成可读标签名）；WebP/PNG 的 **XMP 块会被自动解析**，
  AVIF 的 EXIF `键:JSON` 标签也会展开（`prompt`/`workflow`/`record_any` 等）成结构化字段展示
  而非原始 bytes/字符串；二进制大值会被截断以免异常。
- **输出**
  - `metadata`（STRING）：完整元数据字符串，可作为文本显示或供其它节点使用。

### 4. ConvertImageToWorkflow（图片转工作流，输出到 output）
- **输入**
  - `image`：选择含工作流元数据的 webp/png/avif 图片（支持上传）。
  - `filename_prefix`（STRING，默认 `workflow`）：输出 .json 文件名前缀。
- **行为**：从图片元数据中提取工作流——PNG 读取 `prompt`/`Workflow` 文本块，WebP 读取 XMP 内嵌的
  `prompt` 与 `workflow`，AVIF 读取 EXIF 的 `prompt`/`workflow` 标签；优先使用前端图（graph）格式，
  缺失时回退到 API prompt。
- **输出**
  - `workflow`（STRING）：工作流 JSON（graph，若存在；否则为 API prompt）。
  - `prompt`（STRING）：API 格式 prompt JSON。
- **终节点**：`OUTPUT_NODE`，会把 `workflow` 保存为 `output/<prefix>_<5位计数>_.json` 到 ComfyUI 输出目录
  （命名与其它保存节点一致，同样被取号正则识别）；图片里**没有任何工作流元数据时不写空文件**，`saved` 为空列表。

### 5. SaveImagePNG（保存 PNG，输出路径）
- **输入**：`images`(IMAGE) + `filename_prefix`（STRING，可含占位符）+ **动态参数**（可增删，见 §9）。
- **行为**：复用核心 `SaveImage` 的 PNG 保存与元数据写入（`prompt` + 各 `extra_pnginfo` 键，
  并自动补 `record_any` 文本块），保存到 ComfyUI 输出目录。
- **额外输出**：`full_path`（STRING）——保存文件的完整绝对路径，可接字符串下游节点。

### 6. SaveLatentFile（保存 Latent，输出路径）
- **输入**：`samples`(LATENT) + `filename_prefix`（STRING，默认 `latents/ComfyUI`）。
- **行为**：复用核心 `SaveLatent` 的 `.latent` 保存与元数据写入（`prompt` + 各 `extra_pnginfo` 键），
  保存到 ComfyUI 输出目录。
- **额外输出**：`full_path`（STRING）——保存文件的完整绝对路径，可接字符串下游节点。

### 7. SaveImageAndLatent（保存图片与 Latent，含元数据）
统合节点：**一步**完成「记录元数据 + 保存 `.latent` + 保存图片（PNG / WebP / AVIF 三选一）」。
- **输入**
  - `images`（IMAGE，**可选**）：要保存的图像（batch 内逐张保存）。**不连线 = 不保存图片**
    （此时 `images` 输出为 `None`、`image_path` 输出为空串）。
  - `samples`（LATENT，**可选**）：要保存的潜空间样本，保存为 `.latent`。**不连线 = 不保存 latent**
    （此时 `latent_path` 输出为空串）。两者都不连线时节点仍会执行，什么都不保存、仅透传 `prompt`。
  - `image_save_path`（STRING，默认**留空**）：**图片保存目录**。**相对路径相对 ComfyUI 输出目录
    （`output`）**，**留空 = 直接保存在 `output` 中**；绝对路径直接使用；不存在会自动创建。
  - `latent_save_path`（STRING，默认**留空**）：**latent 保存目录**，语义与 `image_save_path` 完全一致
    （相对 `output`；留空 = 直接保存在 `output` 中）。
  - `common_prefix`（STRING，默认 `ComfyUI`）：两目录**共用**的文件名前缀。
  - `format`（`png` / `webp` / `avif`，默认 `png`）：图片保存格式。
    `avif` 走 PyAV + SVT-AV1（与内置 AVIF 同路线，元数据写 EXIF，见 §2.1）。
  - `quality`（INT，0-100，默认 80）：有损压缩质量，仅 `format=webp` / `avif` 时生效
    （WebP 交给 cwebp；AVIF 映射为 CRF 1-63：100→1、80→13、0→63）；
    **界面上只在 `format=webp` / `avif` 时才显示**（前端扩展按 format 值显隐，见
    `web/metadata_tools.js`；菜单里的「元数据工具」别名入口 `SaveImageAndLatent@tools` 同样生效）。
  - `prompt`（STRING，可空，**单行输入**）：**要记录的提示词文本**，写入 `record_any.prompt`
    （与 `RecordImageMetadata` 的 `prompt` 入参同义）。可手输，也可由上游节点连线；留空则不写入该字段。
  - `negative_prompt`（STRING，可空，默认空，**单行输入**）：**要记录的负面提示词文本**，写入
    `record_any.negative_prompt`（与 `prompt` 入参同处理）。可手输，也可由上游节点连线；留空则不写入该字段。
    界面位置在 `suffix` 之后（入参追加在末尾）。
  - `metadata`（STRING，可空）：自定义元数据，可接 `RecordImageMetadata` 的 `record_any_json`（存为 `custom_metadata`）。
  - `suffix`（STRING，可空，默认空）：**文件名后缀**，图片与 latent 共用。填写后文件名变成
    `<common_prefix>_<5位序号>_<后缀>.<扩展名>`（如 `A_00012_v2.png` / `A_00012_v2.latent`）；
    留空保持原命名 `<前缀>_<序号>_.<扩展名>`。非法文件名字符（`< > : " / \ | ? *` 等）会替换为
    下划线，首尾空白、下划线与点会被去掉（全部被去掉时等于未填写）；实际发生改写时会打一条 warning。
    界面位置在动态参数之后（入参追加在末尾，旧工作流的控件值位置不受影响）。
  - **动态参数**（可增删）：见 §9；取值优先级为「上游记录节点字段 < 本节点动态参数 < `latent_path`/`prompt`/`negative_prompt`」。
- **文件名**：`<common_prefix>_<5位序号>_<后缀>.<扩展名>`（未填 `suffix` 时是
  `<common_prefix>_<5位序号>_.<扩展名>`，沿用 ComfyUI 惯例）；图片与 latent 同后缀、同号，latent 扩展名为 `.latent`。
  带后缀的文件仍满足取号正则，下次执行序号照常进位。
- **联合编号（关键，与保存内容解耦）**：序号取 **1 + max(图片目录中已有最大序号, latent目录中已有最大序号)**，
  两目录都无则从 `1` 开始；**无论本次实际保存什么（只存图 / 只存 latent / 都不存），序号都高于两目录的既有最大序号**，
  交叉补存不会错位。都保存时图片与 latent **同号**（如 `abc_00003_.png` 配 `abc_00003_.latent`）；
  batch 时 latent 与**首张图同号**，其余图依次递增。
- **预览取图路径**：回传的 `ui.images` / `ui.latents` 里 `subfolder` 是**相对 `output` 的子目录**
  （目录填 `mysub` 时前端才能用 `/view?filename=…&subfolder=mysub` 取到图）；目录在 `output`
  **之外**（如绝对路径指到别的盘）时回退空串——文件照常落盘，只是前端预览不显示缩略图。
- **元数据**：结构与其它保存节点一致（`prompt` + 各 `extra_pnginfo` 键 + `custom_metadata` + `record_any`）；
  **保存 latent 时**自动把实际路径写入 `record_any.latent_path`（与 `RecordImageMetadata` 的 `latent_path` 入参同处理），
  **无需再手动接线**；`prompt` 入参非空时会写入 `record_any.prompt`，`negative_prompt` 入参非空时会写入 `record_any.negative_prompt`；`record_any` 为空时不写该键。
  PNG 写 `PngInfo` 文本块，WebP 写 XMP（cwebp + webpmux），AVIF 写 EXIF（PyAV + SVT-AV1，
  与内置 AVIF 同格式，见 §2.1）。
- **输出**
  - `images`（IMAGE）：原样透传（未保存图片时为 `None`）。
  - `latent_path`（STRING）：latent 文件的完整绝对路径（未保存 latent 时为空串）。
  - `image_path`（STRING）：首张图片文件的完整绝对路径（未保存图片时为空串）。
  - `prompt`（STRING）：**透传提示词**——把 `prompt` 入参原样输出，方便下游继续使用，无需再从上游绕线。

#### 7.1 SaveImageAndLatentDual（保存图片与 Latent·二采）
给**二采工作流**用的变体：在 §7 的基础上多一组数据入参，**一次执行保存两张图 + 两个 latent**。
除下述差异外，目录/前缀/格式/质量/动态参数/`prompt` 透传/**联合编号**等语义与 §7 完全相同（代码上直接继承 §7 的节点类）。

- **输入**（`image_save_path` / `latent_save_path` / `common_prefix` / `format` / `quality` /
  `prompt` / `negative_prompt` / `metadata` / `suffix` / 动态参数与 §7 一致，仅数据入参换成两组；其中
  `prompt_pass2`、`suffix`、`negative_prompt` 依次追加在界面最末尾（`negative_prompt` 最末））
  - `images_pass1`（IMAGE，**一采**图像，可选）：不连线 = 不保存一采图（`images_pass1` 输出 `None`）。
  - `samples_pass1`（LATENT，**一采** latent，可选）：不连线 = 不保存（`latent_path_pass1` 输出空串）。
  - `images_pass2`（**任意类型 `*`**，**二采**图像，可选）：类型放宽见下方「透传防护」。留空 = 不保存二采图（`images_pass2` 输出 `None`）。
  - `samples_pass2`（**任意类型 `*`**，**二采** latent，可选）：同上；留空 = 不保存（`latent_path_pass2` 输出空串）。
  - `prompt`（STRING，**一采提示词**）：写入一采图片元数据的 `record_any.prompt`，并经输出 `prompt` 透传。
  - `prompt_pass2`（STRING，**二采提示词**，可选，默认空）：**留空 = 二采图片沿用一采提示词**；
    填写后只覆盖**二采图片**的 `record_any.prompt`（用于一采/二采提示词不同的工作流，如二采换 prompt 重绘）。
  - `suffix`（STRING，可选，默认空；继承自 §7）：**文件名后缀**，图片与 latent 共用。
    只写一份时：`<前缀>_<序号>_<后缀>.<扩展名>`；写出两份时：
    `<前缀>_<序号>_<后缀>_一采.<扩展名>` / `<前缀>_<序号>_<后缀>_二采.<扩展名>`
    （用户后缀在前、一采/二采标记在后）；留空则命名与下文完全一致。规范化规则与 §7 相同
    （非法字符转下划线、去掉首尾空白/下划线/点）。
  - `negative_prompt`（STRING，可选，默认空；继承自 §7）：**负面提示词**，写入两份图片元数据的
    `record_any.negative_prompt`（一采/二采共用）；留空则不写入。界面位置在 `suffix` 之后（最末尾）。
- **文件名**：`<前缀>_<5位序号>_一采.<扩展名>` / `<前缀>_<5位序号>_二采.<扩展名>`
  （填了 `suffix` 时在序号与一采/二采之间多一段 `<后缀>_`；latent 同规则）。例：前缀 `A`、序号 `00012` →

  ```
  A_00012_一采.png          A_00012_二采.png
  latent\A_00012_一采.latent  latent\A_00012_二采.latent
  ```

  填了 `suffix="v2"` 时则为 `A_00012_v2_一采.png` / `A_00012_v2_二采.png`
  （只写一份时是 `A_00012_v2.png`，不带一采/二采）。

- **二采类型放宽为任意（`*`）——旁路透传防护**：二采工作流常用「分组旁路（Bypass）」来关闭二采，
  旁路后上游对象会沿连线直接透传（例如把 `MODEL` 或一采的 `LATENT` 送进二采入参）。若入参仍声明为
  `IMAGE` / `LATENT`，排队时会被判「无效连接」直接拒绝执行。因此 `images_pass2` / `samples_pass2`
  的类型设为任意 `*`，运行时再按**真实类型**收敛：`images_pass2` 只认 IMAGE 张量、`samples_pass2`
  只认 LATENT（含 `samples` 张量的 dict）；认不出的对象按「未连线」处理——打一条 warning（含入参名与
  收到的类型名）、不保存该采、该采输出为空（`None` / 空串），**不会把垃圾对象继续传给下游**。
  于是「整组旁路」= 只存一采（单份、不加后缀）；「旁路后透传的恰好是一采数据」= 走上一节的相同去重
  （仍单份、不加后缀）。`prompt_pass2` 只在确实要保存二采图像时生效，二采图缺席时不会覆盖一采图元数据。
- **两组输入完全相同 → 只存一份、不加后缀**：关闭二采后，一采的图 / latent 常被直接透传到二采入参，
  这时两组是同一份数据，再写成 `_一采` / `_二采` 两个文件只是重复。图像、latent **各自独立判定**
  （同一对象，或 batch 内逐张张量形状与值都相同即算相同）：
  - 图像相同 → 只写一个图片文件，文件名与普通保存节点一致（`A_00012_.png`）；
  - latent 相同 → 只写一个 `.latent`（`A_00012_.latent`）；
  - 只有一边相同时，另一边照旧带后缀（例如图相同、latent 不同 → 图一份 `A_00012_.png` + latent 两份
    `A_00012_一采.latent` / `A_00012_二采.latent`）。

  此时两采的**路径输出都指向同一个文件**（下游不会因为「二采没单独写」而拿到空串）；若两组不完全相同则行为不变。
  **例外**：两组**提示词不同**时不合并图片——即使图像完全相同也各写一份 `_一采`/`_二采`，
  否则二采那份提示词会无处保存（latent 不含提示词，仍按上一规则去重）。
- **只连了一组 → 同样不加后缀**：只跑一采（或只接了一采）时不存在「两采对照」，文件按普通保存节点的
  名字写（`A_00012_.png` / `A_00012_.latent`）——**后缀只在真正写出两份时才出现**。此时缺席那一采的
  输出为空（`None` / 空串），在场那一采照常输出自己的路径。
- **两组共用同一个序号**（成对好找），序号仍取「1 + max(图片目录, latent目录)」，且能识别本节点写出的
  带后缀文件名——所以连续执行会正常进位（`…_一采` / `…_二采` 都参与取号）。
- **元数据按采归属**：一采图的 `record_any.latent_path` 指**一采** latent，二采图指**二采** latent，
  因此按图反查 latent（`find_orphan_latents` / `delete_image_and_latent`）保持一对一；batch 时每组 latent 与**该组首张图同号**。
- **输出**：`images_pass1` / `images_pass2`（原样透传；二采入参被忽略时为 `None`）、`latent_path_pass1` / `latent_path_pass2`、
  `image_path_pass1` / `image_path_pass2`（各自首张图，未保存时为空串）、`prompt`（透传）。
- 取消 `quality` 显隐规则、动态参数、`@tools` 汇总分类别名（`SaveImageAndLatentDual@tools`）均与 §7 相同。

### 8. PreviewTextPassthrough（预览文本，透传）
**内联式**文本预览：输入两个字符串，**预览第二个**、**透传第一个**。

- **输入**
  - `passthrough`（STRING，第一个）：原样透传到输出，用于把本节点接入主执行路径。
  - `preview`（STRING，第二个）：仅在本节点被执行时预览显示。
- **预览显示**：节点执行后（透传输出被下游消费时）在**节点底部**显示 `preview` 内容
  （ShowText 同款**只读多行 widget**，高度随行数自适应，斜体半透明以区别于输入框；
  前端扩展实现，见 `web/metadata_tools.js`）。
  预览内容**不随工作流持久化**（`serialize = false`），重新加载工作流后执行一次即可恢复显示。
- **输出**：`passthrough`（STRING）——第一个字符串原样透传。
- **为什么要这样设计**：普通「预览文本」节点是**终端节点**（`OUTPUT_NODE`），排队列时会被强制执行，
  从而把它上游的节点（尤其是 LLM 节点）一并拉起。本节点**刻意不设 `OUTPUT_NODE`**，并提供一个
  被下游消费的透传输出，因此**只在其所属分支被真正执行时才运行并刷新预览**。
  配合 lazy switch：当思考内容所在分支未被选中时，本节点不执行，LLM 也就不会被不必要地激活。
- **用法**：把 `passthrough` 接到主路径上的某个字符串（并把它继续往下接），把 `preview` 接到
  LLM 的思考内容输出。⚠️ `passthrough` 输出**必须接入图**，否则本节点没有下游、永远不会执行。

### 9. 动态参数（可增删参数条目）

**所有「元数据节点」都支持动态增删参数**：`RecordImageMetadata` / `RecordMetadataFields` /
`SaveImageAndLatent` / `SaveImageWebP` / `SaveImageAVIF` / `SaveImagePNG`。在节点上按需添加任意多个
「参数名 = 参数值」，写入元数据的 `record_any`（见 §1 的容器结构）。

#### 9.1 交互：输入参数名 → 出现参数值输入项 → 自动追加新的空参数名

节点底部永远有一个**待输入行**（空参数名输入框）：

1. 在其中键入参数名 → 该行**固化**，正下方随即出现**与之对应的「参数值」输入项**；
2. 同时**自动追加一个新的空参数名输入项**，于是可以连续不断地添加参数；
3. 每行的「×」= **删除该参数**（清空并断开它的参数值槽）。

```
┌ 保存图片与 Latent（含元数据）────────┐
│ … 常规入参（保存目录 / 前缀 / 格式）… │
│ 参数名 [模型____________]        [×] │  ← 你输入的名字
│         [SDXL_______________]        │  ← 该参数的「参数值」输入项（可手输 / 可拖线）
│ 参数名 [____________]           [ ]  │  ← 自动追加的待输入行
└──────────────────────────────────────┘
```

#### 9.2 参数值支持两种用法：手输 **或** 从上游连线

参数值是一个**真正的输入槽**（`value_1` … `value_12`），所以：

- **手输**：直接在输入框里打字；
- **连线**：从上游节点（如文本节点）拉线到该参数值左侧的输入点，值即来自上游
  （被连线时 ComfyUI 原生会把输入框变暗）。

#### 9.3 数量变化时的校验与保存规则

| 情况 | 结果 |
| --- | --- |
| 参数名为空 | 该行不写入元数据（输入框描红提示），但行与值都保留 |
| 参数名超过 64 字符 | 输入框硬截断（后端再截断并告警） |
| 参数名重复 | 允许；保存时**靠后的行覆盖靠前的行**（输入框描黄提示） |
| 参数个数达上限 12 | 不再追加空行，提示「已达上限」 |
| 参数值为空 | 该参数不写入元数据 |
| 删除某行 | 该行从清单移除、其参数值槽清空并断开连线，槽号回收给下一个新参数 |

#### 9.4 存储：一份清单 + 一组值槽（可手改）

节点上有两个「隐式」入参承载参数数据（默认被界面隐藏，互不干扰）：

- `field_schema`：有序参数清单，`[{"name":"参数名","slot":1}, …]`；
- `value_1` … `value_12`：各参数的**值**。

因参数值走真实输入槽，它们随工作流一起保存、也进入 API prompt；清单一并存在 `field_schema` 中，
**重开工作流会原样还原整个参数表**。`field_schema` 也可手工填写（界面上隐藏，但手改 JSON 有效），
支持四种写法：清单数组、`{"名":"值"}`、`[["名","值"], …]`、或每行 `名=值`（容忍 `名: 值`）。
详见 `docs/DESIGN.md` §14。

**手写内容的保护**：编辑器载入时按上面四种形态解析。前三种与「行文本」会被**就地接管**成参数行
（字面值搬进对应的 `value_N` 槽，再规范成清单）；而**认不出的内容**（例如随手写的说明文字、
`[1,2,3]` 这类合法但无条目的 JSON）**不接管、也不回写**：`field_schema` 保持可见以便手改，原文一字不动。
——这条是硬约束：`field_schema` 平时是**隐藏**的，一旦被回写成 `[]`，用户手写的内容就静默消失了。

#### 9.5 RecordMetadataFields（记录多字段元数据，可增删参数）

只做「记录参数」的独立节点，入参与上面完全一致（V3 `io.ComfyNode` 实现，需带 V3 API 的
ComfyUI；旧环境自动跳过注册）。

- **输出**：`record_any_json`（STRING）——参数表合并后的 record_any 容器 JSON。
- **两种用法**：
  1. 把输出接到保存节点的 `metadata` 入参（存为 `custom_metadata`）；
  2. 图里**有本节点即可**——`SaveImageAndLatent` / `SaveImagePNG` / `SaveImageWebP` / `SaveImageAVIF` 会经
     `extract_record_any`（`core/dynamic.py`）从 PROMPT 隐藏输入自动拾取，写入 `record_any`，**无需接线**。
     ⚠️ 自动拾取**只取第一个命中的记录节点**（多个记录节点时其余静默忽略）：要合并多份参数，请把
     它们的输出接到同一个保存节点的 `metadata`（或改用动态参数）。
- **旧工作流兼容**：0.39.x 之前本节点用 V3 Autogrow，每行是「连一个字符串上游、内容 `字段名=值`」。
  那个形态仍可解析（`fields.field_N` 会被收下并按 `字段名=值` 解析）；但新界面不再需要连线——
  参数名直接输入即可，参数值另有独立输入项。

### 10. RandomPromptPicker（随机取词，提示词抽样）

从**一整段提示词**里随机抽取若干条目并重新拼接。就是下面这段逻辑的节点化：

```python
a = input()                                            # 整段提示词
b = a.split(input(symbol))                             # 按分隔符切分
b = list(set(b))                                       # 去重
return ",".join(random.sample(b, randint(input(min), input(max))))
```

- **输入**
  - `text`：整段提示词（多行）。**已关闭「动态提示词」开关**，花括号内容原样保留。
  - `symbol`：切分用的分隔符，默认 `,`（按整串匹配，支持多字符）。**留空则按任意空白切分**
    （空格 / 换行 / 制表符，等价 `str.split()`）。
  - `min_count` / `max_count`：抽取条数的下限与上限，默认都是 `1`。
  - `seed`：`>= 0` 结果可复现；`-1`（默认）用系统熵真随机。带了 `control_after_generate`，
    前端默认 `randomize` —— 这正是**每次排队都会重新抽**的原因。
  - `unique`（默认开）：去重后再抽。关掉则允许抽到重复条目。
  - `trim`（默认开）：去掉每条首尾空白。
  - `join_symbol`：输出拼接符，默认 `,`。
- **输出**
  - `result`（STRING）：抽取结果。
  - `count`（INT）：实际抽到的条数。
- **用法**：把 `result` 接到 CLIP 文本编码器，`min_count` / `max_count` 控制每次保留几个元素，
  每次排队换一批。例如 `text` 填
  `1girl, solo, long hair, blue eyes, smile, outdoors`，`min_count=2`、`max_count=4`，
  每次就会随机保留其中 2~4 个（不重复）。

**行为细节（与上面伪代码的差异，都是为了不被异常打断）**

| 情况 | 处理 |
| --- | --- |
| `min_count > max_count`（写反） | 自动交换，不报错 |
| 数量超过切分后的条目总数 | 夹取到条目总数（原式 `random.sample` 会抛 `ValueError`） |
| `min_count` / `max_count` 为负 | 夹到 `0`，输出空串、`count=0` |
| 切分后没有可用条目（空输入、全是分隔符） | 输出空串、`count=0`，控制台一条 `warning`，**不抛异常** |
| `text` / `symbol` 传 `None` | 降级为空串处理 |
| 去重 | 用**保序去重**而非 `set`：抽样结果是随机的，二者集合相同；但 `set` 顺序受 `PYTHONHASHSEED` 影响、跨进程不稳定，保序去重才能让「同 `seed` → 同结果」成立 |

⚠️ 本节点不设 `OUTPUT_NODE`（不是终端节点），必须接到下游才会执行。

### 11. LazySwitchMulti（多路懒开关）

**多组输入、多组输出**的二选一开关，仿照 KJNodes 的 `LazySwitchKJ` 的懒执行逻辑：

```
第 1 组：input_1_1 / input_1_2  →  output_1
第 2 组：input_2_1 / input_2_2  →  output_2
...
```

所有组**共用同一个布尔开关**：关闭时每组取第 1 路，打开时每组取第 2 路。

- **输入**
  - `groups`（INT，1~8，默认 2）：组数。前端按它增删插槽 —— 改大补出新的
    `input_<组>_1/2` 与 `output_<组>`，改小则从尾部裁掉（**先断开被裁插槽的连线**）。
  - `input_<组>_1` / `input_<组>_2`（任意类型，可选）：每组两路。**不连线 = 该组输出 `None`**。
  - `switch`（BOOLEAN，默认关）：所有组共用的开关，控件位于数据入参下方。
- **输出**：`output_1` … `output_8`（任意类型），实际可用个数 = `groups`。
- **类型**：全部是 ComfyUI 通配类型 `*`，任意类型（IMAGE / LATENT / MODEL / STRING…）都能连。
- **插槽显示名**：`locales/zh` 把 16 个入参译成「组 N · 路 M」，供界面阅读；**内部名仍是
  `input_<组>_<路>`**（前端按公式改名/补名，API prompt 里也是这个名字），改名会导致连线丢失。

**懒执行（核心行为，与 KJ 一致）**

1. **只拉起被选中的那一路**：没被 `switch` 选中的分支，上游节点**根本不执行**。
2. **只拉起被下游用到的组**：若某个 `output_<组>` 没有连到任何节点，该组的输入也不会被求值。
   这条是多路场景相对 KJ 单输出节点的补充（否则「连了 8 组但只用第 1 组」会把 8 条分支全跑一遍）。
3. **没连线的入参不会被请求**：选中一侧没接线时直接输出 `None`，不会报
   `Node <id> says it needs input ...` 之类的错。

⚠️ 由此带来一个使用上的注意：**「接了输入但输出没人用」的组不会执行**。若某个分支的副作用
（例如保存文件）必须发生，请直接把它接在输出节点链上，不要绕经本节点的空闲输出口。

**改组数的行为**：改小会断开被移除组的连线（控制台有提示），不会被静默保留。

## 本地化（中文译名）

本包自带 `locales/zh/`，ComfyUI 会通过 `GET /i18n` 自动加载（`app/custom_node_manager.py`），
把节点的**显示名**与**每个入参 / 出参的名称**翻译成中文：

```
locales/
└── zh/
    ├── nodeDefs.json   # 节点显示名 + inputs.<入参>.name + outputs.<索引>.name
    └── main.json       # nodeCategories：补上 metadata=元数据、save=保存、preview=预览、random=随机
```

- 生效条件：ComfyUI 语言为**中文**。该设置（`Comfy.Locale`）默认跟随**浏览器语言**，
  支持语言为 `en/es/fr/ja/ko/ru/zh`（无 `zh-TW`）；若界面仍是英文，请在
  `设置 → Comfy → Locale` 里选「中文」。
- 节点显示名在代码里（`NODE_DISPLAY_NAME_MAPPINGS`）本就是中文，locale 文件负责的是
  **控件与连线端口的名称**（例如 `image_save_path` → 「图片保存目录」），同时把 6 个旧别名节点一并译好。
- 入参的 `tooltip` 中文说明由后端直接提供，无需在 locale 里重复。
- 加其它语言：`locales/<lang>/nodeDefs.json`，结构与 `zh` 相同即可（`<lang>` 需在支持列表内）。

## 目录结构

**两个子包的简单分层**：`core/`（共享工具）+ `nodes/`（节点定义），单文件均控制在 500 行内
（此前是单文件 `core.py` 752 行 + `nodes.py` 1147 行；拆分以**职责连贯**为先，
如「四个保存节点」「两类记录节点」各自成组）：

```
ComfyUI-Image-Metadata-Tools/
├── __init__.py        只装配：节点映射 + WEB_DIRECTORY + 核心 SaveImage 补丁
├── nodes/             节点定义（一层子包）
│   ├── __init__.py      节点层装配 + 旧私有名兼容段（保留 nodes.<符号> 访问路径）
│   ├── record.py        记录类：RecordImageMetadata + V3 RecordMetadataFields（+ @tools 别名）
│   ├── view.py          查看类：ViewImageMetadata（含 own_only）/ ConvertImageToWorkflow
│   ├── save.py          保存类：WebP / PNG / Latent / SaveImageAndLatent
│   ├── save_avif.py     AVIF 保存：SaveImageAVIF（PyAV + SVT-AV1，元数据写 EXIF）
│   ├── save_dual.py     二采保存：SaveImageAndLatentDual（继承 save.py 的统合节点，加一组数据入参）
│   ├── switch.py        多路懒开关：LazySwitchMulti（每组二选一、共用布尔开关、懒执行）
│   ├── text.py          文本类：PreviewTextPassthrough / RandomPromptPicker
│   └── register.py      注册装配：原名 + 旧名别名 + @tools 汇总别名
├── core/              共享工具（一层子包；不定义节点、不碰注册表）
│   ├── __init__.py      共享层装配（节点层统一 from ..core import ...）
│   ├── naming.py        注册名/分类常量 + V3 运行期探针
│   ├── values.py        值处理：publish_safe / tensor_to_pil / is_link / is_blank / to_json_str
│   ├── meta.py          record_any 容器 + 元数据载体（XMP / PNG tEXt / AVIF EXIF / 读取 / 本包键过滤）
│   ├── dynamic.py       动态参数载荷 + 记录节点的 prompt 拾取
│   ├── webp.py          libwebp 调用（cwebp / webpmux；唯一读 webp_config 的地方）
│   ├── avif.py          AVIF 编码 + EXIF 注入（PyAV + SVT-AV1；唯一用 av 的地方）
│   └── storage.py       目录语义、联合取号、输出文件名、输入目录枚举
├── web/               前端扩展：质量条件显隐（metadata_tools.js）、动态参数编辑器（dynamic_fields.js）、
│                      懒开关插槽同步（lazy_switch.js）
├── locales/zh/        中文本地化（节点显示名 + 入参/出参译名 + 分类名）
├── tools/             非节点脚本：清理工具（find_orphan_latents / delete_image_and_latent）+ 验证脚本
├── webp_config.py     libwebp 路径解析（WEBP_BIN_DIR → PATH → Windows 常见目录）
├── requirements.txt   Python 依赖（PyAV / Pillow）
├── LICENSE            MIT 许可证
└── docs/DESIGN.md     架构与设计取舍
```

> 分层与行数约束由 `tools/verify_package_layout.py` 用 AST 强制（子包只有 `core/` 与 `nodes/`；
> `core/` 不得 import `nodes/`、不含 class / 不碰注册表；`nodes/` 只依赖 `core/`
> （唯一例外：`save_dual.py` 继承 `save.py` 的统合节点，复用其写入逻辑）；
> 注册表只在 `nodes/register.py` 装配；每个文件 ≤ 500 行）。**新增节点写进 `nodes/` 里对应职责的模块、
> 新增共享逻辑写进 `core/` 里对应职责的模块；不要新建第三层子包。**

## 安装

1. 将本目录复制（或克隆）到 `ComfyUI/custom_nodes/ComfyUI-Image-Metadata-Tools`。
2. 安装 Python 依赖：`pip install -r requirements.txt`（`av>=17.1.0` 用于 AVIF 编解码，
   `Pillow>=11.3.0` 用于读取 AVIF；新版 ComfyUI 核心通常已自带这两个包）。
3. 如需保存 WebP，安装 libwebp 工具（`cwebp`、`webpmux`，Windows 下为 `.exe`）：加入 `PATH`，
   或设置环境变量 `WEBP_BIN_DIR` 指向其 bin 目录（`webp_config.py` 会自动查找 `PATH` 与 Windows
   常见安装目录；PNG / AVIF 保存不需要 libwebp）。
4. 重启 ComfyUI（或刷新节点）。

> 自定义节点不热重载：改动 `core/`、`nodes/`、`__init__.py` 后需**重启**才生效。

## 典型连法

```
... → VAE Decode → RecordImageMetadata(any_value=你的任意值) → SaveImageWebP(quality=80)
```

查看图像元数据：直接添加 `ViewImageMetadata`，在其 `image` 下拉里选择文件即可。

一步保存图片 + latent（推荐）：把解码后的图像与采样器的 LATENT 一起接入统合节点：

```
... → VAE Decode → ┐
                    ├→ SaveImageAndLatent(format=webp, common_prefix=abc,
... → KSampler ────┘        image_save_path=D:/out/img, latent_save_path=D:/out/lat)
```

它会以同一序号写出 `abc_00001_.webp` 与 `abc_00001_.latent`，并把 latent 路径自动写进图片元数据，
可替代 `SaveLatentFile` + `SaveImagePNG` / `SaveImageWebP` 的组合，且无需手动接 `latent_path`。

二采工作流（两图两 latent 一次存完）：把一采/二采两组解码图与 latent 都接进二采节点：

```
一采: VAE Decode → images_pass1     一采: KSampler → samples_pass1
二采: VAE Decode → images_pass2     二采: KSampler → samples_pass2
                └→ SaveImageAndLatentDual(common_prefix=abc, format=webp)
```

写出 `abc_00012_一采.webp` / `abc_00012_二采.webp` 与对应的两个 `.latent`（同序号、按后缀成对）。

## 工具脚本（非节点）

`tools/find_orphan_latents.py`：扫描图片目录与 latent 目录，找出**没有对应图片的 latent 文件**
（图片已删、latent 残留的孤立文件）。**默认只读，不改动任何文件。**

**判定依据（优先级从高到低）**：

1. **图片元数据里的 latent 路径为准**：本包保存的图片会把 latent 的**真实路径**写进元数据
   （PNG 在 `record_any` 文本块、WebP 在 XMP 的 `record_any`、AVIF 在 EXIF 的 `record_any:<JSON>` 标签）。
   只要某张图片的元数据指向某个
   latent，该 latent 就视为「有图片对应」，**不再看文件名**。
   ⚠️ 这点对 batch 很关键：一次保存多张图只写 **一个** latent（`abc_00001_.latent` 配
   `abc_00001_.png`/`abc_00002_.png`/…），若只按文件名判断，删掉 `abc_00001_.png` 后会
   把仍然有效的 `abc_00001_.latent` 误报为孤立。
2. **文件名兜底**：仅当图片**没有**该元数据时，才按「相对路径去掉扩展名」匹配，
   与 `<前缀>_<5位序号>_.<扩展名>` 命名一致。

因此若图片 A 的元数据指向 L1，即使存在与 A 同名的 L2，L2 也会被判为孤立，报告里标注
「同名图片的元数据指向: …」（即“以元数据为准”）。

```bash
# 只报告
python tools/find_orphan_latents.py D:/out/img D:/out/lat

# JSON 输出（含每条孤立文件的原因 reason：no_image / meta_mismatch）
python tools/find_orphan_latents.py D:/out/img D:/out/lat --json

# 预演：只列出将移动哪些文件（不实际移动）
python tools/find_orphan_latents.py D:/out/img D:/out/lat --move-to D:/out/lat_orphans --dry-run

# 把孤立文件移动到独立目录（可恢复，不覆盖同名文件；交互确认，非交互环境需加 --yes）
python tools/find_orphan_latents.py D:/out/img D:/out/lat --move-to D:/out/lat_orphans

# 对照：完全忽略元数据，只按文件名匹配
python tools/find_orphan_latents.py D:/out/img D:/out/lat --no-metadata
```

- `--no-metadata`：忽略图片元数据，只按文件名匹配（用于对照排查）。
- `--no-recursive`：只扫第一层，不递归子目录（默认递归）。
- `--match basename`：两目录结构不一致时不看子目录，只按文件名匹配。
- `--image-ext` / `--latent-ext`：自定义扩展名，逗号分隔（图片默认 `png,webp,jpg,jpeg,bmp,tif,tiff,avif,gif`，latent 默认 `latent`）。
- `--move-to DIR`：只移动孤立文件，**目标目录不能位于被扫描的图片/latent 目录内**（否则下次还会被扫成孤立文件）；实际移动**需交互确认**（输入 `yes`），非交互环境必须显式加 `-y/--yes`，否则拒绝执行（退出码 `2`）。`--dry-run` 只列出 `move_planned`，一个文件都不移动。
- 退出码：`0` 无孤立文件、`1` 发现孤立文件（或取消确认）、`2` 参数/目录错误或缺少确认（含 `--move-to` 落在扫描目录内）。
- 报告末尾会给出两类提示：
  - 「图片元数据指向的 latent 在磁盘上不存在」的数量（说明图片与 latent 已被拆散）；
  - 「仅大小写不同」才匹配上的数量（如 `anima_00001_.latent ↔ Anima_00001_.png`，Windows 上视为同名文件但未必同一批产物）。
- 扫描速度：PNG 走纯 Python 块扫描（只读块头、跳过图像数据，约 2ms/张，文本块在 IDAT 之后也能读到，支持 tEXt/iTXt/zTXt），
  WebP 走 PIL/Riff 解析 XMP，AVIF 走 PIL 读 EXIF 标签；4000 张图约 10 秒。文件量大时会在 stderr 显示进度。
- 脚本**不提供硬删除**；确认无用后请自行清理（或先 `--move-to` 到隔离目录）。

### `tools/delete_image_and_latent.py`：删除图像并联动清理其 latent

删除指定图像；仅当该图像对应的 latent **不再被其他任何图像引用**时才一并删除
（默认进**回收站**，可恢复）。与 `find_orphan_latents.py` 相反方向的清理工具。

**核心语义**：latent 去留取决于**删除后剩余的全部图像**（先建全量引用映射，再排除待删图像），
天然覆盖「一个 latent 对应一段连续序号图像（如 1–4），分多次删除」的边界——
先删 2、3，再删 1 时 latent 仍被 4 引用而保留，删 4 时才真正删除。

**latent 归属判定**：优先读图像元数据 `record_any.latent_path`（本包保存的图都写）；
无元数据时退回启发式——同前缀、序号 ≤ 当前图序号中最大的 latent（对应 batch 共享首图 latent 的语义）。

```bash
# 删除单张图（latent 自动判断，默认进回收站；交互确认，输入 yes）
python tools/delete_image_and_latent.py D:/out/t_00003_.png D:/out/latents

# 批量：文件夹全部图像 + 彻底删除 + 含子文件夹 + 预演（不真删）
python tools/delete_image_and_latent.py D:/out/img D:/out/latents --mode permanent --recursive --dry-run

# 非交互（脚本/计划任务）实际删除：必须显式加 --yes
python tools/delete_image_and_latent.py D:/out/img D:/out/latents --mode permanent --recursive --yes

# JSON 统计输出（便于脚本消费）
python tools/delete_image_and_latent.py D:/out/img D:/out/latents --json
```

**参数**：

| 参数 | 说明 |
| --- | --- |
| `images ...` | 要删除的图像文件或文件夹（可多个，混合） |
| `latent_dir` | latent 文件夹路径 |
| `--mode trash\|permanent` | 回收站（默认，可恢复）/ 彻底删除 |
| `--dry-run` | 只显示将执行的操作，不真正删除（JSON 里 `images_deleted`/`latents_deleted` 保持 `0`，只填 `latents_planned`） |
| `-y` / `--yes` | 跳过交互确认；**非交互环境实际删除时必须显式指定**，否则拒绝执行（退出码 `2`，一个文件都不删） |
| `--recursive` | 处理文件夹的嵌套子目录（默认一层） |
| `--image-ext` / `--latent-ext` | 自定义扩展名（默认同 find_orphan_latents） |
| `--no-metadata` | 忽略元数据，纯序号启发式 |
| `--prune-empty-dirs` | 删后清理因此变空的子目录——**只清理显式传入目录（及 latent 目录）之内、本次删除文件所在链上变空的目录**；根目录本身、原本就存在的空目录、与本次删除无关的目录都不动（只传单个文件时不剪枝） |
| `--json` / `-q` | JSON 统计 / 只输出摘要 |

**输出统计**：请求/已删/失败张数、latent 删除/保留（保留时列出仍引用它的图像）、
元数据指向缺失、推断不出 latent 的图像等；退出码 `0` 全部成功、`1` 有删除失败或取消确认、`2` 参数/目录错误或缺少确认。
Windows 下回收站与彻底删除均直接走 Win32（`SHFileOperationW` / `DeleteFileW`），
回收站判据为「原位置文件已消失」（部分系统 shell32 返回码不可靠）。

## 旧节点名（向后兼容）

本包曾以 `ComfyUI-WebP-Metadata` 为名，节点也做过统一重命名。**旧注册名仍保留为别名**（标记 `deprecated`、显示名带「（旧）」前缀），
因此历史工作流不会因改名而失效；新工作流请使用新名。

| 新名 | 旧名（别名，仍可用） |
|---|---|
| `RecordImageMetadata` | `RecordAnyToMetadata` |
| `ViewImageMetadata` | `ImageMetadataViewer` |
| `SaveImageWebP` | `SaveWebP_Lossy` |
| `SaveImagePNG` | `SavePNGWithPath` |
| `SaveLatentFile` | `SaveLatentWithPath` |
| `ConvertImageToWorkflow` | `ImageToWorkflow` |

## 汇总分类「元数据工具」

本包节点分散在 6 个分类（`image/metadata`、`image/save`、`image/workflow`、`text/preview`、`text/random`、
`utils/switch`）。为方便集中查找，**每个节点另有一个注册名带 `@tools` 后缀的别名入口**，统一归入顶级分类
**「元数据工具」（`metadata_tools`）**：

- 原节点与其分类**保持不动**；别名与原节点是**同一实现**（子类仅改分类），行为完全一致。
- 菜单中展开「元数据工具」即可看到本包全部 13 个节点（显示名与原名相同）。
- 从汇总分类添加的节点保存到工作流后，`class_type` 为 `原名@tools`（如 `SaveImageAndLatent@tools`），
  本包保存节点的 `record_any` 自动拾取逻辑已兼容该形态。
- 中文界面下分类名与别名节点的控件译名均已包含在 `locales/zh/` 中。

## 元数据可读性说明（重要）

WebP 原生不保存 PNG 的 tEXt 文本块元数据；ComfyUI 重新加载时无法像 PNG 那样回读
`prompt` 文本块。本包将元数据写入 WebP 的标准 **XMP 块**，可用 ExifTool、digikam、
图片查看器等读取验证。这是 WebP 格式本身 + 使用 cwebp 的固有取舍，属预期行为。

AVIF 没有与 PNG 文本块 / WebP XMP 等价的通用纯文本块：本包沿用 ComfyUI 内置 AVIF 的
**EXIF `键:JSON` 标签格式**（`prompt` 在 tag `0x0110`，其余键从 `0x010F` 递减、值为
`"<键>:<JSON>"`；可用标签仅 6 格，放不下的键合并进最后一格的 `metadata_extra` 溢出包，读取端展开）。
因此与内置 AVIF 保存的图片互相兼容（前端元数据读取器按 `avif` 主品牌识别）；AVIF 输出仅支持
RGB / 灰度（SVT-AV1 不支持透明通道），`quality` 映射为 CRF 1-63。

## 常见问题

- `FileNotFoundError: 未找到 cwebp(.exe)`：把 libwebp 的 bin 目录加入 `PATH`，或设置环境变量
  `WEBP_BIN_DIR` 指向该目录。
- 中文元数据乱码：XMP 以 UTF-8 编码写入，请使用支持 UTF-8 XMP 的工具查看。
- AVIF 报「仅支持 RGB / 灰度图」：SVT-AV1 不支持透明通道，请先把 RGBA 去掉 alpha 再保存。
- AVIF 编码报缺少 `av`：确认使用 ComfyUI 自带 Python 环境并安装依赖（`requirements.txt` 已含 `av>=17.1.0`）。
- 查看/转换 AVIF 报无法识别图片：需要 Pillow 的 AVIF 支持（`Pillow>=11.3.0`，旧版 Pillow 可另装
  `pillow-avif-plugin`）。

## 许可证

[MIT](LICENSE) © 2026 xjqxjq