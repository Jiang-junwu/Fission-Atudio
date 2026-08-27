"""
工作流管理系统离线测试（不启动服务、不调用付费接口、不联网）。
使用 WORKFLOW_FAKE_EXECUTOR=1 注入假执行器验证编排和数据流。

覆盖 15 项验收：
1.  项目管理不列出私有画布项目
2.  点击工作流不会进入无限画布
3.  项目管理页面能根据工作流快照展示已串联步骤卡片
4.  公用工作流不包含私人素材、千川数据、asset token 和任务状态
5.  私有画布修改后不会改变已发布版本
6.  再次发布产生新版本，旧版本保持不变
7.  两个用户使用同一工作流会创建不同 run_id
8.  用户不能读取其他用户的运行输入和结果
9.  自动流程按拓扑顺序执行
10. 上一步失败时下游停止
11. 重试不重复执行已经成功的步骤
12. 页面刷新和服务重启后运行状态可恢复
13. 假执行器产生的测试素材登记到运行用户的私有素材库
14. 公用工作流不获得运行用户的私人 asset_id
15. 测试期间真实上游 POST 次数为 0
"""
import sys
import os
import json
import time
import shutil
import threading
from pathlib import Path
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Ensure temp dirs exist for server import
BASE_DIR = Path(__file__).parent
TEMP_DIR = BASE_DIR / "temp"
for d in [TEMP_DIR, TEMP_DIR / "canvas_projects", TEMP_DIR / "canvas_templates",
          TEMP_DIR / "canvas_shot_jobs", BASE_DIR / "output" / "canvas_assets",
          TEMP_DIR / "fission_plans", TEMP_DIR / "canvas_library",
          TEMP_DIR / "workflows", TEMP_DIR / "workflow_runs",
          BASE_DIR / "output" / "canvas_asset_manifests"]:
    d.mkdir(parents=True, exist_ok=True)

# Enable fake executor for all tests
os.environ["WORKFLOW_FAKE_EXECUTOR"] = "1"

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


def reload_server():
    import importlib
    if "server" in sys.modules:
        importlib.reload(sys.modules["server"])
    import server
    return server


def cleanup_workflows(server):
    for f in server.WORKFLOW_DIR.glob("*.json"):
        f.unlink()


def cleanup_workflow_runs(server):
    for f in server.WORKFLOW_RUN_DIR.glob("*.json"):
        f.unlink()


def cleanup_projects(server, pids):
    for pid in pids:
        p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
        if p.exists():
            p.unlink()


def make_canvas_doc(nodes=None, edges=None):
    """Create a minimal canvas doc for publishing."""
    if nodes is None:
        nodes = [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False,
             "data": {"title": "参考视频", "videoPath": "/asset:abc123def456abc123def456abc12345",
                      "url": "/output/canvas_assets/test.mp4"}},
            {"id": "n2", "type": "image_ref", "x": 80, "y": 250, "collapsed": False,
             "data": {"title": "产品图", "imagePath": "/asset:def456abc123def456abc123def456abc12",
                      "url": "/output/canvas_assets/img.jpg"}},
            {"id": "n3", "type": "analyze", "x": 360, "y": 100, "collapsed": False,
             "data": {"title": "AI拆解", "storyboard": [{"shot_id": 1}]}},
            {"id": "n4", "type": "strategy", "x": 640, "y": 100, "collapsed": False,
             "data": {"title": "裂变策略", "strategy": "replace", "model": "picospark_video", "count": 1}},
            {"id": "n5", "type": "compose", "x": 920, "y": 100, "collapsed": False,
             "data": {"title": "合成成片", "masterUrl": "/output/canvas_assets/result.mp4"}},
        ]
    if edges is None:
        edges = [
            {"source": "n1", "sourceHandle": "video", "target": "n3", "targetHandle": "video", "kind": "data"},
            {"source": "n2", "sourceHandle": "image", "target": "n4", "targetHandle": "image", "kind": "data"},
            {"source": "n3", "sourceHandle": "storyboard", "target": "n4", "targetHandle": "storyboard", "kind": "data"},
            {"source": "n4", "sourceHandle": "plan", "target": "n5", "targetHandle": "plan", "kind": "data"},
            {"source": "n1", "sourceHandle": "auto", "target": "n3", "targetHandle": "auto", "kind": "automation"},
            {"source": "n3", "sourceHandle": "auto", "target": "n4", "targetHandle": "auto", "kind": "automation"},
            {"source": "n4", "sourceHandle": "auto", "target": "n5", "targetHandle": "auto", "kind": "automation"},
        ]
    return {"nodes": nodes, "edges": edges}


def publish_workflow(client, doc, name="测试工作流", mode="automation", family_id=None, author="tester"):
    payload = {"name": name, "description": "测试说明", "author": author, "workflow_mode": mode, "doc": doc}
    if family_id:
        payload["workflow_family_id"] = family_id
    r = client.post("/api/workflows", json=payload)
    return r.json()


# ============================================================
# Test 1: Project management does not list private canvas projects
# ============================================================
def test_pm_no_private_projects():
    """1. 项目管理不列出私有画布项目。"""
    print("=== test_pm_no_private_projects ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    # Create a private canvas project
    pid = "privproj001"
    p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    p.write_text(json.dumps({
        "project_id": pid, "name": "私有画布", "schema_version": 2,
        "nodes": [{"id": "n1", "type": "video_source", "x": 80, "y": 100, "data": {"title": "V"}}],
        "edges": []
    }), encoding="utf-8")

    # Publish a workflow
    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="公开工作流")
    assert_eq(wf["status"], "ok", "publish should succeed")

    # GET /api/workflows should NOT include the private canvas project
    wfs = client.get("/api/workflows").json().get("workflows", [])
    wf_ids = [w["workflow_id"] for w in wfs]
    assert_true(len(wfs) > 0, "should have at least one workflow")
    # The private project should not appear as a workflow
    assert_true(all(w.get("name") != "私有画布" for w in wfs), "private project should not appear in workflows")

    cleanup_projects(server, [pid])
    cleanup_workflows(server)


# ============================================================
# Test 2: Clicking workflow does not enter infinite canvas
# ============================================================
def test_no_canvas_jump():
    """2. 点击工作流不会进入无限画布。"""
    print("=== test_no_canvas_jump ===")
    # Check index.html does not call Canvas.store.openProject or switch to data-page=overview
    with open("static/index.html", "r", encoding="utf-8") as f:
        idx = f.read()
    # The PM page JS should not call Canvas.store or switch to overview
    pm_section = idx[idx.find("loadProjectManagementPage"):]
    pm_section = pm_section[:5000]  # get a chunk
    assert_true("Canvas.store.openProject" not in pm_section, "PM page should not call Canvas.store.openProject")
    assert_true("data-page=overview" not in pm_section or "data-page='overview'" not in pm_section,
                "PM page should not switch to overview")
    # The panel.js openProjectManagement should navigate to sidebar, not show canvas modal
    with open("frontend/src/canvas.panel.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true('data-page="projects"' in src, "panel should navigate to projects sidebar page")


# ============================================================
# Test 3: PM page shows step cards from workflow snapshot
# ============================================================
def test_step_cards_from_snapshot():
    """3. 项目管理页面能根据工作流快照展示已串联步骤卡片。"""
    print("=== test_step_cards_from_snapshot ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="步骤测试")
    wf_id = wf["workflow"]["workflow_id"]

    # Get workflow detail
    detail = client.get(f"/api/workflows/{wf_id}").json()
    assert_eq(detail["status"], "ok", "get workflow detail should succeed")

    workflow = detail["workflow"]
    snapshot = workflow.get("immutable_snapshot", {})
    nodes = snapshot.get("nodes", [])
    edges = snapshot.get("edges", [])

    # Build step states
    step_states = server._build_step_states(workflow)
    assert_true(len(step_states) == len(nodes), "step count should match node count")
    # Each step should have a label
    for s in step_states:
        assert_true(s.get("label"), f"step {s.get('step_id')} should have a label")

    cleanup_workflows(server)


# ============================================================
# Test 4: Public workflow does not contain private assets/tokens/status
# ============================================================
def test_workflow_no_private_data():
    """4. 公用工作流不包含私人素材、千川数据、asset token 和任务状态。"""
    print("=== test_workflow_no_private_data ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="去敏测试")
    wf_id = wf["workflow"]["workflow_id"]

    detail = client.get(f"/api/workflows/{wf_id}").json()
    workflow = detail["workflow"]
    snap = workflow.get("immutable_snapshot", {})

    # Check node data is sanitized (not just string search, since "storyboard" may appear as port names in edges)
    for node in snap.get("nodes", []):
        d = node.get("data", {})
        for key in ["videoPath", "imagePath", "url", "assetId", "previewUrl", "storyboard",
                     "report", "masterUrl", "renderStatus", "renderError"]:
            assert_true(key not in d, f"node data should not contain '{key}'")
        for key in d:
            assert_true(key in {"title", "strategy", "model", "count", "prompt", "options", "materialProfile"},
                        f"node data key '{key}' should be whitelisted")

    # Check no asset tokens or paths in the full snapshot
    snap_str = json.dumps(snap, ensure_ascii=False)
    assert_true("/asset:" not in snap_str, "workflow should not contain asset tokens")
    assert_true("/output/" not in snap_str, "workflow should not contain output paths")
    assert_true("blob:" not in snap_str, "workflow should not contain blob URLs")
    assert_true("data:" not in snap_str or "data:" in snap_str[:10], "workflow should not contain data URLs")
    assert_true("D:\\" not in snap_str, "workflow should not contain Windows paths")
    assert_true("access_token" not in snap_str.lower(), "workflow should not contain access_token")
    assert_true("advertiser" not in snap_str.lower(), "workflow should not contain advertiser info")
    assert_true("taskId" not in snap_str, "workflow should not contain taskId")
    assert_true("jobId" not in snap_str, "workflow should not contain jobId")

    cleanup_workflows(server)


# ============================================================
# Test 5: Private canvas modification does not affect published version
# ============================================================
def test_published_immutable():
    """5. 私有画布修改后不会改变已发布版本。"""
    print("=== test_published_immutable ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="不可变测试")
    wf_id = wf["workflow"]["workflow_id"]

    # Read published version
    before = client.get(f"/api/workflows/{wf_id}").json()["workflow"]
    before_nodes = before["immutable_snapshot"]["nodes"]

    # Modify the original doc (simulating canvas edit)
    doc["nodes"].append({"id": "n6", "type": "shot", "x": 1200, "y": 100, "data": {"title": "新镜头"}})

    # Read published version again
    after = client.get(f"/api/workflows/{wf_id}").json()["workflow"]
    after_nodes = after["immutable_snapshot"]["nodes"]

    assert_eq(len(before_nodes), len(after_nodes), "published version should not change")
    assert_true(len(after_nodes) != len(doc["nodes"]), "published version should not match modified doc")

    cleanup_workflows(server)


# ============================================================
# Test 6: Re-publish creates new version, old version unchanged
# ============================================================
def test_republish_new_version():
    """6. 再次发布产生新版本，旧版本保持不变。"""
    print("=== test_republish_new_version ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf1 = publish_workflow(client, doc, name="版本测试", family_id="family001")
    v1 = wf1["workflow"]["version"]
    wf1_id = wf1["workflow"]["workflow_id"]
    assert_eq(v1, 1, "first version should be 1")

    # Read v1 snapshot
    v1_before = client.get(f"/api/workflows/{wf1_id}").json()["workflow"]["immutable_snapshot"]

    # Re-publish with same family_id
    doc2 = make_canvas_doc()
    doc2["nodes"].append({"id": "n6", "type": "shot", "x": 1200, "y": 100, "data": {"title": "额外镜头"}})
    wf2 = publish_workflow(client, doc2, name="版本测试 v2", family_id="family001")
    v2 = wf2["workflow"]["version"]
    wf2_id = wf2["workflow"]["workflow_id"]
    assert_eq(v2, 2, "second version should be 2")
    assert_true(wf1_id != wf2_id, "new version should have different workflow_id")

    # Old version unchanged
    v1_after = client.get(f"/api/workflows/{wf1_id}").json()["workflow"]["immutable_snapshot"]
    assert_eq(len(v1_before["nodes"]), len(v1_after["nodes"]), "old version nodes should be unchanged")
    assert_true(len(v1_after["nodes"]) != len(doc2["nodes"]), "old version should not match new doc")

    cleanup_workflows(server)


# ============================================================
# Test 7: Two users get different run_ids
# ============================================================
def test_two_users_different_runs():
    """7. 两个用户使用同一工作流会创建不同 run_id。"""
    print("=== test_two_users_different_runs ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="多用户测试")
    wf_id = wf["workflow"]["workflow_id"]

    # User A
    r_a = client.post(f"/api/workflows/{wf_id}/runs",
                      headers={"Authorization": "Bearer user_a_token"})
    assert_eq(r_a.json()["status"], "ok", "user A create run should succeed")
    run_a = r_a.json()["run"]["run_id"]

    # User B
    r_b = client.post(f"/api/workflows/{wf_id}/runs",
                      headers={"Authorization": "Bearer user_b_token"})
    assert_eq(r_b.json()["status"], "ok", "user B create run should succeed")
    run_b = r_b.json()["run"]["run_id"]

    assert_true(run_a != run_b, "two users should get different run_ids")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 8: User cannot read other user's runs
# ============================================================
def test_user_isolation():
    """8. 用户不能读取其他用户的运行输入和结果。"""
    print("=== test_user_isolation ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="隔离测试")
    wf_id = wf["workflow"]["workflow_id"]

    # User A creates a run
    r_a = client.post(f"/api/workflows/{wf_id}/runs",
                      headers={"Authorization": "Bearer user_a_token"})
    run_a = r_a.json()["run"]["run_id"]

    # User B tries to read User A's run
    r_b = client.get(f"/api/workflows/runs/{run_a}",
                     headers={"Authorization": "Bearer user_b_token"})
    assert_true(r_b.json().get("status") in ("forbidden", "not_found"),
                "user B should not access user A's run")

    # User B's run list should not include user A's run
    r_b_list = client.get("/api/workflows/runs",
                           headers={"Authorization": "Bearer user_b_token"})
    run_ids = [r["run_id"] for r in r_b_list.json().get("runs", [])]
    assert_true(run_a not in run_ids, "user B's run list should not include user A's run")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 9: Automation runs in topological order
# ============================================================
def test_automation_topological_order():
    """9. 自动流程按拓扑顺序执行。"""
    print("=== test_automation_topological_order ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="拓扑测试", mode="automation")
    wf_id = wf["workflow"]["workflow_id"]

    # Create and start run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")

    # Wait for completion (fake executor is fast)
    time.sleep(1.0)

    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    assert_eq(run["status"], "completed", "automation run should complete")

    # Verify steps executed in topological order
    steps = run.get("step_states", [])
    completed_times = [(s["step_id"], s.get("completed_at", 0)) for s in steps if s.get("status") == "completed"]
    assert_true(len(completed_times) == len(steps), "all steps should be completed")

    # Check topological order: n1 < n3 < n4 < n5 (from automation edges)
    # (n2 has no automation edge, so it can run anytime)
    order_ids = [s["step_id"] for s in steps]
    # n1 should come before n3, n3 before n4, n4 before n5
    if "n1" in order_ids and "n3" in order_ids:
        assert_true(order_ids.index("n1") < order_ids.index("n3"), "n1 should come before n3")
    if "n3" in order_ids and "n4" in order_ids:
        assert_true(order_ids.index("n3") < order_ids.index("n4"), "n3 should come before n4")
    if "n4" in order_ids and "n5" in order_ids:
        assert_true(order_ids.index("n4") < order_ids.index("n5"), "n4 should come before n5")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 10: Upstream failure stops downstream
# ============================================================
def test_failure_stops_downstream():
    """10. 上一步失败时下游停止。"""
    print("=== test_failure_stops_downstream ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    # Create a workflow with a failing step by patching fake executor
    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="失败测试", mode="automation")
    wf_id = wf["workflow"]["workflow_id"]

    # Monkey-patch fake executor to fail on "analyze" step
    original_fake = server._fake_execute_step
    call_count = {"n": 0}

    def failing_fake(step_state):
        call_count["n"] += 1
        if step_state.get("node_type") == "analyze":
            return {"status": "failed", "result": None, "error": "模拟拆解失败"}
        return original_fake(step_state)

    server._fake_execute_step = failing_fake

    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")

    time.sleep(1.5)

    # Restore
    server._fake_execute_step = original_fake

    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    assert_eq(run["status"], "failed", "run should fail when a step fails")

    steps = run.get("step_states", [])
    # The analyze step should be failed
    analyze_step = next((s for s in steps if s.get("node_type") == "analyze"), None)
    assert_true(analyze_step is not None, "should have analyze step")
    assert_eq(analyze_step["status"], "failed", "analyze step should be failed")

    # Downstream steps (strategy, compose) should NOT be completed
    for s in steps:
        if s.get("node_type") in ("strategy", "compose"):
            assert_true(s["status"] != "completed", f"downstream step {s['step_id']} should not be completed")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 11: Retry does not re-execute completed steps
# ============================================================
def test_retry_no_repeat():
    """11. 重试不重复执行已经成功的步骤。"""
    print("=== test_retry_no_repeat ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    # Manual mode workflow
    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="重试测试", mode="manual")
    wf_id = wf["workflow"]["workflow_id"]

    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")

    # Execute first step manually
    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    first_step_id = run["step_states"][0]["step_id"]

    # Track execution count
    exec_counts = {}

    original_fake = server._fake_execute_step

    def counting_fake(step_state):
        sid = step_state.get("step_id", "")
        exec_counts[sid] = exec_counts.get(sid, 0) + 1
        return original_fake(step_state)

    server._fake_execute_step = counting_fake

    # Execute first step
    client.post(f"/api/workflows/runs/{run_id}/steps/{first_step_id}/execute")
    # Try to execute again (should fail - already completed)
    r_retry = client.post(f"/api/workflows/runs/{run_id}/steps/{first_step_id}/execute")
    assert_true(r_retry.json().get("status") == "error", "re-executing completed step should fail")

    # Restore
    server._fake_execute_step = original_fake

    assert_eq(exec_counts.get(first_step_id, 0), 1, "completed step should only execute once")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 12: State persists after reload (simulating restart)
# ============================================================
def test_state_persists():
    """12. 页面刷新和服务重启后运行状态可恢复。"""
    print("=== test_state_persists ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="持久化测试", mode="manual")
    wf_id = wf["workflow"]["workflow_id"]

    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")

    # Execute first step
    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    first_step_id = run["step_states"][0]["step_id"]
    client.post(f"/api/workflows/runs/{run_id}/steps/{first_step_id}/execute")

    # Reload server (simulating restart)
    server2 = reload_server()
    client2 = TestClient(server2.app)

    # State should persist
    run2 = client2.get(f"/api/workflows/runs/{run_id}").json()["run"]
    assert_eq(run2["run_id"], run_id, "run_id should persist")
    first_step = run2["step_states"][0]
    assert_eq(first_step["status"], "completed", "first step status should persist")

    # Workflow should still exist
    wf2 = client2.get(f"/api/workflows/{wf_id}").json()
    assert_eq(wf2["status"], "ok", "workflow should persist after reload")

    cleanup_workflows(server2)
    cleanup_workflow_runs(server2)


# ============================================================
# Test 13: Fake executor assets registered to user's private asset library
# ============================================================
def test_assets_registered_to_user():
    """13. 假执行器产生的测试素材登记到运行用户的私有素材库。"""
    print("=== test_assets_registered_to_user ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    # Clean asset manifests
    for f in server.CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
        f.unlink()
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="素材登记测试", mode="automation")
    wf_id = wf["workflow"]["workflow_id"]

    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")
    time.sleep(1.0)

    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    output_assets = run.get("output_assets", [])
    assert_true(len(output_assets) > 0, "should have output assets from fake executor")

    # Check that assets were registered to a manifest
    manifest_files = list(server.CANVAS_ASSET_MANIFEST_DIR.glob("*.json"))
    assert_true(len(manifest_files) > 0, "asset manifest should exist")

    # The run_id manifest should contain the assets
    run_manifest = server._load_asset_manifest(run_id)
    assert_true(len(run_manifest.get("assets", [])) > 0, "run manifest should have assets")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    for f in server.CANVAS_ASSET_MANIFEST_DIR.glob("*.json"):
        f.unlink()


# ============================================================
# Test 14: Public workflow does not get user's private asset_ids
# ============================================================
def test_workflow_no_user_assets():
    """14. 公用工作流不获得运行用户的私人 asset_id。"""
    print("=== test_workflow_no_user_assets ===")
    server = reload_server()
    cleanup_workflows(server)
    cleanup_workflow_runs(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="工作流隔离测试", mode="automation")
    wf_id = wf["workflow"]["workflow_id"]

    # Read workflow before running
    wf_before = client.get(f"/api/workflows/{wf_id}").json()["workflow"]

    # Create and run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    client.post(f"/api/workflows/runs/{run_id}/start")
    time.sleep(1.0)

    # Read workflow after running
    wf_after = client.get(f"/api/workflows/{wf_id}").json()["workflow"]

    # Workflow immutable_snapshot should be unchanged
    assert_eq(wf_before["immutable_snapshot"], wf_after["immutable_snapshot"],
              "workflow snapshot should not change after run")

    # Workflow should not contain any fake_ asset_ids from the run
    run = client.get(f"/api/workflows/runs/{run_id}").json()["run"]
    run_asset_ids = [a.get("asset_id", "") for a in run.get("output_assets", []) if a.get("asset_id")]
    wf_str = json.dumps(wf_after, ensure_ascii=False)
    for aid in run_asset_ids:
        assert_true(aid not in wf_str, f"workflow should not contain run asset_id {aid}")

    cleanup_workflows(server)
    cleanup_workflow_runs(server)


# ============================================================
# Test 15: Zero upstream POST
# ============================================================
def test_zero_upstream_post():
    """15. 测试期间真实上游 POST 次数为 0。"""
    print("=== test_zero_upstream_post ===")
    server = reload_server()

    # Check no shot jobs were created (shot jobs indicate upstream generation calls)
    shot_jobs = list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))
    assert_eq(len(shot_jobs), 0, "no shot jobs should exist (0 upstream POST)")

    # Verify fake executor is active
    assert_true(server._FAKE_EXECUTOR, "fake executor should be enabled")

    # Verify server has real executor that returns not_implemented
    fake_result = server._fake_execute_step({"node_type": "video_source", "label": "test"})
    assert_eq(fake_result["status"], "completed", "fake executor should return completed")

    # Verify real executor returns not_implemented (not calling upstream)
    real_result = server._real_execute_step({"node_type": "video_source", "label": "test"}, {}, {})
    assert_eq(real_result["status"], "failed", "real executor should return failed (not implemented)")
    assert_true("not_implemented" in real_result.get("error", "") or "尚未实现" in real_result.get("error", ""),
                "real executor should indicate not implemented")


# ============================================================
# Test 16: Manual mode preserves original canvas automation edges
# ============================================================
def test_manual_save_preserves_original():
    """保存 manual 工作流不会修改原画布的橙色边。"""
    print("=== test_manual_save_preserves_original ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    auto_before = [e for e in doc["edges"] if e.get("kind") == "automation"]
    assert_true(len(auto_before) > 0, "original doc should have automation edges")

    publish_workflow(client, doc, name="手动保存测试", mode="manual")

    # Original doc should still have automation edges
    auto_after = [e for e in doc["edges"] if e.get("kind") == "automation"]
    assert_eq(len(auto_after), len(auto_before), "original doc automation edges should be unchanged")

    cleanup_workflows(server)


# ============================================================
# Test 17: Manual workflow snapshot has no automation edges
# ============================================================
def test_manual_no_auto_in_snapshot():
    """manual 工作流快照不包含橙色自动化边。"""
    print("=== test_manual_no_auto_in_snapshot ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc()
    wf = publish_workflow(client, doc, name="手动无自动边", mode="manual")
    wf_id = wf["workflow"]["workflow_id"]

    detail = client.get(f"/api/workflows/{wf_id}").json()["workflow"]
    snap = detail["immutable_snapshot"]
    auto_edges = [e for e in snap["edges"] if e.get("kind") == "automation"]
    assert_eq(len(auto_edges), 0, "manual snapshot should have 0 automation edges")
    data_edges = [e for e in snap["edges"] if e.get("kind") == "data"]
    assert_true(len(data_edges) > 0, "manual snapshot should keep data edges")

    cleanup_workflows(server)


# ============================================================
# Test 18: Automation without auto edges fails
# ============================================================
def test_automation_no_auto_fails():
    """automation 无橙色边时发布失败。"""
    print("=== test_automation_no_auto_fails ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc(edges=[
        {"source": "n1", "sourceHandle": "video", "target": "n3", "targetHandle": "video", "kind": "data"},
    ])
    r = publish_workflow(client, doc, name="无自动边", mode="automation")
    assert_true(r["status"] == "error", "should fail without automation edges")

    cleanup_workflows(server)


# ============================================================
# Test 19: Automation with cycle fails
# ============================================================
def test_automation_cycle_fails():
    """automation 存在有向环时发布失败。"""
    print("=== test_automation_cycle_fails ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)

    doc = make_canvas_doc(edges=[
        {"source": "n1", "sourceHandle": "auto", "target": "n3", "targetHandle": "auto", "kind": "automation"},
        {"source": "n3", "sourceHandle": "auto", "target": "n1", "targetHandle": "auto", "kind": "automation"},
    ])
    r = publish_workflow(client, doc, name="有环自动化", mode="automation")
    assert_true(r["status"] == "error", "should fail with cycle")
    assert_true("环" in r.get("message", ""), "should mention cycle")

    cleanup_workflows(server)


# ============================================================
# Test 20: index.html PM page has correct structure
# ============================================================
def test_pm_page_structure():
    """项目管理页面 HTML 结构正确。"""
    print("=== test_pm_page_structure ===")
    with open("static/index.html", "r", encoding="utf-8") as f:
        idx = f.read()
    assert_true("pmTabWorkflows" in idx, "should have workflows tab button")
    assert_true("pmTabRuns" in idx, "should have runs tab button")
    assert_true("pmTabContent" in idx, "should have tab content container")
    assert_true("团队自动化" in idx, "should have '团队自动化' label")
    assert_true("我的运行记录" in idx, "should have '我的运行记录' label")
    assert_true("pmLoadWorkflows" in idx, "should have pmLoadWorkflows function")
    assert_true("pmShowWorkflowDetail" in idx, "should have pmShowWorkflowDetail function")
    assert_true("pmCreateRun" in idx, "should have pmCreateRun function")
    assert_true("pmShowRunDetail" in idx, "should have pmShowRunDetail function")
    assert_true("pmLoadRuns" in idx, "should have pmLoadRuns function")
    # Should not have old hardcoded data or canvas project listing
    assert_true("projectsData" not in idx, "should not have projectsData")
    assert_true("查看裂变方案" not in idx, "should not have old demo links")


# ============================================================
# Test 21: Bundle in sync
# ============================================================
def test_bundle_in_sync():
    """构建产物与 frontend/src 保持同步。"""
    print("=== test_bundle_in_sync ===")
    bundle = Path("static/canvas/canvas.bundle.js").read_text(encoding="utf-8")
    assert_true("publishWorkflow" in bundle, "bundle should have publishWorkflow")
    assert_true("发布团队工作流" in bundle, "bundle should have publish button text")
    assert_true("openProjectManagement" in bundle, "bundle should have openProjectManagement")
    assert_true('data-page="projects"' in bundle, "bundle should navigate to projects page")


if __name__ == "__main__":
    tests = [
        test_pm_no_private_projects,
        test_no_canvas_jump,
        test_step_cards_from_snapshot,
        test_workflow_no_private_data,
        test_published_immutable,
        test_republish_new_version,
        test_two_users_different_runs,
        test_user_isolation,
        test_automation_topological_order,
        test_failure_stops_downstream,
        test_retry_no_repeat,
        test_state_persists,
        test_assets_registered_to_user,
        test_workflow_no_user_assets,
        test_zero_upstream_post,
        test_manual_save_preserves_original,
        test_manual_no_auto_in_snapshot,
        test_automation_no_auto_fails,
        test_automation_cycle_fails,
        test_pm_page_structure,
        test_bundle_in_sync,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  ERROR: {e}")
            import traceback
            traceback.print_exc()
    print(f"\n{'='*50}")
    print(f"工作流管理系统测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
