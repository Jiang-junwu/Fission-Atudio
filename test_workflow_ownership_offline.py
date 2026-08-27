"""
工作流所有权与管理权限离线测试（不启动服务、不调用付费接口、不联网）。
覆盖：
1. 新发布工作流正确保存服务端 owner_id
2. 前端伪造 owner_id 无效
3. 普通用户不能修改别人的工作流，返回403
4. 普通用户不能删除工作流，返回403
5. owner 可以停用、恢复、归档自己的工作流
6. owner 不能永久删除，返回403
7. 管理员可以永久删除整个 family 的全部版本
8. 删除后旧版本不会重新出现在公共列表
9. 有 running 任务时永久删除返回409
10. 删除后历史运行记录、运行快照和素材仍然存在
11. disabled/archived 工作流不能创建新运行
12. 旧数据缺少 owner_id/status 时能够兼容
13. UI只根据后端 permissions 展示管理操作
14. 删除按钮具有二次确认
15. 现有项目管理、运行记录和无限画布冒烟测试通过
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
for d in [TEMP_DIR, TEMP_DIR / "canvas_projects", TEMP_DIR / "canvas_templates",
          TEMP_DIR / "canvas_shot_jobs", BASE_DIR / "output" / "canvas_assets",
          TEMP_DIR / "fission_plans", TEMP_DIR / "canvas_library",
          TEMP_DIR / "workflows", TEMP_DIR / "workflow_runs"]:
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


def reload_server():
    import importlib
    if "server" in sys.modules:
        importlib.reload(sys.modules["server"])
    import server
    return server


def cleanup_workflows(server):
    for f in server.WORKFLOW_DIR.glob("*.json"):
        f.unlink()
    for f in server.WORKFLOW_RUN_DIR.glob("*.json"):
        f.unlink()


def make_simple_doc():
    return {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
            {"id": "n2", "type": "result", "x": 400, "y": 100, "collapsed": False, "data": {"title": "成片"}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2", "kind": "manual"},
        ],
    }


def publish_workflow(client, name="测试工作流", author="tester", family_id=None, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "name": name,
        "description": "测试说明",
        "author": author,
        "workflow_mode": "manual",
        "doc": make_simple_doc(),
    }
    if family_id:
        payload["workflow_family_id"] = family_id
    r = client.post("/api/workflows", json=payload, headers=headers)
    return r.json()


# ============================================================
# Test 1: New published workflow saves server-side owner_id
# ============================================================
def test_publish_saves_owner_id():
    """1. 新发布工作流正确保存服务端 owner_id。"""
    print("=== test_publish_saves_owner_id ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    assert_eq(result["status"], "ok", "publish should succeed")
    wf = result["workflow"]
    assert_true(wf.get("owner_id") == "user_alice123", f"owner_id should be user_alice123, got {wf.get('owner_id')}")
    assert_true(wf.get("status") == "published", f"status should be published, got {wf.get('status')}")
    assert_true("updated_at" in wf, "should have updated_at")
    assert_true("permissions" in wf, "should have permissions")
    assert_true(wf["permissions"]["can_edit"] == True, "owner can edit")
    assert_true(wf["permissions"]["can_delete"] == False, "owner cannot delete")
    assert_true(wf.get("is_owner") == True, "should be owner")


# ============================================================
# Test 2: Frontend-forged owner_id is ignored
# ============================================================
def test_forged_owner_id_ignored():
    """2. 前端伪造 owner_id 无效。"""
    print("=== test_forged_owner_id_ignored ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    payload = {
        "name": "伪造测试",
        "description": "",
        "author": "hacker",
        "workflow_mode": "manual",
        "doc": make_simple_doc(),
        "owner_id": "admin",
        "is_admin": True,
    }
    r = client.post("/api/workflows", json=payload)
    result = r.json()
    assert_eq(result["status"], "ok", "publish should succeed")
    wf = result["workflow"]
    assert_true(wf.get("owner_id") == "local_user", f"owner_id should be local_user (not forged 'admin'), got {wf.get('owner_id')}")


# ============================================================
# Test 3: Non-owner cannot modify, returns 403
# ============================================================
def test_non_owner_cannot_patch():
    """3. 普通用户不能修改别人的工作流，返回403。"""
    print("=== test_non_owner_cannot_patch ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    wf_id = result["workflow"]["workflow_id"]
    r = client.patch(f"/api/workflows/{wf_id}", json={"name": "hacked"}, headers={"Authorization": "Bearer bob456"})
    assert_eq(r.status_code, 403, "non-owner patch should return 403")


# ============================================================
# Test 4: Non-owner cannot delete, returns 403
# ============================================================
def test_non_owner_cannot_delete():
    """4. 普通用户不能删除工作流，返回403。"""
    print("=== test_non_owner_cannot_delete ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    wf_id = result["workflow"]["workflow_id"]
    r = client.delete(f"/api/workflows/{wf_id}", headers={"Authorization": "Bearer bob456"})
    assert_eq(r.status_code, 403, "non-owner delete should return 403")


# ============================================================
# Test 5: Owner can disable, restore, archive
# ============================================================
def test_owner_can_manage_status():
    """5. owner 可以停用、恢复、归档自己的工作流。"""
    print("=== test_owner_can_manage_status ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    wf_id = result["workflow"]["workflow_id"]
    # Disable
    r = client.patch(f"/api/workflows/{wf_id}", json={"status": "disabled"}, headers={"Authorization": "Bearer alice123"})
    assert_eq(r.json()["status"], "ok", "owner can disable")
    assert_eq(r.json()["workflow"]["status"], "disabled", "status should be disabled")
    # Restore
    r = client.patch(f"/api/workflows/{wf_id}", json={"status": "published"}, headers={"Authorization": "Bearer alice123"})
    assert_eq(r.json()["status"], "ok", "owner can restore")
    assert_eq(r.json()["workflow"]["status"], "published", "status should be published")
    # Archive
    r = client.patch(f"/api/workflows/{wf_id}", json={"status": "archived"}, headers={"Authorization": "Bearer alice123"})
    assert_eq(r.json()["status"], "ok", "owner can archive")
    assert_eq(r.json()["workflow"]["status"], "archived", "status should be archived")


# ============================================================
# Test 6: Owner cannot permanently delete, returns 403
# ============================================================
def test_owner_cannot_delete():
    """6. owner 不能永久删除，返回403。"""
    print("=== test_owner_cannot_delete ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    wf_id = result["workflow"]["workflow_id"]
    r = client.delete(f"/api/workflows/{wf_id}", headers={"Authorization": "Bearer alice123"})
    assert_eq(r.status_code, 403, "owner delete should return 403")


# ============================================================
# Test 7: Admin can delete entire family with all versions
# ============================================================
def test_admin_can_delete_family():
    """7. 管理员可以永久删除整个 family 的全部版本。"""
    print("=== test_admin_can_delete_family ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    # Publish v1
    result1 = publish_workflow(client, token="alice123")
    family_id = result1["workflow"]["workflow_family_id"]
    wf_id_v1 = result1["workflow"]["workflow_id"]
    # Publish v2 (same family)
    result2 = publish_workflow(client, token="alice123", family_id=family_id)
    wf_id_v2 = result2["workflow"]["workflow_id"]
    assert_true(wf_id_v1 != wf_id_v2, "versions should have different IDs")
    # Admin deletes (local_user is admin by default)
    r = client.delete(f"/api/workflows/{wf_id_v2}")
    assert_eq(r.status_code, 200, "admin delete should return 200")
    result = r.json()
    assert_eq(result["status"], "ok", "delete should succeed")
    assert_eq(result["deleted_versions"], 2, "should delete 2 versions")
    assert_true(result["family_id"] == family_id, "should return correct family_id")


# ============================================================
# Test 8: After deletion, old versions don't reappear in public list
# ============================================================
def test_deleted_versions_dont_reappear():
    """8. 删除后旧版本不会重新出现在公共列表。"""
    print("=== test_deleted_versions_dont_reappear ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result1 = publish_workflow(client, token="alice123")
    family_id = result1["workflow"]["workflow_family_id"]
    wf_id_v1 = result1["workflow"]["workflow_id"]
    result2 = publish_workflow(client, token="alice123", family_id=family_id)
    wf_id_v2 = result2["workflow"]["workflow_id"]
    # Verify it appears in list
    r = client.get("/api/workflows")
    wfs = r.json().get("workflows", [])
    assert_true(any(w["workflow_id"] == wf_id_v2 for w in wfs), "v2 should be in list before delete")
    # Delete as admin
    client.delete(f"/api/workflows/{wf_id_v2}")
    # Check it's gone from public list
    r = client.get("/api/workflows")
    wfs = r.json().get("workflows", [])
    assert_true(not any(w["workflow_family_id"] == family_id for w in wfs), "family should not appear in public list after delete")
    # Check v1 file is also gone
    assert_true(not (server.WORKFLOW_DIR / f"{wf_id_v1}.json").is_file(), "v1 file should be deleted")
    assert_true(not (server.WORKFLOW_DIR / f"{wf_id_v2}.json").is_file(), "v2 file should be deleted")


# ============================================================
# Test 9: Running task blocks deletion, returns 409
# ============================================================
def test_running_blocks_delete():
    """9. 有 running 任务时永久删除返回409。"""
    print("=== test_running_blocks_delete ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client)
    wf_id = result["workflow"]["workflow_id"]
    # Create a run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    # Set run status to running manually
    run_path = server.WORKFLOW_RUN_DIR / f"{run_id}.json"
    with run_path.open("r", encoding="utf-8") as h:
        run_doc = json.load(h)
    run_doc["status"] = "running"
    with run_path.open("w", encoding="utf-8") as h:
        json.dump(run_doc, h)
    # Try to delete as admin
    r = client.delete(f"/api/workflows/{wf_id}")
    assert_eq(r.status_code, 409, "delete with running task should return 409")


# ============================================================
# Test 10: After deletion, runs, snapshots, assets preserved
# ============================================================
def test_deletion_preserves_runs():
    """10. 删除后历史运行记录、运行快照和素材仍然存在。"""
    print("=== test_deletion_preserves_runs ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client)
    wf_id = result["workflow"]["workflow_id"]
    # Create a run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    run_id = r.json()["run"]["run_id"]
    # Verify run has workflow_snapshot
    run_path = server.WORKFLOW_RUN_DIR / f"{run_id}.json"
    with run_path.open("r", encoding="utf-8") as h:
        run_doc = json.load(h)
    assert_true("workflow_snapshot" in run_doc, "run should have workflow_snapshot")
    assert_true(len(run_doc["workflow_snapshot"].get("nodes", [])) > 0, "snapshot should have nodes")
    # Delete workflow
    client.delete(f"/api/workflows/{wf_id}")
    # Verify run file still exists
    assert_true(run_path.is_file(), "run file should still exist after workflow deletion")
    # Verify run snapshot still intact
    with run_path.open("r", encoding="utf-8") as h:
        run_doc2 = json.load(h)
    assert_true("workflow_snapshot" in run_doc2, "snapshot should still exist")
    assert_true(len(run_doc2["workflow_snapshot"].get("nodes", [])) > 0, "snapshot nodes should be intact")


# ============================================================
# Test 11: disabled/archived workflows cannot create new runs
# ============================================================
def test_disabled_archived_no_new_runs():
    """11. disabled/archived 工作流不能创建新运行。"""
    print("=== test_disabled_archived_no_new_runs ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    result = publish_workflow(client, token="alice123")
    wf_id = result["workflow"]["workflow_id"]
    # Disable
    client.patch(f"/api/workflows/{wf_id}", json={"status": "disabled"}, headers={"Authorization": "Bearer alice123"})
    # Try to create run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    assert_eq(r.status_code, 403, "disabled workflow should return 403 for new run")
    assert_true("disabled" in r.json().get("message", ""), "error message should mention disabled")
    # Archive
    client.patch(f"/api/workflows/{wf_id}", json={"status": "archived"}, headers={"Authorization": "Bearer alice123"})
    r = client.post(f"/api/workflows/{wf_id}/runs")
    assert_eq(r.status_code, 403, "archived workflow should return 403 for new run")


# ============================================================
# Test 12: Old data without owner_id/status is compatible
# ============================================================
def test_old_data_compat():
    """12. 旧数据缺少 owner_id/status 时能够兼容。"""
    print("=== test_old_data_compat ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    # Write old-style workflow without owner_id, status, updated_at
    wf_id = "oldwf" + uuid.uuid4().hex[:8]
    family_id = uuid.uuid4().hex
    old_doc = {
        "workflow_id": wf_id,
        "name": "旧工作流",
        "description": "无owner无status",
        "author": "old_author",
        "workflow_mode": "manual",
        "version": 1,
        "workflow_family_id": family_id,
        "published_at": 1000000,
        "immutable_snapshot": {"nodes": [], "edges": []},
    }
    with server.WORKFLOW_LOCK:
        server._atomic_write_json(server._workflow_path(wf_id), old_doc)
    # List should work with defaults
    r = client.get("/api/workflows")
    wfs = r.json().get("workflows", [])
    found = [w for w in wfs if w["workflow_id"] == wf_id]
    assert_true(len(found) == 1, "old workflow should appear in list")
    w = found[0]
    assert_eq(w["owner_id"], "local_user", "missing owner_id should default to local_user")
    assert_eq(w["status"], "published", "missing status should default to published")
    assert_eq(w["updated_at"], 1000000, "missing updated_at should fall back to published_at")
    # Get detail should also work
    r = client.get(f"/api/workflows/{wf_id}")
    assert_eq(r.json()["status"], "ok", "get detail should work")
    wf = r.json()["workflow"]
    assert_eq(wf["owner_id"], "local_user", "detail owner_id should be local_user")
    assert_eq(wf["status"], "published", "detail status should be published")
    # Re-run list to verify idempotency (migration shouldn't re-write)
    r2 = client.get("/api/workflows")
    wfs2 = r2.json().get("workflows", [])
    found2 = [w for w in wfs2 if w["workflow_id"] == wf_id]
    assert_true(len(found2) == 1, "old workflow should still appear (idempotent)")


# ============================================================
# Test 13: UI only shows management actions based on permissions
# ============================================================
def test_ui_permissions():
    """13. UI只根据后端 permissions 展示管理操作。"""
    print("=== test_ui_permissions ===")
    with open("static/index.html", "r", encoding="utf-8") as f:
        idx = f.read()
    # Should not have is_admin in frontend
    assert_true("is_admin" not in idx, "frontend should not have is_admin")
    # Should have permissions-based menu
    assert_true("permissions" in idx, "frontend should use permissions")
    assert_true("pmToggleWfMenu" in idx, "should have menu toggle")
    assert_true("pmEditWf" in idx, "should have edit function")
    assert_true("pmPatchWf" in idx, "should have patch function")
    assert_true("pmDeleteWf" in idx, "should have delete function")
    # Should have filter buttons
    assert_true("pmWfStatusFilter" in idx, "should have status filter variable")
    assert_true("pmSetWfFilter" in idx, "should have filter setter")
    # Should have archived status
    assert_true("archived" in idx, "should have archived status")


# ============================================================
# Test 14: Delete button has double confirmation
# ============================================================
def test_delete_double_confirm():
    """14. 删除按钮具有二次确认。"""
    print("=== test_delete_double_confirm ===")
    with open("static/index.html", "r", encoding="utf-8") as f:
        idx = f.read()
    # pmDeleteWf should have two confirm() calls
    delete_fn_start = idx.find("async function pmDeleteWf")
    assert_true(delete_fn_start >= 0, "should find pmDeleteWf function")
    delete_fn_end = idx.find("\n}", delete_fn_start)
    delete_fn = idx[delete_fn_start:delete_fn_end]
    confirm_count = delete_fn.count("confirm(")
    assert_true(confirm_count >= 2, f"should have at least 2 confirm() calls, found {confirm_count}")
    # Check for the exact confirmation text
    assert_true("将永久删除该工作流的全部历史版本" in delete_fn, "should have exact confirmation text")
    assert_true("此操作不可恢复" in delete_fn, "should mention irreversible")


# ============================================================
# Test 15: Existing project management, runs, and canvas smoke tests
# ============================================================
def test_existing_smoke():
    """15. 现有项目管理、运行记录和无限画布冒烟测试通过。"""
    print("=== test_existing_smoke ===")
    server = reload_server()
    cleanup_workflows(server)
    client = TestClient(server.app)
    # Workflow list
    r = client.get("/api/workflows")
    assert_eq(r.status_code, 200, "GET /api/workflows should return 200")
    assert_true("workflows" in r.json(), "should have workflows key")
    # Runs list
    r = client.get("/api/workflows/runs")
    assert_eq(r.status_code, 200, "GET /api/workflows/runs should return 200")
    # Canvas projects
    r = client.get("/api/canvas/projects")
    assert_eq(r.status_code, 200, "GET /api/canvas/projects should return 200")
    # Publish workflow
    result = publish_workflow(client)
    wf_id = result["workflow"]["workflow_id"]
    # Get detail
    r = client.get(f"/api/workflows/{wf_id}")
    assert_eq(r.status_code, 200, "GET /api/workflows/{id} should return 200")
    # Create run
    r = client.post(f"/api/workflows/{wf_id}/runs")
    assert_eq(r.json()["status"], "ok", "POST runs should succeed")
    run_id = r.json()["run"]["run_id"]
    # Get run
    r = client.get(f"/api/workflows/runs/{run_id}")
    assert_eq(r.status_code, 200, "GET /api/workflows/runs/{id} should return 200")
    # Versions
    r = client.get(f"/api/workflows/{wf_id}/versions")
    assert_eq(r.status_code, 200, "GET /api/workflows/{id}/versions should return 200")
    # Admin filter: disabled
    r = client.get("/api/workflows?status=disabled")
    assert_eq(r.status_code, 200, "GET /api/workflows?status=disabled should return 200")


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    tests = [
        test_publish_saves_owner_id,
        test_forged_owner_id_ignored,
        test_non_owner_cannot_patch,
        test_non_owner_cannot_delete,
        test_owner_can_manage_status,
        test_owner_cannot_delete,
        test_admin_can_delete_family,
        test_deleted_versions_dont_reappear,
        test_running_blocks_delete,
        test_deletion_preserves_runs,
        test_disabled_archived_no_new_runs,
        test_old_data_compat,
        test_ui_permissions,
        test_delete_double_confirm,
        test_existing_smoke,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  EXCEPTION: {e}")
    print(f"\n{'='*60}")
    print(f"Results: {passed} passed, {failed} failed, {len(tests)} total")
    if failed > 0:
        sys.exit(1)
    else:
        print("ALL TESTS PASSED")
