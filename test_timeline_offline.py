"""
前端时间线 helper 与操作回归测试（JS/Node 状态测试）。
验证 _recomputeTimeline 和操作函数在纯数据上的行为：
- [A(2s), B(3s)] 拖为 [B,A] 后时间段是 B 0–3、A 3–5
- 复制 A 后无重叠
- 删除中间镜头后无 gap
- 改 duration 后后续 start/end 连续
- 替换列表过滤空 token
- 渲染按钮不并发保存两次
"""
import sys
import os
import subprocess
import json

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
    """运行一个 Node.js 测试脚本，返回 (returncode, stdout)"""
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    # 写测试脚本到文件
    smoke_dir = os.path.join(base, "temp", "test_timeline")
    os.makedirs(smoke_dir, exist_ok=True)
    script_file = os.path.join(smoke_dir, f"{test_name}.js")
    bundle_file = os.path.join(smoke_dir, "bundle_test.js")
    # 复制 bundle 到测试目录
    import shutil
    shutil.copy2(bundle, bundle_file)
    # 写测试脚本
    full_code = "var BUNDLE_PATH = './bundle_test.js';\n" + test_code
    with open(script_file, "w", encoding="utf-8") as f:
        f.write(full_code)
    result = subprocess.run(
        ["node", script_file],
        cwd=smoke_dir,
        capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace",
    )
    return result.returncode, result.stdout, result.stderr


SETUP_CODE = r"""
var recompute = null;
try {
    var code = require("fs").readFileSync(BUNDLE_PATH, "utf-8");
    global.window = { Canvas: {}, addEventListener: function(){} };
    global.document = { getElementById: function(){return null;}, createElement: function(){return {style:{},appendChild:function(){},addEventListener:function(){}};}, createElementNS: function(){return {setAttribute:function(){}};}, addEventListener: function(){}, querySelector: function(){return null;}, querySelectorAll: function(){return [];}, body:{appendChild:function(){}} };
    global.localStorage = { getItem: function(){return null;}, setItem: function(){} };
    global.fetch = function(){ return Promise.resolve({ok:false,json:function(){return Promise.resolve({status:"error"});}}); };
    try { global.URL = global.URL || { createObjectURL: function(){return "blob:test";}, revokeObjectURL: function(){} }; } catch(e) {}
    eval(code);
    recompute = window.Canvas.workbench._recomputeTimeline;
} catch(e) { console.error("SETUP_FAIL: " + e.message + "\n" + e.stack); process.exit(1); }
if (!recompute) { console.error("FAIL: _recomputeTimeline not exported"); process.exit(1); }
"""


def test_timeline_recompute_drag():
    """[A(2s), B(3s)] 拖为 [B,A] 后时间段是 B 0–3、A 3–5"""
    print("=== test_timeline_recompute_drag ===")
    test_code = SETUP_CODE + r"""
var edl = { shots: [
    {shot_id:1, duration:2, timeline:{start:0,end:2}},
    {shot_id:2, duration:3, timeline:{start:2,end:5}},
]};
var tmp = edl.shots[0]; edl.shots[0] = edl.shots[1]; edl.shots[1] = tmp;
recompute(edl);
var b = edl.shots[0];
var a = edl.shots[1];
var pass = true;
if (b.timeline.start !== 0 || b.timeline.end !== 3) { console.error("FAIL: B should be 0-3, got " + b.timeline.start + "-" + b.timeline.end); pass = false; }
if (a.timeline.start !== 3 || a.timeline.end !== 5) { console.error("FAIL: A should be 3-5, got " + a.timeline.start + "-" + a.timeline.end); pass = false; }
if (b.duration !== 3) { console.error("FAIL: B duration should be 3, got " + b.duration); pass = false; }
if (a.duration !== 2) { console.error("FAIL: A duration should be 2, got " + a.duration); pass = false; }
if (pass) console.log("TEST_OK");
else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "drag")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_timeline_recompute_copy_no_overlap():
    """复制 A 后无重叠"""
    print("=== test_timeline_recompute_copy_no_overlap ===")
    test_code = SETUP_CODE + r"""
var edl = { shots: [
    {shot_id:1, duration:2, timeline:{start:0,end:2}},
    {shot_id:2, duration:3, timeline:{start:2,end:5}},
]};
var copy = JSON.parse(JSON.stringify(edl.shots[0]));
copy.shot_id = 3;
edl.shots.splice(1, 0, copy);
recompute(edl);
var pass = true;
var s = edl.shots;
if (s[0].timeline.start !== 0 || s[0].timeline.end !== 2) { console.error("FAIL: shot0 should be 0-2"); pass = false; }
if (s[1].timeline.start !== 2 || s[1].timeline.end !== 4) { console.error("FAIL: shot1 should be 2-4, got " + s[1].timeline.start + "-" + s[1].timeline.end); pass = false; }
if (s[2].timeline.start !== 4 || s[2].timeline.end !== 7) { console.error("FAIL: shot2 should be 4-7, got " + s[2].timeline.start + "-" + s[2].timeline.end); pass = false; }
for (var i = 1; i < s.length; i++) {
    if (s[i].timeline.start !== s[i-1].timeline.end) { console.error("FAIL: gap/overlap at " + i); pass = false; }
}
if (pass) console.log("TEST_OK");
else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "copy")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_timeline_recompute_delete_no_gap():
    """删除中间镜头后无 gap"""
    print("=== test_timeline_recompute_delete_no_gap ===")
    test_code = SETUP_CODE + r"""
var edl = { shots: [
    {shot_id:1, duration:2, timeline:{start:0,end:2}},
    {shot_id:2, duration:3, timeline:{start:2,end:5}},
    {shot_id:3, duration:4, timeline:{start:5,end:9}},
]};
edl.shots.splice(1, 1);
recompute(edl);
var pass = true;
var s = edl.shots;
if (s.length !== 2) { console.error("FAIL: should have 2 shots, got " + s.length); pass = false; }
if (s[0].timeline.start !== 0 || s[0].timeline.end !== 2) { console.error("FAIL: A should be 0-2"); pass = false; }
if (s[1].timeline.start !== 2 || s[1].timeline.end !== 6) { console.error("FAIL: C should be 2-6, got " + s[1].timeline.start + "-" + s[1].timeline.end); pass = false; }
if (s[1].timeline.start !== s[0].timeline.end) { console.error("FAIL: gap after delete"); pass = false; }
if (pass) console.log("TEST_OK");
else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "delete")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_timeline_recompute_change_duration():
    """改 duration 后后续 start/end 连续"""
    print("=== test_timeline_recompute_change_duration ===")
    test_code = SETUP_CODE + r"""
var edl = { shots: [
    {shot_id:1, duration:2, timeline:{start:0,end:2}},
    {shot_id:2, duration:3, timeline:{start:2,end:5}},
    {shot_id:3, duration:4, timeline:{start:5,end:9}},
]};
edl.shots[1].duration = 5;
recompute(edl);
var pass = true;
var s = edl.shots;
if (s[0].timeline.start !== 0 || s[0].timeline.end !== 2) { console.error("FAIL: A should be 0-2"); pass = false; }
if (s[1].timeline.start !== 2 || s[1].timeline.end !== 7) { console.error("FAIL: B should be 2-7, got " + s[1].timeline.start + "-" + s[1].timeline.end); pass = false; }
if (s[2].timeline.start !== 7 || s[2].timeline.end !== 11) { console.error("FAIL: C should be 7-11, got " + s[2].timeline.start + "-" + s[2].timeline.end); pass = false; }
for (var i = 1; i < s.length; i++) {
    if (s[i].timeline.start !== s[i-1].timeline.end) { console.error("FAIL: gap at " + i); pass = false; }
}
if (pass) console.log("TEST_OK");
else process.exit(1);
"""
    rc, stdout, stderr = _run_node_test(test_code, "change_dur")
    assert_eq(rc, 0, f"测试应通过: {stderr or stdout}")
    assert_true("TEST_OK" in stdout, f"应输出 TEST_OK: {stdout}")


def test_replace_filter_empty_token():
    """替换列表过滤空 token（bundle 源码包含 token 正则过滤）"""
    print("=== test_replace_filter_empty_token ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    content = open(bundle, "r", encoding="utf-8").read()
    # 验证源码包含合法 token 正则过滤
    assert_true("/asset:[0-9a-f]{32}" in content, "bundle 应包含 /asset:<32hex> 正则过滤")
    assert_true("validSources" in content, "bundle 应包含 validSources 过滤逻辑")


def test_render_button_no_double_save():
    """渲染按钮不并发保存两次（源码验证）"""
    print("=== test_render_button_no_double_save ===")
    base = os.path.dirname(os.path.abspath(__file__))
    bundle = os.path.join(base, "static", "canvas", "canvas.bundle.js")
    content = open(bundle, "r", encoding="utf-8").read()
    assert_true("renderBtn.addEventListener(\"click\",function(){ doRender(); })" in content,
                "renderBtn 应只调用 doRender()，不调用 doSave()")
    assert_true("doSave(); doRender()" not in content,
                "不应存在 doSave(); doRender() 的并发调用")


if __name__ == "__main__":
    tests = [
        test_timeline_recompute_drag,
        test_timeline_recompute_copy_no_overlap,
        test_timeline_recompute_delete_no_gap,
        test_timeline_recompute_change_duration,
        test_replace_filter_empty_token,
        test_render_button_no_double_save,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  EXCEPTION in {t.__name__}: {e}")
    print(f"\n{'='*50}")
    print(f"前端时间线回归测试：{passed} 通过，{failed} 失败")
    sys.exit(1 if failed else 0)
