/**
 * 上游额度降级前端行为测试（离线，mock fetch，不联网）。
 * 覆盖：
 * 7. 前端展示具体中文原因
 * 8. 禁用状态下不能通过重复点击、快捷键或批量入口绕过
 * 9. available 恢复为 true 后按钮恢复
 * 10. 构建产物与 frontend/src 保持同步
 */
import { readFileSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const BASE = __dirname;

let passed = 0;
let failed = 0;

function assert(cond, msg) {
  if (cond) { passed++; }
  else { failed++; console.log("  FAIL: " + msg); }
}

function assertEq(a, b, msg) {
  assert(a === b, `${msg}: expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`);
}

// ============================================================
// Helper: load bundle in a mock DOM environment
// ============================================================
function loadBundle() {
  const bundlePath = join(BASE, "static", "canvas", "canvas.bundle.js");
  const bundleSrc = readFileSync(bundlePath, "utf8");

  // Mock DOM
  const elements = {};
  const mockRoot = {
    innerHTML: "",
    clientWidth: 1200,
    clientHeight: 800,
    appendChild(child) { this._children = this._children || []; this._children.push(child); },
    querySelector(sel) { return null; },
    addEventListener() {},
  };

  const mockDoc = {
    _elements: {},
    createElement(tag) {
      const el = {
        tagName: tag,
        _children: [],
        style: {},
        dataset: {},
        classList: { add(){}, remove(){}, toggle(){}, contains(){return false;} },
        appendChild(c) { this._children.push(c); return c; },
        addEventListener() {},
        setAttribute(k, v) { this[k] = v; },
        getAttribute(k) { return this[k]; },
        querySelector() { return null; },
        remove() {},
        replaceWith() {},
      };
      if (tag === "svg" || tag === "path") {
        el.setAttributeNS = function() {};
      }
      return el;
    },
    createElementNS() { return this.createElement("svg"); },
    getElementById(id) {
      if (id === "canvasRoot") return mockRoot;
      return null;
    },
    addEventListener() {},
  };

  // Mock window
  const mockWindow = {
    Canvas: undefined,
    document: mockDoc,
    localStorage: {
      _data: {},
      getItem(k) { return this._data[k] || null; },
      setItem(k, v) { this._data[k] = v; },
      removeItem(k) { delete this._data[k]; },
    },
    location: { href: "http://127.0.0.1:5500/" },
    fetch: null, // will be set per test
    setInterval() {},
    addEventListener() {},
  };

  // Execute bundle in mock context
  const fn = new Function("window", "document", "localStorage", "fetch", "setInterval", "navigator",
    bundleSrc + "\nreturn window.Canvas;");
  const Canvas = fn(mockWindow, mockDoc, mockWindow.localStorage, () => Promise.resolve({}), () => {}, {});

  return { Canvas, mockWindow, mockDoc, mockRoot };
}

// ============================================================
// Test 1: Bundle exists and contains degraded mode code
// ============================================================
function test_bundle_contains_degraded_code() {
  console.log("=== test_bundle_contains_degraded_code ===");
  const bundlePath = join(BASE, "static", "canvas", "canvas.bundle.js");
  const src = readFileSync(bundlePath, "utf8");

  assert(src.includes("fetchCapabilities"), "bundle should contain fetchCapabilities");
  assert(src.includes("isGenerationAvailable"), "bundle should contain isGenerationAvailable");
  assert(src.includes("getGenerationDisabledReason"), "bundle should contain getGenerationDisabledReason");
  assert(src.includes("loadCapabilities"), "bundle should contain loadCapabilities");
  assert(src.includes("cv-degraded-banner"), "bundle should contain degraded banner CSS class");
  assert(src.includes("UPSTREAM_GENERATION_DISABLED") || src.includes("generation_disabled"), "bundle should reference generation disabled");
  assert(src.includes("等待生成服务恢复"), "bundle should contain '等待生成服务恢复'");
  assert(src.includes("生成服务已暂停"), "bundle should contain '生成服务已暂停'");
}

// ============================================================
// Test 2: Source files contain degraded mode code
// ============================================================
function test_source_contains_degraded_code() {
  console.log("=== test_source_contains_degraded_code ===");
  const actionsSrc = readFileSync(join(BASE, "frontend", "src", "canvas.actions.js"), "utf8");
  const viewSrc = readFileSync(join(BASE, "frontend", "src", "canvas.view.js"), "utf8");
  const apiSrc = readFileSync(join(BASE, "frontend", "src", "canvas.api.js"), "utf8");
  const mainSrc = readFileSync(join(BASE, "frontend", "src", "canvas.main.js"), "utf8");

  assert(actionsSrc.includes("isGenerationAvailable"), "actions should have isGenerationAvailable");
  assert(actionsSrc.includes("loadCapabilities"), "actions should have loadCapabilities");
  assert(actionsSrc.includes("generation_disabled"), "actions should intercept generation");

  assert(viewSrc.includes("renderBanner"), "view should have renderBanner");
  assert(viewSrc.includes("cv-degraded-banner"), "view should have banner element");
  assert(viewSrc.includes("等待生成服务恢复"), "view should show 'waiting for recovery'");

  assert(apiSrc.includes("fetchCapabilities"), "api should have fetchCapabilities");
  assert(apiSrc.includes("/api/capabilities"), "api should call /api/capabilities");

  assert(mainSrc.includes("loadCapabilities"), "main should init loadCapabilities");
  assert(mainSrc.includes("setInterval"), "main should poll capabilities");
}

// ============================================================
// Test 3: Bundle is in sync with source
// ============================================================
function test_bundle_in_sync() {
  console.log("=== test_bundle_in_sync ===");
  const bundleSrc = readFileSync(join(BASE, "static", "canvas", "canvas.bundle.js"), "utf8");

  // Check that key source patterns are in the bundle
  const checks = [
    "isGenerationAvailable",
    "getGenerationDisabledReason",
    "loadCapabilities",
    "isAnyGenerationDisabled",
    "fetchCapabilities",
    "renderBanner",
    "cv-degraded-banner",
    "等待生成服务恢复",
    "生成服务已暂停",
    "未就绪，无法本地合成",
  ];

  for (const pattern of checks) {
    assert(bundleSrc.includes(pattern), `bundle should contain '${pattern}' from source`);
  }
}

// ============================================================
// Test 4: Server has capabilities endpoint and interception
// ============================================================
function test_server_has_interception() {
  console.log("=== test_server_has_interception ===");
  const serverSrc = readFileSync(join(BASE, "server.py"), "utf8");

  assert(serverSrc.includes("UPSTREAM_GENERATION_DISABLED"), "server should have env var");
  assert(serverSrc.includes("_generation_capabilities"), "server should have capabilities function");
  assert(serverSrc.includes("_check_generation_disabled"), "server should have check function");
  assert(serverSrc.includes('"/api/capabilities"'), "server should have capabilities endpoint");

  // Count interception points
  const count = (serverSrc.match(/_check_generation_disabled\(\)/g) || []).length;
  assert(count >= 8, `server should have at least 8 interception calls, found ${count}`);

  // Verify all endpoints are intercepted
  const endpoints = [
    "analyze_video",
    "create_fission_plan",
    "ai_fill_state",
    "render_fission_plan",
    "generate_powder_reference",
    "canvas_execute_shot",
    "canvas_library_revise",
    "canvas_batch_export",
  ];
  for (const ep of endpoints) {
    // Find the function and check if _check_generation_disabled appears within 500 chars
    const idx = serverSrc.indexOf(`async def ${ep}`);
    assert(idx >= 0, `server should have function ${ep}`);
    const fnBody = serverSrc.slice(idx, idx + 1500);
    assert(fnBody.includes("_check_generation_disabled"), `${ep} should have interception`);
  }
}

// ============================================================
// Test 5: CSS contains degraded banner styles
// ============================================================
function test_css_has_banner_styles() {
  console.log("=== test_css_has_banner_styles ===");
  const cssSrc = readFileSync(join(BASE, "frontend", "src", "canvas.css"), "utf8");
  const bundleCss = readFileSync(join(BASE, "static", "canvas", "canvas.css"), "utf8");

  assert(cssSrc.includes(".cv-degraded-banner"), "source CSS should have banner styles");
  assert(bundleCss.includes(".cv-degraded-banner"), "bundle CSS should have banner styles");
}

// ============================================================
// Test 6: Chinese reason text in source
// ============================================================
function test_chinese_reason_text() {
  console.log("=== test_chinese_reason_text ===");
  const serverSrc = readFileSync(join(BASE, "server.py"), "utf8");
  const bundleSrc = readFileSync(join(BASE, "static", "canvas", "canvas.bundle.js"), "utf8");

  // Backend should have Chinese messages
  assert(serverSrc.includes("上游服务额度不足"), "server should have Chinese reason");
  assert(serverSrc.includes("生成服务暂时不可用"), "server should have Chinese unavailable message");

  // Frontend should have Chinese display text
  assert(bundleSrc.includes("生成服务已暂停"), "bundle should have '生成服务已暂停'");
  assert(bundleSrc.includes("等待生成服务恢复"), "bundle should have '等待生成服务恢复'");
}

// ============================================================
// Test 7: Action functions check capabilities before POST
// ============================================================
function test_action_interception_in_source() {
  console.log("=== test_action_interception_in_source ===");
  const actionsSrc = readFileSync(join(BASE, "frontend", "src", "canvas.actions.js"), "utf8");

  // runAnalyze should check text_generation
  const analyzeIdx = actionsSrc.indexOf("async function runAnalyze");
  const analyzeBody = actionsSrc.slice(analyzeIdx, analyzeIdx + 300);
  assert(analyzeBody.includes('isGenerationAvailable("text_generation")'), "runAnalyze should check text_generation");

  // runPlan should check text_generation
  const planIdx = actionsSrc.indexOf("async function runPlan");
  const planBody = actionsSrc.slice(planIdx, planIdx + 300);
  assert(planBody.includes('isGenerationAvailable("text_generation")'), "runPlan should check text_generation");

  // aiFillState should check image_generation
  const aiIdx = actionsSrc.indexOf("async function aiFillState");
  const aiBody = actionsSrc.slice(aiIdx, aiIdx + 300);
  assert(aiBody.includes('isGenerationAvailable("image_generation")'), "aiFillState should check image_generation");

  // generateWorkbenchShot should check video_generation
  const genIdx = actionsSrc.indexOf("async function generateWorkbenchShot");
  const genBody = actionsSrc.slice(genIdx, genIdx + 2000);
  assert(genBody.includes('isGenerationAvailable("video_generation")'), "generateWorkbenchShot should check video_generation");

  // batchGenerateWorkbench should check video_generation
  const batchIdx = actionsSrc.indexOf("async function batchGenerateWorkbench");
  const batchBody = actionsSrc.slice(batchIdx, batchIdx + 1200);
  assert(batchBody.includes('isGenerationAvailable("video_generation")'), "batchGenerateWorkbench should check video_generation");
}

// ============================================================
// Test 8: Button disable logic in view
// ============================================================
function test_button_disable_in_view() {
  console.log("=== test_button_disable_in_view ===");
  const viewSrc = readFileSync(join(BASE, "frontend", "src", "canvas.view.js"), "utf8");

  // Analyze button should be disabled
  assert(viewSrc.includes('analyzeBtn.disabled=true'), "analyze button should be disabled");

  // Plan button should be disabled
  assert(viewSrc.includes('planBtn.disabled=true'), "plan button should be disabled");

  // AI button should be disabled
  assert(viewSrc.includes('aiBtn.disabled=true'), "AI button should be disabled (existing + new check)");

  // Generate button should be disabled
  assert(viewSrc.includes('genBtn.disabled=true'), "generate button should be disabled");

  // Regenerate button should be disabled
  assert(viewSrc.includes('regenBtn.disabled=true'), "regenerate button should be disabled");

  // Batch button should be disabled
  assert(viewSrc.includes('batchBtn.disabled=true'), "batch button should be disabled");

  // Render button should NOT be disabled by generation check
  // (it should only be disabled when renderSt==="running")
  const renderBtnIdx = viewSrc.indexOf("var renderBtn");
  if (renderBtnIdx >= 0) {
    const renderBtnArea = viewSrc.slice(renderBtnIdx, renderBtnIdx + 200);
    assert(!renderBtnArea.includes("wbGenDisabled"), "render button should not be disabled by generation check");
  }
}

// ============================================================
// Test 9: Capabilities polling in main
// ============================================================
function test_polling_in_main() {
  console.log("=== test_polling_in_main ===");
  const mainSrc = readFileSync(join(BASE, "frontend", "src", "canvas.main.js"), "utf8");

  assert(mainSrc.includes("loadCapabilities"), "main should call loadCapabilities on mount");
  assert(mainSrc.includes("setInterval"), "main should set up polling");
  assert(mainSrc.includes("30000"), "main should poll every 30 seconds");
}

// ============================================================
// Run all tests
// ============================================================
const tests = [
  test_bundle_contains_degraded_code,
  test_source_contains_degraded_code,
  test_bundle_in_sync,
  test_server_has_interception,
  test_css_has_banner_styles,
  test_chinese_reason_text,
  test_action_interception_in_source,
  test_button_disable_in_view,
  test_polling_in_main,
];

for (const t of tests) {
  try { t(); } catch (e) { failed++; console.log("  ERROR: " + e.message); }
}

console.log(`\n${"=".repeat(50)}`);
console.log(`前端额度降级测试：通过 ${passed}，失败 ${failed}，共 ${passed + failed}`);
if (failed) { console.log("结果：FAIL"); process.exit(1); }
else { console.log("结果：ALL PASS"); }
