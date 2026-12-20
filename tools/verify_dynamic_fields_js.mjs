// 无头行为测试：动态参数编辑器的前端逻辑（web/dynamic_fields.js）
//
// 为什么要跑这个：编辑器不是"纯展示"，它维护着 field_schema 清单与 value_N 槽位的对应关系。
// 一旦「固化后的行没登记进清单」或「重排时把行 widget 弄丢」，表现就是
//   · 显示顺序错乱（行的 DOM widget 没排在它自己的 value_N 之前）、
//   · 只能加一条、之后再加没反应（槽号被重复分配）。
// 这两类 bug 光靠 `node --check`（语法）和 Python 侧测试（后端）都发现不了，
// 所以这里用最小 DOM + 最小 LGraphNode 桩把模块真跑起来，直接断言可观测结果：
//   node.widgets 的顺序、value_N 的 hidden、field_schema 的值、DOM 行的存亡、
//   以及布局契约（行 widget 的 margin/行高/样式内缩——前端给 DOM widget 的默认 10px 边距
//   会让整行下移、压到下一个 widget 上，真机实测偏差 +10px）。
//
// 运行：node tools/verify_dynamic_fields_js.mjs [被测试的 js 路径]
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const PKG_DIR = join(HERE, "..");
const TARGET = process.argv[2]
  ? resolve(process.argv[2])
  : join(PKG_DIR, "web", "dynamic_fields.js");
const SRC = readFileSync(TARGET, "utf8");
console.log(`被测文件：${TARGET}`);

let failures = 0;
let passed = 0;
function check(name, cond, detail = "") {
  if (cond) {
    passed += 1;
    console.log(`[PASS] ${name}`);
  } else {
    failures += 1;
    console.log(`[FAIL] ${name}${detail ? "  → " + detail : ""}`);
  }
}

// ------------------------------------------------------------------ 最小 DOM
class FakeClassList {
  constructor(el) { this.el = el; }
  _tokens() { return String(this.el.className || "").split(/\s+/).filter(Boolean); }
  toggle(name, force) {
    const t = this._tokens();
    const has = t.includes(name);
    const want = force === undefined ? !has : !!force;
    if (want && !has) this.el.className = [...t, name].join(" ");
    if (!want && has) this.el.className = t.filter((x) => x !== name).join(" ");
    return want;
  }
  contains(name) { return this._tokens().includes(name); }
  add(name) { this.toggle(name, true); }
  remove(name) { this.toggle(name, false); }
}

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.className = "";
    this.id = "";
    this.textContent = "";
    this.value = "";
    this.placeholder = "";
    this.title = "";
    this.type = "";
    this.maxLength = 0;
    this.spellcheck = true;
    this.style = {};
    this.children = [];
    this.parentNode = null;
    this.classList = new FakeClassList(this);
    this._listeners = new Map();
  }
  append(...nodes) {
    for (const n of nodes) { n.parentNode = this; this.children.push(n); }
  }
  appendChild(node) { this.append(node); return node; }
  _walk(out = []) {
    for (const c of this.children) { out.push(c); c._walk(out); }
    return out;
  }
  querySelector(sel) {
    const want = sel.startsWith(".") ? sel.slice(1) : null;
    if (!want) return null;
    return this._walk().find((el) => el.classList.contains(want)) ?? null;
  }
  remove() {
    if (!this.parentNode) return;
    const arr = this.parentNode.children;
    const i = arr.indexOf(this);
    if (i >= 0) arr.splice(i, 1);
    this.parentNode = null;
  }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  dispatch(type, event = {}) {
    const ev = { preventDefault() {}, stopPropagation() {}, ...event };
    for (const fn of this._listeners.get(type) ?? []) fn(ev);
  }
  blur() {}
}

const fakeDocument = {
  head: new FakeElement("head"),
  body: new FakeElement("body"),
  createElement: (tag) => new FakeElement(tag),
  getElementById(id) {
    return this.head._walk().find((el) => el.id === id) ?? null;
  },
};

// ------------------------------------------------------------------ 载入模块
let captured = null;
const fakeApp = {
  registerExtension: (ext) => { captured = ext; },
  canvas: { setDirty() {} },
};

const body = SRC.replace(/^\s*import\s+.*$/m, ""); // 去掉 `import { app } from "..."`，改由参数注入
const loadModule = new Function(
  "app", "document", "globalThis",
  `${body}\n;return { normalizeNodeName: typeof normalizeNodeName === "function" ? normalizeNodeName : null };`
);

// globalThis.LiteGraph 影响行高计算，给一个真实值
const fakeGlobal = { LiteGraph: { NODE_WIDGET_HEIGHT: 20 } };
loadModule(fakeApp, fakeDocument, fakeGlobal);
check("模块加载后注册了扩展", !!captured && captured.name === "ComfyUI-Image-Metadata-Tools.DynamicFields");

// ------------------------------------------------------------------ 最小节点
const NATIVE_WIDGETS = [
  "image_save_path", "latent_save_path", "common_prefix", "format",
  "quality", "prompt", "metadata", "field_schema",
  ...Array.from({ length: 12 }, (_, i) => `value_${i + 1}`),
  "suffix", "negative_prompt",
];

function makeNode() {
  const node = {
    widgets: [],
    inputs: [],
    graph: {},
    size: [320, 200],
    arrangeCalls: 0,
    addDOMWidget(name, type, element, options) {
      const w = {
        name, type, element, options: { ...(options ?? {}) },
        value: "", hidden: false, y: 0, computedHeight: 0, onRemove() {},
      };
      this.widgets.push(w);
      return w;
    },
    arrange() { this.arrangeCalls += 1; },
    disconnectInput() {},
    // 下面几个只在「手动算尺寸」的旧实现里会用到；一旦被调用就说明违反了自动布局约定
    computeSize() { this.computedSizeCalls = (this.computedSizeCalls ?? 0) + 1; return [320, 400]; },
    setSize() { this.setSizeCalls = (this.setSizeCalls ?? 0) + 1; },
  };
  for (const name of NATIVE_WIDGETS) {
    node.widgets.push({ name, value: "", hidden: false, options: {}, callback: null });
  }
  return node;
}

const nodeType = function NodeType() {};
captured.beforeRegisterNodeDef(nodeType, { name: "SaveImageAndLatent" });

function newNode() {
  const n = Object.create(nodeType.prototype);
  Object.assign(n, makeNode());
  n.onNodeCreated();
  return n;
}

const names = (n) => n.widgets.map((w) => w.name).join(",");
/** 真正参与自动布局的顺序：隐藏的 widget 不占行。 */
const visibleNames = (n) => n.widgets.filter((w) => !w.hidden).map((w) => w.name).join(",");
const W = (n, name) => n.widgets.find((w) => w.name === name);
const rows = (n) => n.widgets.filter((w) => /^dfmt_row_\d+$/.test(w.name));
const schema = (n) => W(n, "field_schema").value;
const parse = (n) => JSON.parse(schema(n));
const pendingRow = (n) => rows(n)[rows(n).length - 1];
const rowInputs = (n) => rows(n).map((w) => w.element.querySelector(".dfmt-name"));
const nativeOrder = (n) => n.widgets.filter((w) => !/^dfmt_row_\d+$/.test(w.name)).map((w) => w.name).join(",");

function addParam(n, name) {
  const w = pendingRow(n);
  const input = w.element.querySelector(".dfmt-name");
  input.value = name;
  input.dispatch("input");
  return w;
}
function delRow(n, idx) {
  const w = rows(n)[idx];
  w.element.querySelector(".dfmt-del").dispatch("click");
}

// ================================================================== A. 初始化
console.log("\n== A. 初始化 ==");
{
  const n = newNode();
  check("A1 初始化后 12 个 value 槽全部隐藏",
    Array.from({ length: 12 }, (_, i) => W(n, `value_${i + 1}`).hidden).every(Boolean));
  check("A2 field_schema 隐藏且为空清单", W(n, "field_schema").hidden && schema(n) === "[]");
  check("A3 初始化后有且仅有 1 个待输入行", rows(n).length === 1 && rows(n)[0].name.startsWith("dfmt_row_"));
  check("A4 待输入行的删除按钮被隐藏",
    pendingRow(n).element.querySelector(".dfmt-del").style.display === "none");
  check("A5 待输入行排在所有 widget 末尾",
    n.widgets[n.widgets.length - 1] === pendingRow(n));
  check("A6 不调用手动尺寸计算（computeSize / setSize）",
    (n.computedSizeCalls ?? 0) === 0 && (n.setSizeCalls ?? 0) === 0);
}

// ================================================================== B. 加第一条
console.log("\n== B. 添加第一条 ==");
{
  const n = newNode();
  addParam(n, "负向提示词");
  check("B1 value_1 显示、value_2..12 仍隐藏",
    W(n, "value_1").hidden === false && Array.from({ length: 11 }, (_, i) => W(n, `value_${i + 2}`).hidden).every(Boolean));
  check("B2 field_schema 写入 1 条且 slot=1",
    schema(n) === '[{"name":"负向提示词","slot":1}]', schema(n));
  check("B3 参数名行紧贴在自己的 value_1 之前",
    names(n).includes("dfmt_row_1,value_1,") || n.widgets.indexOf(rows(n)[0]) + 1 === n.widgets.indexOf(W(n, "value_1")),
    names(n));
  check("B4 自动追加了新的待输入行", rows(n).length === 2);
  check("B5 旧行留下、行数 = 已用 + 待输入", rows(n).map((w) => w.name).length === 2);
}

// ================================================================== C. 加第二条（本次回归核心）
console.log("\n== C. 继续添加（回归：只能加一条）==");
{
  const n = newNode();
  addParam(n, "负向提示词");
  addParam(n, "模型");
  check("C1 第二条用 slot=2（不复用 1）",
    schema(n) === '[{"name":"负向提示词","slot":1},{"name":"模型","slot":2}]', schema(n));
  check("C2 value_2 显示", W(n, "value_2").hidden === false);
  check("C3 可见顺序 = 行1, value_1, 行2, value_2, suffix, 行3(待输入)",
    visibleNames(n).endsWith("dfmt_row_1,value_1,dfmt_row_2,value_2,suffix,negative_prompt,dfmt_row_3"), visibleNames(n));
  check("C4 每个行 widget 都还在（未被重排丢弃）", rows(n).length === 3);

  addParam(n, "画质");
  check("C5 第三条用 slot=3 且可见顺序继续正确",
    parse(n).length === 3 && visibleNames(n).endsWith(
      "dfmt_row_1,value_1,dfmt_row_2,value_2,dfmt_row_3,value_3,suffix,negative_prompt,dfmt_row_4"), visibleNames(n));
}

// ================================================================== D. 上限
console.log("\n== D. 槽位上限 ==");
{
  const n = newNode();
  for (let i = 1; i <= 12; i += 1) addParam(n, `p${i}`);
  check("D1 12 条全部写入清单", parse(n).length === 12, schema(n));
  check("D2 12 个 value 槽全部显示",
    Array.from({ length: 12 }, (_, i) => W(n, `value_${i + 1}`).hidden === false).every(Boolean));
  check("D3 待输入行提示「已达上限」",
    (pendingRow(n).element.querySelector(".dfmt-note").textContent || "").includes("已达上限"),
    pendingRow(n).element.querySelector(".dfmt-note").textContent);
  const before = schema(n);
  addParam(n, "p13");
  check("D4 第 13 条被拒绝：清单不变、无新增可见槽",
    schema(n) === before && n.widgets.filter((w) => w.hidden === false && /^value_/.test(w.name)).length === 12);
}

// ================================================================== E. 删除与槽位回收
console.log("\n== E. 删除与槽位回收 ==");
{
  const n = newNode();
  addParam(n, "a");
  addParam(n, "b");
  delRow(n, 0);
  check("E1 删行后 value_1 隐藏且清空",
    W(n, "value_1").hidden === true && W(n, "value_1").value === "");
  check("E2 清单只剩 b(slot=2)", schema(n) === '[{"name":"b","slot":2}]', schema(n));
  check("E3 被删行的 DOM widget 已从 widgets 移除",
    !n.widgets.some((w) => w.name === "dfmt_row_1"), names(n));
  check("E4 剩下的行仍紧贴自己的 value_2",
    n.widgets.indexOf(rows(n)[0]) + 1 === n.widgets.indexOf(W(n, "value_2")), names(n));
  addParam(n, "c");
  check("E5 槽号 1 被回收重用",
    schema(n) === '[{"name":"b","slot":2},{"name":"c","slot":1}]', schema(n));
}

// ================================================================== F. 体积/顺序不变式
console.log("\n== F. 不变式（反复增删 + 位置化序列化保护）==");
{
  const n = newNode();
  const nativeBefore = nativeOrder(n);
  const rowCount = () => rows(n).length;
  for (let round = 0; round < 20; round += 1) {
    addParam(n, `x${round}`);
    if (round % 3 === 2) delRow(n, 0);
  }
  check("F1 反复增删后原生 widget 的相对顺序完全不变",
    nativeOrder(n) === nativeBefore, nativeOrder(n).slice(0, 80));
  check("F2 widgets 数量 = 原生 + 行",
    n.widgets.length === NATIVE_WIDGETS.length + rowCount(), `${n.widgets.length}`);
  check("F3 行数与清单一致 + 1 个待输入行",
    rowCount() === parse(n).length + 1, `rows=${rowCount()} schema=${parse(n).length}`);
  check("F4 每个行 widget 都在它自己的 value_N 之前",
    rows(n).every((w) => {
      const input = w.element.querySelector(".dfmt-name");
      const slot = (() => {
        const i = n.widgets.indexOf(w);
        for (let k = i + 1; k < n.widgets.length; k += 1) {
          const m = /^value_(\d+)$/.exec(n.widgets[k].name);
          if (m) return Number(m[1]);
          if (/^dfmt_row_/.test(n.widgets[k].name)) return 0;
        }
        return 0;
      })();
      return slot > 0 || input.placeholder === "输入参数名…"; // 待输入行允许没有 value_N
    }), names(n));
}

// ================================================================== G. 命名/清空
console.log("\n== G. 参数名规则 ==");
{
  const n = newNode();
  addParam(n, "  ");
  check("G1 纯空白名不写入清单也不占槽",
    schema(n) === "[]" && W(n, "value_1").hidden === true, schema(n));
  const w = addParam(n, "x");
  check("G2 名字里的空白被去掉后再写清单", schema(n) === '[{"name":"x","slot":1}]', schema(n));
  const input = w.element.querySelector(".dfmt-name");
  input.value = "";
  input.dispatch("input");
  check("G3 清空名字后从清单移除、但不丢行也不回收槽",
    schema(n) === "[]" && rows(n).length === 2 && W(n, "value_1").hidden === false, schema(n));
  check("G4 空名行标红提示",
    w.element.querySelector(".dfmt-name").classList.contains("dfmt-empty"));
}

// ================================================================== H. 布局契约
// 前端把 DOM widget 定位在 `node.pos + margin + widget.y`、尺寸取 `computedHeight - 2*margin`，
// 而 DOM widget 的默认 margin 是 10（DOMWidgetImpl.DEFAULT_MARGIN）——不显式归零，
// 整行会被下移 10px、装饰盒只剩 (行高 - 20)，内容溢出压到下一行（表现为「参数名」压在「参数值」上）。
console.log("\n== H. 布局契约（DOM 行必须正好占满自己的槽位）==");
{
  const n = newNode();
  addParam(n, "a");
  addParam(n, "b");
  const allRows = rows(n);
  check("H1 每个行 widget 都显式把 DOM 边距设为 0（抵消前端默认的 10px）",
    allRows.length === 3 && allRows.every((w) => w.options.margin === 0),
    allRows.map((w) => String(w.options.margin)).join(","));
  check("H2 行高 = 原生行高（NODE_WIDGET_HEIGHT + 4 = 24），与槽位等高",
    allRows.every((w) => w.options.getMinHeight() === 24 && w.options.getMaxHeight() === 24 &&
      w.options.getHeight() === 24),
    allRows.map((w) => `${w.options.getMinHeight()}/${w.options.getMaxHeight()}`).join(","));
  check("H3 行不参与序列化、且缩放时不隐藏",
    allRows.every((w) => w.options.serialize === false && w.options.hideOnZoom === false),
    allRows.map((w) => `${w.options.serialize}/${w.options.hideOnZoom}`).join(","));
  const styleEl = fakeDocument.getElementById("comfyui-image-metadata-tools-dfmt-style");
  const css = styleEl?.textContent ?? "";
  check("H4 行样式：高度 = 24px、水平内缩 16px（= 原「DOM 边距 10 + 内边距 6」，只向上挪不左右挪）",
    css.includes("height: 24px") && css.includes("padding: 0 16px"), css.slice(0, 120));
}

// ================================================================== X. 手写 field_schema
// 后端（core.dynamic.parse_dynamic_schema）支持「本编辑器清单 / {"名":"值"} / [["名","值"]] /
// 每行 `名=值`」四种载荷。编辑器若把认不出的形态当空清单处理、又无条件回写 `[]`，
// 用户手写的内容就会被静默清空（而 field_schema 是被隐藏的，看不见）。这一节锁死两种行为：
//   · 行文本形态要**就地接管**成行（不丢值）；
//   · 真认不出的载荷要**保持原样**（不隐藏、不回写）。
console.log("\n== X. 手写 field_schema 不得被清空 ==");
function newNodeWithSchema(text) {
  const n = Object.create(nodeType.prototype);
  Object.assign(n, makeNode());
  W(n, "field_schema").value = text;
  n.onNodeCreated();
  return n;
}
const nameInputs = (n) => rowInputs(n).map((el) => el.value);
{
  const n = newNodeWithSchema("model=SDXL\nseed=42");
  check("X1 行文本被就地接管成两行参数名",
    nameInputs(n).slice(0, 2).join(",") === "model,seed", nameInputs(n).join(","));
  check("X2 行文本的字面值迁进自己的 value 槽",
    W(n, "value_1").value === "SDXL" && W(n, "value_2").value === "42",
    `${W(n, "value_1").value}/${W(n, "value_2").value}`);
  check("X3 规范化成清单后值不丢（后端两种形态等价）",
    schema(n) === '[{"name":"model","slot":1},{"name":"seed","slot":2}]', schema(n));
  check("X4 行文本接管后 field_schema 才隐藏", W(n, "field_schema").hidden === true);
}
{
  const n = newNodeWithSchema("# 这不是参数行\n随便写点什么");
  check("X5 认不出的载荷原样保留（不被回写成 []）",
    schema(n) === "# 这不是参数行\n随便写点什么", JSON.stringify(schema(n)));
  check("X6 认不出时 field_schema 保持可见（用户仍能手改）",
    W(n, "field_schema").hidden === false);
  check("X7 认不出时不接管界面（无行 widget，原生槽位不受影响）",
    rows(n).length === 0 && W(n, "value_1").hidden === false,
    `rows=${rows(n).length} value_1.hidden=${W(n, "value_1").hidden}`);
}
{
  const n = newNodeWithSchema("[1,2,3]");
  check("X8 JSON 合法但无可用条目 → 同样不回写", schema(n) === "[1,2,3]", schema(n));
}
{
  const n = newNodeWithSchema('{"模型":"SDXL"}');
  check("X9 dict 形态仍被接管（回归）",
    schema(n) === '[{"name":"模型","slot":1}]' && W(n, "value_1").value === "SDXL",
    `${schema(n)} / ${W(n, "value_1").value}`);
}

// ================================================================== 结果
console.log(`\n合计 ${passed + failures} 项断言：PASS ${passed} / FAIL ${failures}`);
if (failures) {
  console.log("\nFAILED");
  process.exit(1);
}
console.log("\nALL OK");
