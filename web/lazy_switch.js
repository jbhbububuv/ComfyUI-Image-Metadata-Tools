// ComfyUI-Image-Metadata-Tools 前端扩展（多路懒开关）
//
// 后端 `LazySwitchMulti` 需要「组数可配置 + 插槽动态增删」，而 INPUT_TYPES 是类级
// 静态声明、/object_info 也不会随控件值改变，所以由前端接管：
//   1. 后端把 MAX_GROUPS 组插槽全部声明出来（input_1_1 … input_8_2 / output_1 … output_8）；
//   2. 这里按 `groups` 控件的值把多余的数据插槽**从尾部**裁掉（顺序不变，名字恒为
//      input_<组>_<路>），改大时再按同样的规则补回来；
//   3. 工作流载入后（onConfigure）再对齐一次，保证存档里 groups 与插槽数一致。
//
// 之所以「声明满 + 裁剪」而不是「什么都不声明、前端自己造」：连线的恢复依赖节点
// 创建时就存在同名插槽（litegraph 的 configure 按名字回填 link），不声明会让旧工作流
// 载入后丢连线。
//
// ⚠️ 只裁尾部，绝不重排既有插槽 —— 输出序号变化会让下游连到错的输出口。
// ⚠️ 只操作数据插槽（input_<组>_<路> / output_<组>）：真实前端里 node.inputs 还包含
// 控件插槽（groups / switch 也有对应的 widget input），按数组长度裁会把它们误删。
// ⚠️ MAX_GROUPS 必须与 nodes/switch.py 的 MAX_GROUPS 保持一致。
import { app } from "../../scripts/app.js";

const NODE_NAME = "LazySwitchMulti";
const MAX_GROUPS = 8;
const DEFAULT_GROUPS = 2;
const ANY_TYPE = "*";
const SUMMARY_SUFFIX = "@tools";
const INPUT_SLOT_RE = /^input_\d+_\d+$/;
const OUTPUT_SLOT_RE = /^output_\d+$/;

// 注册名 `<原名>@tools` 是汇总分类别名，行为与原名完全一致
function normalizeNodeName(name) {
  if (typeof name !== "string" || !name) return "";
  let n = name;
  while (n.endsWith(SUMMARY_SUFFIX)) n = n.slice(0, -SUMMARY_SUFFIX.length);
  return n;
}

function groupsValue(node) {
  const widget = node.widgets?.find((w) => w.name === "groups");
  const raw = Number(widget?.value);
  if (!Number.isFinite(raw)) return DEFAULT_GROUPS;
  return Math.min(MAX_GROUPS, Math.max(1, Math.round(raw)));
}

function inputName(index) {
  return `input_${Math.floor(index / 2) + 1}_${(index % 2) + 1}`;
}

function inputSlotOptions(index) {
  return { localized_name: `组 ${Math.floor(index / 2) + 1} · 路 ${(index % 2) + 1}` };
}

function outputSlotOptions(index) {
  return { localized_name: `输出 ${index + 1}` };
}

function dataInputs(node) {
  return (node.inputs ?? []).filter((item) => INPUT_SLOT_RE.test(item?.name ?? ""));
}

function dataOutputs(node) {
  return (node.outputs ?? []).filter((item) => OUTPUT_SLOT_RE.test(item?.name ?? ""));
}

function dropLink(node, linkId) {
  if (linkId == null || linkId < 0) return;
  try {
    node.graph?.removeLink?.(linkId);
  } catch (error) {
    console.warn("[lazy_switch] 断开连线失败", linkId, error);
  }
}

function trimInputs(node, want) {
  let slots = dataInputs(node);
  while (slots.length > want) {
    const last = slots[slots.length - 1];
    dropLink(node, last?.link);
    const index = node.inputs.indexOf(last);
    if (index < 0) break;
    if (typeof node.removeInput === "function") node.removeInput(index);
    else node.inputs.splice(index, 1);
    slots = dataInputs(node);
  }
  while (slots.length < want) {
    if (typeof node.addInput !== "function") break;
    const index = slots.length;
    const added = node.addInput(inputName(index), ANY_TYPE, inputSlotOptions(index));
    // 新槽默认追加到数组末尾；若末尾还有控件插槽（switch），把它挪回数据区末尾
    if (added && slots.length > 0 && Array.isArray(node.inputs)) {
      const at = node.inputs.indexOf(added);
      const anchor = node.inputs.indexOf(slots[slots.length - 1]);
      if (at >= 0 && anchor >= 0 && at > anchor) {
        node.inputs.splice(at, 1);
        node.inputs.splice(anchor + 1, 0, added);
      }
    }
    slots = dataInputs(node);
  }
}

function trimOutputs(node, want) {
  let slots = dataOutputs(node);
  while (slots.length > want) {
    const last = slots[slots.length - 1];
    for (const linkId of [...(last?.links ?? [])]) dropLink(node, linkId);
    const index = node.outputs.indexOf(last);
    if (index < 0) break;
    if (typeof node.removeOutput === "function") node.removeOutput(index);
    else node.outputs.splice(index, 1);
    slots = dataOutputs(node);
  }
  while (slots.length < want) {
    if (typeof node.addOutput !== "function") break;
    const index = slots.length;
    node.addOutput(`output_${index + 1}`, ANY_TYPE, outputSlotOptions(index));
    slots = dataOutputs(node);
  }
}

function syncSockets(node) {
  if (!node || node.__lazySwitchSyncing) return;
  node.__lazySwitchSyncing = true;
  try {
    const groups = groupsValue(node);
    trimInputs(node, groups * 2);
    trimOutputs(node, groups);
  } finally {
    node.__lazySwitchSyncing = false;
  }
  const size = node.computeSize?.();
  if (Array.isArray(size)) {
    size[0] = Math.max(size[0], node.size?.[0] ?? size[0]); // 保留用户手动拉宽的宽度
    node.setSize?.(size);
  }
  node.setDirtyCanvas?.(true, true);
}

app.registerExtension({
  name: "ComfyUI-Image-Metadata-Tools.lazy_switch",
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (normalizeNodeName(nodeData?.name) !== NODE_NAME) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const node = this;
      const widget = node.widgets?.find((w) => w.name === "groups");
      if (widget) {
        const callback = widget.callback;
        widget.callback = function (...args) {
          const ret = callback?.apply(this, args);
          syncSockets(node);
          return ret;
        };
      }
      // 新建节点时插槽是「满的」，这里立刻收敛到默认组数（此时还没有连线，安全）
      syncSockets(node);
      requestAnimationFrame(() => syncSockets(node)); // 布局完成后再兜底一次
      return result;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      // 载入工作流/粘贴：插槽已按存档恢复，这里只对齐（正常情况下是空操作）
      syncSockets(this);
      return result;
    };
  },
});
