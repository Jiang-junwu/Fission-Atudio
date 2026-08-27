// test_workbench_blocker_view_behavior.mjs
// 前端视图测试：证明 editing_workbench 节点卡片与剪辑工作台全屏编辑器都会调用实时
// blocker 计算函数并渲染具体中文 blocker 文案；无 blocker 时不占位。
// 加载 frontend/src 全部 JS（按构建顺序拼接）到 node:vm，配合可记录文本的 DOM mock，
// 调用 Canvas.view.render() 与 Canvas.actions.openWorkbenchEditor()，遍历渲染树断言文案。
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC_DIR = join(__dirname, "frontend", "src");

let passed = 0, failed = 0;
function assert(cond, msg) {
  if (cond) { passed++; }
  else { failed++; console.error("  FAIL: " + msg); throw new Error(msg); }
}
function assertEq(a, b, msg) { assert(a === b, `${msg}: expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`); }

const BUILD_ORDER = [
  "canvas.const.js", "canvas.api.js", "canvas.store.js", "canvas.actions.js",
  "canvas.automation.js", "canvas.view.js", "canvas.interact.js", "canvas.panel.js", "canvas.main.js",
];

// ---- DOM mock that records text + hierarchy ----
function makeText(text) { return { nodeType: 3, textContent: String(text), children: [], childNodes: [], _parent: null }; }
function makeEl(tag) {
  const el = {
    tagName: (tag || "").toUpperCase(), className: "", classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    style: {}, dataset: {}, children: [], childNodes: [], textContent: "", innerHTML: "", value: "", _parent: null,
    appendChild(c) { if (c == null) return c; this.children.push(c); this.childNodes.push(c); if (typeof c === "object" && c) c._parent = this; return c; },
    removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
    setAttribute(k, v) { this["_a_" + k] = String(v); if (k === "class") this.className = String(v); },
    removeAttribute() {}, addEventListener() {}, removeEventListener() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
    replaceWith(n) { if (this._parent) { const i = this._parent.children.indexOf(this); if (i >= 0) { this._parent.children[i] = n; const j = this._parent.childNodes.indexOf(this); if (j >= 0) this._parent.childNodes[j] = n; n._parent = this._parent; } } },
    remove() { if (this._parent) { const i = this._parent.children.indexOf(this); if (i >= 0) this._parent.children.splice(i, 1); } },
    getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 50 }; },
    cloneNode() { return makeEl(this.tagName); }, insertBefore(n) { this.children.push(n); this.childNodes.push(n); n._parent = this; return n; },
    contains() { return false; }, focus() {},
  };
  return el;
}

function walkText(node, out) {
  if (node == null) return;
  if (typeof node === "string") { out.push(node); return; }
  if (node.nodeType === 3) { out.push(node.textContent || ""); return; }
  if (node.childNodes && node.childNodes.length) { node.childNodes.forEach(c => walkText(c, out)); return; }
  if (node.textContent) { out.push(node.textContent); return; }
  if (node.innerHTML) { out.push(String(node.innerHTML).replace(/<[^>]+>/g, "")); return; }
}
function collectText(root) { const out = []; walkText(root, out); return out.join("\n"); }

// ---- Load the full frontend bundle into a fresh vm with the DOM mock ----
function loadBundle() {
  let bundle = "(function(){\n";
  for (const name of BUILD_ORDER) {
    let src = readFileSync(join(SRC_DIR, name), "utf8");
    src = src.replace(/const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g, "var Canvas = window.Canvas = window.Canvas || {};");
    bundle += "\n/* ====== " + name + " ====== */\n" + src + "\n";
  }
  bundle += "})();\n";

  const document = {
    createElement: (t) => makeEl(t),
    createElementNS: (ns, t) => makeEl(t),
    createTextNode: (t) => makeText(t),
    addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
    body: makeEl("body"),
  };
  const sandbox = {};
  sandbox.window = sandbox;
  sandbox.self = sandbox;
  sandbox.addEventListener = () => {};
  sandbox.removeEventListener = () => {};
  sandbox.document = document;
  sandbox.console = console;
  sandbox.setTimeout = (fn, ms) => setTimeout(fn, 0);
  sandbox.clearTimeout = clearTimeout;
  sandbox.setInterval = () => 0;
  sandbox.clearInterval = () => {};
  sandbox.Promise = Promise;
  sandbox.JSON = JSON; sandbox.Math = Math; sandbox.Date = Date; sandbox.Object = Object; sandbox.Array = Array;
  sandbox.Set = Set; sandbox.Map = Map; sandbox.RegExp = RegExp; sandbox.Error = Error;
  sandbox.isNaN = isNaN; sandbox.isFinite = isFinite; sandbox.parseInt = parseInt; sandbox.parseFloat = parseFloat;
  sandbox.undefined = undefined;
  sandbox.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
  sandbox.navigator = { clipboard: { writeText() {} } };
  sandbox.fetch = () => Promise.resolve({ ok: false, json() { return Promise.resolve({ status: "error" }); } });
  try { sandbox.URL = { createObjectURL: () => "blob:test", revokeObjectURL() {} }; } catch (e) {}
  vm.createContext(sandbox);
  vm.runInContext(bundle, sandbox);
  const Canvas = sandbox.Canvas;
  // Wire DOM container elements the view expects.
  Canvas.dom.root = makeEl("div");
  Canvas.dom.world = makeEl("div");
  Canvas.dom.stage = makeEl("div");
  Canvas.dom.edges = makeEl("svg");
  Canvas.dom.minimap = makeEl("div");
  // Avoid panel rendering side-effects during isolated render checks.
  if (Canvas.panel) { Canvas.panel.render = () => {}; Canvas.panel.build = () => {}; }
  return Canvas;
}

const VBLOCKER_MSGS = [
  "缺少分镜连接或分镜为空，请连接拆解节点并执行拆解",
  "缺少受控原视频，请连接已上传的视频源",
  "计划包含替换镜头但缺少产品图，请连接产品图到工作台",
];
const FORBIDDEN_TERMS = ["token", "input_blockers", "OpenCV", "Provider"];

function planWithGenReplace() {
  return {
    plan_id: "plan_view_001",
    variants: [{ variant_id: 1, timeline: [
      { shot_id: 1, operation: "replace_material", needs_confirmation: false,
        start_time: 0, end_time: 5, duration_seconds: 5,
        required_reference_states: ["raw"],
        objective_observation: { product: { present: true } },
        material_analysis: { is_material_shot: true },
        target_material: "bracelet", target_state_label: "raw",
        visual_summary: "hand showing bracelet", audio_policy: "keep_original" },
      { shot_id: 2, operation: "keep", needs_confirmation: false,
        start_time: 5, end_time: 10, duration_seconds: 5,
        objective_observation: { product: { present: false } }, audio_policy: "keep_original" },
    ] }],
    material_profile: {}, count: 1, strategy: "replace",
  };
}

function makeWorkbenchGraph(Canvas, plan, withInputs) {
  const strat = Canvas.store.addNode("strategy", 100, 100, { plan });
  const analyze = Canvas.store.addNode("analyze", 50, 50, {
    storyboard: [
      { shot_id: 1, visual_summary: "hand showing bracelet", start_time: 0, end_time: 5 },
      { shot_id: 2, visual_summary: "product display", start_time: 5, end_time: 10 },
    ],
  });
  const video = Canvas.store.addNode("video_source", 0, 0, { videoPath: "/asset:" + "b".repeat(32) });
  Canvas.store.addEdge(video.id, "video", analyze.id, "video");
  Canvas.store.addEdge(analyze.id, "storyboard", strat.id, "storyboard");
  const wb = Canvas.store.addNode("editing_workbench", 200, 100, {
    title: "剪辑工作台", plan_id: "", generationShots: [], generationSettings: {},
    audioMode: "reuse_original", subtitleMode: "preserve_original", edl: Canvas.actions.createDefaultEdl(),
  });
  Canvas.store.addEdge(strat.id, "plan", wb.id, "plan");
  if (withInputs) {
    Canvas.store.addEdge(analyze.id, "storyboard", wb.id, "storyboard");
    Canvas.store.addEdge(video.id, "video", wb.id, "video");
    const img = Canvas.store.addNode("image_ref", 0, 200, {
      imagePath: "/asset:" + "c".repeat(32), assetId: "c".repeat(32),
      url: "https://cdn.example.com/product.jpg", name: "product image",
    });
    Canvas.store.addEdge(img.id, "image", wb.id, "image");
  }
  Canvas.actions.createOrSyncWorkbenchFromPlan(strat, wb);
  return Canvas.store.state.nodes.find(n => n.id === wb.id);
}

// ============================================================
// Test 1: node card renders specific blocker messages when inputs missing
// ============================================================
function test_1_node_card_blocker_messages() {
  console.log("=== test_1_node_card_blocker_messages ===");
  const Canvas = loadBundle();
  const wb = makeWorkbenchGraph(Canvas, planWithGenReplace(), false);
  assertEq(Canvas.actions.getWorkbenchInputBlockers(wb).length, 3, "3 live blockers when inputs missing");
  Canvas.view.render();
  const text = collectText(Canvas.dom.world);
  for (const msg of VBLOCKER_MSGS) {
    assert(text.includes(msg), "node card renders blocker message: " + msg);
  }
  // Rendered blocker text must not leak low-level terms.
  for (const term of FORBIDDEN_TERMS) {
    assert(!text.includes(term), "node card text has no low-level term: " + term);
  }
  console.log("  PASS");
}

// ============================================================
// Test 2: full-screen editor renders specific blocker messages at top of 分镜生成区
// ============================================================
function test_2_editor_blocker_messages() {
  console.log("=== test_2_editor_blocker_messages ===");
  const Canvas = loadBundle();
  const wb = makeWorkbenchGraph(Canvas, planWithGenReplace(), false);
  assertEq(Canvas.actions.getWorkbenchInputBlockers(wb).length, 3, "3 live blockers when inputs missing");
  Canvas.actions.openWorkbenchEditor(wb);
  const text = collectText(Canvas.dom.root);
  for (const msg of VBLOCKER_MSGS) {
    assert(text.includes(msg), "editor renders blocker message: " + msg);
  }
  // Blocker messages themselves must not contain low-level terms.
  for (const term of FORBIDDEN_TERMS) {
    for (const msg of VBLOCKER_MSGS) {
      assert(!msg.includes(term), "blocker message has no low-level term: " + term);
    }
  }
  console.log("  PASS");
}

// ============================================================
// Test 3: no blockers → no blocker messages rendered (node card + editor)
// ============================================================
function test_3_no_blockers_no_render() {
  console.log("=== test_3_no_blockers_no_render ===");
  const Canvas = loadBundle();
  const wb = makeWorkbenchGraph(Canvas, planWithGenReplace(), true);
  assertEq(Canvas.actions.getWorkbenchInputBlockers(wb).length, 0, "0 live blockers when inputs complete");
  Canvas.view.render();
  let text = collectText(Canvas.dom.world);
  for (const msg of VBLOCKER_MSGS) {
    assert(!text.includes(msg), "node card does NOT render blocker when none: " + msg);
  }
  Canvas.actions.openWorkbenchEditor(wb);
  text = collectText(Canvas.dom.root);
  for (const msg of VBLOCKER_MSGS) {
    assert(!text.includes(msg), "editor does NOT render blocker when none: " + msg);
  }
  console.log("  PASS");
}

// ============================================================
// Test 4: blocker recomputes live in the view after edge changes (no re-sync)
// ============================================================
function test_4_view_live_recompute_on_edge_change() {
  console.log("=== test_4_view_live_recompute_on_edge_change ===");
  const Canvas = loadBundle();
  const wb = makeWorkbenchGraph(Canvas, planWithGenReplace(), true);
  // All inputs connected → no blockers rendered.
  Canvas.view.render();
  let text = collectText(Canvas.dom.world);
  assert(!text.includes(VBLOCKER_MSGS[1]), "no video blocker when video connected");
  // Disconnect the video edge WITHOUT re-syncing → live recompute should show video blocker.
  const videoEdge = Canvas.store.state.edges.find(e => e.target === wb.id && e.targetHandle === "video");
  const vi = Canvas.store.state.edges.indexOf(videoEdge);
  if (vi >= 0) Canvas.store.state.edges.splice(vi, 1);
  // Force a re-render by touching node data signature (simulates store changed() → render).
  Canvas.store.updateNode(wb.id, { _viewTick: Date.now() });
  Canvas.view.render();
  text = collectText(Canvas.dom.world);
  assert(text.includes(VBLOCKER_MSGS[1]), "node card shows video blocker immediately after disconnect (live recompute)");
  console.log("  PASS");
}

async function main() {
  const tests = [test_1_node_card_blocker_messages, test_2_editor_blocker_messages, test_3_no_blockers_no_render, test_4_view_live_recompute_on_edge_change];
  for (const t of tests) {
    try { await t(); } catch (e) { failed++; console.error("  EXCEPTION: " + (e && e.stack || e)); }
  }
  console.log("\n" + "=".repeat(40));
  console.log(`Results: ${passed} passed, ${failed} failed`);
  if (failed > 0) process.exit(1);
}
main();
