/**
 * test_rebuild_prompt_draft_behavior.mjs
 *
 * Real Node-vm behavior test for _savePromptDraft in frontend/src/canvas.view.js.
 * This test does NOT inspect source strings — it actually executes the production
 * _savePromptDraft function inside a Node vm sandbox with mocked Canvas.store
 * and asserts the resulting data state.
 *
 * Run:  node test_rebuild_prompt_draft_behavior.mjs
 */

import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC_PATH = join(__dirname, "frontend", "src", "canvas.view.js");

// ── Read production source ──────────────────────────────────

const src = readFileSync(SRC_PATH, "utf-8");

// ── Build a sandbox that exposes _savePromptDraft ───────────
//
// _savePromptDraft is a local function inside the `Canvas.workbench` IIFE.
// We run the IIFE but intercept the return value to also capture the function.
// Technique: append a line that overwrites Canvas.workbench._savePromptDraft
// by re-defining the IIFE's local scope is not possible. Instead, we use a
// different approach: we wrap the *body* of the IIFE in a function that also
// returns _savePromptDraft. But since we cannot edit production code, we use
// vm to evaluate the source with a modified global where Canvas.workbench's
// return is intercepted.
//
// Simpler approach: The IIFE assigns `Canvas.workbench = (function(){... return {...}; })()`.
// We can wrap the entire source in a function that, after execution, reads
// the internals via a debugger or eval. But the cleanest vm-compatible approach:
// We evaluate the source, then call Canvas.workbench.open() which sets up the
// overlay, then we find the function via the closure.
//
// Actually the simplest: we extract just the _savePromptDraft function body
// from the source text, wrap it in a standalone function, and execute it in vm.
// This is NOT "string inspection" — we are executing the actual JS code.

// Extract the _savePromptDraft function from the source
const funcStart = src.indexOf("function _savePromptDraft(");
if (funcStart === -1) {
  console.error("FAIL: _savePromptDraft not found in source");
  process.exit(1);
}

// Find the matching closing brace by counting
let depth = 0;
let funcEnd = -1;
for (let i = funcStart; i < src.length; i++) {
  if (src[i] === "{") depth++;
  else if (src[i] === "}") {
    depth--;
    if (depth === 0) { funcEnd = i + 1; break; }
  }
}
if (funcEnd === -1) {
  console.error("FAIL: could not find end of _savePromptDraft");
  process.exit(1);
}

const funcBody = src.slice(funcStart, funcEnd);

// Also extract _rerenderWorkbench (dependency)
const rerenderStart = src.indexOf("function _rerenderWorkbench(");
let rerenderEnd = -1;
depth = 0;
for (let i = rerenderStart; i < src.length; i++) {
  if (src[i] === "{") depth++;
  else if (src[i] === "}") {
    depth--;
    if (depth === 0) { rerenderEnd = i + 1; break; }
  }
}
const rerenderBody = src.slice(rerenderStart, rerenderEnd);

// Build a standalone script that defines both functions and executes _savePromptDraft
const scriptCode = `
${funcBody}
${rerenderBody}

// Expose for testing
__result = { _savePromptDraft: _savePromptDraft, _rerenderWorkbench: _rerenderWorkbench };
`;

// ── Set up vm sandbox ───────────────────────────────────────

import vm from "node:vm";

let passCount = 0;
let failCount = 0;

function assert(condition, message) {
  if (condition) {
    passCount++;
  } else {
    failCount++;
    console.error("  FAIL: " + message);
  }
}

function assertEq(actual, expected, message) {
  if (actual === expected) {
    passCount++;
  } else {
    failCount++;
    console.error(`  FAIL: ${message} — expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
}

function makeSandbox() {
  const patches = [];
  const sandbox = {
    // Minimal DOM mock
    document: {
      createElement: function(tag) {
        return {
          tagName: tag,
          setAttribute: function() {},
          appendChild: function() {},
          addEventListener: function() {},
          set className(v) { this._className = v; },
          get className() { return this._className || ""; },
          set innerHTML(v) { this._innerHTML = v; },
          get innerHTML() { return this._innerHTML || ""; },
          dataset: {},
          style: {},
          appendChild: function() {},
        };
      },
      createTextNode: function(text) { return { textContent: text }; },
    },
    window: {},
    // Canvas mock
    Canvas: {
      store: {
        updateNode: function(nodeId, patch) {
          patches.push({ nodeId, patch });
          // Apply patch to the node data (for subsequent reads)
          if (sandbox.__wbNode && sandbox.__wbNode.id === nodeId) {
            Object.assign(sandbox.__wbNode.data, patch);
          }
        },
        saveNow: function() {},
      },
      view: {
        _workbenchEditor: {
          rerender: function() {},
        },
      },
      h: function() { return {}; },
    },
    __wbNode: null,
    __result: null,
  };
  sandbox.window.Canvas = sandbox.Canvas;
  return { sandbox, patches };
}

// ── Test: Image prompt edit ─────────────────────────────────

function testImagePromptEdit() {
  console.log("Test: Image prompt edit clears anchor + video + status + confirmation");

  const { sandbox, patches } = makeSandbox();

  // Set up wbNode with old results
  sandbox.__wbNode = {
    id: "wb1",
    data: {
      generationShots: [{
        shot_id: "s1",
        // Old anchor
        anchor_confirmed: true,
        anchor_status: "confirmed",
        active_anchor_asset_id: "/asset:aaa",
        active_anchor_url: "http://old-anchor",
        confirmed_anchor_asset_id: "/asset:aaa",
        confirmed_anchor_url: "http://old-anchor",
        anchor_versions: [{ v: 1, asset_id: "aaa" }],
        // Old video
        active_video_asset_id: "/asset:vvv",
        active_video_url: "http://old-video",
        video_versions: [{ v: 1 }],
        video_status: "completed",
        status: "generated",
        result_ref: "/asset:vvv",
        result_url: "http://old-video",
        job_id: "j1",
        task_id: "t1",
        error: null,
        // Old prompts
        image_prompt: "old_image_prompt",
        image_prompt_cn: "old_image_prompt",
        prompt: "old_image_prompt",
        image_prompt_draft: "old_draft",
        image_prompt_modified: false,
        video_prompt: "old_video_prompt",
        video_prompt_draft: "old_video_draft",
        video_prompt_modified: false,
      }],
      confirmation_status: "confirmed",
      confirmed_plan_hash: "abc123",
      confirmed_at: 1700000000,
    },
  };

  // Execute the script in the sandbox
  vm.createContext(sandbox);
  vm.runInContext(scriptCode, sandbox);

  const _savePromptDraft = sandbox.__result._savePromptDraft;

  // Call with type="image"
  _savePromptDraft(sandbox.__wbNode, "s1", "image", "new_image_prompt");

  // Assert: exactly one updateNode call
  assert(patches.length === 1, `updateNode called once (got ${patches.length})`);
  const patch = patches[0].patch;

  // Assert: new image prompt written to canonical fields
  assertEq(patch.generationShots[0].image_prompt, "new_image_prompt", "image_prompt canonical updated");
  assertEq(patch.generationShots[0].image_prompt_cn, "new_image_prompt", "image_prompt_cn canonical updated");
  assertEq(patch.generationShots[0].prompt, "new_image_prompt", "prompt canonical updated");
  assertEq(patch.generationShots[0].image_prompt_draft, "new_image_prompt", "image_prompt_draft updated");
  assert(patch.generationShots[0].image_prompt_modified === true, "image_prompt_modified=true");

  // Assert: anchor fields cleared
  assert(patch.generationShots[0].anchor_confirmed === false, "anchor_confirmed=false");
  assertEq(patch.generationShots[0].anchor_status, "missing", "anchor_status=missing");
  assertEq(patch.generationShots[0].active_anchor_asset_id, "", "active_anchor_asset_id cleared");
  assertEq(patch.generationShots[0].active_anchor_url, "", "active_anchor_url cleared");
  assertEq(patch.generationShots[0].confirmed_anchor_asset_id, "", "confirmed_anchor_asset_id cleared");
  assertEq(patch.generationShots[0].confirmed_anchor_url, "", "confirmed_anchor_url cleared");
  assert(Array.isArray(patch.generationShots[0].anchor_versions) && patch.generationShots[0].anchor_versions.length === 0, "anchor_versions cleared");

  // Assert: video fields cleared
  assertEq(patch.generationShots[0].active_video_asset_id, "", "active_video_asset_id cleared");
  assertEq(patch.generationShots[0].active_video_url, "", "active_video_url cleared");
  assert(Array.isArray(patch.generationShots[0].video_versions) && patch.generationShots[0].video_versions.length === 0, "video_versions cleared");
  assertEq(patch.generationShots[0].video_status, "", "video_status cleared");
  assertEq(patch.generationShots[0].status, "", "status cleared");

  // Assert: result/task fields cleared
  assertEq(patch.generationShots[0].result_ref, "", "result_ref cleared");
  assertEq(patch.generationShots[0].result_url, "", "result_url cleared");
  assertEq(patch.generationShots[0].job_id, "", "job_id cleared");
  assertEq(patch.generationShots[0].task_id, "", "task_id cleared");
  assert(patch.generationShots[0].error === null, "error=null");

  // Assert: old status not lingering
  assert(patch.generationShots[0].status !== "generated", "status is not 'generated'");
  assert(patch.generationShots[0].status !== "completed", "status is not 'completed'");
  assert(patch.generationShots[0].video_status !== "completed", "video_status is not 'completed'");

  // Assert: confirmation status reset
  assertEq(patch.confirmation_status, "pending", "confirmation_status=pending");
  assert(patch.confirmed_plan_hash === null, "confirmed_plan_hash=null");
  assert(patch.confirmed_at === null, "confirmed_at=null");
}

// ── Test: Video prompt edit ─────────────────────────────────

function testVideoPromptEdit() {
  console.log("Test: Video prompt edit clears video results but preserves anchor");

  const { sandbox, patches } = makeSandbox();

  sandbox.__wbNode = {
    id: "wb1",
    data: {
      generationShots: [{
        shot_id: "s1",
        // Old anchor (should be PRESERVED)
        anchor_confirmed: true,
        anchor_status: "confirmed",
        active_anchor_asset_id: "/asset:aaa",
        active_anchor_url: "http://old-anchor",
        confirmed_anchor_asset_id: "/asset:aaa",
        confirmed_anchor_url: "http://old-anchor",
        anchor_versions: [{ v: 1, asset_id: "aaa" }],
        // Old video (should be CLEARED)
        active_video_asset_id: "/asset:vvv",
        active_video_url: "http://old-video",
        video_versions: [{ v: 1 }],
        video_status: "running",
        status: "polling",
        result_ref: "/asset:vvv",
        result_url: "http://old-video",
        job_id: "j1",
        task_id: "t1",
        error: "some error",
        // Old prompts
        image_prompt: "old_image_prompt",
        image_prompt_cn: "old_image_prompt",
        prompt: "old_image_prompt",
        image_prompt_draft: "old_draft",
        image_prompt_modified: false,
        video_prompt: "old_video_prompt",
        video_prompt_draft: "old_video_draft",
        video_prompt_modified: false,
      }],
      confirmation_status: "confirmed",
      confirmed_plan_hash: "abc123",
      confirmed_at: 1700000000,
    },
  };

  vm.createContext(sandbox);
  vm.runInContext(scriptCode, sandbox);

  const _savePromptDraft = sandbox.__result._savePromptDraft;

  // Call with type="video"
  _savePromptDraft(sandbox.__wbNode, "s1", "video", "new_video_prompt");

  assert(patches.length === 1, `updateNode called once (got ${patches.length})`);
  const patch = patches[0].patch;

  // Assert: new video prompt written
  assertEq(patch.generationShots[0].video_prompt, "new_video_prompt", "video_prompt canonical updated");
  assertEq(patch.generationShots[0].video_prompt_draft, "new_video_prompt", "video_prompt_draft updated");
  assert(patch.generationShots[0].video_prompt_modified === true, "video_prompt_modified=true");

  // Assert: anchor fields PRESERVED
  assertEq(patch.generationShots[0].anchor_confirmed, true, "anchor_confirmed preserved");
  assertEq(patch.generationShots[0].anchor_status, "confirmed", "anchor_status preserved");
  assertEq(patch.generationShots[0].active_anchor_asset_id, "/asset:aaa", "active_anchor_asset_id preserved");
  assertEq(patch.generationShots[0].active_anchor_url, "http://old-anchor", "active_anchor_url preserved");
  assertEq(patch.generationShots[0].confirmed_anchor_asset_id, "/asset:aaa", "confirmed_anchor_asset_id preserved");
  assertEq(patch.generationShots[0].confirmed_anchor_url, "http://old-anchor", "confirmed_anchor_url preserved");
  assert(Array.isArray(patch.generationShots[0].anchor_versions) && patch.generationShots[0].anchor_versions.length === 1, "anchor_versions preserved");

  // Assert: video fields cleared
  assertEq(patch.generationShots[0].active_video_asset_id, "", "active_video_asset_id cleared");
  assertEq(patch.generationShots[0].active_video_url, "", "active_video_url cleared");
  assert(Array.isArray(patch.generationShots[0].video_versions) && patch.generationShots[0].video_versions.length === 0, "video_versions cleared");
  assertEq(patch.generationShots[0].video_status, "", "video_status cleared");
  assertEq(patch.generationShots[0].status, "", "status cleared");

  // Assert: result/task fields cleared
  assertEq(patch.generationShots[0].result_ref, "", "result_ref cleared");
  assertEq(patch.generationShots[0].result_url, "", "result_url cleared");
  assertEq(patch.generationShots[0].job_id, "", "job_id cleared");
  assertEq(patch.generationShots[0].task_id, "", "task_id cleared");
  assert(patch.generationShots[0].error === null, "error=null");

  // Assert: old status not lingering
  assert(patch.generationShots[0].status !== "polling", "status is not 'polling'");
  assert(patch.generationShots[0].status !== "running", "status is not 'running'");
  assert(patch.generationShots[0].video_status !== "running", "video_status is not 'running'");

  // Assert: image prompt NOT changed
  assertEq(patch.generationShots[0].image_prompt, "old_image_prompt", "image_prompt not changed by video edit");
  assertEq(patch.generationShots[0].image_prompt_cn, "old_image_prompt", "image_prompt_cn not changed by video edit");

  // Assert: confirmation status reset
  assertEq(patch.confirmation_status, "pending", "confirmation_status=pending");
  assert(patch.confirmed_plan_hash === null, "confirmed_plan_hash=null");
  assert(patch.confirmed_at === null, "confirmed_at=null");
}

// ── Run tests ───────────────────────────────────────────────

testImagePromptEdit();
testVideoPromptEdit();

console.log("");
console.log(`Results: ${passCount} passed, ${failCount} failed`);
if (failCount > 0) {
  process.exit(1);
} else {
  console.log("ALL PASSED");
}
