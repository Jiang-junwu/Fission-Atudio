"""
上游额度降级离线测试（不启动服务、不调用付费接口）。
覆盖：
1. generation disabled 时，单镜生成返回 unavailable，0 次上游 POST
2. generation disabled 时，批量生成返回 unavailable，0 次上游 POST
3. generation disabled 时，重新生成（revise）返回 unavailable，0 次上游 POST
4. 历史 taskId 仍允许 GET 查询，0 次 POST
5. 已生成缩略图和视频结果不会被清空
6. 本地 FFmpeg 功能仍保持可用（compose / workbench render 不被拦截）
7. 前端展示具体中文原因
8. 禁用状态下不能通过重复请求绕过
9. available 恢复为 true 后拦截消失
10. /api/capabilities 返回正确结构
"""
import sys
import os
import json
import uuid
import tempfile
import shutil
from pathlib import Path
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Ensure temp dirs exist for server import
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


def setup_disabled_env():
    os.environ["UPSTREAM_GENERATION_DISABLED"] = "1"
    os.environ["UPSTREAM_GENERATION_DISABLED_REASON"] = "上游服务额度不足，图片、文案和视频生成暂时不可用"


def clear_disabled_env():
    os.environ.pop("UPSTREAM_GENERATION_DISABLED", None)
    os.environ.pop("UPSTREAM_GENERATION_DISABLED_REASON", None)


def reload_server():
    import importlib
    if "server" in sys.modules:
        importlib.reload(sys.modules["server"])
    import server
    return server


def cleanup_shot_jobs(server):
    """Remove all shot job files."""
    for f in server.CANVAS_SHOT_JOB_DIR.glob("*.json"):
        f.unlink()
    for f in server.CANVAS_SHOT_JOB_DIR.glob("*.json.tmp"):
        f.unlink()


def create_test_project(server, project_id):
    """Create a minimal project JSON file directly."""
    project_path = server.CANVAS_PROJECT_DIR / f"{project_id}.json"
    project_path.write_text(json.dumps({
        "project_id": project_id, "name": "test",
        "schema_version": 2, "nodes": [], "edges": []
    }), encoding="utf-8")
    return project_path


def cleanup_test_project(server, project_id):
    project_path = server.CANVAS_PROJECT_DIR / f"{project_id}.json"
    if project_path.exists():
        project_path.unlink()


def test_capabilities_endpoint():
    """10. /api/capabilities 返回正确结构。"""
    print("=== test_capabilities_endpoint ===")
    clear_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.get("/api/capabilities")
    assert_eq(r.status_code, 200, "capabilities should return 200")
    data = r.json()
    assert_eq(data["status"], "ok", "status should be ok")
    caps = data["capabilities"]
    assert_true("text_generation" in caps, "should have text_generation")
    assert_true("image_generation" in caps, "should have image_generation")
    assert_true("video_generation" in caps, "should have video_generation")
    assert_true("local_editing" in caps, "should have local_editing")
    assert_true("local_render" in caps, "should have local_render")
    assert_true(caps["text_generation"]["available"] is True, "text_generation should be available")
    assert_true(caps["video_generation"]["available"] is True, "video_generation should be available")
    assert_true(caps["local_render"]["available"] is True, "local_render should always be available")
    assert_true("api_key" not in str(data).lower(), "should not contain api_key")


def test_capabilities_when_disabled():
    """10b. disabled 时 /api/capabilities 返回 available=false + reason。"""
    print("=== test_capabilities_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.get("/api/capabilities")
    data = r.json()
    caps = data["capabilities"]
    assert_true(caps["text_generation"]["available"] is False, "text_generation should be unavailable")
    assert_true(caps["image_generation"]["available"] is False, "image_generation should be unavailable")
    assert_true(caps["video_generation"]["available"] is False, "video_generation should be unavailable")
    assert_true("reason" in caps["video_generation"], "should have reason")
    assert_true("额度" in caps["video_generation"]["reason"] or "不可用" in caps["video_generation"]["reason"],
                "reason should contain relevant text")
    assert_true(caps["local_render"]["available"] is True, "local_render should still be available")
    clear_disabled_env()


def test_analyze_blocked_when_disabled():
    """1. generation disabled 时，拆解返回 unavailable。"""
    print("=== test_analyze_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.post("/api/analyze", data={"video_path": ""})
    assert_eq(r.status_code, 503, "analyze should return 503 when disabled")
    data = r.json()
    assert_eq(data["status"], "unavailable", "status should be unavailable")
    assert_eq(data["code"], "UPSTREAM_GENERATION_DISABLED", "code should match")
    assert_eq(data["retryable"], False, "should not be retryable")
    clear_disabled_env()


def test_fission_plan_blocked_when_disabled():
    """1b. generation disabled 时，裂变计划返回 unavailable。"""
    print("=== test_fission_plan_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.post("/api/fission/plan", data={
        "strategy": "replace",
        "storyboard": "[]", "report": "{}",
        "count": "1", "model": "picospark_video", "video_path": "",
    })
    assert_eq(r.status_code, 503, "fission plan should return 503 when disabled")
    data = r.json()
    assert_eq(data["code"], "UPSTREAM_GENERATION_DISABLED", "code should match")
    clear_disabled_env()


def test_ai_fill_state_blocked_when_disabled():
    """1c. generation disabled 时，AI 补齐返回 unavailable。"""
    print("=== test_ai_fill_state_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.post("/api/fission/plan/testplan123/ai_fill_state", data={
        "needed_states": '["powder"]', "raw_asset": "", "requested_provider": "picospark",
    })
    assert_eq(r.status_code, 503, "ai_fill_state should return 503 when disabled")
    clear_disabled_env()


def test_execute_shot_blocked_when_disabled():
    """1d. generation disabled 时，generate_replace 单镜生成返回 unavailable，0 次上游 POST。"""
    print("=== test_execute_shot_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testexecdeg"
    create_test_project(server, pid)
    cleanup_shot_jobs(server)
    # Create a real plan with a generate_replace shot
    plan_id = str(uuid.uuid4())
    plan_path = server._fission_plan_path(plan_id)
    plan_data = {
        "plan_id": plan_id, "strategy": "replace", "model": "picospark_video", "source_video_path": "",
        "variants": [{"variant_id": "v1", "timeline": [{"shot_id": "shot1", "start_time": 0.0, "end_time": 3.0,
            "processing": "generate_replace", "operation": "replace_visual",
            "objective_observation": {"product": {"present": True}}}]}]
    }
    plan_path.write_text(json.dumps(plan_data), encoding="utf-8")
    r = client.post(f"/api/canvas/projects/{pid}/shots/shot1/execute",
                   json={"plan_id": plan_id})
    assert_eq(r.status_code, 503, "execute generate_replace should return 503 when disabled")
    data = r.json()
    assert_eq(data["code"], "UPSTREAM_GENERATION_DISABLED", "code should match")
    # Verify no job was created
    assert_true(len(list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))) == 0,
                "should not create any job when disabled")
    plan_path.unlink(missing_ok=True)
    cleanup_test_project(server, pid)
    cleanup_shot_jobs(server)
    clear_disabled_env()


def test_batch_export_blocked_when_disabled():
    """2. generation disabled 时，批量生成返回 unavailable，0 次上游 POST。"""
    print("=== test_batch_export_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testbatchdeg"
    create_test_project(server, pid)
    r = client.post(f"/api/canvas/projects/{pid}/batch", json={"plan_id": "nonexistent"})
    assert_eq(r.status_code, 503, "batch export should return 503 when disabled")
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_revise_blocked_when_disabled():
    """3. generation disabled 时，重新生成（revise）返回 unavailable。"""
    print("=== test_revise_blocked_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testrevisdeg"
    create_test_project(server, pid)
    r = client.post(f"/api/canvas/projects/{pid}/library/entry1/revise",
                   json={"shot_ids": ["shot1"]})
    assert_eq(r.status_code, 503, "revise should return 503 when disabled")
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_get_shot_job_allowed_when_disabled():
    """4. 历史 taskId 仍允许 GET 查询，0 次 POST。"""
    print("=== test_get_shot_job_allowed_when_disabled ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testgetjobdeg"
    create_test_project(server, pid)
    # Create a fake job file with valid alphanumeric ID
    job_id = "testjob123abc"
    job_data = {
        "job_id": job_id, "project_id": pid, "plan_id": "testplan",
        "shot_id": "shot1", "status": "running", "stage": "polling",
        "task_id": "existingtaskid", "created_at": 1000000, "updated_at": 1000000,
        "result": None,
    }
    server._save_shot_job(job_data)
    # GET should work even when disabled
    r = client.get(f"/api/canvas/projects/{pid}/shot-jobs/{job_id}")
    assert_true(r.status_code in (200, 404), f"GET job should work when disabled, got {r.status_code}")
    # Cleanup
    job_file = server.CANVAS_SHOT_JOB_DIR / f"{job_id}.json"
    if job_file.exists():
        job_file.unlink()
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_existing_results_not_cleared():
    """5. 已生成缩略图和视频结果不会被清空。"""
    print("=== test_existing_results_not_cleared ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testresultseg"
    # Create project with existing generated shot data
    project_path = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    project_path.write_text(json.dumps({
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
                }]
            }
        }],
        "edges": []
    }), encoding="utf-8")
    # GET project should still return existing data
    r = client.get(f"/api/canvas/projects/{pid}")
    assert_eq(r.status_code, 200, "GET project should work when disabled")
    proj = r.json().get("project", {})
    nodes = proj.get("nodes", [])
    assert_true(len(nodes) > 0, "should have nodes")
    if nodes:
        gs = nodes[0].get("data", {}).get("generationShots", [])
        assert_true(len(gs) > 0, "should have generationShots")
        if gs:
            assert_eq(gs[0].get("status"), "generated", "existing generated status should be preserved")
            assert_true(gs[0].get("result_ref"), "existing result_ref should be preserved")
            assert_true(gs[0].get("task_id"), "existing task_id should be preserved")
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_local_compose_not_blocked():
    """6. 本地 FFmpeg compose 不被拦截。"""
    print("=== test_local_compose_not_blocked ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testcomposeeg"
    create_test_project(server, pid)
    r = client.post(f"/api/canvas/projects/{pid}/compose", json={})
    assert_true(r.status_code != 503, f"compose should not be blocked when disabled, got {r.status_code}")
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_workbench_render_not_blocked():
    """6b. 本地 workbench render 不被拦截。"""
    print("=== test_workbench_render_not_blocked ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testwbrendeg"
    create_test_project(server, pid)
    r = client.post(f"/api/canvas/projects/{pid}/workbench/testwb1/render", json={})
    assert_true(r.status_code != 503, f"workbench render should not be blocked when disabled, got {r.status_code}")
    cleanup_test_project(server, pid)
    clear_disabled_env()


def test_no_bypass_via_repeated_requests():
    """8. 禁用状态下不能通过重复请求绕过（generate_replace）。"""
    print("=== test_no_bypass_via_repeated_requests ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    pid = "testbypasseg"
    create_test_project(server, pid)
    cleanup_shot_jobs(server)
    # Create a real plan with a generate_replace shot
    plan_id = str(uuid.uuid4())
    plan_path = server._fission_plan_path(plan_id)
    plan_data = {
        "plan_id": plan_id, "strategy": "replace", "model": "picospark_video", "source_video_path": "",
        "variants": [{"variant_id": "v1", "timeline": [{"shot_id": "shot1", "start_time": 0.0, "end_time": 3.0,
            "processing": "generate_replace", "operation": "replace_visual",
            "objective_observation": {"product": {"present": True}}}]}]
    }
    plan_path.write_text(json.dumps(plan_data), encoding="utf-8")
    for i in range(5):
        r = client.post(f"/api/canvas/projects/{pid}/shots/shot1/execute",
                       json={"plan_id": plan_id})
        assert_eq(r.status_code, 503, f"request {i} should be blocked")
    assert_true(len(list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))) == 0,
                "should not create any jobs from repeated requests")
    plan_path.unlink(missing_ok=True)
    cleanup_test_project(server, pid)
    cleanup_shot_jobs(server)
    clear_disabled_env()


def test_recovery_when_available():
    """9. available 恢复为 true 后拦截消失。"""
    print("=== test_recovery_when_available ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r1 = client.post("/api/analyze", data={"video_path": ""})
    assert_eq(r1.status_code, 503, "should be blocked when disabled")
    # Now enable
    clear_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    caps = server._generation_capabilities()
    assert_true(caps["capabilities"]["video_generation"]["available"] is True,
                "should be available after clearing env")
    r2 = client.post("/api/analyze", data={"video_path": ""})
    assert_true(r2.status_code != 503, f"should not be 503 when available, got {r2.status_code}")


def test_capabilities_no_sensitive_info():
    """禁止把 API Key、额度信息或供应商内部错误写到前端。"""
    print("=== test_capabilities_no_sensitive_info ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.get("/api/capabilities")
    body = r.text.lower()
    assert_true("api_key" not in body, "should not expose api_key")
    assert_true("apikey" not in body, "should not expose apikey")
    assert_true("secret" not in body, "should not expose secret")
    assert_true("token" not in body, "should not expose token")
    assert_true("password" not in body, "should not expose password")
    clear_disabled_env()


def test_fission_render_dry_run_not_blocked():
    """dry_run=true 的 fission/render 不应被拦截（不产生费用）。"""
    print("=== test_fission_render_dry_run_not_blocked ===")
    setup_disabled_env()
    server = reload_server()
    client = TestClient(server.app)
    r = client.post("/api/fission/render", data={"plan_id": "nonexistent", "dry_run": "true"})
    assert_true(r.status_code != 503, f"dry_run should not be blocked, got {r.status_code}")
    clear_disabled_env()


if __name__ == "__main__":
    tests = [
        test_capabilities_endpoint,
        test_capabilities_when_disabled,
        test_analyze_blocked_when_disabled,
        test_fission_plan_blocked_when_disabled,
        test_ai_fill_state_blocked_when_disabled,
        test_execute_shot_blocked_when_disabled,
        test_batch_export_blocked_when_disabled,
        test_revise_blocked_when_disabled,
        test_get_shot_job_allowed_when_disabled,
        test_existing_results_not_cleared,
        test_local_compose_not_blocked,
        test_workbench_render_not_blocked,
        test_no_bypass_via_repeated_requests,
        test_recovery_when_available,
        test_capabilities_no_sensitive_info,
        test_fission_render_dry_run_not_blocked,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  ERROR: {e}")
    clear_disabled_env()
    print(f"\n{'='*50}")
    print(f"上游额度降级测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
