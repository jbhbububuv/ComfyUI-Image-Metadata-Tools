// ComfyUI-Image-Metadata-Tools 前端扩展
//
// 功能 1：SaveImageAndLatent / SaveImageAndLatentDual 的 quality 控件只在 format=webp 或 avif 时显示
//   （png 无损，不显示质量控件；webp 走 cwebp、avif 走 PyAV SVT-AV1 + CRF 映射）。
//   实现依据前端 1.53+ 的原生 widget 隐藏机制：
//     isWidgetVisible(widget) => !collapsed && !widget.hidden && !(advanced && !showAdvanced)
//   因此设置 widget.hidden（并同步 options.hidden，与官方 3D 扩展做法一致）即可，
//   布局与绘制都会自动跳过隐藏的 widget。
//   ⚠️ 节点名必须**归一化后**匹配：菜单「元数据工具」分类下的入口注册名是
//   `SaveImageAndLatent@tools`（汇总分类别名），旧工作流里还可能是旧注册名。
//   只按原名比较会漏掉别名，表现为「quality 一直显示、format 切换不生效」。
//
// 功能 2：PreviewTextPassthrough 显示执行后的文本预览。
//   后端对**任何**有 ui 输出的节点都会发送 executed 消息（execution.py 只判断
//   len(output_ui) > 0，与 OUTPUT_NODE 无关），但前端只有注册了 onExecuted
//   回调的节点才会消费 ui.text —— 不写 JS 就什么都不显示。
//   显示方式与 pysssss ShowText 同款：为每段文本动态创建**只读多行 STRING widget**
//   （原生 textarea，自动换行、可复制）。与 ShowText 的差异：本节点不设
//   OUTPUT_NODE（不强制拉起上游），预览 widget serialize=false（不持久化到工作流）。
import { app } from "../../scripts/app.js";
import { ComfyWidgets } from "../../scripts/widgets.js";

const PREVIEW_PREFIX = "preview_text_";

// 汇总分类别名后缀（注册名 `<原名>@tools`）与旧注册名 → 归一化原名
const SUMMARY_SUFFIX = "@tools";
const LEGACY_ALIASES = {
  SaveWebP_Lossy: "SaveImageWebP",
  SavePNGWithPath: "SaveImagePNG",
  RecordAnyToMetadata: "RecordImageMetadata",
  ImageMetadataViewer: "ViewImageMetadata",
  SaveLatentWithPath: "SaveLatentFile",
  ImageToWorkflow: "ConvertImageToWorkflow",
};

function normalizeNodeName(name) {
  if (typeof name !== "string" || !name) return "";
  let n = name;
  while (n.endsWith(SUMMARY_SUFFIX)) n = n.slice(0, -SUMMARY_SUFFIX.length);
  return LEGACY_ALIASES[n] || n;
}

// 带 quality 控件、需要按 format 条件显隐的节点（单采统合节点 + 二采统合节点）
const QUALITY_FORMAT_NODES = new Set(["SaveImageAndLatent", "SaveImageAndLatentDual"]);

function hasQualityWidget(name) {
  return QUALITY_FORMAT_NODES.has(normalizeNodeName(name));
}

function isPreviewTextPassthrough(name) {
  return normalizeNodeName(name) === "PreviewTextPassthrough";
}

// 有损格式：quality 控件对它们生效（png 无损不显示）
const QUALITY_FORMATS = new Set(["webp", "avif"]);

function applyQualityVisibility(node) {
  const formatWidget = node.widgets?.find((w) => w.name === "format");
  const qualityWidget = node.widgets?.find((w) => w.name === "quality");
  if (!formatWidget || !qualityWidget) return;
  const show = QUALITY_FORMATS.has(formatWidget.value);
  qualityWidget.hidden = !show;
  if (qualityWidget.options) qualityWidget.options.hidden = !show;
}

app.registerExtension({
  name: "ComfyUI-Image-Metadata-Tools",

  beforeRegisterNodeDef(nodeType, nodeData) {
    // ---------- 功能 1：保存节点的 quality 条件显隐 ----------
    if (hasQualityWidget(nodeData?.name)) {
      // 新建节点时：挂 format 变化回调，并按初始值校正一次
      const onNodeCreated = nodeType.prototype.onNodeCreated;
      nodeType.prototype.onNodeCreated = function () {
        const r = onNodeCreated?.apply(this, arguments);
        const formatWidget = this.widgets?.find((w) => w.name === "format");
        if (formatWidget) {
          const origCallback = formatWidget.callback;
          formatWidget.callback = (...args) => {
            if (origCallback) origCallback.apply(formatWidget, args);
            applyQualityVisibility(this);
          };
        }
        applyQualityVisibility(this);
        return r;
      };

      // 加载工作流时：widget 值在 configure 阶段恢复，之后再校正一次
      const onConfigure = nodeType.prototype.onConfigure;
      nodeType.prototype.onConfigure = function () {
        const r = onConfigure?.apply(this, arguments);
        applyQualityVisibility(this);
        return r;
      };

      // 兜底：撤销/重做等外部改值可能绕过 callback，绘制时每帧幂等校正
      const onDrawBackground = nodeType.prototype.onDrawBackground;
      nodeType.prototype.onDrawBackground = function (ctx) {
        const r = onDrawBackground?.apply(this, arguments);
        applyQualityVisibility(this);
        return r;
      };
    }

    // ---------- 功能 2：PreviewTextPassthrough 的文本预览 ----------
    if (isPreviewTextPassthrough(nodeData?.name)) {
      // 清掉旧预览 widget，再为每段文本创建只读多行 widget
      function populate(text) {
        if (this.widgets) {
          this.widgets = this.widgets.filter((w) => {
            if (w.name?.startsWith(PREVIEW_PREFIX)) {
              w.onRemove?.();
              return false;
            }
            return true;
          });
        }
        const items = Array.isArray(text) ? text : [text];
        let n = 0;
        for (const item of items) {
          const lines = Array.isArray(item) ? item : [item];
          for (const line of lines) {
            const w = ComfyWidgets["STRING"](
              this, PREVIEW_PREFIX + this.widgets.length,
              ["STRING", { multiline: true }], app
            ).widget;
            const el = w.inputEl ?? w.element;
            if (el) {
              el.readOnly = true;
              el.style.opacity = 0.6;
              el.style.fontStyle = "italic";
            }
            // 两处都置 false：widget.serialize 管工作流 widgets_values，options.serialize 管 API prompt
            w.serialize = false;
            w.options && (w.options.serialize = false);
            w.value = line ?? "";
            n++;
          }
        }
        if (n === 0) return;
        requestAnimationFrame(() => {
          const sz = this.computeSize();
          this.onResize?.([Math.max(sz[0], this.size[0]), sz[1]]);
          app.graph.setDirtyCanvas(true, false);
        });
      }

      // 消费后端 executed 消息里的 ui.text（后端形态：string 数组）
      const onExecuted = nodeType.prototype.onExecuted;
      nodeType.prototype.onExecuted = function (message) {
        onExecuted?.apply(this, arguments);
        populate.call(this, message?.text ?? []);
      };
    }
  },
});
