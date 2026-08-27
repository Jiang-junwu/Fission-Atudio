// test_plan_resolver_behavior.mjs
// 行为测试：验证 _resolvePlan 在所有异步入口中被 await，plan_id-only 节点不会误报"缺计划"。
// 并发同一 plan_id 只发 1 次 GET。不依赖浏览器 DOM，mock Canvas 全局对象。
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC = join(__dirname, "frontend", "src", "canvas.actions.js");

let passed = 0, failed = 0;
function assert(cond, msg) {
  if (cond) { passed++; }
  else { failed++; console.error("  FAIL: " + msg); throw new Error(msg); }
}
function assertEq(a, b, msg) { assert(a === b, `${msg}: expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`); }

// ---- Mock Canvas ----
function makeMockCanvas() {
  let getPlanCallCount = 0;
  const fakePlan = {
    plan_id: "plan_test_001",
    variants: [{ variant_id: 1, timeline: [
      { shot_id: 1, operation: "replace_material", needs_confirmation: true,
        start_time: 0, end_time: 5, duration_seconds: 5,
        required_reference_states: ["raw"], reference_assets: [],
        objective_observation: { product: { present: true } },
        audio_policy: "keep_original" },
      { shot_id: 2, operation: "keep", needs_confirmation: false,
        start_time: 5, end_time: 10, duration_seconds: 5,
        objective_observation: { product: { present: false } },
        audio_policy: "keep_original" },
    ] }],
    execution_estimate: { generated_clips: 1, reused_clips: 1 },
    material_profile: {},
    count: 1,
    strategy: "replace",
  };

  const store = {
    state: { edges: [], nodes: [],
      capabilities: { status: "ok", capabilities: {
        text_generation: { available: true },
        image_generation: { available: true },
        video_generation: { available: true },
        local_editing: { available: true },
        local_render: { available: true },
      } },
      capabilitiesRevision: 1,
    },
    getProjectId: () => "test_project_001",
    updateNode: (id, patch) => {
      const n = store.state.nodes.find(x => x.id === id);
      if (n) { n.data = n.data || {}; Object.assign(n.data, patch); }
    },
    addNode: (type, x, y, data) => {
      const id = "n" + Math.random().toString(36).slice(2, 8);
      const node = { id, type, x, y, data: data || {} };
      store.state.nodes.push(node);
      return node;
    },
    addEdge: (from, fh, to, th) => {
      const e = { source: from, sourceHandle: fh, target: to, targetHandle: th };
      store.state.edges.push(e);
      return e;
    },
  };

  const api = {
    getPlan: async (planId) => {
      getPlanCallCount++;
      await new Promise(r => setTimeout(r, 10));
      return { status: "ok", plan: fakePlan };
    },
    applyConfirmations: async (planId, decisions, stateAssets) => {
      return { status: "ok", plan: fakePlan };
    },
    aiFillState: async (planId, missing, rawAsset) => {
      const results = {};
      missing.forEach(st => { results[st] = { status: "ok", asset_token: "/asset:" + "0".repeat(32), url: "/output/test.jpg" }; });
      return { status: "ok", results };
    },
    validatePlan: async (planId) => {
      return { status: "ok" };
    },
    executeShot: async (pid, shotId, opts) => {
      return { status: "queued", job_id: "job_test_001", job: { status: "ok", result: { status: "ok", processing: "reuse_original", result_ref: "/asset:test" } } };
    },
    getShotJob: async (pid, jobId) => {
      return { status: "ok", job: { status: "ok", result: { status: "ok", processing: "reuse_original", result_ref: "/asset:test" } } };
    },
  };

  const toastCalls = [];
  const toast = (msg, type, duration) => { toastCalls.push({ msg, type, duration }); };
  const h = (tag, props, ...children) => ({ tag, props, children });
  const modalCalls = [];
  const modal = (config) => { modalCalls.push(config); };
  const view = { render: () => {} };
  const dom = { root: { appendChild: () => {}, querySelector: () => null } };
  const panel = {};
  const workbench = { open: () => {} };

  const Canvas = {
    store, api, toast, h, modal, view, dom, panel, workbench,
    _getPlanCallCount: () => getPlanCallCount,
    _resetGetPlanCallCount: () => { getPlanCallCount = 0; },
    _getToastCalls: () => toastCalls,
    _getModalCalls: () => modalCalls,
  };
  return Canvas;
}

// ---- Load canvas.actions.js in a mock browser context using vm ----
function loadActions(Canvas) {
  const src = readFileSync(SRC, "utf8");
  const transformed = src.replace(
    /const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g,
    "var Canvas = window.Canvas = window.Canvas || {};"
  );
  // Create a context where window.Canvas is pre-set to our mock Canvas.
  // The source does `var Canvas = window.Canvas = window.Canvas || {};`
  // which keeps window.Canvas if already set.
  const sandbox = {};
  sandbox.window = sandbox;
  sandbox.Canvas = Canvas;
  sandbox.console = console;
  sandbox.setTimeout = setTimeout;
  sandbox.clearTimeout = clearTimeout;
  sandbox.Promise = Promise;
  sandbox.JSON = JSON;
  sandbox.Math = Math;
  sandbox.Date = Date;
  sandbox.Object = Object;
  sandbox.Array = Array;
  sandbox.Set = Set;
  sandbox.Map = Map;
  sandbox.RegExp = RegExp;
  sandbox.Error = Error;
  sandbox.isNaN = isNaN;
  sandbox.isFinite = isFinite;
  sandbox.parseInt = parseInt;
  sandbox.parseFloat = parseFloat;
  sandbox.undefined = undefined;
  vm.createContext(sandbox);
  vm.runInContext(transformed + "\n; globalThis.__actions = Canvas.actions;", sandbox);
  return sandbox.__actions || sandbox.Canvas.actions;
}

// ---- Tests ----
function makePlanIdOnlyNode(id, planId) {
  return {
    id: id || "confirm1",
    type: "confirm",
    x: 100, y: 100,
    data: { plan_id: planId, confirmDecisions: {} }
  };
}

async function test_applyConfirm_await_resolver() {
  console.log("=== test_applyConfirm_await_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = makePlanIdOnlyNode("confirm1", "plan_test_001");
  Canvas.store.state.nodes = [node];
  Canvas.store.state.edges = [];

  const result = await actions.applyConfirm(node);
  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("尚无计划") || t.msg.includes("缺计划"));
  assert(!hasNoPlanToast, "applyConfirm should not report missing plan when plan_id exists");
  assert(Canvas._getPlanCallCount() >= 1, "applyConfirm should have called getPlan at least once");
  console.log("  PASS: applyConfirm awaits _resolvePlan, no false 'missing plan' error");
}

async function test_aiFillState_await_resolver() {
  console.log("=== test_aiFillState_await_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = makePlanIdOnlyNode("confirm2", "plan_test_001");
  // Connect a raw image to the confirm node so aiFillStateStatus can find it
  const imgNode = Canvas.store.addNode("image_ref", 50, 50, { imagePath: "/asset:" + "a".repeat(32), assetId: "a".repeat(32) });
  Canvas.store.state.nodes = [node, imgNode];
  Canvas.store.state.edges = [{ source: imgNode.id, sourceHandle: "image", target: node.id, targetHandle: "raw" }];

  await actions.aiFillState(node);
  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("尚无计划"));
  assert(!hasNoPlanToast, "aiFillState should not report missing plan when plan_id exists");
  assert(Canvas._getPlanCallCount() >= 1, "aiFillState should have called getPlan at least once");
  console.log("  PASS: aiFillState awaits _resolvePlan, no false 'missing plan' error");
}

async function test_dryRun_await_resolver() {
  console.log("=== test_dryRun_await_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = { id: "task1", type: "task", x: 100, y: 100, data: { plan_id: "plan_test_001" } };
  Canvas.store.state.nodes = [node];
  Canvas.store.state.edges = [];

  const result = await actions.dryRun(node);
  assert(result && result.ok === true, "dryRun should succeed when plan_id resolves");
  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("缺裂变计划"));
  assert(!hasNoPlanToast, "dryRun should not report missing plan when plan_id exists");
  assert(Canvas._getPlanCallCount() >= 1, "dryRun should have called getPlan at least once");
  console.log("  PASS: dryRun awaits _resolvePlan, succeeds with plan_id-only node");
}

async function test_buildShotNodes_await_resolver() {
  console.log("=== test_buildShotNodes_await_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = { id: "strategy1", type: "strategy", x: 100, y: 100, data: { plan_id: "plan_test_001" } };
  Canvas.store.state.nodes = [node];
  Canvas.store.state.edges = [];

  const result = await actions.buildShotNodes(node);
  assert(result && result.ok === true, "buildShotNodes should succeed when plan_id resolves");
  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("缺计划"));
  assert(!hasNoPlanToast, "buildShotNodes should not report missing plan when plan_id exists");
  assert(Canvas._getPlanCallCount() >= 1, "buildShotNodes should have called getPlan at least once");
  const shotNodes = Canvas.store.state.nodes.filter(n => n.type === "shot");
  assert(shotNodes.length > 0, "buildShotNodes should create shot nodes from resolved plan");
  console.log("  PASS: buildShotNodes awaits _resolvePlan, creates shot nodes");
}

async function test_runShotAuto_await_resolver() {
  console.log("=== test_runShotAuto_await_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = { id: "shot1", type: "shot", x: 200, y: 100, data: { plan_id: "plan_test_001", shot_id: 1 } };
  Canvas.store.state.nodes = [node];
  Canvas.store.state.edges = [];

  const result = await actions.runShotAuto(node);
  assert(!result || result.ok !== false || !result.reason?.includes("plan_id"),
    "runShotAuto should not fail with missing plan_id when _resolvePlan succeeds");
  assert(Canvas._getPlanCallCount() >= 1, "runShotAuto should have called getPlan at least once");
  console.log("  PASS: runShotAuto awaits _resolvePlan, no false 'missing plan_id' error");
}

async function test_concurrent_same_plan_id_single_get() {
  console.log("=== test_concurrent_same_plan_id_single_get ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node1 = { id: "confirm_a", type: "confirm", x: 100, y: 100, data: { plan_id: "plan_concurrent_001", confirmDecisions: {} } };
  const node2 = { id: "confirm_b", type: "confirm", x: 200, y: 100, data: { plan_id: "plan_concurrent_001", confirmDecisions: {} } };
  Canvas.store.state.nodes = [node1, node2];
  Canvas.store.state.edges = [];

  Canvas._resetGetPlanCallCount();
  await Promise.all([actions.applyConfirm(node1), actions.applyConfirm(node2)]);

  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("尚无计划") || t.msg.includes("缺计划"));
  assert(!hasNoPlanToast, "concurrent applyConfirm should not report missing plan");

  const callCount = Canvas._getPlanCallCount();
  assertEq(callCount, 1, "concurrent same plan_id should only call getPlan 1 time (deduplication via _planFetchInFlight)");
  console.log("  PASS: concurrent same plan_id calls getPlan only 1 time");
}

async function test_runTask_async_with_resolver() {
  console.log("=== test_runTask_async_with_resolver ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const node = { id: "task2", type: "task", x: 100, y: 100, data: { plan_id: "plan_test_001" } };
  Canvas.store.state.nodes = [node];
  Canvas.store.state.edges = [];

  const result = actions.runTask(node);
  assert(result && typeof result.then === "function", "runTask should return a Promise/thenable (async)");
  await result;
  const toasts = Canvas._getToastCalls();
  const hasNoPlanToast = toasts.some(t => t.msg.includes("请先生成裂变计划"));
  assert(!hasNoPlanToast, "runTask should not report missing plan when plan_id exists");
  assert(Canvas._getPlanCallCount() >= 1, "runTask should have called getPlan at least once");
  console.log("  PASS: runTask is async, awaits _resolvePlan, opens modal without false 'missing plan' error");
}

// ---- Run all tests ----
async function main() {
  console.log("Running plan resolver behavior tests...\n");
  const tests = [
    test_applyConfirm_await_resolver,
    test_aiFillState_await_resolver,
    test_dryRun_await_resolver,
    test_buildShotNodes_await_resolver,
    test_runShotAuto_await_resolver,
    test_concurrent_same_plan_id_single_get,
    test_runTask_async_with_resolver,
  ];
  for (const t of tests) {
    try {
      await t();
    } catch (e) {
      console.error("  TEST ERROR: " + e.message + "\n");
    }
  }
  console.log(`\n=== Results: ${passed} passed, ${failed} failed ===`);
  if (failed > 0) process.exit(1);
}

main();
