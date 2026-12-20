// 无头行为测试：多路懒开关的前端插槽同步（web/lazy_switch.js）
//
// 为什么要跑这个：插槽增删是「按 groups 改数组」的机械操作，但有几个一旦写错就很难在
// 画布上发现、却直接毁数据的点：
//   · 增删顺序：必须只从尾部裁 / 只在尾部补，否则插槽序号变了 → 下游连到错的输出口；
//   · 命名公式：补回来的插槽必须仍叫 input_<组>_<路>，否则 API prompt 的键对不上后端；
//   · 裁之前要先断线：直接 splice 会在源节点留下悬空 link；
//   · 节点宽度不能被 computeSize 缩回去（用户手动拉宽的布局要保住）。
// 这些靠 `node --check`（只看语法）和 Python 侧测试都发现不了，所以用最小 LGraphNode 桩
// 把模块真跑起来断言可观测结果。
//
// 运行：node tools/verify_lazy_switch_js.mjs [被测试的 js 路径]
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const PKG_DIR = join(HERE, "..");
const TARGET = process.argv[2]
  ? resolve(process.argv[2])
  : join(PKG_DIR, "web", "lazy_switch.js");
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

const MAX_GROUPS = 8;
const DEFAULT_GROUPS = 2;
const INPUT_NAMES = Array.from(
  { length: MAX_GROUPS * 2 },
  (_, i) => `input_${Math.floor(i / 2) + 1}_${(i % 2) + 1}`,
);
const OUTPUT_NAMES = Array.from({ length: MAX_GROUPS }, (_, i) => `output_${i + 1}`);

// ------------------------------------------------------------------ 载入模块
let captured = null;
const fakeApp = { registerExtension: (ext) => { captured = ext; } };

const body = SRC.replace(/^\s*import\s+.*$/m, ""); // 去掉 `import { app } from "..."`，改由参数注入
const pendingFrames = [];
const fakeRaf = (fn) => { pendingFrames.push(fn); return pendingFrames.length; };
const loadModule = new Function("app", "requestAnimationFrame", "console", body);
loadModule(fakeApp, fakeRaf, console);

check("模块加载后注册了扩展",
  !!captured && captured.name === "ComfyUI-Image-Metadata-Tools.lazy_switch");

// ------------------------------------------------------------------ 最小节点
function makeNode({ groups = DEFAULT_GROUPS, inputs = MAX_GROUPS * 2, outputs = MAX_GROUPS } = {}) {
  const node = {
    widgets: [{ name: "groups", value: groups, callback: null }],
    inputs: [],
    outputs: [],
    size: [320, 160],
    graph: { removed: [], removeLink(id) { this.removed.push(id); } },
    computeSizeCalls: 0,
    setSizeCalls: 0,
    addInput(name, type) {
      const input = { name, type, label: name, link: null };
      this.inputs.push(input);
      return input;
    },
    removeInput(index) { this.inputs.splice(index, 1); },
    addOutput(name, type) {
      const output = { name, type, label: name, links: [] };
      this.outputs.push(output);
      return output;
    },
    removeOutput(index) { this.outputs.splice(index, 1); },
    computeSize() {
      this.computeSizeCalls += 1;
      return [320, 60 + (this.inputs.length + this.outputs.length) * 20];
    },
    setSize(size) { this.setSizeCalls += 1; this.size = size; },
    setDirtyCanvas() {},
  };
  // 模拟 INPUT_TYPES 已经声明满：创建时插槽是「满的」
  for (const name of INPUT_NAMES.slice(0, inputs)) node.addInput(name, "*");
  for (const name of OUTPUT_NAMES.slice(0, outputs)) node.addOutput(name, "*");
  return node;
}

const nodeType = function NodeType() {};
captured.beforeRegisterNodeDef(nodeType, { name: "LazySwitchMulti" });

function newNode(options) {
  const node = Object.create(nodeType.prototype);
  Object.assign(node, makeNode(options));
  node.onNodeCreated();
  return node;
}

const inputNames = (n) => n.inputs.map((i) => i.name).join(",");
const outputNames = (n) => n.outputs.map((o) => o.name).join(",");

// ------------------------------------------------------------------ 1. 创建即收敛
console.log("\n== 1. 新建节点按默认组数收敛 ==");

let node = newNode();
check(`新建节点输入收敛到 ${DEFAULT_GROUPS * 2} 个`, node.inputs.length === DEFAULT_GROUPS * 2,
  inputNames(node));
check("新建节点输出收敛到 2 个", node.outputs.length === DEFAULT_GROUPS,
  outputNames(node));
check("输入名字仍为 input_<组>_<路>（顺序不变）",
  inputNames(node) === "input_1_1,input_1_2,input_2_1,input_2_2", inputNames(node));
check("输出名字仍为 output_<组>", outputNames(node) === "output_1,output_2", outputNames(node));
check("收敛后触发了尺寸重算", node.computeSizeCalls > 0 && node.setSizeCalls > 0);
check("节点宽度未被 computeSize 改小（保留用户拉宽的布局）",
  node.size[0] >= 320, String(node.size[0]));

// rAF 兜底不能把结果改坏
for (const fn of pendingFrames.splice(0)) fn();
check("requestAnimationFrame 兜底再同步一次仍是 4 个输入", node.inputs.length === 4,
  inputNames(node));

// ------------------------------------------------------------------ 2. 增大组数
console.log("\n== 2. 增大组数 ==");

node.widgets[0].value = 4;
node.widgets[0].callback?.(4, null, node);
check("组数改 4 → 输入 8 个", node.inputs.length === 8, inputNames(node));
check("组数改 4 → 输出 4 个", node.outputs.length === 4, outputNames(node));
check("新增插槽名字按 index 正确续接",
  inputNames(node) === INPUT_NAMES.slice(0, 8).join(","), inputNames(node));
check("输出名字连续", outputNames(node) === "output_1,output_2,output_3,output_4", outputNames(node));

// ------------------------------------------------------------------ 3. 缩小组数要先断线
console.log("\n== 3. 缩小组数（必须先断线再裁）==");

node.inputs[5].link = 501; // input_4_1
node.inputs[6].link = 502; // input_4_2
node.outputs[3].links.push(503); // output_4
node.widgets[0].value = 2;
node.widgets[0].callback?.(2, null, node);
check("组数改回 2 → 输入 4 个", node.inputs.length === 4, inputNames(node));
check("组数改回 2 → 输出 2 个", node.outputs.length === 2, outputNames(node));
check("被裁掉的插槽连线已断开（输入 501/502、输出 503 都调用了 removeLink）",
  [501, 502, 503].every((id) => node.graph.removed.includes(id)), JSON.stringify(node.graph.removed));
check("裁剪只动尾部，前 4 个输入名字不变",
  inputNames(node) === "input_1_1,input_1_2,input_2_1,input_2_2", inputNames(node));

// ------------------------------------------------------------------ 4. 边界与钳制
console.log("\n== 4. 组数钳制 ==");

node.widgets[0].value = 0;
node.widgets[0].callback?.(0, null, node);
check("组数 0 被钳到 1（2 输入 / 1 输出）",
  node.inputs.length === 2 && node.outputs.length === 1,
  `${inputNames(node)} | ${outputNames(node)}`);

node.widgets[0].value = 99;
node.widgets[0].callback?.(99, null, node);
check(`组数 99 被钳到 ${MAX_GROUPS}（${MAX_GROUPS * 2} 输入 / ${MAX_GROUPS} 输出）`,
  node.inputs.length === MAX_GROUPS * 2 && node.outputs.length === MAX_GROUPS,
  `${node.inputs.length}|${node.outputs.length}`);
check("钳到上限后名字仍完全一致（与后端 INPUT_TYPES 同名同序）",
  inputNames(node) === INPUT_NAMES.join(",") && outputNames(node) === OUTPUT_NAMES.join(","),
  inputNames(node));

node.widgets[0].value = "abc";
node.widgets[0].callback?.("abc", null, node);
check("非法值回退默认组数", node.inputs.length === DEFAULT_GROUPS * 2, inputNames(node));

// ------------------------------------------------------------------ 5. 载入工作流
console.log("\n== 5. 载入工作流（onConfigure）==");

node = Object.create(nodeType.prototype);
Object.assign(node, makeNode({ groups: 3, inputs: 6, outputs: 3 }));
node.onConfigure();
check("存档 groups=3 / 6 输入 → 载入后保持 6 输入 3 输出",
  node.inputs.length === 6 && node.outputs.length === 3,
  `${node.inputs.length}|${node.outputs.length}`);

node = Object.create(nodeType.prototype);
Object.assign(node, makeNode({ groups: 3, inputs: MAX_GROUPS * 2, outputs: MAX_GROUPS }));
node.onConfigure();
check("存档插槽比 groups 多（旧版本残留）→ 载入后按 groups 裁齐",
  node.inputs.length === 6 && node.outputs.length === 3,
  `${node.inputs.length}|${node.outputs.length}`);

// ------------------------------------------------------------------ 6. 别名与范围
console.log("\n== 6. @tools 别名与不误伤其他节点 ==");

let aliasCaptured = null;
fakeApp.registerExtension = (ext) => { aliasCaptured = ext; };
const aliasType = function AliasType() {};
captured.beforeRegisterNodeDef(aliasType, { name: "LazySwitchMulti@tools" });
check("`LazySwitchMulti@tools` 别名也会接管插槽",
  typeof aliasType.prototype.onNodeCreated === "function");

const otherType = function OtherType() {};
captured.beforeRegisterNodeDef(otherType, { name: "SaveImageAndLatent" });
check("其它节点不被改写（onNodeCreated 未被挂上）",
  otherType.prototype.onNodeCreated === undefined);

const baseType = function BaseType() {};
baseType.prototype.onNodeCreated = function () { this.__base = true; };
captured.beforeRegisterNodeDef(baseType, { name: "LazySwitchMulti" });
const chained = Object.create(baseType.prototype);
Object.assign(chained, makeNode());
chained.onNodeCreated();
check("已存在的 onNodeCreated 被正确串联调用", chained.__base === true);
check("串联后插槽仍然收敛", chained.inputs.length === DEFAULT_GROUPS * 2, inputNames(chained));

// ------------------------------------------------------------------ 收尾
console.log(`\n${passed} 项通过，${failures} 项失败`);
if (failures) process.exit(1);
