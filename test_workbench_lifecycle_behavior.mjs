// test_workbench_lifecycle_behavior.mjs
// Behavioral tests: verify workbench lifecycle and EDL correctness via runtime behavior.
// Uses node:vm to load canvas.actions.js + mock Canvas global, executing real function logic.
// Covers 9 original + 8 new P0-4 scenarios (17 total):
// 1. autoCreateDownstreamChain only creates/syncs one workbench
// 2. Same plan repeat sync is idempotent
// 3. New plan_id but signature unchanged preserves results; signature change resets only that shot
// 4. reuse original EDL source_offset=start_time; generated source_offset=0
// 5. Three persistent non-terminal jobs all GET'd after restart, 0 POST, no double-poll
// 6. continue/resume with reuse_original/missing provider/missing result_ref/missing result_url → failed
// 7. First gen and continue use same terminal validation function
// 8. Missing analyze/video/storyboard doesn't throw
// 9. Regeneration failure preserves old successful result ref
// 10. Same-signature plan refresh preserves running shot with only job_id (no result_ref)
// 11. Signature change only clears corresponding running shot, others preserved
// 12. No-signature + incomplete fields old result not treated as valid current result
// 13. Incomplete generationSettings filled with defaults, user values preserved
// 14. Two workbenches both with shot_id=1, different job_ids, both GET'd after resume
// 15. Concurrent resume calls don't duplicate polling; POST always 0
// 16. Max concurrency <= limit, all non-terminal tasks eventually processed
// 17. Missing storyboard/video produces input_blockers; single+batch generation don't POST; fix → clear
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

// ---- Mock Canvas factory ----
function makeMockCanvas(opts = {}) {
  const state = { edges: [], nodes: [], selectedIds: new Set(),
    capabilities: { status: "ok", capabilities: {
      text_generation: { available: true },
      image_generation: { available: true },
      video_generation: { available: true },
      local_editing: { available: true },
      local_render: { available: true },
    } },
    capabilitiesRevision: 1,
  };
  let nodeIdCounter = 0;
  let executeCallCount = 0;
  let getJobCallCount = 0;
  const getJobCalls = []; // track which job_ids were queried
  const getJobCountByJob = {}; // count per job_id
  let getJobLive = 0; // live in-flight GET count (for global concurrency cap test)
  let getJobMaxLive = 0;
  const toastCalls = [];

  const fakePlan = opts.plan || {
    plan_id: "plan_test_001",
    variants: [{ variant_id: 1, timeline: [
      { shot_id: 1, operation: "replace_material", needs_confirmation: false,
        start_time: 0, end_time: 5, duration_seconds: 5,
        required_reference_states: ["raw"],
        objective_observation: { product: { present: true } },
        material_analysis: { is_material_shot: true },
        target_material: "bracelet", target_state_label: "raw",
        visual_summary: "hand showing bracelet",
        audio_policy: "keep_original" },
      { shot_id: 2, operation: "keep", needs_confirmation: false,
        start_time: 5, end_time: 10, duration_seconds: 5,
        objective_observation: { product: { present: false } },
        audio_policy: "keep_original" },
    ] }],
    material_profile: {},
    count: 1,
    strategy: "replace",
  };

  const store = {
    state,
    getProjectId: () => "test_project_001",
    updateNode: (id, patch) => {
      const n = state.nodes.find(x => x.id === id);
      if (n) { n.data = n.data || {}; Object.assign(n.data, patch); }
    },
    addNode: (type, x, y, data) => {
      const id = "n" + (++nodeIdCounter);
      const node = { id, type, x, y, data: data || {} };
      state.nodes.push(node);
      return node;
    },
    addEdge: (from, fh, to, th) => {
      const e = { source: from, sourceHandle: fh, target: to, targetHandle: th };
      state.edges.push(e);
      return e;
    },
    select: (id) => { state.selectedIds = new Set([id]); },
  };

  const api = {
    executeShot: async (pid, shotId, body) => {
      executeCallCount++;
      const jobResponse = opts.executeShotResponse || {
        status: "queued", job_id: "job_" + shotId,
        job: { status: "ok", result: { status: "ok", processing: "generate_replace",
          result_ref: "/asset:" + "a".repeat(32),
          result_url: "https://cdn.example.com/output.mp4",
          actual_provider: "picospark", actual_model: "picospark_video",
          task_id: "task_001" } },
      };
      return jobResponse;
    },
    getShotJob: async (pid, jobId) => {
      getJobLive++;
      if (getJobLive > getJobMaxLive) getJobMaxLive = getJobLive;
      try {
        // Yield once when tracking concurrency so concurrent workers' GETs overlap,
        // exposing whether the global 3-way cap is actually enforced.
        if (opts.trackGetConcurrency) { await Promise.resolve(); }
        getJobCallCount++;
        getJobCalls.push(jobId);
        getJobCountByJob[jobId] = (getJobCountByJob[jobId] || 0) + 1;

        // Per-job response by call count (for dynamic behavior)
        if (opts.getShotJobByCallCount) {
          const resp = opts.getShotJobByCallCount(jobId, getJobCountByJob[jobId]);
          if (resp) return resp;
        }
        // Per-job static response
        if (opts.getShotJobResponseByJob && opts.getShotJobResponseByJob[jobId]) {
          return opts.getShotJobResponseByJob[jobId];
        }
        // Default response
        const jobResponse = opts.getShotJobResponse || {
          status: "ok", job: { status: "ok", result: { status: "ok", processing: "generate_replace",
            result_ref: "/asset:" + "a".repeat(32),
            result_url: "https://cdn.example.com/output.mp4",
            actual_provider: "picospark", actual_model: "picospark_video",
            task_id: "task_001" } },
        };
        return jobResponse;
      } finally {
        getJobLive--;
      }
    },
    saveWorkbench: async () => (opts.saveWorkbenchResponse || { status: "ok" }),
    renderWorkbench: async () => (opts.renderWorkbenchResponse || { status: "queued", job_id: "rjob_1", job: { status: "ok", result: { status: "ok" } } }),
    getWorkbenchJob: async () => (opts.getWorkbenchJobResponse || { status: "ok", job: { status: "ok" } }),
  };

  const toast = (msg, type, duration) => { toastCalls.push({ msg, type, duration }); };
  const h = (tag, props, ...children) => ({ tag, props, children });
  const modal = (config) => {
    // Auto-confirm the last button (the "confirm/产生费用" action) when requested.
    if (opts.autoConfirmModal && config && config.buttons && config.buttons.length) {
      const btn = config.buttons[config.buttons.length - 1];
      if (btn && typeof btn.onClick === "function") btn.onClick();
    }
  };
  const view = { render: () => {} };

  const Canvas = {
    store, api, toast, h, modal, view,
    dom: { root: { appendChild: () => {}, querySelector: () => null } },
    panel: {}, workbench: { open: () => {} },
    _executeCallCount: () => executeCallCount,
    _getJobCallCount: () => getJobCallCount,
    _getJobCalls: () => getJobCalls,
    _getJobCountByJob: () => getJobCountByJob,
    _getJobMaxLive: () => getJobMaxLive,
    _getToastCalls: () => toastCalls,
    _resetCounters: () => {
      executeCallCount = 0; getJobCallCount = 0; getJobCalls.length = 0; getJobLive = 0; getJobMaxLive = 0;
      for (const k in getJobCountByJob) delete getJobCountByJob[k];
    },
    _setPlan: (p) => { fakePlan.plan_id = p.plan_id; if (p.variants) fakePlan.variants = p.variants; },
    _getPlan: () => fakePlan,
  };
  return Canvas;
}

// ---- Load canvas.actions.js in a mock browser context ----
function loadActions(Canvas) {
  const src = readFileSync(SRC, "utf8");
  const transformed = src.replace(
    /const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g,
    "var Canvas = window.Canvas = window.Canvas || {};"
  );
  const sandbox = {};
  sandbox.window = sandbox;
  sandbox.Canvas = Canvas;
  sandbox.console = console;
  sandbox.setTimeout = (fn, ms) => setTimeout(fn, 0); // instant timeout for test speed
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

// ---- Helper: set up a strategy → workbench graph ----
function setupGraph(Canvas, stratNode) {
  Canvas.store.state.nodes = [stratNode];
  Canvas.store.state.edges = [];
  return stratNode;
}

function makeStrategyNode(plan) {
  return {
    id: "strat1", type: "strategy", x: 100, y: 100,
    data: { plan: plan },
  };
}

function makeAnalyzeNode(storyboard) {
  return {
    id: "analyze1", type: "analyze", x: 50, y: 50,
    data: { storyboard: storyboard || [] },
  };
}

function makeVideoNode(token) {
  return {
    id: "video1", type: "video_source", x: 0, y: 0,
    data: { videoPath: token || "/asset:" + "b".repeat(32) },
  };
}

function setupFullGraph(Canvas, plan, storyboard) {
  const strat = makeStrategyNode(plan);
  const analyze = makeAnalyzeNode(storyboard);
  const video = makeVideoNode("/asset:" + "b".repeat(32));
  Canvas.store.state.nodes = [strat, analyze, video];
  Canvas.store.state.edges = [
    { source: video.id, sourceHandle: "video", target: analyze.id, targetHandle: "video" },
    { source: analyze.id, sourceHandle: "storyboard", target: strat.id, targetHandle: "storyboard" },
  ];
  return { strat, analyze, video };
}

// Helper: wait for all pending timers/promises to settle
function flushTimers(ms = 100) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// Helper: build a fully-connected workbench (plan+storyboard+video+image) with a generate_replace shot.
function setupConnectedWorkbench(Canvas, actions, plan, storyboard) {
  const strat = makeStrategyNode(plan || Canvas._getPlan());
  const analyze = makeAnalyzeNode(storyboard || [
    { shot_id: 1, visual_summary: "hand showing bracelet", start_time: 0, end_time: 5 },
    { shot_id: 2, visual_summary: "product display", start_time: 5, end_time: 10 },
  ]);
  const video = makeVideoNode("/asset:" + "b".repeat(32));
  const img = Canvas.store.addNode("image_ref", 0, 200, {
    imagePath: "/asset:" + "c".repeat(32),
    assetId: "c".repeat(32),
    url: "https://cdn.example.com/product.jpg",
    name: "product image",
  });
  Canvas.store.state.nodes = [strat, analyze, video, img];
  Canvas.store.state.edges = [
    { source: video.id, sourceHandle: "video", target: analyze.id, targetHandle: "video" },
    { source: analyze.id, sourceHandle: "storyboard", target: strat.id, targetHandle: "storyboard" },
  ];
  const wb = Canvas.store.addNode("editing_workbench", 200, 100, {
    title: "wb", generationShots: [], generationSettings: {},
    audioMode: "reuse_original", subtitleMode: "preserve_original",
    edl: actions.createDefaultEdl(),
  });
  Canvas.store.addEdge(strat.id, "plan", wb.id, "plan");
  Canvas.store.addEdge(analyze.id, "storyboard", wb.id, "storyboard");
  Canvas.store.addEdge(video.id, "video", wb.id, "video");
  Canvas.store.addEdge(img.id, "image", wb.id, "image");
  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  return { strat, analyze, video, img, wb: freshWb };
}

// Helpers for direct edge manipulation (no store.removeEdge needed).
function removeEdge(state, from, fh, to, th) {
  const i = state.edges.findIndex(e => e.source === from && e.sourceHandle === fh && e.target === to && e.targetHandle === th);
  if (i >= 0) state.edges.splice(i, 1);
}
function hasBlocker(blockers, key) { return blockers.some(b => b.key === key); }

// ============================================================
// Test 1: autoCreateDownstreamChain only creates workbench
// ============================================================
async function test_1_auto_create_only_workbench() {
  console.log("=== test_1_auto_create_only_workbench ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  const beforeNodes = Canvas.store.state.nodes.length;
  actions.autoCreateDownstreamChain(strat);
  const afterNodes = Canvas.store.state.nodes;

  const workbenchNodes = afterNodes.filter(n => n.type === "editing_workbench");
  const shotNodes = afterNodes.filter(n => n.type === "shot");
  const composeNodes = afterNodes.filter(n => n.type === "compose");
  const resultNodes = afterNodes.filter(n => n.type === "result");

  assertEq(workbenchNodes.length, 1, "should create exactly 1 editing_workbench");
  assertEq(shotNodes.length, 0, "should create 0 shot nodes");
  assertEq(composeNodes.length, 0, "should create 0 compose nodes");
  assertEq(resultNodes.length, 0, "should create 0 result nodes");
  console.log("  PASS");
}

// ============================================================
// Test 2: Same plan repeat sync is idempotent
// ============================================================
async function test_2_idempotent_sync() {
  console.log("=== test_2_idempotent_sync ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  actions.autoCreateDownstreamChain(strat);
  const workbenchAfter1 = Canvas.store.state.nodes.filter(n => n.type === "editing_workbench");
  assertEq(workbenchAfter1.length, 1, "first call creates 1 workbench");

  actions.autoCreateDownstreamChain(strat);
  const workbenchAfter2 = Canvas.store.state.nodes.filter(n => n.type === "editing_workbench");
  assertEq(workbenchAfter2.length, 1, "second call does not create duplicate workbench");

  const wb = workbenchAfter2[0];
  assertEq(wb.data.generationShots.length, 2, "has 2 generation shots");
  assert(!!wb.data.generationShots[0].generation_signature, "shot has generation_signature");
  console.log("  PASS");
}

// ============================================================
// Test 3: New plan_id but signature unchanged preserves results
// ============================================================
async function test_3_signature_preserves_across_plan_id() {
  console.log("=== test_3_signature_preserves_across_plan_id ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  const { strat } = setupFullGraph(Canvas, plan1, []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  wb.data.generationShots[0].result_ref = "/asset:" + "c".repeat(32);
  wb.data.generationShots[0].result_url = "https://cdn.example.com/out1.mp4";
  wb.data.generationShots[0].status = "generated";
  wb.data.generationShots[0].actual_provider = "picospark";
  wb.data.generationShots[0].job_id = "job_old_001";
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  const plan2 = JSON.parse(JSON.stringify(plan1));
  plan2.plan_id = "plan_test_002";
  strat.data.plan = plan2;

  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot1 = freshWb.data.generationShots.find(s => s.shot_id === 1);
  const shot2 = freshWb.data.generationShots.find(s => s.shot_id === 2);

  assertEq(shot1.result_ref, "/asset:" + "c".repeat(32), "shot 1 result_ref preserved (same signature)");
  assertEq(shot1.status, "generated", "shot 1 status preserved");
  assertEq(shot1.job_id, "job_old_001", "shot 1 job_id preserved");
  assertEq(shot1.plan_id, "plan_test_002", "shot 1 plan_id updated to new plan");

  const plan3 = JSON.parse(JSON.stringify(plan2));
  plan3.plan_id = "plan_test_003";
  plan3.variants[0].timeline[0].operation = "keep";
  plan3.variants[0].timeline[0].objective_observation.product.present = false;
  strat.data.plan = plan3;

  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb2 = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot1v2 = freshWb2.data.generationShots.find(s => s.shot_id === 1);
  const shot2v2 = freshWb2.data.generationShots.find(s => s.shot_id === 2);

  assertEq(shot1v2.result_ref, "", "shot 1 result_ref cleared (signature changed)");
  assertEq(shot2v2.result_ref, "", "shot 2 still no result_ref (never generated)");
  console.log("  PASS");
}

// ============================================================
// Test 4: EDL source_offset: generated=0, reuse=start_time
// ============================================================
async function test_4_edl_source_offset() {
  console.log("=== test_4_edl_source_offset ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  const edl1 = wb.data.edl;
  const edlShot1 = edl1.shots.find(s => s.shot_id === 1);
  const edlShot2 = edl1.shots.find(s => s.shot_id === 2);

  assertEq(edlShot1.source_offset, 0, "shot 1 (no result_ref): source_offset = start_time (0)");
  assertEq(edlShot1.source.kind, "original", "shot 1 kind = original (no result_ref)");
  assertEq(edlShot2.source_offset, 5, "shot 2 (reuse): source_offset = start_time (5)");

  wb.data.generationShots[0].result_ref = "/asset:" + "d".repeat(32);
  wb.data.generationShots[0].status = "generated";
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  actions._syncWorkbenchEdl(wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const edl2 = freshWb.data.edl;
  const edlShot1v2 = edl2.shots.find(s => s.shot_id === 1);
  const edlShot2v2 = edl2.shots.find(s => s.shot_id === 2);

  assertEq(edlShot1v2.source_offset, 0, "shot 1 (generated): source_offset = 0");
  assertEq(edlShot1v2.source.kind, "generated", "shot 1 kind = generated");
  assertEq(edlShot1v2.source.asset_token, "/asset:" + "d".repeat(32), "shot 1 uses result_ref token");
  assertEq(edlShot2v2.source_offset, 5, "shot 2 (reuse): source_offset = start_time (5)");
  assertEq(edlShot2v2.source.kind, "original", "shot 2 kind = original");
  assertEq(edlShot1v2.duration, 5, "shot 1 duration = 5");
  assertEq(edlShot2v2.duration, 5, "shot 2 duration = 5");
  assertEq(edlShot1v2.timeline.start, 0, "shot 1 timeline start = 0");
  assertEq(edlShot1v2.timeline.end, 5, "shot 1 timeline end = 5");
  console.log("  PASS");
}

// ============================================================
// Test 5: Resume all non-terminal jobs, 0 POST, no double-poll
// ============================================================
async function test_5_resume_all_non_terminal() {
  console.log("=== test_5_resume_all_non_terminal ===");
  const Canvas = makeMockCanvas({
    getShotJobResponse: { status: "ok", job: { status: "failed", error: "test failure" } },
  });
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  wb.data.generationShots[0].job_id = "job_001";
  wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
  wb.data.generationShots[1].job_id = "job_002";
  wb.data.generationShots[1].status = "queued";
  wb.data.generationShots.push({
    shot_id: 3, job_id: "job_003", status: "running",
    processing: "generate_replace", start_time: 10, end_time: 15,
    duration: 5, plan_id: "plan_test_001",
  });
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  await actions.resumeWorkbenchShotJobs();
  await flushTimers();

  const jobCalls = Canvas._getJobCalls();
  assert(jobCalls.includes("job_001"), "job_001 was GET-queried");
  assert(jobCalls.includes("job_002"), "job_002 was GET-queried");
  assert(jobCalls.includes("job_003"), "job_003 was GET-queried");
  assertEq(Canvas._executeCallCount(), 0, "0 executeShot POST calls during resume");

  const jobCountByJob = Canvas._getJobCountByJob();
  assertEq(jobCountByJob["job_001"], 1, "job_001 queried exactly once (first GET immediate, terminal)");
  assertEq(jobCountByJob["job_002"], 1, "job_002 queried exactly once");
  assertEq(jobCountByJob["job_003"], 1, "job_003 queried exactly once");
  console.log("  PASS");
}

// ============================================================
// Test 6: continue/resume strict validation - all failure cases
// ============================================================
async function test_6_continue_resume_strict_validation() {
  console.log("=== test_6_continue_resume_strict_validation ===");

  // Case A: reuse_original returned for generate_replace
  {
    const Canvas = makeMockCanvas({
      getShotJobResponse: { status: "ok", job: { status: "ok", result: {
        status: "ok", processing: "reuse_original", result_ref: "", result_url: "",
      } } },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);
    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

    wb.data.generationShots[0].job_id = "job_a";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    wb.data.generationShots[0].processing = "generate_replace";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    await actions.continueQueryWorkbenchShot(wb, 1);
    await flushTimers();
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    const shot = freshWb.data.generationShots.find(s => s.shot_id === 1);
    assert(shot.status === "failed", "reuse_original \u2192 failed");
    assert(!!shot.error, "has error message");
  }

  // Case B: missing provider
  {
    const Canvas = makeMockCanvas({
      getShotJobResponse: { status: "ok", job: { status: "ok", result: {
        status: "ok", processing: "generate_replace",
        result_ref: "/asset:" + "a".repeat(32), result_url: "https://cdn.example.com/out.mp4",
      } } },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);
    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

    wb.data.generationShots[0].job_id = "job_b";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    wb.data.generationShots[0].processing = "generate_replace";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    await actions.continueQueryWorkbenchShot(wb, 1);
    await flushTimers();
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    const shot = freshWb.data.generationShots.find(s => s.shot_id === 1);
    assert(shot.status === "failed", "missing provider \u2192 failed");
  }

  // Case C: missing result_ref
  {
    const Canvas = makeMockCanvas({
      getShotJobResponse: { status: "ok", job: { status: "ok", result: {
        status: "ok", processing: "generate_replace",
        actual_provider: "picospark", result_url: "https://cdn.example.com/out.mp4",
        result_ref: "",
      } } },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);
    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

    wb.data.generationShots[0].job_id = "job_c";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    wb.data.generationShots[0].processing = "generate_replace";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    await actions.continueQueryWorkbenchShot(wb, 1);
    await flushTimers();
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    const shot = freshWb.data.generationShots.find(s => s.shot_id === 1);
    assert(shot.status === "failed", "missing result_ref \u2192 failed");
  }

  // Case D: missing result_url
  {
    const Canvas = makeMockCanvas({
      getShotJobResponse: { status: "ok", job: { status: "ok", result: {
        status: "ok", processing: "generate_replace",
        actual_provider: "picospark",
        result_ref: "/asset:" + "a".repeat(32),
        result_url: "",
      } } },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);
    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

    wb.data.generationShots[0].job_id = "job_d";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    wb.data.generationShots[0].processing = "generate_replace";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    await actions.continueQueryWorkbenchShot(wb, 1);
    await flushTimers();
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    const shot = freshWb.data.generationShots.find(s => s.shot_id === 1);
    assert(shot.status === "failed", "missing result_url \u2192 failed");
  }

  console.log("  PASS");
}

// ============================================================
// Test 7: First gen and continue use same validation function
// ============================================================
async function test_7_same_validation_function() {
  console.log("=== test_7_same_validation_function ===");
  const Canvas = makeMockCanvas({
    getShotJobResponse: { status: "ok", job: { status: "ok", result: {
      status: "ok", processing: "reuse_original", result_ref: "", result_url: "",
    } } },
  });
  const actions = loadActions(Canvas);

  assert(typeof actions._applyShotTerminalResult === "function", "_applyShotTerminalResult is exported");

  const gs = {
    shot_id: 1, processing: "generate_replace",
    result_ref: "", result_url: "", status: "\u6267\u884c\u4e2d\u2026",
  };
  const job = {
    status: "ok", result: {
      status: "ok", processing: "reuse_original", result_ref: "", result_url: "",
    },
  };
  const wbNode = { id: "wb1", data: { generationShots: [gs], edl: { shots: [], audio: {} } } };

  const result = actions._applyShotTerminalResult(gs, job, wbNode, 1);
  assert(!result.ok, "reuse_original for generate_replace \u2192 fail");
  assert(!!result.reason, "has failure reason");

  const src = readFileSync(SRC, "utf8");
  const genStart = src.indexOf("async function generateWorkbenchShot");
  const genEnd = src.indexOf("function _updateGenShot", genStart);
  const genBody = src.slice(genStart, genEnd);
  assert(genBody.includes("_applyShotTerminalResult"), "generateWorkbenchShot calls _applyShotTerminalResult");

  const contStart = src.indexOf("async function continueQueryWorkbenchShot");
  const contEnd = src.indexOf("function resumeWorkbenchShotJobs", contStart);
  const contBody = src.slice(contStart, contEnd);
  assert(contBody.includes("_applyShotTerminalResult"), "continueQueryWorkbenchShot calls _applyShotTerminalResult");

  console.log("  PASS");
}

// ============================================================
// Test 8: Missing analyze/video/storyboard doesn't throw
// ============================================================
async function test_8_null_safety_no_crash() {
  console.log("=== test_8_null_safety_no_crash ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);

  const strat = makeStrategyNode(Canvas._getPlan());
  Canvas.store.state.nodes = [strat];
  Canvas.store.state.edges = [];

  let threw = false;
  try {
    actions.createOrSyncWorkbenchFromPlan(strat, strat);
  } catch (e) {
    threw = true;
    console.error("  Unexpected throw: " + e.message);
  }
  assert(!threw, "createOrSyncWorkbenchFromPlan does not throw with missing analyze/video");

  const analyze = makeAnalyzeNode([]);
  Canvas.store.state.nodes = [strat, analyze];
  Canvas.store.state.edges = [
    { source: analyze.id, sourceHandle: "storyboard", target: strat.id, targetHandle: "storyboard" },
  ];
  threw = false;
  try {
    const wb = Canvas.store.addNode("editing_workbench", 200, 100, {
      title: "test wb", generationShots: [], edl: actions.createDefaultEdl(),
    });
    Canvas.store.addEdge(strat.id, "plan", wb.id, "plan");
    actions.createOrSyncWorkbenchFromPlan(strat, wb);
  } catch (e) {
    threw = true;
    console.error("  Unexpected throw: " + e.message);
  }
  assert(!threw, "createOrSyncWorkbenchFromPlan does not throw with analyze but no video");

  console.log("  PASS");
}

// ============================================================
// Test 9: Regeneration failure preserves old successful result
// ============================================================
async function test_9_preserve_old_on_failure() {
  console.log("=== test_9_preserve_old_on_failure ===");
  const Canvas = makeMockCanvas({
    getShotJobResponse: { status: "ok", job: { status: "ok", result: {
      status: "ok", processing: "reuse_original", result_ref: "", result_url: "",
    } } },
  });
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  const oldRef = "/asset:" + "e".repeat(32);
  const oldUrl = "https://cdn.example.com/old.mp4";
  wb.data.generationShots[0].result_ref = oldRef;
  wb.data.generationShots[0].result_url = oldUrl;
  wb.data.generationShots[0].status = "generated";
  wb.data.generationShots[0].actual_provider = "picospark";
  wb.data.generationShots[0].job_id = "job_new";
  wb.data.generationShots[0].processing = "generate_replace";
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  await actions.continueQueryWorkbenchShot(wb, 1);
  await flushTimers();
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot = freshWb.data.generationShots.find(s => s.shot_id === 1);

  assertEq(shot.status, "failed", "status is failed");
  assertEq(shot.result_ref, oldRef, "old result_ref preserved on failure");
  assertEq(shot.result_url, oldUrl, "old result_url preserved on failure");
  assert(!!shot.error, "has error message");
  assert(shot.error.includes("\u4fdd\u7559\u4e0a\u4e00\u7248\u672c"), "error mentions keeping previous version");

  console.log("  PASS");
}

// ============================================================
// Test 10: Same-signature plan refresh preserves running shot with only job_id
// ============================================================
async function test_10_preserve_running_only_job_id() {
  console.log("=== test_10_preserve_running_only_job_id ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  const { strat } = setupFullGraph(Canvas, plan1, []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // Simulate a running task with only job_id (no result_ref), with proper signature
  const shot1 = wb.data.generationShots.find(s => s.shot_id === 1);
  shot1.job_id = "job_running_001";
  shot1.task_id = "task_running_001";
  shot1.status = "\u6267\u884c\u4e2d\u2026";
  shot1.actual_provider = "picospark";
  shot1.actual_model = "picospark_video";
  shot1.result_ref = "";
  shot1.result_url = "";
  // Ensure generation_signature is set (it should be from initial sync)
  assert(!!shot1.generation_signature, "shot has generation_signature from sync");
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  // New plan_id, same timeline (signatures unchanged)
  const plan2 = JSON.parse(JSON.stringify(plan1));
  plan2.plan_id = "plan_test_010";
  strat.data.plan = plan2;

  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot1v2 = freshWb.data.generationShots.find(s => s.shot_id === 1);

  // Running task with only job_id should be preserved (same signature)
  assertEq(shot1v2.job_id, "job_running_001", "job_id preserved across plan refresh (same signature)");
  assertEq(shot1v2.task_id, "task_running_001", "task_id preserved");
  assertEq(shot1v2.actual_provider, "picospark", "actual_provider preserved");
  assertEq(shot1v2.actual_model, "picospark_video", "actual_model preserved");
  assert(shot1v2.status === "\u6267\u884c\u4e2d\u2026" || shot1v2.status.includes("\u6267\u884c"), "non-terminal status preserved");
  assertEq(shot1v2.plan_id, "plan_test_010", "plan_id updated to new plan");
  assertEq(shot1v2.result_ref, "", "result_ref still empty (was running, not completed)");
  console.log("  PASS");
}

// ============================================================
// Test 11: Signature change only clears corresponding running shot, others preserved
// ============================================================
async function test_11_signature_change_only_corresponding() {
  console.log("=== test_11_signature_change_only_corresponding ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  // Include storyboard with visual_summary for all shots so signatures match
  const storyboard = [
    { shot_id: 1, visual_summary: "hand showing bracelet", start_time: 0, end_time: 5 },
    { shot_id: 2, visual_summary: "", start_time: 5, end_time: 10 },
    { shot_id: 3, visual_summary: "third shot", start_time: 10, end_time: 15 },
  ];
  const { strat } = setupFullGraph(Canvas, plan1, storyboard);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // Shot 1: running with job_id, no result_ref
  const shot1 = wb.data.generationShots.find(s => s.shot_id === 1);
  shot1.job_id = "job_run_1";
  shot1.status = "\u6267\u884c\u4e2d\u2026";
  shot1.actual_provider = "picospark";
  shot1.result_ref = "";

  // Shot 2: successful result (but shot 2 is reuse_original, so won't have result_ref)
  // Add a third shot with a successful generate_replace result
  wb.data.generationShots.push({
    shot_id: 3, job_id: "job_done_3", status: "generated",
    processing: "generate_replace", start_time: 10, end_time: 15,
    duration: 5, plan_id: plan1.plan_id,
    result_ref: "/asset:" + "f".repeat(32),
    result_url: "https://cdn.example.com/done3.mp4",
    actual_provider: "picospark",
    generation_signature: actions._generationSignature(
      { shot_id: 3, operation: "replace_material", needs_confirmation: false,
        start_time: 10, end_time: 15, duration_seconds: 5,
        required_reference_states: ["raw"],
        objective_observation: { product: { present: true } },
        material_analysis: { is_material_shot: true },
        target_material: "bracelet", target_state_label: "raw",
        visual_summary: "third shot", audio_policy: "keep_original" },
      "generate_replace",
      { visual_summary: "third shot" }
    ),
    target_material: "bracelet", target_state_label: "raw",
    _mat_is_material: true,
    objective_observation: { product: { present: true } },
    required_reference_states: ["raw"],
    operation: "replace_material",
  });
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  // Change plan to have a different timeline: shot 1 changes signature, shots 2,3 unchanged
  const plan2 = JSON.parse(JSON.stringify(plan1));
  plan2.plan_id = "plan_test_011";
  // Change shot 1's operation → changes processing from generate_replace to reuse_original
  plan2.variants[0].timeline[0].operation = "keep";
  plan2.variants[0].timeline[0].objective_observation.product.present = false;
  // Add shot 3 to timeline (same as before)
  plan2.variants[0].timeline.push({
    shot_id: 3, operation: "replace_material", needs_confirmation: false,
    start_time: 10, end_time: 15, duration_seconds: 5,
    required_reference_states: ["raw"],
    objective_observation: { product: { present: true } },
    material_analysis: { is_material_shot: true },
    target_material: "bracelet", target_state_label: "raw",
    visual_summary: "third shot", audio_policy: "keep_original",
  });
  strat.data.plan = plan2;

  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot1v2 = freshWb.data.generationShots.find(s => s.shot_id === 1);
  const shot2v2 = freshWb.data.generationShots.find(s => s.shot_id === 2);
  const shot3v2 = freshWb.data.generationShots.find(s => s.shot_id === 3);

  // Shot 1: signature changed → reset (job_id cleared)
  assertEq(shot1v2.job_id, "", "shot 1 job_id cleared (signature changed)");
  assertEq(shot1v2.result_ref, "", "shot 1 result_ref cleared");
  assertEq(shot1v2.actual_provider, "", "shot 1 provider cleared");

  // Shot 3: signature unchanged → preserved
  assertEq(shot3v2.result_ref, "/asset:" + "f".repeat(32), "shot 3 result_ref preserved (same signature)");
  assertEq(shot3v2.status, "generated", "shot 3 status preserved");
  assertEq(shot3v2.job_id, "job_done_3", "shot 3 job_id preserved");

  console.log("  PASS");
}

// ============================================================
// Test 12: No-signature + incomplete fields old result not treated as valid
// ============================================================
async function test_12_no_signature_incomplete_not_valid() {
  console.log("=== test_12_no_signature_incomplete_not_valid ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  const { strat } = setupFullGraph(Canvas, plan1, []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // Simulate an old record with result_ref but NO generation_signature and NO target_material etc.
  const shot1 = wb.data.generationShots.find(s => s.shot_id === 1);
  // Remove the new fields to simulate an old record
  delete shot1.generation_signature;
  delete shot1.target_material;
  delete shot1.target_state_label;
  delete shot1._mat_is_material;
  shot1.result_ref = "/asset:" + "a".repeat(32);
  shot1.result_url = "https://cdn.example.com/old.mp4";
  shot1.status = "generated";
  shot1.actual_provider = "picospark";
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  // Sync with same plan (same timeline)
  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const shot1v2 = freshWb.data.generationShots.find(s => s.shot_id === 1);

  // Old result should NOT be treated as current valid result
  assertEq(shot1v2.result_ref, "", "old result_ref cleared (no signature, incomplete fields)");
  assertEq(shot1v2.status, "pending", "status reset to pending");
  // Audit info should be saved
  assertEq(shot1v2.previous_result_ref, "/asset:" + "a".repeat(32), "previous_result_ref saved for audit");
  assertEq(shot1v2.previous_result_url, "https://cdn.example.com/old.mp4", "previous_result_url saved for audit");
  // New signature should now be set
  assert(!!shot1v2.generation_signature, "new generation_signature set after sync");
  assert(!!shot1v2.target_material, "target_material filled after sync");

  console.log("  PASS");
}

// ============================================================
// Test 13: Incomplete generationSettings filled with defaults, user values preserved
// ============================================================
async function test_13_gensettings_incremental_fill() {
  console.log("=== test_13_gensettings_incremental_fill ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  const { strat } = setupFullGraph(Canvas, plan1, []);

  // Create workbench with incomplete generationSettings (user-set model, missing others)
  const wb = Canvas.store.addNode("editing_workbench", 200, 100, {
    title: "test wb",
    generationShots: [],
    generationSettings: { model: "custom_user_model" }, // missing aspect_ratio, failure_strategy
    audioMode: "reuse_original",
    subtitleMode: "preserve_original",
    edl: actions.createDefaultEdl(),
  });
  Canvas.store.addEdge(strat.id, "plan", wb.id, "plan");

  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);

  // User value preserved
  assertEq(freshWb.data.generationSettings.model, "custom_user_model", "user-set model preserved");
  // Missing fields filled with defaults
  assertEq(freshWb.data.generationSettings.aspect_ratio, "9:16", "aspect_ratio filled with default");
  assertEq(freshWb.data.generationSettings.failure_strategy, "stop_on_error", "failure_strategy filled with default");

  console.log("  PASS");
}

// ============================================================
// Test 14: Two workbenches with shot_id=1, different job_ids, both GET'd
// ============================================================
async function test_14_two_workbenches_same_shot_id() {
  console.log("=== test_14_two_workbenches_same_shot_id ===");
  const Canvas = makeMockCanvas({
    getShotJobResponse: { status: "ok", job: { status: "failed", error: "test failure" } },
  });
  const actions = loadActions(Canvas);
  const plan1 = Canvas._getPlan();
  const { strat, analyze, video } = setupFullGraph(Canvas, plan1, []);

  // Create two workbenches connected to the same strategy
  actions.autoCreateDownstreamChain(strat);
  const wb1 = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // Create a second workbench manually
  const wb2 = Canvas.store.addNode("editing_workbench", 300, 200, {
    title: "wb2", generationShots: [], generationSettings: {},
    edl: actions.createDefaultEdl(),
  });
  Canvas.store.addEdge(strat.id, "plan", wb2.id, "plan");
  Canvas.store.addEdge(analyze.id, "storyboard", wb2.id, "storyboard");
  Canvas.store.addEdge(video.id, "video", wb2.id, "video");
  actions.createOrSyncWorkbenchFromPlan(strat, wb2);
  const wb2Fresh = Canvas.store.state.nodes.find(n => n.id === wb2.id);

  // Both workbenches have shot_id=1 with different job_ids
  wb1.data.generationShots[0].job_id = "job_wb1_001";
  wb1.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
  Canvas.store.updateNode(wb1.id, { generationShots: wb1.data.generationShots });

  wb2Fresh.data.generationShots[0].job_id = "job_wb2_001";
  wb2Fresh.data.generationShots[0].status = "queued";
  Canvas.store.updateNode(wb2.id, { generationShots: wb2Fresh.data.generationShots });

  // Resume
  await actions.resumeWorkbenchShotJobs();
  await flushTimers();

  const jobCountByJob = Canvas._getJobCountByJob();
  // Both job_ids must be GET'd (old code used shot_id as key, would miss one)
  assertEq(jobCountByJob["job_wb1_001"], 1, "wb1 job GET'd exactly once");
  assertEq(jobCountByJob["job_wb2_001"], 1, "wb2 job GET'd exactly once (different workbench, same shot_id)");
  assertEq(Canvas._executeCallCount(), 0, "0 POST calls");

  console.log("  PASS");
}

// ============================================================
// Test 15: Concurrent resume calls don't duplicate polling; POST always 0
// ============================================================
async function test_15_concurrent_resume_no_duplicate() {
  console.log("=== test_15_concurrent_resume_no_duplicate ===");

  // Scenario A: Two concurrent resume calls
  {
    const Canvas = makeMockCanvas({
      // Return queued for first 2 calls per job, then failed (terminal)
      getShotJobByCallCount: (jobId, callCount) => {
        if (callCount <= 2) return { status: "ok", job: { status: "queued" } };
        return { status: "ok", job: { status: "failed", error: "done" } };
      },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");
    wb.data.generationShots[0].job_id = "job_dup";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    // Call resume twice concurrently
    await Promise.all([
      actions.resumeWorkbenchShotJobs(),
      actions.resumeWorkbenchShotJobs(),
    ]);
    await flushTimers();

    const jobCountByJob = Canvas._getJobCountByJob();
    // One polling loop does 3 GETs (2 queued + 1 failed). With dedup, total = 3 (not 6).
    assertEq(jobCountByJob["job_dup"], 3, "job_dup GET'd exactly 3 times (one polling loop, not two)");
    assertEq(Canvas._executeCallCount(), 0, "0 POST calls");
  }

  // Scenario B: Resume + manual continue concurrent
  {
    const Canvas = makeMockCanvas({
      getShotJobByCallCount: (jobId, callCount) => {
        if (callCount <= 2) return { status: "ok", job: { status: "queued" } };
        return { status: "ok", job: { status: "failed", error: "done" } };
      },
    });
    const actions = loadActions(Canvas);
    const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

    actions.autoCreateDownstreamChain(strat);
    const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");
    wb.data.generationShots[0].job_id = "job_dup2";
    wb.data.generationShots[0].status = "\u6267\u884c\u4e2d\u2026";
    Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

    // Call resume and manual continue concurrently
    await Promise.all([
      actions.resumeWorkbenchShotJobs(),
      actions.continueQueryWorkbenchShot(wb, 1),
    ]);
    await flushTimers();

    const jobCountByJob = Canvas._getJobCountByJob();
    // Only one polling loop should run (3 GETs), not two (6 GETs)
    assertEq(jobCountByJob["job_dup2"], 3, "job_dup2 GET'd exactly 3 times (dedup works for resume+continue)");
    assertEq(Canvas._executeCallCount(), 0, "0 POST calls");
  }

  console.log("  PASS");
}

// ============================================================
// Test 16: Max concurrency <= limit, all non-terminal tasks processed
// ============================================================
async function test_16_max_concurrency_bounded() {
  console.log("=== test_16_max_concurrency_bounded ===");
  const Canvas = makeMockCanvas({
    // Return queued for first 2 calls, then failed (terminal) — ensures workers overlap
    getShotJobByCallCount: (jobId, callCount) => {
      if (callCount <= 2) return { status: "ok", job: { status: "queued" } };
      return { status: "ok", job: { status: "failed", error: "done" } };
    },
  });
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);

  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // Add 5 non-terminal tasks (shot 1 + 4 more)
  for (let i = 1; i <= 5; i++) {
    if (i <= wb.data.generationShots.length) {
      wb.data.generationShots[i - 1].job_id = "job_batch_" + i;
      wb.data.generationShots[i - 1].status = "\u6267\u884c\u4e2d\u2026";
    } else {
      wb.data.generationShots.push({
        shot_id: i, job_id: "job_batch_" + i, status: "queued",
        processing: "generate_replace", start_time: (i - 1) * 5, end_time: i * 5,
        duration: 5, plan_id: "plan_test_001",
      });
    }
  }
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  await actions.resumeWorkbenchShotJobs();
  await flushTimers();

  const stats = actions._getResumeStats();
  assertEq(stats.total, 5, "5 tasks collected");
  assert(stats.maxConcurrent <= 3, "max concurrency <= 3 (got " + stats.maxConcurrent + ")");
  assert(stats.maxConcurrent >= 1, "at least 1 concurrent (got " + stats.maxConcurrent + ")");
  assertEq(stats.processed, 5, "all 5 tasks processed");

  const jobCountByJob = Canvas._getJobCountByJob();
  for (let i = 1; i <= 5; i++) {
    const key = "job_batch_" + i;
    assert(jobCountByJob[key] === 3, "job " + key + " GET'd exactly 3 times (2 queued + 1 failed)");
  }
  assertEq(Canvas._executeCallCount(), 0, "0 POST calls");

  console.log("  PASS");
}

// ============================================================
// Test 17: Missing storyboard/video produces input_blockers, blocks generation
// ============================================================
async function test_17_input_blockers_block_generation() {
  console.log("=== test_17_input_blockers_block_generation ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const plan = Canvas._getPlan();

  // Start with just strategy (no analyze, no video) → blockers for storyboard and video
  const strat = makeStrategyNode(plan);
  Canvas.store.state.nodes = [strat];
  Canvas.store.state.edges = [];

  // Create a workbench and sync
  const wb = Canvas.store.addNode("editing_workbench", 200, 100, {
    title: "blocked wb", generationShots: [], generationSettings: {},
    edl: actions.createDefaultEdl(),
  });
  Canvas.store.addEdge(strat.id, "plan", wb.id, "plan");
  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);

  // Should have input_blockers for missing storyboard and video
  const blockers = freshWb.data.input_blockers || [];
  const blockerKeys = blockers.map(b => b.key);
  assert(blockerKeys.includes("storyboard"), "has storyboard blocker");
  assert(blockerKeys.includes("video"), "has video blocker");
  // Plan has generate_replace shots but no product images connected → product_image blocker
  assert(blockerKeys.includes("product_image"), "has product_image blocker");

  // Single shot generation should be blocked (0 POST)
  Canvas._resetCounters();
  const genResult = await actions.generateWorkbenchShot(freshWb, 1, false);
  assert(!genResult.ok, "generateWorkbenchShot blocked by input_blockers");
  assertEq(Canvas._executeCallCount(), 0, "0 POST calls when blocked (single)");

  // Batch generation should also be blocked (0 POST)
  Canvas._resetCounters();
  const batchResult = await actions.batchGenerateWorkbench(freshWb);
  assert(!batchResult.ok, "batchGenerateWorkbench blocked by input_blockers");
  assertEq(Canvas._executeCallCount(), 0, "0 POST calls when blocked (batch)");

  // Now fix: add analyze with storyboard, video with token, connect to workbench
  const analyze = makeAnalyzeNode([
    { shot_id: 1, visual_summary: "hand showing bracelet", start_time: 0, end_time: 5 },
    { shot_id: 2, visual_summary: "product display", start_time: 5, end_time: 10 },
  ]);
  Canvas.store.state.nodes.push(analyze);
  Canvas.store.state.edges.push(
    { source: analyze.id, sourceHandle: "storyboard", target: strat.id, targetHandle: "storyboard" },
  );

  const video = makeVideoNode("/asset:" + "b".repeat(32));
  Canvas.store.state.nodes.push(video);
  Canvas.store.state.edges.push(
    { source: video.id, sourceHandle: "video", target: analyze.id, targetHandle: "video" },
    { source: video.id, sourceHandle: "video", target: wb.id, targetHandle: "video" },
  );
  Canvas.store.state.edges.push(
    { source: analyze.id, sourceHandle: "storyboard", target: wb.id, targetHandle: "storyboard" },
  );

  // Add product image node
  const imgNode = Canvas.store.addNode("image_ref", 0, 200, {
    imagePath: "/asset:" + "c".repeat(32),
    assetId: "c".repeat(32),
    url: "https://cdn.example.com/product.jpg",
    name: "product image",
  });
  Canvas.store.addEdge(imgNode.id, "image", wb.id, "image");

  // Re-sync
  actions.createOrSyncWorkbenchFromPlan(strat, wb);
  const fixedWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
  const fixedBlockers = fixedWb.data.input_blockers || [];
  assertEq(fixedBlockers.length, 0, "all blockers cleared after inputs fixed");

  console.log("  PASS");
}

// ============================================================
// Test 18: 6 distinct jobs, 2 concurrent resume calls → global max GET concurrency <= 3
// ============================================================
async function test_18_concurrent_resume_global_cap() {
  console.log("=== test_18_concurrent_resume_global_cap ===");
  const Canvas = makeMockCanvas({
    trackGetConcurrency: true,
    // Terminal on first GET so each job is polled exactly once.
    getShotJobResponse: { status: "ok", job: { status: "failed", error: "done" } },
  });
  const actions = loadActions(Canvas);
  const { strat } = setupFullGraph(Canvas, Canvas._getPlan(), []);
  actions.autoCreateDownstreamChain(strat);
  const wb = Canvas.store.state.nodes.find(n => n.type === "editing_workbench");

  // 6 distinct non-terminal jobs
  for (let i = 1; i <= 6; i++) {
    if (i <= wb.data.generationShots.length) {
      wb.data.generationShots[i - 1].job_id = "job_cap_" + i;
      wb.data.generationShots[i - 1].status = "执行中…";
      wb.data.generationShots[i - 1].processing = "generate_replace";
    } else {
      wb.data.generationShots.push({
        shot_id: i, job_id: "job_cap_" + i, status: "queued",
        processing: "generate_replace", start_time: (i - 1) * 5, end_time: i * 5,
        duration: 5, plan_id: "plan_test_001",
      });
    }
  }
  Canvas.store.updateNode(wb.id, { generationShots: wb.data.generationShots });

  // Two concurrent resume calls — single-flight must collapse them into ONE batch.
  await Promise.all([
    actions.resumeWorkbenchShotJobs(),
    actions.resumeWorkbenchShotJobs(),
  ]);
  await flushTimers();

  const stats = actions._getResumeStats();
  assertEq(stats.total, 6, "6 tasks collected");
  assertEq(stats.processed, 6, "all 6 tasks processed");
  assert(Canvas._getJobMaxLive() <= 3, "global max GET concurrency <= 3 (got " + Canvas._getJobMaxLive() + ")");
  assert(Canvas._getJobMaxLive() >= 3, "global max GET concurrency reached the 3-worker cap (got " + Canvas._getJobMaxLive() + ")");
  assertEq(Canvas._executeCallCount(), 0, "0 POST calls (resume is GET-only)");

  const jobCountByJob = Canvas._getJobCountByJob();
  for (let i = 1; i <= 6; i++) {
    const key = "job_cap_" + i;
    assert(jobCountByJob[key] === 1, "job " + key + " GET'd exactly once (no duplicate polling)");
  }
  console.log("  PASS");
}

// ============================================================
// Test 19: real-time blocker changes (product_image / video / storyboard add/remove)
// ============================================================
async function test_19_realtime_blocker_changes() {
  console.log("=== test_19_realtime_blocker_changes ===");
  const Canvas = makeMockCanvas();
  const actions = loadActions(Canvas);
  const { wb, video, analyze, img } = setupConnectedWorkbench(Canvas, actions);
  const state = Canvas.store.state;

  // All connected → no blockers
  let blockers = actions.getWorkbenchInputBlockers(wb);
  assertEq(blockers.length, 0, "no blockers when all inputs connected");

  // --- product_image: remove → appears; add back → clears ---
  removeEdge(state, img.id, "image", wb.id, "image");
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(hasBlocker(blockers, "product_image"), "product_image blocker after removing image edge");
  state.edges.push({ source: img.id, sourceHandle: "image", target: wb.id, targetHandle: "image" });
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(!hasBlocker(blockers, "product_image"), "product_image blocker cleared immediately after re-adding image edge (no re-sync)");

  // --- video: remove → appears; add back → clears ---
  removeEdge(state, video.id, "video", wb.id, "video");
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(hasBlocker(blockers, "video"), "video blocker after removing video edge");
  state.edges.push({ source: video.id, sourceHandle: "video", target: wb.id, targetHandle: "video" });
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(!hasBlocker(blockers, "video"), "video blocker cleared immediately after re-adding video edge (no re-sync)");

  // --- storyboard: remove → appears; add back → clears ---
  removeEdge(state, analyze.id, "storyboard", wb.id, "storyboard");
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(hasBlocker(blockers, "storyboard"), "storyboard blocker after removing storyboard edge");
  state.edges.push({ source: analyze.id, sourceHandle: "storyboard", target: wb.id, targetHandle: "storyboard" });
  blockers = actions.getWorkbenchInputBlockers(wb);
  assert(!hasBlocker(blockers, "storyboard"), "storyboard blocker cleared immediately after re-adding storyboard edge (no re-sync)");

  console.log("  PASS");
}

// ============================================================
// Test 20: single + batch generation use LIVE blockers (not stale persistent value)
// ============================================================
async function test_20_stale_and_empty_persistent_blockers() {
  console.log("=== test_20_stale_and_empty_persistent_blockers ===");

  // Case A: stale persistent blocker present, but current edges complete → NOT blocked, POST happens
  {
    // Single shot (fresh workbench, shot 1 pending)
    const Canvas = makeMockCanvas();
    const actions = loadActions(Canvas);
    const { wb } = setupConnectedWorkbench(Canvas, actions);
    Canvas.store.updateNode(wb.id, { input_blockers: [{ key: "video", message: "stale" }] });
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    assertEq(actions.getWorkbenchInputBlockers(freshWb).length, 0, "live blockers empty despite stale persistent (single)");
    Canvas._resetCounters();
    const r = await actions.generateWorkbenchShot(freshWb, 1, false);
    assert(r.ok, "single generate not blocked by stale persistent blocker");
    assert(Canvas._executeCallCount() > 0, "single generate POSTed (not blocked)");

    // Batch (fresh workbench so shot 1 is still pending and actually gets generated)
    const Canvas2 = makeMockCanvas({ autoConfirmModal: true });
    const actions2 = loadActions(Canvas2);
    const { wb: wb2 } = setupConnectedWorkbench(Canvas2, actions2);
    Canvas2.store.updateNode(wb2.id, { input_blockers: [{ key: "video", message: "stale" }] });
    const freshWb2 = Canvas2.store.state.nodes.find(n => n.id === wb2.id);
    assertEq(actions2.getWorkbenchInputBlockers(freshWb2).length, 0, "live blockers empty despite stale persistent (batch)");
    Canvas2._resetCounters();
    const rb = await actions2.batchGenerateWorkbench(freshWb2);
    assert(Canvas2._executeCallCount() > 0, "batch generate POSTed (not blocked by stale persistent)");
    assert(!rb.reason || !String(rb.reason).startsWith("输入阻塞"), "batch reason is not a blocker reason");
  }

  // Case B: empty persistent blocker, but current edges missing → blocked, 0 POST
  {
    const Canvas = makeMockCanvas({ autoConfirmModal: true });
    const actions = loadActions(Canvas);
    const { wb, video } = setupConnectedWorkbench(Canvas, actions);
    Canvas.store.updateNode(wb.id, { input_blockers: [] });
    const freshWb = Canvas.store.state.nodes.find(n => n.id === wb.id);
    // Remove the video edge WITHOUT re-syncing → live missing but persistent array is empty
    removeEdge(Canvas.store.state, video.id, "video", wb.id, "video");
    assert(hasBlocker(actions.getWorkbenchInputBlockers(freshWb), "video"), "live video blocker despite empty persistent");

    Canvas._resetCounters();
    const r2 = await actions.generateWorkbenchShot(freshWb, 1, false);
    assert(!r2.ok, "single generate blocked by live missing video edge");
    assertEq(Canvas._executeCallCount(), 0, "0 POST when live blocked (single)");

    Canvas._resetCounters();
    const rb2 = await actions.batchGenerateWorkbench(freshWb);
    assert(!rb2.ok, "batch generate blocked by live missing video edge");
    assertEq(Canvas._executeCallCount(), 0, "0 POST when live blocked (batch)");
  }

  console.log("  PASS");
}

// ---- Runner ----
async function main() {
  const tests = [
    test_1_auto_create_only_workbench,
    test_2_idempotent_sync,
    test_3_signature_preserves_across_plan_id,
    test_4_edl_source_offset,
    test_5_resume_all_non_terminal,
    test_6_continue_resume_strict_validation,
    test_7_same_validation_function,
    test_8_null_safety_no_crash,
    test_9_preserve_old_on_failure,
    test_10_preserve_running_only_job_id,
    test_11_signature_change_only_corresponding,
    test_12_no_signature_incomplete_not_valid,
    test_13_gensettings_incremental_fill,
    test_14_two_workbenches_same_shot_id,
    test_15_concurrent_resume_no_duplicate,
    test_16_max_concurrency_bounded,
    test_17_input_blockers_block_generation,
    test_18_concurrent_resume_global_cap,
    test_19_realtime_blocker_changes,
    test_20_stale_and_empty_persistent_blockers,
  ];
  for (const t of tests) {
    try {
      await t();
    } catch (e) {
      // error already printed
    }
  }
  console.log("\n" + "=".repeat(40));
  console.log(`Results: ${passed} passed, ${failed} failed`);
  if (failed > 0) process.exit(1);
}

main();
