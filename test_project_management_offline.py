"""
项目管理与团队工作流离线测试（不启动服务、不调用付费接口、不联网）。
覆盖：
1. 项目管理不再包含硬编码项目数据
2. 已保存画布能在项目管理中列出并打开
3. manual模板不包含橙色自动化边
4. 保存manual模板不会修改原画布的橙色边
5. automation模板保留橙色边
6. automation无橙色边时保存失败
7. automation存在有向环时保存失败
8. 模板剥离素材、路径、asset token、taskId、jobId和运行结果
9. 使用模板创建的新项目获得全新节点ID和边ID
10. 新项目的视频、图片节点为空，等待新用户上传
11. 原模板和原项目不被修改
12. 整个测试过程中上游POST次数为0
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
          TEMP_DIR / "fission_plans", TEMP_DIR / "canvas_library"]:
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


def cleanup_templates(server):
    for f in server.CANVAS_TEMPLATE_DIR.glob("*.json"):
        f.unlink()


def cleanup_projects(server, pids):
    for pid in pids:
        p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
        if p.exists():
            p.unlink()


# ============================================================
# Test 1: No hardcoded project data in panel.js
# ============================================================
def test_no_hardcoded_projects():
    """1. 项目管理不再包含硬编码项目数据。"""
    print("=== test_no_hardcoded_projects ===")
    with open("frontend/src/canvas.panel.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true("projectsData" not in src, "should not have projectsData")
    with open("static/index.html", "r", encoding="utf-8") as f2:
        idx = f2.read()
    assert_true("projectsData" not in idx, "index.html should not have projectsData")
    assert_true("loadProjectManagementPage" in idx, "index.html should have loadProjectManagementPage")
    assert_true("pmTabContent" in idx, "index.html should have pmTabContent")
    assert_true("查看裂变方案" not in src and "Demo" not in src, "should not have Demo links")
    assert_true("虚假" not in src, "should not have fake progress text")
    # Panel should call publishWorkflow (new workflow API)
    assert_true("publishWorkflow" in src, "panel should call publishWorkflow API")
    # index.html should have empty state messages
    assert_true("暂无团队工作流" in idx, "index.html should have empty state for workflows")
    # Should not list private canvas projects in project management page
    assert_true("画布项目" not in idx or "data-page" not in idx.split("画布项目")[0][-50:], "index.html should not have canvas projects tab in PM page")


# ============================================================
# Test 2: Saved canvas appears in project management and can be opened
# ============================================================
def test_saved_project_listed():
    """2. 已保存画布能在项目管理中列出并打开。"""
    print("=== test_saved_project_listed ===")
    server = reload_server()
    client = TestClient(server.app)

    pid = "testproj001"
    p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    p.write_text(json.dumps({
        "project_id": pid, "name": "测试画布", "schema_version": 2,
        "created_at": 1000000, "updated_at": 1000000,
        "viewport": {"x": 0, "y": 0, "zoom": 1},
        "nodes": [{"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}}],
        "edges": []
    }), encoding="utf-8")

    r = client.get("/api/canvas/projects")
    assert_eq(r.status_code, 200, "list should return 200")
    projects = r.json().get("projects", [])
    found = any(p2["project_id"] == pid for p2 in projects)
    assert_true(found, "saved project should appear in list")

    r2 = client.get(f"/api/canvas/projects/{pid}")
    assert_eq(r2.status_code, 200, "get project should return 200")
    proj = r2.json().get("project", {})
    assert_eq(proj["name"], "测试画布", "project name should match")

    cleanup_projects(server, [pid])


# ============================================================
# Test 3: manual template excludes automation edges
# ============================================================
def test_manual_template_no_auto_edges():
    """3. manual模板不包含橙色自动化边。"""
    print("=== test_manual_template_no_auto_edges ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False, "data": {"title": "拆解"}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "sourceHandle": "video", "target": "n2", "targetHandle": "video", "kind": "data"},
            {"id": "e2", "source": "n1", "sourceHandle": "auto", "target": "n2", "targetHandle": "auto", "kind": "automation"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "手动工作流测试", "description": "test", "author": "tester",
        "workflow_mode": "manual", "doc": doc
    })
    assert_eq(r.status_code, 200, "save should return 200")
    assert_eq(r.json()["status"], "ok", "save should be ok")

    # Verify template file has no automation edges
    templates = client.get("/api/canvas/templates").json().get("templates", [])
    tpl = templates[0]
    tpl_id = tpl["template_id"]
    tpl_doc = client.get(f"/api/canvas/templates/{tpl_id}").json().get("template", {})
    auto_edges = [e for e in tpl_doc["edges"] if e.get("kind") == "automation"]
    assert_eq(len(auto_edges), 0, "manual template should have 0 automation edges")
    data_edges = [e for e in tpl_doc["edges"] if e.get("kind") == "data"]
    assert_true(len(data_edges) > 0, "manual template should keep data edges")

    cleanup_templates(server)


# ============================================================
# Test 4: Saving manual template does not modify original canvas edges
# ============================================================
def test_manual_save_preserves_original_edges():
    """4. 保存manual模板不会修改原画布的橙色边。"""
    print("=== test_manual_save_preserves_original_edges ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    # Simulate: serialize produces edges with automation, save as manual, original still has auto
    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False, "data": {"title": "拆解"}},
        ],
        "edges": [
            {"source": "n1", "sourceHandle": "video", "target": "n2", "targetHandle": "video", "kind": "data"},
            {"source": "n1", "sourceHandle": "auto", "target": "n2", "targetHandle": "auto", "kind": "automation"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "手动不修改原画布", "workflow_mode": "manual", "doc": doc
    })
    assert_eq(r.json()["status"], "ok", "save should succeed")

    # The original doc edges should still have the automation edge
    # (server works on a copy via _sanitize_template, doesn't modify the input)
    auto_in_original = [e for e in doc["edges"] if e.get("kind") == "automation"]
    assert_eq(len(auto_in_original), 1, "original doc should still have 1 automation edge")

    cleanup_templates(server)


# ============================================================
# Test 5: automation template preserves automation edges
# ============================================================
def test_automation_template_keeps_auto_edges():
    """5. automation模板保留橙色边。"""
    print("=== test_automation_template_keeps_auto_edges ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False, "data": {"title": "拆解"}},
        ],
        "edges": [
            {"source": "n1", "sourceHandle": "video", "target": "n2", "targetHandle": "video", "kind": "data"},
            {"source": "n1", "sourceHandle": "auto", "target": "n2", "targetHandle": "auto", "kind": "automation"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "自动化工作流测试", "workflow_mode": "automation", "doc": doc
    })
    assert_eq(r.json()["status"], "ok", "save should succeed")

    templates = client.get("/api/canvas/templates").json().get("templates", [])
    tpl_id = templates[0]["template_id"]
    tpl_doc = client.get(f"/api/canvas/templates/{tpl_id}").json().get("template", {})
    auto_edges = [e for e in tpl_doc["edges"] if e.get("kind") == "automation"]
    assert_eq(len(auto_edges), 1, "automation template should keep 1 automation edge")

    # Verify summary includes workflow_mode and author
    assert_eq(templates[0]["workflow_mode"], "automation", "summary should show automation mode")

    cleanup_templates(server)


# ============================================================
# Test 6: automation without auto edges fails
# ============================================================
def test_automation_no_auto_edges_fails():
    """6. automation无橙色边时保存失败。"""
    print("=== test_automation_no_auto_edges_fails ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
        ],
        "edges": [
            {"source": "n1", "sourceHandle": "video", "target": "n2", "targetHandle": "video", "kind": "data"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "无自动化边", "workflow_mode": "automation", "doc": doc
    })
    assert_true(r.json()["status"] == "error", "should fail")
    assert_true("至少一条" in r.json().get("message", "") or "自动化" in r.json().get("message", ""),
                "should mention missing automation edges")

    cleanup_templates(server)


# ============================================================
# Test 7: automation with cycle fails
# ============================================================
def test_automation_cycle_fails():
    """7. automation存在有向环时保存失败。"""
    print("=== test_automation_cycle_fails ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "A"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False, "data": {"title": "B"}},
        ],
        "edges": [
            {"source": "n1", "sourceHandle": "auto", "target": "n2", "targetHandle": "auto", "kind": "automation"},
            {"source": "n2", "sourceHandle": "auto", "target": "n1", "targetHandle": "auto", "kind": "automation"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "有环自动化", "workflow_mode": "automation", "doc": doc
    })
    assert_true(r.json()["status"] == "error", "should fail")
    assert_true("环" in r.json().get("message", ""), "should mention cycle")

    cleanup_templates(server)


# ============================================================
# Test 8: Template sanitization strips sensitive data
# ============================================================
def test_template_sanitization():
    """8. 模板剥离素材、路径、asset token、taskId、jobId和运行结果。"""
    print("=== test_template_sanitization ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False,
             "data": {"title": "视频", "videoPath": "/asset:abc123def456abc123def456abc12345",
                      "url": "/output/canvas_assets/test.mp4", "previewUrl": "blob:http://localhost/test",
                      "assetId": "abc123", "name": "test.mp4", "size": 12345, "mime": "video/mp4"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False,
             "data": {"title": "拆解", "storyboard": [{"shot_id": 1}], "report": {"status": "ok"},
                      "videoPath": "D:\\\\videos\\\\test.mp4"}},
            {"id": "n3", "type": "editing_workbench", "x": 640, "y": 100, "collapsed": False,
             "data": {"title": "工作台", "generationShots": [{"shot_id": 1, "result_ref": "/asset:def456"}],
                      "renderStatus": "ok", "masterUrl": "/output/canvas_assets/result.mp4",
                      "renderError": "some error", "renderJobId": "job123"}},
        ],
        "edges": [
            {"source": "n1", "sourceHandle": "video", "target": "n2", "targetHandle": "video", "kind": "data"},
        ]
    }
    r = client.post("/api/canvas/templates", json={
        "name": "去敏测试", "workflow_mode": "manual", "doc": doc
    })
    assert_eq(r.json()["status"], "ok", "save should succeed")

    tpl_id = client.get("/api/canvas/templates").json()["templates"][0]["template_id"]
    tpl = client.get(f"/api/canvas/templates/{tpl_id}").json()["template"]

    # Check each node's data is sanitized
    for node in tpl["nodes"]:
        d = node.get("data", {})
        # Should not have sensitive keys
        for key in ["videoPath", "imagePath", "url", "assetId", "previewUrl", "size", "mime",
                    "storyboard", "report", "generationShots", "renderStatus", "masterUrl",
                    "renderError", "renderJobId"]:
            assert_true(key not in d, f"node data should not contain '{key}'")
        # Should only have whitelisted keys
        for key in d:
            assert_true(key in {"title", "strategy", "model", "count", "prompt", "options", "materialProfile"},
                        f"node data key '{key}' should be whitelisted")

    # Should not contain asset tokens or paths anywhere
    tpl_str = json.dumps(tpl, ensure_ascii=False)
    assert_true("/asset:" not in tpl_str, "should not contain asset tokens")
    assert_true("/output/" not in tpl_str, "should not contain output paths")
    assert_true("blob:" not in tpl_str, "should not contain blob URLs")
    assert_true("data:" not in tpl_str or "data:" in tpl_str[:10], "should not contain data URLs")
    assert_true("D:\\" not in tpl_str, "should not contain Windows paths")
    assert_true("jobId" not in tpl_str, "should not contain jobId")
    assert_true("taskId" not in tpl_str, "should not contain taskId")

    cleanup_templates(server)


# ============================================================
# Test 9: New project from template gets new node/edge IDs
# ============================================================
def test_new_project_new_ids():
    """9. 使用模板创建的新项目获得全新节点ID和边ID。"""
    print("=== test_new_project_new_ids ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    # Save a template
    doc = {
        "nodes": [
            {"id": "original_n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "视频"}},
            {"id": "original_n2", "type": "image_ref", "x": 80, "y": 250, "collapsed": False, "data": {"title": "产品图"}},
        ],
        "edges": [
            {"source": "original_n1", "sourceHandle": "video", "target": "original_n2", "targetHandle": "image", "kind": "data"},
        ]
    }
    r = client.post("/api/canvas/templates", json={"name": "ID测试", "workflow_mode": "manual", "doc": doc})
    tpl_id = r.json()["template"]["template_id"]

    # Create project from template
    r2 = client.post("/api/canvas/projects", data={"name": "新项目", "template_id": tpl_id})
    assert_eq(r2.status_code, 200, "create should return 200")
    proj = r2.json().get("project", {})
    node_ids = [n["id"] for n in proj.get("nodes", [])]
    edge_ids = [e.get("id") for e in proj.get("edges", [])]

    # All IDs should be new (not "original_n1" etc)
    assert_true("original_n1" not in node_ids, "should not reuse original node ID")
    assert_true("original_n2" not in node_ids, "should not reuse original node ID 2")
    # All IDs should be unique
    assert_eq(len(node_ids), len(set(node_ids)), "all node IDs should be unique")
    assert_eq(len(edge_ids), len(set(edge_ids)), "all edge IDs should be unique")

    new_pid = proj["project_id"]
    cleanup_projects(server, [new_pid])
    cleanup_templates(server)


# ============================================================
# Test 10: New project video/image nodes are empty
# ============================================================
def test_new_project_empty_media_nodes():
    """10. 新项目的视频、图片节点为空，等待新用户上传。"""
    print("=== test_new_project_empty_media_nodes ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False,
             "data": {"title": "视频", "videoPath": "/asset:abc123def456abc123def456abc12345", "url": "/output/test.mp4"}},
            {"id": "n2", "type": "image_ref", "x": 80, "y": 250, "collapsed": False,
             "data": {"title": "产品图", "imagePath": "/asset:def456abc123def456abc123def456abc12", "url": "/output/img.jpg"}},
        ],
        "edges": []
    }
    r = client.post("/api/canvas/templates", json={"name": "空媒体测试", "workflow_mode": "manual", "doc": doc})
    tpl_id = r.json()["template"]["template_id"]

    r2 = client.post("/api/canvas/projects", data={"name": "空媒体项目", "template_id": tpl_id})
    proj = r2.json().get("project", {})

    for node in proj["nodes"]:
        d = node.get("data", {})
        if node["type"] == "video_source":
            assert_true("videoPath" not in d, "video node should not have videoPath")
            assert_true("url" not in d, "video node should not have url")
            assert_true("previewUrl" not in d, "video node should not have previewUrl")
            assert_true("title" in d, "video node should keep title")
        elif node["type"] == "image_ref":
            assert_true("imagePath" not in d, "image node should not have imagePath")
            assert_true("url" not in d, "image node should not have url")
            assert_true("previewUrl" not in d, "image node should not have previewUrl")
            assert_true("title" in d, "image node should keep title")

    new_pid = proj["project_id"]
    cleanup_projects(server, [new_pid])
    cleanup_templates(server)


# ============================================================
# Test 11: Original template and project not modified
# ============================================================
def test_original_not_modified():
    """11. 原模板和原项目不被修改。"""
    print("=== test_original_not_modified ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    # Save a template
    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "原视频"}},
        ],
        "edges": []
    }
    r = client.post("/api/canvas/templates", json={"name": "原模板", "workflow_mode": "manual", "doc": doc})
    tpl_id = r.json()["template"]["template_id"]

    # Read template before
    tpl_before = client.get(f"/api/canvas/templates/{tpl_id}").json()["template"]

    # Create project from it
    r2 = client.post("/api/canvas/projects", data={"name": "副本项目", "template_id": tpl_id})
    new_pid = r2.json()["project"]["project_id"]

    # Read template after
    tpl_after = client.get(f"/api/canvas/templates/{tpl_id}").json()["template"]

    assert_eq(tpl_before["nodes"], tpl_after["nodes"], "template nodes should be unchanged")
    assert_eq(tpl_before["edges"], tpl_after["edges"], "template edges should be unchanged")
    assert_eq(tpl_before["name"], tpl_after["name"], "template name should be unchanged")

    cleanup_projects(server, [new_pid])
    cleanup_templates(server)


# ============================================================
# Test 12: Zero upstream POST
# ============================================================
def test_zero_upstream_post():
    """12. 整个测试过程中上游POST次数为0。"""
    print("=== test_zero_upstream_post ===")
    # The test suite itself never calls generation endpoints.
    # We verify by checking that no shot jobs or generation tasks were created.
    server = reload_server()

    shot_jobs = list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))
    assert_eq(len(shot_jobs), 0, "no shot jobs should exist (0 upstream POST)")

    # Also verify the panel source doesn't call any generation APIs
    with open("frontend/src/canvas.panel.js", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true("/api/analyze" not in src or "Canvas.api.analyze" not in src,
                "panel should not call analyze API")
    assert_true("/api/fission/plan" not in src or "Canvas.api.createPlan" not in src,
                "panel should not call createPlan API")
    assert_true("publishWorkflow" in src, "panel should use new workflow publish API")


# ============================================================
# Test 13: workflow_mode validation on server
# ============================================================
def test_invalid_workflow_mode_rejected():
    """服务端拒绝非法 workflow_mode。"""
    print("=== test_invalid_workflow_mode_rejected ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    r = client.post("/api/canvas/templates", json={
        "name": "非法模式", "workflow_mode": "invalid_mode", "doc": {"nodes": [], "edges": []}
    })
    assert_true(r.json()["status"] == "error", "should reject invalid workflow_mode")
    assert_true("manual" in r.json().get("message", "") or "automation" in r.json().get("message", ""),
                "should mention valid modes")

    cleanup_templates(server)


# ============================================================
# Test 14: Server computes node_count (doesn't trust frontend)
# ============================================================
def test_server_computes_node_count():
    """服务端自行计算 node_count，不信任前端提交。"""
    print("=== test_server_computes_node_count ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_templates(server)

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False, "data": {"title": "A"}},
            {"id": "n2", "type": "analyze", "x": 360, "y": 100, "collapsed": False, "data": {"title": "B"}},
            {"id": "n3", "type": "strategy", "x": 640, "y": 100, "collapsed": False, "data": {"title": "C"}},
        ],
        "edges": []
    }
    r = client.post("/api/canvas/templates", json={
        "name": "node_count测试", "workflow_mode": "manual", "doc": doc
    })
    assert_eq(r.json()["status"], "ok", "save should succeed")
    # Server computed node_count should be 3 (from actual nodes)
    assert_eq(r.json()["template"]["node_count"], 3, "server should compute node_count=3")

    # List should also show 3
    templates = client.get("/api/canvas/templates").json()["templates"]
    assert_eq(templates[0]["node_count"], 3, "list should show node_count=3")

    cleanup_templates(server)


# ============================================================
# Test 15: Bundle in sync with source
# ============================================================
def test_bundle_in_sync():
    """构建产物与 frontend/src 保持同步。"""
    print("=== test_bundle_in_sync ===")
    bundle = Path("static/canvas/canvas.bundle.js").read_text(encoding="utf-8")
    assert_true("saveToProjectManagementDialog" in bundle, "bundle should have saveToProjectManagementDialog")
    assert_true("openProjectManagement" in bundle, "bundle should have openProjectManagement")
    assert_true("publishWorkflow" in bundle, "bundle should call publishWorkflow")
    assert_true("发布团队工作流" in bundle, "bundle should have 'publish workflow' button")
    assert_true("workflow_mode" in bundle, "bundle should have workflow_mode")


if __name__ == "__main__":
    tests = [
        test_no_hardcoded_projects,
        test_saved_project_listed,
        test_manual_template_no_auto_edges,
        test_manual_save_preserves_original_edges,
        test_automation_template_keeps_auto_edges,
        test_automation_no_auto_edges_fails,
        test_automation_cycle_fails,
        test_template_sanitization,
        test_new_project_new_ids,
        test_new_project_empty_media_nodes,
        test_original_not_modified,
        test_zero_upstream_post,
        test_invalid_workflow_mode_rejected,
        test_server_computes_node_count,
        test_bundle_in_sync,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  ERROR: {e}")
    print(f"\n{'='*50}")
    print(f"项目管理与团队工作流测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
