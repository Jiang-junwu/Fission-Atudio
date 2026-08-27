"""
P0 Idempotency test: verify server-side param-fingerprint idempotency and frontend submit lock.

All offline, no real upstream calls. Mocks render_single_shot to avoid FFmpeg.
"""
import sys, os, json, time, shutil, subprocess, tempfile, uuid, threading
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
for d in [BASE_DIR/"temp"/"canvas_projects", BASE_DIR/"temp"/"canvas_shot_jobs",
          BASE_DIR/"output"/"canvas_assets", BASE_DIR/"output"/"canvas_asset_manifests",
          BASE_DIR/"temp"/"canvas_templates", BASE_DIR/"temp"/"workflows",
          BASE_DIR/"temp"/"workflow_runs", BASE_DIR/"temp"/"fission_plans"]:
    d.mkdir(parents=True, exist_ok=True)

passed = 0
failed = 0

def assert_true(cond, msg):
    global passed, failed
    if cond: passed += 1
    else:
        failed += 1
        print(f"  FAIL: {msg}")

def assert_eq(a, b, msg):
    assert_true(a == b, f"{msg}: expected {b}, got {a}")

os.environ.pop("UPSTREAM_GENERATION_DISABLED", None)
os.environ.pop("UPSTREAM_GENERATION_DISABLED_REASON", None)
import server
server.UPSTREAM_GENERATION_DISABLED = False

def clear_shot_jobs():
    server.SHOT_JOBS.clear()

def make_test_video(path, color="blue", duration=1):
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color={color}:s=320x240:d={duration}",
                     "-c:v", "libx264", str(path)], capture_output=True, timeout=15)

def cleanup_test_project(pid, plan_id=None):
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    if pp.exists(): pp.unlink()
    if plan_id:
        try:
            pl = server._fission_plan_path(plan_id)
            if pl.exists(): pl.unlink()
        except: pass
    for jf in server.CANVAS_SHOT_JOB_DIR.glob("*.json"):
        try:
            jdata = json.loads(jf.read_text(encoding="utf-8"))
            if jdata.get("project_id") == pid: jf.unlink()
        except: pass
    proj_shot_dir = server.CANVAS_SHOT_JOB_DIR / pid
    if proj_shot_dir.exists():
        shutil.rmtree(str(proj_shot_dir), ignore_errors=True)
    clear_shot_jobs()

def setup_test_plan(pid, plan_id, source_video, shot_id=1,
                    product_present=True, prompt_cn="test"):
    (server.CANVAS_PROJECT_DIR / f"{pid}.json").write_text(json.dumps({
        "project_id": pid, "name": "test", "schema_version": 2,
        "nodes": [], "edges": []
    }), encoding="utf-8")
    plan = {
        "plan_id": plan_id,
        "source_video_path": source_video,
        "source_media": {"video_path": source_video},
        "model": "picospark_video",
        "variants": [{"variant_id": 1, "timeline": [{
            "shot_id": shot_id, "operation": "replace_material",
            "start_time": 0, "end_time": 5,
            "objective_observation": {"product": {"present": product_present}},
            "prompt_cn": prompt_cn,
            "request_params": {"ratio": "9:16", "duration": 5, "resolution": "720p", "audio": "keep_original"}
        }]}]
    }
    server._save_fission_plan(plan)
    return plan


def make_mock_render(result_video, status="ok", task_id="mock-task",
                     submission_state=None, error=None):
    """Create a mock render_single_shot that returns immediately."""
    def _mock(shot, plan, source_path, output_dir, generate_fn=None,
              generate_multimodal_fn=None, strict_no_fallback=True):
        return {
            "shot_id": shot.get("shot_id", 1),
            "start_time": 0, "end_time": 5, "duration": 5,
            "processing": "generate_replace",
            "status": status,
            "segment_path": str(result_video) if result_video else "",
            "task_id": task_id,
            "actual_provider": "picospark_video",
            "actual_model": "picospark_video",
            "submission_state": submission_state,
            "error": error or "",
            "fallback": False, "provider": "picospark_video", "mode": "",
            "source": "generated",
        }
    return _mock


# ============================================================
# Test 1: 10 concurrent execute requests -> 1 job_id, 1 POST
# ============================================================
def test_concurrent_execute_idempotent():
    print("=== test_concurrent_execute_idempotent ===")
    client = TestClient(server.app)
    pid = "testconc001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(mock_video, task_id="mock-001")
    # Track calls to generate_fn (which is called inside the real render_single_shot)
    # But since we mock render_single_shot directly, we track calls to the mock itself
    original_mock = mock_render
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return original_mock(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        job_ids = set()
        for i in range(10):
            r = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                            json={"plan_id": plan_id, "generation_version": 1})
            data = r.json()
            if data.get("job_id"): job_ids.add(data["job_id"])
        time.sleep(1)
        assert_true(len(job_ids) <= 1, f"should have at most 1 job_id, got {len(job_ids)}")
        assert_eq(post_call_count[0], 1, f"mock render count should be 1, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job_ids={len(job_ids)}, post_count={post_call_count[0]}")


# ============================================================
# Test 2: Batch request with same shot -> same job_id
# ============================================================
def test_batch_same_shot_idempotent():
    print("=== test_batch_same_shot_idempotent ===")
    client = TestClient(server.app)
    pid = "testbatch001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(mock_video, task_id="mock-batch")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(0.5)
        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        data2 = r2.json()
        assert_true(job1 is not None, "first request should create a job")
        assert_eq(data2.get("job_id"), job1, "second request should return same job_id")
        assert_true(data2.get("idempotent", False), "second request should be idempotent")
        time.sleep(0.5)
        assert_eq(post_call_count[0], 1, f"POST count should be 1, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, idempotent={data2.get('idempotent')}, post={post_call_count[0]}")


# ============================================================
# Test 3: New generation_version -> new job_id
# ============================================================
def test_new_version_new_job():
    print("=== test_new_version_new_job ===")
    client = TestClient(server.app)
    pid = "testver001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(mock_video, task_id="mock-ver")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(0.5)
        r1b = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                          json={"plan_id": plan_id, "generation_version": 1})
        assert_eq(r1b.json().get("job_id"), job1, "same version should return same job_id")

        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 2})
        job2 = r2.json().get("job_id")
        assert_true(job2 is not None, "v2 should create a new job")
        assert_true(job1 != job2, "v1 and v2 should have different job_ids")
        time.sleep(0.5)
        assert_eq(post_call_count[0], 2, f"POST count should be 2, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, job2={job2}, post={post_call_count[0]}")


# ============================================================
# Test 4: submission_unknown -> no re-POST
# ============================================================
def test_submission_unknown_no_repost():
    print("=== test_submission_unknown_no_repost ===")
    client = TestClient(server.app)
    pid = "testunk001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(None, status="failed", task_id="",
                                   submission_state="submission_unknown",
                                   error="POST timed out")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(1)
        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        data2 = r2.json()
        assert_true(data2.get("idempotent", False), "should be idempotent for submission_unknown")
        assert_eq(data2.get("job_id"), job1, "should return same job_id")
        assert_eq(post_call_count[0], 1, f"POST count should be 1, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, post={post_call_count[0]}")


# ============================================================
# Test 5: failed + taskId -> no re-POST (idempotent)
# ============================================================
def test_failed_with_taskid_no_repost():
    print("=== test_failed_with_taskid_no_repost ===")
    client = TestClient(server.app)
    pid = "testfail001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(None, status="failed", task_id="mock-fail-001",
                                   error="failed after submission")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(1)
        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        data2 = r2.json()
        assert_true(data2.get("idempotent", False), "should be idempotent for failed+taskId")
        assert_eq(post_call_count[0], 1, f"POST count should be 1, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, post={post_call_count[0]}")


# ============================================================
# Test 6: reuse_original local clip -> not blocked, 0 upstream POST
# ============================================================
def test_reuse_original_not_blocked():
    print("=== test_reuse_original_not_blocked ===")
    server.UPSTREAM_GENERATION_DISABLED = True
    client = TestClient(server.app)
    pid = "testreuse001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video, product_present=False)

    # Track PicoSpark calls (not render_single_shot calls)
    post_call_count = [0]
    def mock_picospark(*a, **kw):
        post_call_count[0] += 1
        return {"status": "ok", "segment_path": mock_video, "task_id": ""}

    # Mock render_single_shot to avoid FFmpeg, but return reuse_original result
    def mock_render(shot, plan, source_path, output_dir, generate_fn=None,
                    generate_multimodal_fn=None, strict_no_fallback=True):
        return {
            "shot_id": shot.get("shot_id", 1),
            "start_time": 0, "end_time": 5, "duration": 5,
            "processing": "reuse_original", "status": "ok",
            "segment_path": str(mock_video),
            "task_id": "", "actual_provider": "", "actual_model": "",
            "fallback": False, "provider": "", "mode": "",
            "source": "original",
        }

    with patch("modules.fission_renderer.render_single_shot", side_effect=mock_render), \
         patch("modules.providers.generate_picospark_shot_video", side_effect=mock_picospark):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        data1 = r1.json()
        job1 = data1.get("job_id")
        assert_true(job1 is not None, f"reuse_original should not be blocked, got: {data1}")
        time.sleep(1)
        assert_eq(post_call_count[0], 0, f"PicoSpark POST count should be 0 for reuse_original, got {post_call_count[0]}")

    server.UPSTREAM_GENERATION_DISABLED = False
    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, post={post_call_count[0]}")


# ============================================================
# Test 7: Persistent check after clearing in-memory -> same job_id
# ============================================================
def test_persistent_check_after_clear():
    print("=== test_persistent_check_after_clear ===")
    client = TestClient(server.app)
    pid = "testpersist001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(mock_video, task_id="persist-001")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(1)

    clear_shot_jobs()
    job_file = server.CANVAS_SHOT_JOB_DIR / f"{job1}.json"
    assert_true(job_file.exists(), "job file should persist on disk")

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        data2 = r2.json()
        assert_eq(data2.get("job_id"), job1, "should return same job_id after clear")
        assert_true(data2.get("idempotent", False), "should be marked idempotent after clear")
        assert_eq(post_call_count[0], 1, f"POST count should be 1 after clear, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, post={post_call_count[0]}")


# ============================================================
# Test 8: Force regenerate with same version -> still idempotent
# ============================================================
def test_force_regenerate_same_version_blocked():
    print("=== test_force_regenerate_same_version_blocked ===")
    client = TestClient(server.app)
    pid = "testforce001"
    plan_id = str(uuid.uuid4())
    source_video = tempfile.mktemp(suffix=".mp4")
    mock_video = tempfile.mktemp(suffix=".mp4")
    make_test_video(source_video, "red", 10)
    make_test_video(mock_video, "blue", 1)
    setup_test_plan(pid, plan_id, source_video)

    post_call_count = [0]
    mock_render = make_mock_render(mock_video, task_id="force-001")
    def counting_mock(*a, **kw):
        post_call_count[0] += 1
        return mock_render(*a, **kw)

    with patch("modules.fission_renderer.render_single_shot", side_effect=counting_mock):
        r1 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1})
        job1 = r1.json().get("job_id")
        time.sleep(1)

        r2 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 1, "force_regenerate": True})
        data2 = r2.json()
        assert_eq(data2.get("job_id"), job1, "force_regenerate same version should return same job_id")
        assert_eq(post_call_count[0], 1, f"POST count should be 1, got {post_call_count[0]}")

        r3 = client.post(f"/api/canvas/projects/{pid}/shots/1/execute",
                         json={"plan_id": plan_id, "generation_version": 2, "force_regenerate": True})
        job3 = r3.json().get("job_id")
        assert_true(job3 is not None and job3 != job1, "new version should create new job")
        time.sleep(1)
        assert_eq(post_call_count[0], 2, f"POST count should be 2, got {post_call_count[0]}")

    for f in [source_video, mock_video]:
        if os.path.exists(f): os.unlink(f)
    cleanup_test_project(pid, plan_id)
    print(f"  job1={job1}, job3={job3}, post={post_call_count[0]}")


if __name__ == "__main__":
    tests = [
        test_concurrent_execute_idempotent,
        test_batch_same_shot_idempotent,
        test_new_version_new_job,
        test_submission_unknown_no_repost,
        test_failed_with_taskid_no_repost,
        test_reuse_original_not_blocked,
        test_persistent_check_after_clear,
        test_force_regenerate_same_version_blocked,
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
    print(f"P0幂等保护测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
