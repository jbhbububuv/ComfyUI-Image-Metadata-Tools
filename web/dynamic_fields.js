// ComfyUI-Image-Metadata-Tools · 动态参数编辑器（前端扩展）
//
// 目标：让本包的「元数据节点」支持**动态增删参数条目**：
//   用户先输入一个参数名 → 该行随即出现与之对应的「参数值输入项」→ 同时再追加一个新的空参数名输入项，
//   形成可连续循环添加的参数输入机制；每一行都可以单独删除。
//
// ── 节点与参数项的联动逻辑 ────────────────────────────────────────────────
// 一行参数 = 【一个「参数名」输入框（本编辑器用 DOM 提供）】+【一个「参数值」原生输入槽 value_N】。
// · 参数名：只存在于本编辑器；整份有序清单（`[{name, slot}, …]`）写进隐藏入参 field_schema。
// · 参数值：由真正的原生 widget 承载，因此天然支持「手输」与「从上游连线」两种用法，
//   也天然进入工作流保存（widgets_values）与 API prompt。
// 后端（core.py 的动态参数分区）只按清单去取对应槽位的值，所以本编辑器不搬运数据，只维护清单本身。
//
// ── 新增 / 删除入参时的界面与数据同步 ─────────────────────────────────────
// 新增：在最后一行（待输入行）键入非空参数名 → 该行「固化」：分配最小空闲槽号 N、
//       把同槽位的原生 value_N 由隐藏改为显示（即"新增了参数值输入项"）、
//       并立刻追加一个新的空参数名行；两者在同一帧内完成。
// 删除：点行尾「×」→ 清空并隐藏 value_N、断开该槽位已有连线（ComfyUI 原生断链）、
//       从清单里移除该行；槽号立即回收，下一个新行会复用该号。
// 同步：任何改名/增删都会立刻把清单写回 field_schema（工作流保存与 API prompt 的唯一来源）。
//
// ── 参数数量变化时的校验与保存规则 ───────────────────────────────────────
// · 参数名去空白后为空 → 该行不写入元数据（输入框标红提示），但保留在编辑器里不丢值；
// · 参数名超过 64 字符 → 输入框 maxlength 硬截断（后端亦会截断并告警）；
// · 参数名重复 → 允许；写入时**靠后的行覆盖靠前的行**（与后端一致，输入框标黄提示）；
// · 行数上限 = 原生槽位数量（默认 12）→ 用满后不再追加空行，待输入行显示「已达上限」；
// · 行内参数值清空 → 该参数不写入元数据（后端对空值跳过）；
// · 删除行会断开其槽位连线：这是 ComfyUI 原生行为，删除即放弃该行的一切关联。
//
// ── 布局：全部交给前端自动布局，本扩展不算任何尺寸/坐标 ───────────────────
// 前端（1.5x）的 `LGraphNode._arrangeWidgets()` 严格按 `node.widgets` 数组顺序自上而下排布：
//   原生 widget 高度 = computeSize()[1] + 4（= LiteGraph.NODE_WIDGET_HEIGHT + 4）
//   DOM widget 高度 = computeLayoutSize() 给的 min/maxHeight。
// 因此本扩展只做三件事，且**只碰自己创建的 widget**：
//   ① 把自己那行的 DOM widget 在 `node.widgets` 里挪到对应 value_N **之前**（仅调整顺序，不改数值）；
//   ② 行高 = 原生行高，让两种行在自动布局里无缝相接；
//   ③ **显式把 DOM 行的边距设为 0**（见 DOM_MARGIN）：前端把 DOM 元素定位在
//      `node.pos + margin + widget.y`、尺寸取 `computedHeight - 2*margin`，而 DOM widget 的
//      默认 margin 是 10 → 行会被整体下移 10px、且装饰盒只剩 (行高 - 20) 那么高，内容溢出压到
//      下一行（表现为「参数名」行压在「参数值 N」行上）。设 0 后行元素正好占满自己的槽位。
//      水平内缩改由 `ROW_INSET` 提供，内容位置与修复前一致。
// 绝不做 `computeSize()` / `setSize()` 之类的尺寸计算，也不碰任何被序列化的 widget 顺序——
// 否则不仅会和前端的 ResizeObserver 打架，还会让 widgets_values 的位置化还原错位。
//
// ── 实现要点（针对 ComfyUI 前端 1.5x）────────────────────────────────────
// · field_schema 与未被使用的 value_N / 参数名行用 `widget.hidden` 隐藏（前端把它映射为
//   `suppression.byExtension`，布局与绘制都会跳过）；
// · field_schema 只接受「本编辑器形态 / `{"名":"值"}` / `[["名","值"]]` / 每行 `名=值`」四种
//   载荷（与后端 `core.dynamic.parse_dynamic_schema` 一致）；**认不出时不接管**：既不隐藏该
//   widget、也不回写 `[]`，用户仍可手改——被隐藏的清单一但被覆盖成空，用户无从察觉；
// · DOM 行用 `LGraphNode.addDOMWidget` 挂载，serialize:false —— 既不进 widgets_values，
//   也不进 API prompt，所以不会干扰位置化的变量还原；
// · 重排是**无损**的：只搬 `dfmt_row_*`，且任何没有配到 value_N 的行（待输入行、槽位异常行）
//   都会被补回数组末尾，绝不会把已有 widget 弄丢；
// · DOM 行 widget 名带自增序号，保证任一时刻节点内 widget 名唯一
//   （DOM widget 的状态按 `graphId:nodeId:name` 登记，重名会互相覆盖）。
import { app } from "../../scripts/app.js";

// 目标节点（原注册名）→ 归一化后匹配，覆盖「汇总分类别名」与「旧注册名别名」
const TARGET_ROOTS = new Set([
  "RecordImageMetadata",
  "RecordMetadataFields",
  "SaveImageAndLatent",
  "SaveImageAndLatentDual",
  "SaveImageWebP",
  "SaveImageAVIF",
  "SaveImagePNG",
]);
const LEGACY_ALIASES = {
  RecordAnyToMetadata: "RecordImageMetadata",
  SaveWebP_Lossy: "SaveImageWebP",
  SavePNGWithPath: "SaveImagePNG",
};
const SUMMARY_SUFFIX = "@tools";

const SCHEMA_WIDGET = "field_schema";
const VALUE_RE = /^value_(\d+)$/;
const ROW_WIDGET_RE = /^dfmt_row_\d+$/;
const MAX_NAME = 64;

// 与原生 widget 行保持一致的大小（见文件头「布局」一节）
const NODE_WIDGET_HEIGHT = (() => {
  const h = Number(globalThis.LiteGraph?.NODE_WIDGET_HEIGHT);
  return Number.isFinite(h) && h > 0 ? h : 20;
})();
const ROW_HEIGHT = NODE_WIDGET_HEIGHT + 4;
// 前端给 DOM widget 的默认边距（DOMWidgetImpl.DEFAULT_MARGIN = 10）会同时作用于「元素左上角偏移」
// 与「元素尺寸（各减 2 个 margin）」；本扩展的行要精确占满自己的槽位，故显式归零。
// 注意 `?? DEFAULT_MARGIN` 用的是空值合并 → 0 不会被默认值顶掉。
const DOM_MARGIN = 0;
// 行内容的水平内缩 = 修复前的「DOM 默认边距 10 + 内边距 6」，保证只向上挪、不左右挪。
const ROW_INSET = 16;

const STYLE_ID = "comfyui-image-metadata-tools-dfmt-style";
const STYLE = `
.dfmt-row { box-sizing: border-box; width: 100%; height: ${ROW_HEIGHT}px; display: flex;
  align-items: center; gap: 4px; padding: 0 ${ROW_INSET}px; font: 12px/1.2 sans-serif; }
.dfmt-tag { flex: 0 0 auto; opacity: .65; }
.dfmt-name { flex: 1 1 auto; min-width: 0; height: ${NODE_WIDGET_HEIGHT}px; box-sizing: border-box;
  padding: 0 6px; border: 1px solid var(--border-color, #666); border-radius: 4px;
  background: var(--comfy-input-bg, #222); color: var(--input-text, #ddd); }
.dfmt-name::placeholder { opacity: .5; }
.dfmt-name:focus { outline: none; border-color: var(--p-primary-color, #4d9fff); }
.dfmt-name.dfmt-empty { border-color: var(--p-red-400, #d9534f); }
.dfmt-name.dfmt-dupe { border-color: var(--p-yellow-500, #d1a02a); }
.dfmt-del { flex: 0 0 auto; width: ${NODE_WIDGET_HEIGHT}px; height: ${NODE_WIDGET_HEIGHT}px;
  padding: 0; line-height: 1; border: 1px solid var(--border-color, #666); border-radius: 4px;
  cursor: pointer; background: var(--comfy-input-bg, #222); color: var(--input-text, #ddd); }
.dfmt-del:hover { border-color: var(--p-red-400, #d9534f); color: var(--p-red-400, #d9534f); }
.dfmt-note { flex: 0 0 auto; opacity: .55; font-style: italic; white-space: nowrap; }
`;

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const el = document.createElement("style");
  el.id = STYLE_ID;
  el.textContent = STYLE;
  document.head.appendChild(el);
}

function normalizeNodeName(name) {
  if (typeof name !== "string" || !name) return "";
  let n = name;
  while (n.endsWith(SUMMARY_SUFFIX)) n = n.slice(0, -SUMMARY_SUFFIX.length);
  return LEGACY_ALIASES[n] || n;
}

function isTargetNode(name) {
  return TARGET_ROOTS.has(normalizeNodeName(name));
}

function widgetsOf(node) {
  return node?.widgets ?? [];
}

function findWidget(node, name) {
  return widgetsOf(node).find((w) => w.name === name);
}

/** 槽号 → 原生 value_N widget 映射。 */
function valueWidgetMap(node) {
  const map = new Map();
  for (const w of widgetsOf(node)) {
    const m = VALUE_RE.exec(w.name ?? "");
    if (m) map.set(Number(m[1]), w);
  }
  return map;
}

function valueWidget(node, slot) {
  return valueWidgetMap(node).get(slot);
}

function setWidgetHidden(widget, hidden) {
  if (!widget) return;
  widget.hidden = hidden;
  if (widget.options) widget.options.hidden = hidden;
}

function trimName(name) {
  return typeof name === "string" ? name.trim().slice(0, MAX_NAME) : "";
}

function stateOf(node) {
  if (!node.__dfmtState) {
    node.__dfmtState = { rows: [], pending: null, seq: 0 };
  }
  if (typeof node.__dfmtState.seq !== "number") node.__dfmtState.seq = 0;
  if (!Array.isArray(node.__dfmtState.rows)) node.__dfmtState.rows = [];
  return node.__dfmtState;
}

// ---------------------------------------------------------------- 载荷读写
const FIELD_ENTRY_RE = /^\s*([^=:]{1,64}?)\s*[=:]\s*(.*)$/;

/** 解析一行 `参数名=值`（也容忍 `参数名: 值`）→ `{ name, slot, literal }`；认不出返回 null。
 *
 * 与后端 `core.meta.parse_field_entry` / `core.dynamic.parse_dynamic_schema` 同一套行文本规则。
 */
function parseLineEntry(line) {
  const m = FIELD_ENTRY_RE.exec(String(line ?? ""));
  if (!m) return null;
  const name = m[1].trim();
  if (!name) return null;
  return { name, slot: 0, literal: m[2].trim() };
}

/**
 * 解析 field_schema → [{ name, slot, literal }]；literal 为手写形态里的字面值。
 *
 * 返回值三态，调用方必须区分：
 *   `[]`   空载荷（合法，等价于「还没有参数」）；
 *   `[...]` 解析出的条目（本编辑器形态 / dict / 名值对 / 行文本）；
 *   `null`  **有内容但认不出**——绝不能当空清单回写，否则用户手写的载荷会被 `[]`
 *           覆盖掉；而 `field_schema` 是被隐藏的，清空了用户根本看不见。
 */
function parseSchema(text) {
  if (!text || typeof text !== "string") return [];
  const trimmed = text.trim();
  if (!trimmed) return [];

  let data = null;
  let isJson = true;
  try {
    data = JSON.parse(trimmed);
  } catch (e) {
    isJson = false;
  }

  const out = [];
  if (!isJson) {
    // 行文本形态（每行 `名=值`）：后端支持，这里**就地接管**成行，而不是判定为坏数据
    for (const line of trimmed.split(/\r?\n/)) {
      const entry = parseLineEntry(line);
      if (entry) out.push(entry);
    }
    if (!out.length) {
      console.warn(
        "[Image-Metadata-Tools] field_schema 无法识别，保持原文不覆盖：",
        trimmed.slice(0, 120),
      );
      return null;
    }
    return out;
  }

  if (Array.isArray(data)) {
    for (const item of data) {
      if (item && typeof item === "object" && !Array.isArray(item)) {
        const name = typeof item.name === "string" ? item.name : "";
        const slot = Number(item.slot);
        out.push({ name, slot: Number.isFinite(slot) ? slot : 0, literal: null });
      } else if (Array.isArray(item) && item.length >= 2) {
        out.push({ name: String(item[0] ?? ""), slot: 0, literal: item[1] });
      } else if (typeof item === "string") {
        const entry = parseLineEntry(item);
        if (entry) out.push(entry);
      }
    }
  } else if (data && typeof data === "object") {
    for (const key of Object.keys(data)) out.push({ name: key, slot: 0, literal: data[key] });
  }

  // JSON 合法但一条可用条目都没解出来（如 `[1,2,3]`、`"abc"`）→ 同样是「认不出」
  const hadContent = Array.isArray(data)
    ? data.length > 0
    : data && typeof data === "object"
      ? Object.keys(data).length > 0
      : true;
  if (!out.length && hadContent) return null;
  return out;
}

/** 把当前清单写回 field_schema（工作流保存与 API prompt 的唯一来源）。空名行不写入。 */
function writeSchema(node) {
  const sw = findWidget(node, SCHEMA_WIDGET);
  if (!sw) return;
  const payload = stateOf(node)
    .rows.filter((r) => r.slot > 0 && trimName(r.name))
    .map((r) => ({ name: trimName(r.name), slot: r.slot }));
  const text = JSON.stringify(payload);
  if (sw.value !== text) sw.value = text;
}

// ---------------------------------------------------------------- 槽位
function usedSlots(node) {
  const used = new Set();
  for (const r of stateOf(node).rows) if (r.slot > 0) used.add(r.slot);
  return used;
}

/** 最小空闲槽号；无空闲返回 0。 */
function takeFreeSlot(node) {
  const used = usedSlots(node);
  for (const slot of [...valueWidgetMap(node).keys()].sort((a, b) => a - b)) {
    if (!used.has(slot)) return slot;
  }
  return 0;
}

function valueSlotCount(node) {
  return valueWidgetMap(node).size;
}

// ---------------------------------------------------------------- DOM 行
function nextRowWidgetName(node) {
  const st = stateOf(node);
  do {
    st.seq += 1;
  } while (findWidget(node, `dfmt_row_${st.seq}`));
  return `dfmt_row_${st.seq}`;
}

function attachRowWidget(node, row, element) {
  row.domWidget = node.addDOMWidget(nextRowWidgetName(node), "dfmt_row", element, {
    serialize: false,
    hideOnZoom: false,
    margin: DOM_MARGIN, // 关键：抵消前端给 DOM widget 的 10px 默认边距，否则整行下移 10px
    getMinHeight: () => ROW_HEIGHT,
    getMaxHeight: () => ROW_HEIGHT,
    getHeight: () => ROW_HEIGHT,
  });
  // 前端序列化（serialiseWidgetValues）只认 widget.serialize === false，DOMWidgetImpl 不会
  // 把 options.serialize 复制到实例；不显式置 false 时行 widget 会被写进 widgets_values，
  // 重载工作流时占掉位置、把后续原生入参值整体错位。
  if (row.domWidget) row.domWidget.serialize = false;
  return row.domWidget;
}

function makeRowElement(node, row) {
  const root = document.createElement("div");
  root.className = "dfmt-row";

  const tag = document.createElement("span");
  tag.className = "dfmt-tag";
  tag.textContent = "参数名";

  const input = document.createElement("input");
  input.className = "dfmt-name";
  input.type = "text";
  input.maxLength = MAX_NAME;
  input.spellcheck = false;

  const del = document.createElement("button");
  del.className = "dfmt-del";
  del.textContent = "×";
  del.title = "删除该参数（同时清空并断开对应的参数值槽）";

  const note = document.createElement("span");
  note.className = "dfmt-note";

  root.append(tag, input, del, note);
  row.element = root;
  row.inputEl = input;

  input.addEventListener("input", () => {
    row.name = input.value;
    onNameEdited(node, row);
  });
  input.addEventListener("change", () => onNameEdited(node, row));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      onNameEdited(node, row);
      input.blur();
    }
  });
  input.addEventListener("pointerdown", (e) => e.stopPropagation());
  del.addEventListener("pointerdown", (e) => e.stopPropagation());
  del.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    deleteRow(node, row);
  });

  return root;
}

function renderRow(node, row) {
  const input = row.inputEl;
  if (!input) return;
  const isPending = row.slot === 0;
  const del = row.element?.querySelector(".dfmt-del");
  const note = row.element?.querySelector(".dfmt-note");

  if (input.value !== row.name) input.value = row.name;
  input.placeholder = isPending ? "输入参数名…" : "参数名";
  if (del) del.style.display = isPending ? "none" : "";

  const name = trimName(row.name);
  const stale = !isPending && !name;
  const dupe =
    !!name &&
    stateOf(node).rows.some((r) => r !== row && r.slot > 0 && trimName(r.name) === name);
  input.classList.toggle("dfmt-empty", stale);
  input.classList.toggle("dfmt-dupe", dupe);
  input.title = dupe
    ? "参数名重复：写入元数据时靠后的行会覆盖靠前的行"
    : stale
      ? "参数名为空：该行不会写入元数据"
      : "参数名（回车确认；填写后自动生成对应的参数值输入项）";
  if (note) note.textContent = isPending ? "回车新增" : "";
}

function renderRows(node) {
  const st = stateOf(node);
  for (const r of st.rows) renderRow(node, r);
  if (st.pending) {
    renderRow(node, st.pending);
    if (takeFreeSlot(node) === 0) {
      const note = st.pending.element?.querySelector(".dfmt-note");
      if (note) note.textContent = `已达上限（${valueSlotCount(node)} 项）`;
    }
  }
}

/**
 * 固化「待输入行」：占一个最小空闲槽 → 显示对应 value_N → 登记进清单 → 追加新的待输入行。
 * 返回是否成功（槽位用满时返回 false）。
 */
function promoteRow(node, row) {
  const slot = takeFreeSlot(node);
  if (slot <= 0) return false;

  const st = stateOf(node);
  row.slot = slot;
  // 关键：固化后的行必须登记进清单，否则 writeSchema 会漏掉它、takeFreeSlot 也会把它
  // 占用的槽当空闲而重复分配（表现为「只能加一条，再加就没反应」）。
  if (!st.rows.includes(row)) st.rows.push(row);
  if (st.pending === row) st.pending = null;

  setWidgetHidden(valueWidget(node, slot), false);
  createPendingRow(node); // 立刻追加新的空参数名输入项
  reorderRows(node);
  return true;
}

/** 行内容变化：待输入行填了非空名字就固化，然后统一落盘/渲染/重排。 */
function onNameEdited(node, row) {
  try {
    if (row.slot === 0 && trimName(row.name) && !promoteRow(node, row)) {
      renderRows(node); // 槽位用满：给出「已达上限」提示
      return;
    }
    writeSchema(node);
    renderRows(node);
    refreshLayout(node);
  } catch (e) {
    console.error("[Image-Metadata-Tools] 处理参数行失败：", e);
  }
}

function createPendingRow(node) {
  const st = stateOf(node);
  const row = { name: "", slot: 0, element: null, inputEl: null, domWidget: undefined };
  const element = makeRowElement(node, row);
  attachRowWidget(node, row, element);
  st.pending = row;
  return row;
}

/** 断开某个 `value_N` 输入槽上的连线（隐藏/删除该槽之前调用，避免悬挂 link 仍进 API prompt）。 */
function disconnectSlot(node, slot) {
  const inputIdx = node.inputs?.findIndex?.((i) => i?.name === `value_${slot}`) ?? -1;
  if (inputIdx < 0) return;
  try {
    node.disconnectInput?.(inputIdx);
  } catch (e) {
    console.warn("[Image-Metadata-Tools] 断开 value_%d 的连线失败：", slot, e);
  }
}

function deleteRow(node, row) {
  const st = stateOf(node);
  const idx = st.rows.indexOf(row);
  if (idx < 0) return;
  st.rows.splice(idx, 1);

  if (row.slot > 0) {
    disconnectSlot(node, row.slot);
    const w = valueWidget(node, row.slot);
    if (w) {
      w.value = "";
      setWidgetHidden(w, true);
    }
  }
  removeRowDom(node, row);
  reorderRows(node);
  writeSchema(node);
  renderRows(node);
  refreshLayout(node);
}

function removeRowDom(node, row) {
  const w = row.domWidget;
  if (!w) return;
  const list = widgetsOf(node);
  const i = list.indexOf(w);
  if (i >= 0) list.splice(i, 1);
  try {
    w.onRemove?.();
    w.element?.remove?.();
  } catch (e) {
    console.warn("[Image-Metadata-Tools] 移除参数行 DOM 失败：", e);
  }
  row.domWidget = undefined;
  row.element = undefined;
  row.inputEl = undefined;
}

/**
 * 把每个「参数名行」的 DOM widget 挪到它自己的 value_N **之前**。
 *
 * 只做顺序：不新建/不删除任何 widget（配不到 value_N 的行统一补回末尾），
 * 也绝不改动被序列化的原生 widget 之间的相对顺序 —— 位置化还原因此不受影响。
 */
function reorderRows(node) {
  const st = stateOf(node);
  const list = widgetsOf(node);

  const rowsBySlot = new Map();
  for (const r of st.rows) if (r.domWidget && r.slot > 0) rowsBySlot.set(r.slot, r.domWidget);

  const placed = new Set();
  const out = [];
  for (const w of list) {
    const name = w.name ?? "";
    const m = VALUE_RE.exec(name);
    if (m) {
      const rw = rowsBySlot.get(Number(m[1]));
      if (rw) {
        out.push(rw);
        placed.add(rw);
      }
      out.push(w);
      continue;
    }
    if (ROW_WIDGET_RE.test(name)) continue; // 参数名行统一在下面按位插回
    out.push(w);
  }
  // 兜底：待输入行 / 槽位异常而未配到 value_N 的行，按插入顺序补回末尾，确保不丢 widget
  for (const r of st.rows) {
    if (r.domWidget && !placed.has(r.domWidget)) out.push(r.domWidget);
  }
  if (st.pending?.domWidget && !placed.has(st.pending.domWidget)) out.push(st.pending.domWidget);

  list.splice(0, list.length, ...out);
}

// ---------------------------------------------------------------- 布局
/**
 * 触发前端自己的自动布局（`LGraphNode.arrange()`）并请求重绘。
 * 刻意**不**做 `computeSize()` / `setSize()`：节点高度由前端按 DOM/ResizeObserver 自行决定，
 * 这里再算一遍会与前端互相打架（Vue 节点模式下更是明确的反馈环）。
 */
function refreshLayout(node) {
  if (!node.graph) return;
  try {
    node.arrange?.();
  } catch (e) {
    console.warn("[Image-Metadata-Tools] 触发自动布局失败：", e);
  }
  app.canvas?.setDirty(true, true);
}

// ---------------------------------------------------------------- 初始化
function syncFromSchema(node) {
  const st = stateOf(node);
  for (const row of [...st.rows, st.pending].filter(Boolean)) removeRowDom(node, row);
  st.rows = [];
  st.pending = null;

  const sw = findWidget(node, SCHEMA_WIDGET);
  const valueWidgets = valueWidgetMap(node);
  const entries = parseSchema(sw?.value ?? "");
  if (entries === null) {
    // 认不出的载荷：**降级为手动模式**——不隐藏、不回写，用户仍能看见并手改原文。
    // （丢数据比少个编辑器严重得多：这里宁可完全不接管。）
    console.warn("[Image-Metadata-Tools] field_schema 无法识别，动态参数编辑器不接管该节点。");
    setWidgetHidden(sw, false);
    // 手动模式下所有 value_N 都要可见（onNodeCreated 先前可能已隐藏过它们）
    for (const w of valueWidgets.values()) setWidgetHidden(w, false);
    refreshLayout(node);
    return;
  }
  setWidgetHidden(sw, true); // 清单由编辑器维护，不占界面

  const used = new Set();

  for (const entry of entries) {
    let slot = Number(entry.slot);
    if (!(slot > 0) || !valueWidgets.has(slot) || used.has(slot)) {
      // 手写形态（dict / 名值对 / 行文本）或槽号非法 → 重新分配空闲槽，并把字面值迁移进去
      slot = [...valueWidgets.keys()].sort((a, b) => a - b).find((n) => !used.has(n)) ?? 0;
    }
    if (!slot) {
      console.warn("[Image-Metadata-Tools] 参数条目超出槽位上限，已忽略多余的条目。");
      break;
    }
    if (entry.literal != null) {
      const w = valueWidgets.get(slot);
      const text =
        typeof entry.literal === "string" ? entry.literal : JSON.stringify(entry.literal);
      if (w && !w.value) w.value = text ?? "";
    }
    used.add(slot);
    const row = { name: entry.name, slot, element: null, inputEl: null, domWidget: undefined };
    const element = makeRowElement(node, row);
    attachRowWidget(node, row, element);
    st.rows.push(row);
  }
  createPendingRow(node);

  for (const [slot, w] of valueWidgets) {
    const hide = !used.has(slot);
    // 隐藏未使用的槽位前先断线：否则不见的 link 仍会随 API prompt 提交、拉起上游执行
    if (hide) disconnectSlot(node, slot);
    setWidgetHidden(w, hide);
  }
  reorderRows(node);
  writeSchema(node);
  renderRows(node);
  refreshLayout(node);
}

app.registerExtension({
  name: "ComfyUI-Image-Metadata-Tools.DynamicFields",

  beforeRegisterNodeDef(nodeType, nodeData) {
    if (!isTargetNode(nodeData?.name)) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      try {
        injectStyle();
        if (!findWidget(this, SCHEMA_WIDGET)) return r; // 后端未升级：保持原生入参不动
        stateOf(this).rows = [];
        stateOf(this).pending = null;
        syncFromSchema(this);
      } catch (e) {
        // 失败时不要隐藏任何原生入参：至少保留「手工填 field_schema」的降级通路
        console.error("[Image-Metadata-Tools] 动态参数编辑器初始化失败：", e);
      }
      return r;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      try {
        if (findWidget(this, SCHEMA_WIDGET)) syncFromSchema(this);
      } catch (e) {
        console.error("[Image-Metadata-Tools] 动态参数编辑器还原失败：", e);
      }
      return r;
    };
  },
});
