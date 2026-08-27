"""
工作台受控资产 token 识别回归测试（JS/Node 状态测试，离线，不调用付费接口）。
验证最后一个核心链路缺口：工作台必须识别真实镜头结果资产（result_ref/master）。

覆盖（真实 JS 状态，非字符串匹配）：
1. 生成 shot {result_ref, result_url} → _autoBuildEdl 等价逻辑生成的 EDL source.asset_token 非空且等于 result_ref
2. 替换源收集能选中 result_ref，不能选空/绝对路径/blob/data URL
3. preview 的 token 匹配能返回对应 result_url（token 不匹配返回空）
4. compose {master, masterUrl} 连接 video 端口时能作为 audio.source_token（masterUrl 可预览）
5. 空 token / 非法 token 仍被过滤（不放宽到本机路径/blob/data URL）
"""
import sys
import os
import subprocess

passed = 0
failed = 0


def assert_true(cond, msg):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {msg}")


def assert_eq(a, b, msg):
    assert_true(a == b, f"{msg}: expected {b}, got {a}")


def _run_node_test(test_code, test_name):
    """运行一个 Node.js 测试脚本，返回 (returncode, stdout, stderr)"""
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    smoke_dir = os.path.join(base, "temp", "test_wb_asset_token")
    os.makedirs(smoke_dir, exist_ok=True)
    script_file = os.path.join(smoke_dir, f"{test_name}.js")
    bundle_file = os.path.join(smoke_dir, "bundle_test.js")
    import shutil
    shutil.copy2(bundle, bundle_file)
    full_code = "var BUNDLE_PATH = './bundle_test.js';\n" + test_code
    with open(script_file, "w", encoding="utf-8") as f:
        f.write(full_code)
    result = subprocess.run(
        ["node", script_file],
        cwd=smoke_dir,
        capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace",
    )
    return result.returncode, result.stdout, result.stderr


# 公共 setup：加载 bundle，暴露 Canvas.actions 只读 helper
SETUP_CODE = r"""
var safeAssetToken = null, isAssetToken = null, safePreviewUrl = null, collectWorkbenchInputs = null, storeState = null;
try {
    var code = require("fs").readFileSync(BUNDLE_PATH, "utf-8");
    global.window = { Canvas: {}, addEventListener: function(){} };
    global.document = { getElementById: function(){return null;}, createElement: function(){return {style:{},appendChild:function(){},addEventListener:function(){}};}, createElementNS: function(){return {setAttribute:function(){}};}, addEventListener: function(){}, querySelector: function(){return null;}, querySelectorAll: function(){return [];}, body:{appendChild:function(){}} };
    global.localStorage = { getItem: function(){return null;}, setItem: function(){} };
    global.fetch = function(){ return Promise.resolve({ok:false,json:function(){return Promise.resolve({status:"error"});}}); };
    try { global.URL = global.URL || { createObjectURL: function(){return "blob:test";}, revokeObjectURL: function(){} }; } catch(e) {}
    eval(code);
    var A = window.Canvas.actions;
    if (!A) throw new Error("Canvas.actions 未定义");
    safeAssetToken = A._safeAssetToken;
    isAssetToken = A._isAssetToken;
    safePreviewUrl = A._safePreviewUrl;
    collectWorkbenchInputs = A.collectWorkbenchInputs;
    storeState = window.Canvas.store.state;
    if (!safeAssetToken) throw new Error("_safeAssetToken 未导出");
    if (!isAssetToken) throw new Error("_isAssetToken 未导出");
    if (!safePreviewUrl) throw new Error("_safePreviewUrl 未导出");
    if (!collectWorkbenchInputs) throw new Error("collectWorkbenchInputs 未导出");
    if (!storeState) throw new Error("Canvas.store.state 未暴露");
} catch(e) { console.error("SETUP_FAIL: " + e.message + "\n" + e.stack); process.exit(1); }

// 工具：构造一个合法 32hex 受控 token
function tok(ch){ return "/asset:" + new Array(33).join(ch); } // 32 个 ch
var TGEN = tok("a");   // 生成镜头结果 token
var TCOMP = tok("b");  // compose master token

// 重置 store 为干净状态（直接操作暴露的 state 数组）
function resetStore(){ storeState.nodes = []; storeState.edges = []; }
function addNode(id, type, data){ storeState.nodes.push({id:id, type:type, x:0, y:0, data:data}); }
function addEdge(src, sh, tgt, th){ storeState.edges.push({id:src+"-"+sh+"->"+tgt+"-"+th, source:src, sourceHandle:sh, target:tgt, targetHandle:th, kind:"data"}); }

// 复刻 _autoBuildEdl 中 shot source 构建的等价纯逻辑（使用导出的真实 helper）
function buildShotSource(sn){
    var d = sn.data || {};
    var token = safeAssetToken(d);
    return { kind: d.processing === "generate_replace" ? "generated" : "original", asset_token: token };
}
"""


def test_safe_asset_token_generated_shot():
    """_safeAssetToken 能从生成 shot 的 result_ref 提取受控 token。"""
    print("=== test_safe_asset_token_generated_shot ===")
    test_code = SETUP_CODE + r"""
var pass = true;
// 生成 shot：result_ref 合法 → 提取成功，等于 result_ref
var gen = { result_ref: TGEN, result_url: "/output/x.mp4", processing: "generate_replace", status: "generated" };
if (safeAssetToken(gen) !== TGEN) { console.error("FAIL: generated shot token should be TGEN, got " + safeAssetToken(gen)); pass = false; }
// result_ref 大小写变体 resultRef 同样支持
if (safeAssetToken({ resultRef: TGEN }) !== TGEN) { console.error("FAIL: resultRef not supported"); pass = false; }
// 复用 shot：优先 result_ref，缺则回退 source_ref
var reuse1 = { result_ref: TGEN, source_ref: TCOMP, processing: "reuse_original", status: "reuse" };
if (safeAssetToken(reuse1) !== TGEN) { console.error("FAIL: reuse shot should prefer result_ref, got " + safeAssetToken(reuse1)); pass = false; }
var reuse2 = { source_ref: TCOMP, processing: "reuse_original", status: "reuse" };
if (safeAssetToken(reuse2) !== TCOMP) { console.error("FAIL: reuse shot should fallback source_ref, got " + safeAssetToken(reuse2)); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "safe_token_gen")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_auto_build_edl_generated_shot_source_token():
    """生成 shot 连到工作台 → EDL source.asset_token 非空且等于 result_ref。"""
    print("=== test_auto_build_edl_generated_shot_source_token ===")
    test_code = SETUP_CODE + r"""
resetStore();
addNode("wb", "editing_workbench", { edl: null });
addNode("shot1", "shot", { shot_id: 1, processing: "generate_replace", status: "generated",
    result_ref: TGEN, result_url: "/output/x.mp4", start_time: 0, end_time: 3, duration: 3 });
addEdge("shot1", "shot", "wb", "shot");
var wb = storeState.nodes[0];
var inputs = collectWorkbenchInputs(wb);
var pass = true;
if (!inputs.shots || inputs.shots.length !== 1) { console.error("FAIL: should collect 1 shot, got " + (inputs.shots ? inputs.shots.length : "null")); pass = false; }
// 复刻 _autoBuildEdl 等价逻辑构建 source
var src = buildShotSource(inputs.shots[0]);
if (!src.asset_token) { console.error("FAIL: EDL source.asset_token 非空"); pass = false; }
if (src.asset_token !== TGEN) { console.error("FAIL: EDL source.asset_token should equal result_ref TGEN, got " + src.asset_token); pass = false; }
if (src.kind !== "generated") { console.error("FAIL: source.kind should be generated, got " + src.kind); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "auto_edl_gen")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_replace_source_collects_result_ref_only():
    """替换源收集能选中 result_ref，不能选空/绝对路径/blob/data URL。"""
    print("=== test_replace_source_collects_result_ref_only ===")
    test_code = SETUP_CODE + r"""
var pass = true;
// 合法 result_ref → 选中
if (safeAssetToken({ result_ref: TGEN }) !== TGEN) { console.error("FAIL: valid result_ref should be selected"); pass = false; }
// 空 token → 不选
if (safeAssetToken({ result_ref: "" }) !== "") { console.error("FAIL: empty result_ref should be rejected"); pass = false; }
// 绝对路径 → 不选（不放宽到本机路径）
if (safeAssetToken({ result_ref: "/output/x.mp4" }) !== "") { console.error("FAIL: absolute path should be rejected, got " + safeAssetToken({ result_ref: "/output/x.mp4" })); pass = false; }
if (safeAssetToken({ result_ref: "D:\\video\\x.mp4" }) !== "") { console.error("FAIL: win abs path should be rejected"); pass = false; }
// blob URL → 不选
if (safeAssetToken({ result_ref: "blob:https://x/a" }) !== "") { console.error("FAIL: blob should be rejected"); pass = false; }
// data URL → 不选
if (safeAssetToken({ result_ref: "data:video/mp4;base64,AAAA" }) !== "") { console.error("FAIL: data url should be rejected"); pass = false; }
// 短 hex（非 32） → 不选
if (safeAssetToken({ result_ref: "/asset:abc123" }) !== "") { console.error("FAIL: short hex should be rejected"); pass = false; }
// 非 /asset: 前缀 → 不选
if (safeAssetToken({ result_ref: "asset:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }) !== "") { console.error("FAIL: missing slash prefix should be rejected"); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "replace_collect")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_preview_token_match_returns_result_url():
    """preview 的 token 匹配能返回对应 result_url；token 不匹配返回空。"""
    print("=== test_preview_token_match_returns_result_url ===")
    test_code = SETUP_CODE + r"""
var pass = true;
// token 匹配 → 返回 result_url
var genData = { result_ref: TGEN, result_url: "/output/x.mp4" };
if (safePreviewUrl(genData, TGEN) !== "/output/x.mp4") { console.error("FAIL: matching token should return result_url, got " + safePreviewUrl(genData, TGEN)); pass = false; }
// token 不匹配 → 空（不能仅凭"有 URL"误配）
if (safePreviewUrl(genData, TCOMP) !== "") { console.error("FAIL: mismatched token should return empty, got " + safePreviewUrl(genData, TCOMP)); pass = false; }
// 期望 token 非法 → 空
if (safePreviewUrl(genData, "/output/x.mp4") !== "") { console.error("FAIL: illegal expected token should return empty"); pass = false; }
if (safePreviewUrl(genData, "") !== "") { console.error("FAIL: empty expected token should return empty"); pass = false; }
// 节点无受控 token 但有 url → 空（token 不匹配）
if (safePreviewUrl({ url: "/output/x.mp4" }, TGEN) !== "") { console.error("FAIL: node without controlled token should not match"); pass = false; }
// master 节点：master token 匹配 → 返回 masterUrl
var compData = { master: TCOMP, masterUrl: "/output/master.mp4" };
if (safePreviewUrl(compData, TCOMP) !== "/output/master.mp4") { console.error("FAIL: master token match should return masterUrl, got " + safePreviewUrl(compData, TCOMP)); pass = false; }
// previewUrl 也应被取
if (safePreviewUrl({ result_ref: TGEN, previewUrl: "/p.mp4" }, TGEN) !== "/p.mp4") { console.error("FAIL: should read previewUrl"); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "preview_match")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_compose_master_as_audio_source_token():
    """compose {master, masterUrl} 连接 video 端口 → audio.source_token = master。"""
    print("=== test_compose_master_as_audio_source_token ===")
    test_code = SETUP_CODE + r"""
resetStore();
addNode("wb", "editing_workbench", { edl: null });
addNode("comp", "compose", { master: TCOMP, masterUrl: "/output/master.mp4", status: "v1 合成完成" });
addEdge("comp", "master", "wb", "video");
var wb = storeState.nodes[0];
var inputs = collectWorkbenchInputs(wb);
var pass = true;
// collectWorkbenchInputs.video 应为 compose 的 master token（统一受控 token 提取）
if (inputs.video !== TCOMP) { console.error("FAIL: workbench.video should be compose master token TCOMP, got " + JSON.stringify(inputs.video)); pass = false; }
// _autoBuildEdl 等价逻辑：audio.source_token = inputs.video（当为合法 token 时）
var audioToken = isAssetToken(inputs.video) ? inputs.video : "";
if (audioToken !== TCOMP) { console.error("FAIL: audio.source_token should be TCOMP, got " + audioToken); pass = false; }
// masterUrl 可预览（token 匹配）
var compData = storeState.nodes[1].data;
if (safePreviewUrl(compData, TCOMP) !== "/output/master.mp4") { console.error("FAIL: masterUrl should be previewable, got " + safePreviewUrl(compData, TCOMP)); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "compose_master")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_video_source_token_still_works():
    """原 video_source 的 videoPath 仍能被 collectWorkbenchInputs 提取（回归，无 token 丢失）。"""
    print("=== test_video_source_token_still_works ===")
    test_code = SETUP_CODE + r"""
resetStore();
addNode("wb", "editing_workbench", { edl: null });
addNode("vs", "video_source", { videoPath: TGEN, url: "/output/v.mp4" });
addEdge("vs", "video", "wb", "video");
var wb = storeState.nodes[0];
var inputs = collectWorkbenchInputs(wb);
var pass = true;
if (inputs.video !== TGEN) { console.error("FAIL: video_source.videoPath should be extracted as token, got " + JSON.stringify(inputs.video)); pass = false; }
// 本机绝对路径 videoPath（非法）→ 不提取（不放宽到本机路径）
storeState.nodes[1].data.videoPath = "D:\\local\\x.mp4";
var inputs2 = collectWorkbenchInputs(wb);
if (inputs2.video !== "") { console.error("FAIL: local abs path should not be extracted, got " + JSON.stringify(inputs2.video)); pass = false; }
if (pass) console.log("TEST_OK"); else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "video_source_reg")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


if __name__ == "__main__":
    tests = [
        test_safe_asset_token_generated_shot,
        test_auto_build_edl_generated_shot_source_token,
        test_replace_source_collects_result_ref_only,
        test_preview_token_match_returns_result_url,
        test_compose_master_as_audio_source_token,
        test_video_source_token_still_works,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  EXCEPTION in {t.__name__}: {e}")
    print(f"\n{'='*50}")
    print(f"工作台资产 token 识别回归测试：{passed} 通过，{failed} 失败")
    sys.exit(1 if failed else 0)
