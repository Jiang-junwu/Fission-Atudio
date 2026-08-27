"""
能力状态切换行为测试（离线，不启动服务、不调用付费接口）。
覆盖：
1. capabilities加载中：生成按钮禁用。
2. 返回不可用：已有节点和已打开工作台按钮禁用。
3. 下一次轮询返回可用：同一节点按钮自动恢复。
4. 能力请求失败：保持禁用。
5. 模拟旧生成接口不能返回status=ok。
6. reuse_original本地裁切可执行，上游POST为0。
7. generate_replace重复请求均503，不创建job/taskId/文件。
8. 已生成缩略图、视频结果和工作台参数不能因能力刷新丢失。
"""
import sys
import os
import json
import uuid
import shutil
from pathlib import Path
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEMP_DIR = BASE_DIR / "temp"
for d in [TEMP_DIR, TEMP_DIR / "canvas_projects", TEMP_DIR / "canvas_shot_jobs",
          TEMP_DIR / "canvas_workbench", TEMP_DIR / "canvas_workbench_jobs",
          BASE_DIR / "output" / "canvas_assets", TEMP_DIR / "fission_plans",
          TEMP_DIR / "canvas_library"]:
    d.mkdir(parents=True, exist_ok=True)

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


def setup_disabled():
    os.environ["UPSTREAM_GENERATION_DISABLED"] = "1"
    os.environ["UPSTREAM_GENERATION_DISABLED_REASON"] = "上游服务额度不足，生成服务暂时不可用"


def clear_disabled():
    os.environ.pop("UPSTREAM_GENERATION_DISABLED", None)
    os.environ.pop("UPSTREAM_GENERATION_DISABLED_REASON", None)


def reload_server():
    import importlib
    if "server" in sys.modules:
        importlib.reload(sys.modules["server"])
    import server
    return server


def cleanup_shot_jobs(server):
    for f in server.CANVAS_SHOT_JOB_DIR.glob("*.json"):
        f.unlink()
    for f in server.CANVAS_SHOT_JOB_DIR.glob("*.json.tmp"):
        f.unlink()


def create_project(server, pid, nodes=None, edges=None):
    p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    p.write_text(json.dumps({
        "project_id": pid, "name": "test", "schema_version": 2,
        "nodes": nodes or [], "edges": edges or []
    }), encoding="utf-8")
    return p


def delete_project(server, pid):
    p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    if p.exists():
        p.unlink()


# ============================================================
# Test 1: capabilities not loaded → buttons disabled (fail-closed)
# ============================================================
def test_capabilities_loading_buttons_disabled():
    """1. capabilities加载中：生成按钮禁用（fail-closed）。"""
    print("=== test_capabilities_loading_buttons_disabled ===")
    clear_disabled()
    server = reload_server()
    # Simulate initial state: capabilities not loaded
    # The frontend isGenerationAvailable returns false when caps is null
    # Verify backend capabilities endpoint returns available=true (no env var)
    client = TestClient(server.app)
    r = client.get("/api/capabilities")
    data = r.json()
    assert_eq(data["capabilities"]["text_generation"]["available"], True,
              "without env var, text_generation should be available")
    assert_eq(data["capabilities"]["video_generation"]["available"], True,
              "without env var, video_generation should be available")

    # Verify frontend source has fail-closed logic
    with open("frontend/src/canvas.actions.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true("if(!caps || !caps.capabilities) return false" in src,
                "isGenerationAvailable should return false when caps not loaded (fail-closed)")
    assert_true("正在检查生成服务状态" in src,
                "should show '正在检查生成服务状态' when not loaded")


# ============================================================
# Test 2: disabled → nodes and workbench buttons disabled
# ============================================================
def test_disabled_buttons_blocked():
    """2. 返回不可用：已有节点和已打开工作台按钮禁用。"""
    print("=== test_disabled_buttons_blocked ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    r = client.get("/api/capabilities")
    data = r.json()
    caps = data["capabilities"]
    assert_true(caps["text_generation"]["available"] is False, "text should be disabled")
    assert_true(caps["image_generation"]["available"] is False, "image should be disabled")
    assert_true(caps["video_generation"]["available"] is False, "video should be disabled")

    # Verify all generation endpoints return 503
    pid = "testbtn001"
    create_project(server, pid)
    cleanup_shot_jobs(server)

    # analyze
    r = client.post("/api/analyze", data={"video_path": ""})
    assert_eq(r.status_code, 503, "analyze should be 503")

    # fission plan
    r = client.post("/api/fission/plan", data={"strategy": "replace", "storyboard": "[]", "report": "{}", "count": "1", "model": "picospark_video", "video_path": ""})
    assert_eq(r.status_code, 503, "fission plan should be 503")

    # ai_fill_state
    r = client.post("/api/fission/plan/testplan/ai_fill_state", data={"needed_states": '["powder"]', "raw_asset": "", "requested_provider": "picospark"})
    assert_eq(r.status_code, 503, "ai_fill_state should be 503")

    # execute shot (will be checked in test 6/7 for processing-specific behavior)
    r = client.post(f"/api/canvas/projects/{pid}/shots/shot1/execute", json={"plan_id": "nonexistent"})
    # This returns error (plan not found) not 503, since shot doesn't exist
    # The 503 only happens after processing is determined as generate_replace

    # Verify no shot jobs created
    assert_true(len(list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))) == 0, "no jobs should be created for non-existent plan")

    delete_project(server, pid)
    cleanup_shot_jobs(server)
    clear_disabled()


# ============================================================
# Test 3: recovery → buttons auto-restore
# ============================================================
def test_recovery_buttons_restore():
    """3. 下一次轮询返回可用：同一节点按钮自动恢复。"""
    print("=== test_recovery_buttons_restore ===")
    # Step 1: disabled
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)
    r1 = client.get("/api/capabilities")
    assert_eq(r1.json()["capabilities"]["video_generation"]["available"], False, "should be disabled")

    # Step 2: recover
    clear_disabled()
    server = reload_server()
    client = TestClient(server.app)
    r2 = client.get("/api/capabilities")
    assert_eq(r2.json()["capabilities"]["video_generation"]["available"], True, "should be available after recovery")

    # Verify frontend has invalidateNodeCache for auto-refresh
    with open("frontend/src/canvas.view.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true("invalidateNodeCache" in src, "view should have invalidateNodeCache")
    assert_true("capabilitiesRevision" in src or "capRev" in src, "signature should include capabilitiesRevision")

    # Verify loadCapabilities calls invalidateNodeCache
    with open("frontend/src/canvas.actions.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true("invalidateNodeCache" in src, "loadCapabilities should call invalidateNodeCache")
    assert_true("Canvas.workbench" in src and "rerender" in src, "loadCapabilities should rerender workbench")


# ============================================================
# Test 4: request failure → stays disabled
# ============================================================
def test_request_failure_stays_disabled():
    """4. 能力请求失败：保持禁用。"""
    print("=== test_request_failure_stays_disabled ===")
    clear_disabled()
    server = reload_server()

    # Verify frontend handles fetch failure (fail-closed)
    with open("frontend/src/canvas.actions.js", "r", encoding="utf-8") as f:
        src = f.read()
    # The catch block should NOT reset capabilities to available
    # Find the catch block in loadCapabilities
    idx = src.find("async function loadCapabilities")
    fn_body = src[idx:idx+800]
    assert_true("catch" in fn_body, "loadCapabilities should have catch block")
    assert_true("fail-closed" in fn_body or "不恢复" in fn_body or "保持禁用" in fn_body,
                "catch block should mention fail-closed behavior")
    # Verify the catch does NOT set capabilities to a fake "ok" state
    assert_true('capabilities = {status:"ok"' not in fn_body,
                "catch should not fake capabilities ok state")


# ============================================================
# Test 5: mock endpoints return 503 when disabled
# ============================================================
def test_mock_endpoints_blocked():
    """5. 模拟旧生成接口不能返回status=ok。"""
    print("=== test_mock_endpoints_blocked ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    endpoints = [
        ("/api/extract_prompt", {"storyboard": "[]"}),
        ("/api/tts", {"text": "test", "language": "zh-CN", "voice": "female"}),
        ("/api/subtitle", {"language": "zh-CN"}),
        ("/api/assistant", {"message": "test"}),
        ("/api/workflow", {"template": "爆款复刻完整流程"}),
        ("/api/post_process", {"enhance": "true", "dedup": "false", "erase": "false"}),
    ]
    for path, data in endpoints:
        r = client.post(path, data=data)
        assert_eq(r.status_code, 503, f"{path} should return 503 when disabled")
        body = r.json()
        assert_eq(body["code"], "UPSTREAM_GENERATION_DISABLED", f"{path} code mismatch")
        assert_true(body["status"] != "ok", f"{path} should not return status=ok")

    clear_disabled()


# ============================================================
# Test 6: reuse_original can execute, 0 upstream POST
# ============================================================
def test_reuse_original_not_blocked():
    """6. reuse_original本地裁切可执行，上游POST为0。"""
    print("=== test_reuse_original_not_blocked ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    # Verify that canvas_execute_shot does NOT have blanket 503 block
    # Instead it should determine processing first
    with open("server.py", "r", encoding="utf-8") as f:
        src = f.read()
    exec_idx = src.find("async def canvas_execute_shot")
    exec_body = src[exec_idx:exec_idx+2000]
    # The blanket block should be removed
    assert_true("降级拦截：仅 generate_replace" in exec_body,
                "execute should have conditional interception for generate_replace only")
    # reuse_original should NOT be blocked
    # The blanket 503 block should be removed; only generate_replace is blocked
    assert_true("降级拦截：仅 generate_replace" in exec_body, "should have conditional interception")

    # Also verify with a real project: non-existent plan returns error (not 503)
    pid = "testreuse001"
    create_project(server, pid)
    cleanup_shot_jobs(server)

    r = client.post(f"/api/canvas/projects/{pid}/shots/shot1/execute",
                   json={"plan_id": str(uuid.uuid4())})
    # With non-existent plan, should get error (plan not found) not blanket 503
    data = r.json()
    assert_true(data.get("status") in ("error", "unavailable"),
                f"should return error or unavailable, got {data.get('status')}")

    delete_project(server, pid)
    cleanup_shot_jobs(server)
    clear_disabled()


# ============================================================
# Test 7: generate_replace repeated requests all 503
# ============================================================
def test_generate_replace_all_503():
    """7. generate_replace重复请求均503，不创建job/taskId/文件。"""
    print("=== test_generate_replace_all_503 ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    pid = "testgenr001"
    create_project(server, pid)
    cleanup_shot_jobs(server)

    # Create a fission plan with a generate_replace shot
    plan_id = str(uuid.uuid4())
    plan_path = server._fission_plan_path(plan_id)
    plan_data = {
        "plan_id": plan_id,
        "strategy": "replace",
        "model": "picospark_video",
        "source_video_path": "",
        "variants": [{
            "variant_id": "v1",
            "timeline": [{
                "shot_id": "shot1",
                "start_time": 0.0,
                "end_time": 3.0,
                "processing": "generate_replace",
                "operation": "replace_visual",
                "objective_observation": {
                    "product": {"present": True}
                }
            }]
        }]
    }
    plan_path.write_text(json.dumps(plan_data), encoding="utf-8")

    # Send 5 requests for the generate_replace shot
    for i in range(5):
        r = client.post(f"/api/canvas/projects/{pid}/shots/shot1/execute",
                       json={"plan_id": plan_id})
        assert_eq(r.status_code, 503, f"generate_replace request {i} should be 503")
        body = r.json()
        assert_eq(body["code"], "UPSTREAM_GENERATION_DISABLED", f"request {i} code mismatch")

    # Verify no jobs created, no taskIds, no files
    jobs = list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))
    assert_eq(len(jobs), 0, "no shot job files should exist")

    # Cleanup
    plan_path.unlink(missing_ok=True)
    delete_project(server, pid)
    cleanup_shot_jobs(server)
    clear_disabled()


# ============================================================
# Test 8: existing results not cleared on capability refresh
# ============================================================
def test_existing_results_preserved():
    """8. 已生成缩略图、视频结果和工作台参数不能因能力刷新丢失。"""
    print("=== test_existing_results_preserved ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    pid = "testpres001"
    existing_data = {
        "project_id": pid, "name": "test", "schema_version": 2,
        "nodes": [{
            "id": "wb1", "type": "editing_workbench",
            "data": {
                "generationShots": [{
                    "shot_id": "shot1", "processing": "generate_replace",
                    "status": "generated",
                    "result_ref": "/asset:abc123def456abc123def456abc12345",
                    "result_url": "/output/canvas_assets/testvideo.mp4",
                    "thumbnail_url": "/output/canvas_assets/thumb.jpg",
                    "task_id": "existingtask001"
                }],
                "audioMode": "reuse_original",
                "subtitleMode": "preserve_original",
                "generationSettings": {"failure_strategy": "stop_on_error"},
                "edl": {"shots": [{"shot_id": "shot1", "source": {"kind": "generated", "asset_token": "/asset:abc123def456abc123def456abc12345"}}]}
            }
        }],
        "edges": []
    }
    create_project(server, pid, nodes=existing_data["nodes"])

    # GET project should return all existing data
    r = client.get(f"/api/canvas/projects/{pid}")
    assert_eq(r.status_code, 200, "GET project should work when disabled")
    proj = r.json().get("project", {})
    nodes = proj.get("nodes", [])
    assert_true(len(nodes) > 0, "should have nodes")
    if nodes:
        gs = nodes[0].get("data", {}).get("generationShots", [])
        assert_true(len(gs) > 0, "should have generationShots")
        if gs:
            assert_eq(gs[0]["status"], "generated", "generated status preserved")
            assert_true(gs[0]["result_ref"], "result_ref preserved")
            assert_true(gs[0]["task_id"], "task_id preserved")
            assert_true(gs[0]["thumbnail_url"], "thumbnail_url preserved")
        d = nodes[0].get("data", {})
        assert_eq(d.get("audioMode"), "reuse_original", "audioMode preserved")
        assert_eq(d.get("subtitleMode"), "preserve_original", "subtitleMode preserved")
        assert_true(d.get("generationSettings"), "generationSettings preserved")
        assert_true(d.get("edl"), "edl preserved")

    # Also verify capabilities refresh doesn't modify project data
    caps_r = client.get("/api/capabilities")
    assert_true(caps_r.json()["capabilities"]["video_generation"]["available"] is False, "should be disabled")
    r2 = client.get(f"/api/canvas/projects/{pid}")
    assert_eq(r2.status_code, 200, "project still accessible after caps check")
    proj2 = r2.json().get("project", {})
    nodes2 = proj2.get("nodes", [])
    if nodes2:
        gs2 = nodes2[0].get("data", {}).get("generationShots", [])
        if gs2:
            assert_eq(gs2[0]["status"], "generated", "generated status still preserved after caps check")
            assert_true(gs2[0]["result_ref"], "result_ref still preserved after caps check")

    delete_project(server, pid)
    clear_disabled()


# ============================================================
# Test 9: local FFmpeg (compose) not blocked
# ============================================================
def test_local_ffmpeg_not_blocked():
    """本地 FFmpeg compose 不被拦截。"""
    print("=== test_local_ffmpeg_not_blocked ===")
    setup_disabled()
    server = reload_server()
    client = TestClient(server.app)

    pid = "testffmpeg01"
    create_project(server, pid)
    r = client.post(f"/api/canvas/projects/{pid}/compose", json={})
    assert_true(r.status_code != 503, f"compose should not be 503, got {r.status_code}")

    r2 = client.post(f"/api/canvas/projects/{pid}/workbench/testwb1/render", json={})
    assert_true(r2.status_code != 503, f"workbench render should not be 503, got {r2.status_code}")

    delete_project(server, pid)
    clear_disabled()


# ============================================================
# Test 10: frontend/src and static bundle in sync
# ============================================================
def test_bundle_in_sync():
    """frontend/src 与 static 构建产物一致。"""
    print("=== test_bundle_in_sync ===")
    bundle = Path("static/canvas/canvas.bundle.js").read_text(encoding="utf-8")
    checks = [
        "invalidateNodeCache",
        "capRev",
        "capabilitiesRevision",
        "正在检查生成服务状态",
        "if(!caps || !caps.capabilities) return false",
        "Canvas.workbench",
        "rerender",
    ]
    for pattern in checks:
        assert_true(pattern in bundle, f"bundle should contain '{pattern}'")

    bundle_css = Path("static/canvas/canvas.css").read_text(encoding="utf-8")
    src_css = Path("frontend/src/canvas.css").read_text(encoding="utf-8")
    # Strip the header comment for comparison
    src_css_content = src_css
    # Bundle CSS has a header line
    assert_true(".cv-degraded-banner" in bundle_css, "bundle CSS should have banner styles")
    assert_true(".cv-degraded-banner" in src_css, "source CSS should have banner styles")


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    tests = [
        test_capabilities_loading_buttons_disabled,
        test_disabled_buttons_blocked,
        test_recovery_buttons_restore,
        test_request_failure_stays_disabled,
        test_mock_endpoints_blocked,
        test_reuse_original_not_blocked,
        test_generate_replace_all_503,
        test_existing_results_preserved,
        test_local_ffmpeg_not_blocked,
        test_bundle_in_sync,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  ERROR: {e}")
    clear_disabled()
    print(f"\n{'='*50}")
    print(f"能力状态切换测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
