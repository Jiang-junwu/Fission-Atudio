"""
前端脚本语法/构建测试和画布初始化烟雾测试。
覆盖：构建产物、语法、拖线菜单、分镜卡片、用户友好字段、strategy.plan菜单、幂等链路。
"""
import sys, os, re, subprocess, json, unittest

passed = 0
failed = 0

def assert_true(cond, msg):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print(f"  FAIL: {msg}"); raise AssertionError(msg)

def assert_eq(a, b, msg):
    assert_true(a == b, f"{msg}: expected {b}, got {a}")

def test_build():
    print("=== test_build ===")
    result = subprocess.run(["node", "build.mjs"], cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend"), capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
    assert_eq(result.returncode, 0, "build.mjs should succeed")
    assert_true("构建完成" in (result.stdout or ""), "should output 构建完成")

def test_bundle_exists():
    print("=== test_bundle_exists ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    css = os.path.join(base, "static", "canvas", "canvas.css")
    assert_true(os.path.isfile(bundle), "canvas.bundle.js exists")
    assert_true(os.path.isfile(css), "canvas.css exists")
    assert_true(os.path.getsize(bundle) > 10000, "bundle > 10KB")

def test_bundle_syntax():
    print("=== test_bundle_syntax ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    result = subprocess.run(["node", "--check", bundle], capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
    assert_eq(result.returncode, 0, f"node --check should pass: {result.stderr}")

def test_edge_hit_no_black_fill():
    print("=== test_edge_hit_no_black_fill ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_css = open(os.path.join(base, "frontend", "src", "canvas.css"), "r", encoding="utf-8").read()
    bundle_css = open(os.path.join(base, "static", "canvas", "canvas.css"), "r", encoding="utf-8").read()
    rule = re.search(r"\.cv-edge-hit\s*\{([^}]*)\}", src_css)
    assert_true(rule is not None, "source CSS has .cv-edge-hit rule")
    if rule:
        assert_true("fill:none" in rule.group(1).replace(" ", ""), ".cv-edge-hit has fill:none")
        assert_true("stroke-width:14" in rule.group(1).replace(" ", ""), ".cv-edge-hit has 14px hit width")

def test_analyze_done_640_width():
    print("=== test_analyze_done_640_width ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_css = open(os.path.join(base, "frontend", "src", "canvas.css"), encoding="utf-8").read()
    bdl_css = open(os.path.join(base, "static", "canvas", "canvas.css"), encoding="utf-8").read()
    assert_true(re.search(r"\.cv-node\.cv-node-analyze-done\s*\{[^}]*width:640px", src_css) is not None, "source CSS analyze-done width:640px")
    assert_true(re.search(r"\.cv-node\.cv-node-analyze-done\s*\{[^}]*width:640px", bdl_css) is not None, "built CSS analyze-done width:640px")

def test_drag_menu_exists():
    print("=== test_drag_menu_exists ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = open(os.path.join(base, "static", "canvas", "canvas.bundle.js"), "r", encoding="utf-8").read()
    src_interact = open(os.path.join(base, "frontend", "src", "canvas.interact.js"), "r", encoding="utf-8").read()
    assert_true("showDragMenu" in src_interact, "interact.js has showDragMenu")
    assert_true("cv-drag-menu" in bundle, "bundle has cv-drag-menu class")
    assert_true("AI拆解" in bundle, "bundle has AI拆解 menu item")
    assert_true("closeDragMenu" in src_interact, "interact.js has closeDragMenu")

def test_no_add_node_button():
    print("=== test_no_add_node_button ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_panel = open(os.path.join(base, "frontend", "src", "canvas.panel.js"), "r", encoding="utf-8").read()
    assert_true("添加节点 ▾" not in src_panel, "panel.js has no +添加节点 button")

def test_no_confirm_in_new_flow():
    print("=== test_no_confirm_in_new_flow ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_actions = open(os.path.join(base, "frontend", "src", "canvas.actions.js"), "r", encoding="utf-8").read()
    assert_true("autoCreateDownstreamChain" in src_actions, "actions.js has autoCreateDownstreamChain")
    func_start = src_actions.find("function autoCreateDownstreamChain")
    if func_start >= 0:
        func_end = src_actions.find("\n  return {", func_start)
        func_body = src_actions[func_start:func_end] if func_end > func_start else ""
        assert_true('"confirm"' not in func_body and "'confirm'" not in func_body, "autoCreateDownstreamChain does not create confirm nodes")

def test_thumbnail_url_in_analyze():
    print("=== test_thumbnail_url_in_analyze ===")
    base = os.path.dirname(os.path.abspath(__file__))
    server = open(os.path.join(base, "server.py"), "r", encoding="utf-8").read()
    assert_true("thumbnail_url" in server, "server.py has thumbnail_url")
    assert_true("analyze_thumbnails" in server, "server.py has analyze_thumbnails dir")

def test_user_friendly_fields():
    print("=== test_user_friendly_fields ===")
    base = os.path.dirname(os.path.abspath(__file__))
    server = open(os.path.join(base, "server.py"), "r", encoding="utf-8").read()
    assert_true("visual_summary" in server, "server.py has visual_summary")
    assert_true("shot_function" in server, "server.py has shot_function")
    assert_true("replacement_advice" in server, "server.py has replacement_advice")
    assert_true("analysis_status" in server, "server.py has analysis_status")

def test_no_technical_terms_in_frontend():
    print("=== test_no_technical_terms_in_frontend ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_view = open(os.path.join(base, "frontend", "src", "canvas.view.js"), "r", encoding="utf-8").read()
    # Check that technical terms are NOT in the analyze rendering block
    analyze_start = src_view.find('} else if(node.type==="analyze"){')
    analyze_end = src_view.find('} else if(node.type==="strategy"){', analyze_start)
    analyze_block = src_view[analyze_start:analyze_end] if analyze_start >= 0 and analyze_end >= 0 else ""
    assert_true("OpenCV" not in analyze_block, "analyze block has no OpenCV")
    assert_true("Whisper" not in analyze_block, "analyze block has no Whisper")
    assert_true("HSV" not in analyze_block, "analyze block has no HSV")
    assert_true("degraded" not in analyze_block, "analyze block has no degraded")
    assert_true("confidence" not in analyze_block.lower(), "analyze block has no confidence")
    assert_true("evidence" not in analyze_block, "analyze block has no evidence")
    assert_true("inferred_fields" not in analyze_block, "analyze block has no inferred_fields")
    assert_true("prompt_cn" not in analyze_block, "analyze block has no prompt_cn")
    assert_true("prompt_en" not in analyze_block, "analyze block has no prompt_en")
    assert_true("negative_prompt" not in analyze_block, "analyze block has no negative_prompt")
    assert_true("difficulty" not in analyze_block, "analyze block has no difficulty")
    assert_true("emotion" not in analyze_block, "analyze block has no emotion")

def test_strategy_plan_menu():
    print("=== test_strategy_plan_menu ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_interact = open(os.path.join(base, "frontend", "src", "canvas.interact.js"), "r", encoding="utf-8").read()
    assert_true('sNode.type==="strategy" && handle==="plan"' in src_interact, "interact.js has strategy.plan menu branch")
    assert_true("剪辑工作台" in src_interact, "interact.js has '剪辑工作台' option (new consolidated flow)")
    assert_true("createOrSyncWorkbenchAtPosition" in src_interact, "interact.js calls createOrSyncWorkbenchAtPosition")
    assert_true("该节点暂不支持继续创建流程" in src_interact, "interact.js has unsupported port fallback")

def test_shot_uses_processing():
    print("=== test_shot_uses_processing ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_actions = open(os.path.join(base, "frontend", "src", "canvas.actions.js"), "r", encoding="utf-8").read()
    func_start = src_actions.find("function autoCreateDownstreamChain")
    func_end = src_actions.find("\n  return {", func_start)
    func_body = src_actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    # P0-1: autoCreateDownstreamChain delegates to createOrSyncWorkbenchFromPlan (which uses _shotProcessing)
    assert_true("createOrSyncWorkbenchFromPlan" in func_body, "autoCreateDownstreamChain delegates to createOrSyncWorkbenchFromPlan")
    # createOrSyncWorkbenchFromPlan uses _shotProcessing
    wb_start = src_actions.find("function createOrSyncWorkbenchFromPlan")
    wb_end = src_actions.find("function createOrSyncWorkbenchAtPosition", wb_start)
    wb_body = src_actions[wb_start:wb_end] if wb_start >= 0 and wb_end > 0 else ""
    assert_true("_shotProcessing" in wb_body, "createOrSyncWorkbenchFromPlan uses _shotProcessing")
    assert_true("generate_replace" in wb_body, "processing includes generate_replace")
    # Ensure raw operation values are not directly used as processing
    assert_true('processing:shot.operation' not in wb_body, "processing is not raw shot.operation")

def test_result_pending_not_demo():
    print("=== test_result_pending_not_demo ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_actions = open(os.path.join(base, "frontend", "src", "canvas.actions.js"), "r", encoding="utf-8").read()
    func_start = src_actions.find("function autoCreateDownstreamChain")
    func_end = src_actions.find("\n  return {", func_start)
    func_body = src_actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    # P0-1: autoCreateDownstreamChain no longer creates result nodes
    assert_true(func_body.count('addNode("result"') == 0, "autoCreateDownstreamChain does NOT create result nodes")
    assert_true("demo" not in func_body, "no demo in autoCreateDownstreamChain")

def test_idempotent_chain():
    print("=== test_idempotent_chain ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_actions = open(os.path.join(base, "frontend", "src", "canvas.actions.js"), "r", encoding="utf-8").read()
    func_start = src_actions.find("function autoCreateDownstreamChain")
    func_end = src_actions.find("\n  return {", func_start)
    func_body = src_actions[func_start:func_end] if func_start >= 0 and func_end > func_start else ""
    # P0-1: checks for existing workbench (not shots) before creating
    assert_true("existingWb" in func_body, "checks for existing workbench before creating")
    assert_true("同步" in func_body or "已同步" in func_body, "has sync toast message")

def test_no_build_shot_button():
    print("=== test_no_build_shot_button ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_view = open(os.path.join(base, "frontend", "src", "canvas.view.js"), "r", encoding="utf-8").read()
    strat_start = src_view.find('} else if(node.type==="strategy"){')
    strat_end = src_view.find('} else if(node.type==="confirm"){', strat_start)
    strat_block = src_view[strat_start:strat_end] if strat_start >= 0 and strat_end >= 0 else ""
    assert_true("buildShotNodes" not in strat_block, "strategy node has no buildShotNodes button")
    assert_true("生成逐镜头节点" not in strat_block, "strategy node has no '生成逐镜头节点' button")

def test_default_nodes_helper():
    print("=== test_default_nodes_helper ===")
    base = os.path.dirname(os.path.abspath(__file__))
    server = open(os.path.join(base, "server.py"), "r", encoding="utf-8").read()
    assert_true("_default_canvas_nodes" in server, "server.py has _default_canvas_nodes helper")
    assert_true("schema_version" in server, "server.py has schema_version")
    assert_true("_migrate_canvas_project" in server, "server.py has _migrate_canvas_project")
    assert_true("CANVAS_SCHEMA_VERSION" in server, "server.py has CANVAS_SCHEMA_VERSION")

def test_store_validation():
    print("=== test_store_validation ===")
    base = os.path.dirname(os.path.abspath(__file__))
    src_store = open(os.path.join(base, "frontend", "src", "canvas.store.js"), "r", encoding="utf-8").read()
    assert_true("缺少初始素材节点" in src_store, "store.newProject validates missing nodes")
    assert_true("hasVideo" in src_store, "store checks for video_source")
    assert_true("hasImage" in src_store, "store checks for image_ref")

def test_smoke_canvas_init():
    print("=== test_smoke_canvas_init ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    bundle_content = open(bundle, "r", encoding="utf-8").read()
    smoke_dir = os.path.join(base, "temp", "test_smoke")
    os.makedirs(smoke_dir, exist_ok=True)
    smoke_file = os.path.join(smoke_dir, "smoke_test.js")
    bundle_file = os.path.join(smoke_dir, "bundle_test.js")
    with open(bundle_file, "w", encoding="utf-8") as f:
        f.write(bundle_content)
    smoke_script = """// Minimal DOM mock (CommonJS)
var window = { Canvas: {}, addEventListener: function(){} };
window.Canvas = window.Canvas || {};
global.window = window;
global.document = {
  getElementById: function(id) {
    if (id === "canvasRoot") return { clientWidth: 1200, clientHeight: 800, getBoundingClientRect: function(){ return {left:0,top:0,width:1200,height:800}; }, innerHTML: "", appendChild: function(){}, querySelector: function(){ return null; }, querySelectorAll: function(){ return []; }, classList: { add:function(){}, remove:function(){}, toggle:function(){} }, style: {} };
    return null;
  },
  createElement: function(tag) {
    return { tagName: tag.toUpperCase(), style: {}, classList: { add:function(){}, remove:function(){}, toggle:function(){} }, appendChild: function(){}, addEventListener: function(){}, setAttribute: function(){}, removeAttribute: function(){}, querySelector: function(){ return null; }, querySelectorAll: function(){ return []; }, dataset: {}, onclick: null, onmousedown: null, oninput: null, onchange: null, value: "", textContent: "", innerHTML: "" };
  },
  createElementNS: function(ns, tag) {
    return { tagName: tag, setAttribute: function(){}, appendChild: function(){}, addEventListener: function(){}, classList: { add:function(){}, remove:function(){} }, style: {} };
  },
  addEventListener: function(){}, querySelector: function(){ return null; }, querySelectorAll: function(){ return []; }, body: { appendChild: function(){}, removeChild: function(){} },
};
global.localStorage = { getItem: function(){ return null; }, setItem: function(){}, removeItem: function(){} };
global.fetch = function() { return Promise.resolve({ ok: false, json: function(){ return Promise.resolve({status:"error"}); } }); };
try { global.URL = global.URL || { createObjectURL: function(){ return "blob:test"; }, revokeObjectURL: function(){} }; } catch(e) {}
try {
    var bundleCode = require("fs").readFileSync("./bundle_test.js", "utf-8");
    eval(bundleCode);
    if (!window.Canvas) throw new Error("window.Canvas undefined");
    if (!window.Canvas.NODE_TYPES) throw new Error("NODE_TYPES undefined");
    if (!window.Canvas.NODE_TYPES.editing_workbench) throw new Error("editing_workbench not registered");
    if (!window.Canvas.store) throw new Error("store undefined");
    if (!window.Canvas.actions) throw new Error("actions undefined");
    if (!window.Canvas.actions.autoCreateDownstreamChain) throw new Error("autoCreateDownstreamChain undefined");
    if (!window.Canvas.actions.createOrSyncWorkbenchFromPlan) throw new Error("createOrSyncWorkbenchFromPlan undefined");
    if (!window.Canvas.actions.createOrSyncWorkbenchAtPosition) throw new Error("createOrSyncWorkbenchAtPosition undefined");
    if (!window.Canvas.actions.generateWorkbenchShot) throw new Error("generateWorkbenchShot undefined");
    if (!window.Canvas.actions.batchGenerateWorkbench) throw new Error("batchGenerateWorkbench undefined");
    if (window.Canvas.NODE_TYPES.editing_workbench.inputs) {
      var hasPlanPort = window.Canvas.NODE_TYPES.editing_workbench.inputs.some(function(p){return p.id==="plan";});
      if (!hasPlanPort) throw new Error("editing_workbench missing plan input port");
    }
    if (!window.Canvas.interact) throw new Error("interact undefined");
    if (!window.Canvas.interact.closeDragMenu) throw new Error("interact.closeDragMenu undefined");
    if (!window.Canvas.actions._shotProcessing) throw new Error("_shotProcessing undefined");
    console.log("SMOKE_TEST_OK");
} catch (e) {
    console.error("SMOKE_TEST_FAIL: " + e.message);
    console.error(e.stack);
    process.exit(1);
}
"""
    with open(smoke_file, "w", encoding="utf-8") as f:
        f.write(smoke_script)
    result = subprocess.run(["node", smoke_file], cwd=smoke_dir, capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
    assert_eq(result.returncode, 0, f"smoke test should pass: {result.stderr or result.stdout}")
    assert_true("SMOKE_TEST_OK" in (result.stdout or ""), f"should output SMOKE_TEST_OK: {result.stdout}")

# unittest 可发现的 TestCase 包装（python -m unittest test_frontend_smoke 可发现并运行）
class TestFrontendSmoke(unittest.TestCase):
    def test_build(self): test_build()
    def test_bundle_exists(self): test_bundle_exists()
    def test_bundle_syntax(self): test_bundle_syntax()
    def test_edge_hit_no_black_fill(self): test_edge_hit_no_black_fill()
    def test_analyze_done_640_width(self): test_analyze_done_640_width()
    def test_drag_menu_exists(self): test_drag_menu_exists()
    def test_no_add_node_button(self): test_no_add_node_button()
    def test_no_confirm_in_new_flow(self): test_no_confirm_in_new_flow()
    def test_thumbnail_url_in_analyze(self): test_thumbnail_url_in_analyze()
    def test_user_friendly_fields(self): test_user_friendly_fields()
    def test_no_technical_terms_in_frontend(self): test_no_technical_terms_in_frontend()
    def test_strategy_plan_menu(self): test_strategy_plan_menu()
    def test_shot_uses_processing(self): test_shot_uses_processing()
    def test_result_pending_not_demo(self): test_result_pending_not_demo()
    def test_idempotent_chain(self): test_idempotent_chain()
    def test_no_build_shot_button(self): test_no_build_shot_button()
    def test_default_nodes_helper(self): test_default_nodes_helper()
    def test_store_validation(self): test_store_validation()
    def test_smoke_canvas_init(self): test_smoke_canvas_init()


if __name__ == "__main__":
    tests = [
        test_build, test_bundle_exists, test_bundle_syntax,
        test_edge_hit_no_black_fill, test_analyze_done_640_width,
        test_drag_menu_exists, test_no_add_node_button,
        test_no_confirm_in_new_flow, test_thumbnail_url_in_analyze,
        test_user_friendly_fields, test_no_technical_terms_in_frontend,
        test_strategy_plan_menu, test_shot_uses_processing,
        test_result_pending_not_demo, test_idempotent_chain,
        test_no_build_shot_button, test_default_nodes_helper,
        test_store_validation, test_smoke_canvas_init,
    ]
    for t in tests:
        try: t()
        except Exception as e: failed += 1; print(f"  EXCEPTION in {t.__name__}: {e}")
    print(f"\n{'='*50}")
    print(f"前端烟雾测试：{passed} 通过，{failed} 失败")
    if failed: sys.exit(1)
    # 也跑 unittest TestCase（确保 python -m unittest 可发现）
    unittest.main(verbosity=2)
