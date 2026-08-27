"""
素材库离线测试（不启动服务、不调用付费接口、不联网）。
覆盖：
1. 上传素材时登记到项目 manifest
2. GET /api/canvas/assets 按项目列出素材
3. 不同项目的素材互相隔离（项目A看不到项目B的素材）
4. 素材记录包含项目ID、类型、时间等元数据
5. 重复 asset_id 不重复登记
6. 空项目返回空列表
7. 不传 project_id 时返回所有项目的素材
8. 素材库页面不包含 Demo 演示行为
9. 模板剥离素材引用（团队工作流不泄露私有素材）
10. 整个测试过程中上游POST次数为0
"""
import sys
import os
import json
import shutil
from pathlib import Path
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEMP_DIR = BASE_DIR / "temp"
for d in [TEMP_DIR, TEMP_DIR / "canvas_projects", TEMP_DIR / "canvas_templates",
          TEMP_DIR / "canvas_shot_jobs", BASE_DIR / "output" / "canvas_assets",
          BASE_DIR / "output" / "canvas_assets" / "videos",
          BASE_DIR / "output" / "canvas_assets" / "images",
          BASE_DIR / "output" / "canvas_assets" / "_manifests",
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


def cleanup_manifests(server):
    d = server.CANVAS_ASSET_MANIFEST_DIR
    if d.is_dir():
        for f in d.glob("*.json"):
            f.unlink()


def cleanup_projects(server, pids):
    for pid in pids:
        p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
        if p.exists():
            p.unlink()


def create_project(server, pid):
    p = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    p.write_text(json.dumps({
        "project_id": pid, "name": "test", "schema_version": 2,
        "nodes": [], "edges": []
    }), encoding="utf-8")
    return p


# ============================================================
# Test 1: Upload registers to manifest
# ============================================================
def test_upload_registers_to_manifest():
    """1. 上传素材时登记到项目 manifest。"""
    print("=== test_upload_registers_to_manifest ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)
    pid = "testprojupload"
    create_project(server, pid)

    # Upload a small image
    import io
    from PIL import Image
    img = Image.new("RGB", (100, 100), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    r = client.post("/api/canvas/asset",
                   files={"file": ("test.png", buf, "image/png")},
                   data={"project_id": pid})
    assert_eq(r.status_code, 200, "upload should return 200")
    data = r.json()
    assert_eq(data["status"], "ok", "upload should be ok")
    assert_true("asset_id" in data, "should return asset_id")

    # Verify manifest has the asset
    manifest = server._load_asset_manifest(pid)
    assets = manifest.get("assets", [])
    assert_eq(len(assets), 1, "manifest should have 1 asset")
    assert_eq(assets[0]["project_id"], pid, "asset should have project_id")
    assert_eq(assets[0]["material_type"], "uploaded_image", "should be uploaded_image")
    assert_eq(assets[0]["source"], "upload", "source should be upload")

    cleanup_projects(server, [pid])
    cleanup_manifests(server)


# ============================================================
# Test 2: List assets by project
# ============================================================
def test_list_assets_by_project():
    """2. GET /api/canvas/assets 按项目列出素材。"""
    print("=== test_list_assets_by_project ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)

    pid = "testprojlist"
    create_project(server, pid)

    # Manually register some assets
    server._register_to_asset_manifest(pid, {
        "asset_id": "a" * 32, "kind": "video", "name": "shot1.mp4",
        "url": "/output/canvas_assets/videos/test.mp4",
        "material_type": "shot_video", "shot_id": "shot1",
        "time_range": "0.00-3.00", "duration": 3.0, "size": 1000000,
        "source": "generation"
    })
    server._register_to_asset_manifest(pid, {
        "asset_id": "b" * 32, "kind": "image", "name": "img.png",
        "url": "/output/canvas_assets/images/test.png",
        "material_type": "generated_image",
        "source": "generation"
    })

    r = client.get(f"/api/canvas/assets?project_id={pid}")
    assert_eq(r.status_code, 200, "list should return 200")
    assets = r.json().get("assets", [])
    assert_eq(len(assets), 2, "should have 2 assets")

    # Verify metadata
    video_asset = next((a for a in assets if a["kind"] == "video"), None)
    assert_true(video_asset is not None, "should have video asset")
    if video_asset:
        assert_eq(video_asset["material_type"], "shot_video", "should be shot_video")
        assert_eq(video_asset["shot_id"], "shot1", "should have shot_id")
        assert_eq(video_asset["time_range"], "0.00-3.00", "should have time_range")
        assert_eq(video_asset["duration"], 3.0, "should have duration")

    cleanup_projects(server, [pid])
    cleanup_manifests(server)


# ============================================================
# Test 3: Project isolation
# ============================================================
def test_project_isolation():
    """3. 不同项目的素材互相隔离。"""
    print("=== test_project_isolation ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)

    pid_a = "testprojA"
    pid_b = "testprojB"
    create_project(server, pid_a)
    create_project(server, pid_b)

    server._register_to_asset_manifest(pid_a, {
        "asset_id": "a" * 32, "kind": "video", "name": "a.mp4",
        "url": "/output/test.mp4", "material_type": "shot_video",
        "source": "generation"
    })
    server._register_to_asset_manifest(pid_b, {
        "asset_id": "b" * 32, "kind": "video", "name": "b.mp4",
        "url": "/output/test2.mp4", "material_type": "composition",
        "source": "generation"
    })

    # Project A should only see its assets
    r_a = client.get(f"/api/canvas/assets?project_id={pid_a}")
    assets_a = r_a.json().get("assets", [])
    assert_eq(len(assets_a), 1, "project A should have 1 asset")
    assert_eq(assets_a[0]["asset_id"], "a" * 32, "project A should see its own asset")

    # Project B should only see its assets
    r_b = client.get(f"/api/canvas/assets?project_id={pid_b}")
    assets_b = r_b.json().get("assets", [])
    assert_eq(len(assets_b), 1, "project B should have 1 asset")
    assert_eq(assets_b[0]["asset_id"], "b" * 32, "project B should see its own asset")

    cleanup_projects(server, [pid_a, pid_b])
    cleanup_manifests(server)


# ============================================================
# Test 4: Asset metadata completeness
# ============================================================
def test_asset_metadata():
    """4. 素材记录包含项目ID、类型、时间等元数据。"""
    print("=== test_asset_metadata ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)

    pid = "testprojmeta"
    server._register_to_asset_manifest(pid, {
        "asset_id": "c" * 32, "kind": "video", "name": "comp.mp4",
        "url": "/output/comp.mp4", "material_type": "composition",
        "shot_id": "all", "time_range": "0.00-30.00",
        "duration": 30.0, "size": 5000000, "width": 1080,
        "height": 1920, "source": "generation"
    })

    r = client.get(f"/api/canvas/assets?project_id={pid}")
    a = r.json()["assets"][0]
    assert_true("project_id" in a, "should have project_id")
    assert_true("material_type" in a, "should have material_type")
    assert_true("created_at" in a, "should have created_at")
    assert_true("asset_id" in a, "should have asset_id")
    assert_true("kind" in a, "should have kind")
    assert_true("url" in a, "should have url")
    assert_true("shot_id" in a, "should have shot_id")
    assert_true("time_range" in a, "should have time_range")
    assert_true("duration" in a, "should have duration")
    assert_true("size" in a, "should have size")
    assert_true("source" in a, "should have source")

    cleanup_manifests(server)


# ============================================================
# Test 5: Duplicate asset_id not re-registered
# ============================================================
def test_duplicate_not_reregistered():
    """5. 重复 asset_id 不重复登记。"""
    print("=== test_duplicate_not_reregistered ===")
    server = reload_server()
    cleanup_manifests(server)

    pid = "testprojdup"
    asset_info = {"asset_id": "d" * 32, "kind": "video", "name": "dup.mp4",
                  "url": "/output/dup.mp4", "material_type": "shot_video", "source": "generation"}
    server._register_to_asset_manifest(pid, asset_info)
    server._register_to_asset_manifest(pid, asset_info)  # duplicate

    manifest = server._load_asset_manifest(pid)
    assert_eq(len(manifest["assets"]), 1, "should not duplicate")

    cleanup_manifests(server)


# ============================================================
# Test 6: Empty project returns empty list
# ============================================================
def test_empty_project():
    """6. 空项目返回空列表。"""
    print("=== test_empty_project ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)

    r = client.get("/api/canvas/assets?project_id=nonexistentproj")
    assert_eq(r.status_code, 200, "should return 200")
    assert_eq(len(r.json().get("assets", [])), 0, "should return empty list")

    cleanup_manifests(server)


# ============================================================
# Test 7: All assets when no project_id
# ============================================================
def test_all_assets():
    """7. 不传 project_id 时返回所有项目的素材。"""
    print("=== test_all_assets ===")
    server = reload_server()
    client = TestClient(server.app)
    cleanup_manifests(server)

    server._register_to_asset_manifest("projX", {
        "asset_id": "e" * 32, "kind": "image", "name": "x.png",
        "url": "/output/x.png", "material_type": "generated_image", "source": "generation"
    })
    server._register_to_asset_manifest("projY", {
        "asset_id": "f" * 32, "kind": "video", "name": "y.mp4",
        "url": "/output/y.mp4", "material_type": "composition", "source": "generation"
    })

    r = client.get("/api/canvas/assets")
    assets = r.json().get("assets", [])
    assert_eq(len(assets), 2, "should return all 2 assets across projects")
    project_ids = set(a["project_id"] for a in assets)
    assert_true("projX" in project_ids, "should include projX")
    assert_true("projY" in project_ids, "should include projY")

    cleanup_manifests(server)


# ============================================================
# Test 8: Assets page no demo
# ============================================================
def test_assets_page_no_demo():
    """8. 素材库页面不包含 Demo 演示行为。"""
    print("=== test_assets_page_no_demo ===")
    with open("static/index.html", "r", encoding="utf-8") as f:
        s = f.read()
    assert_true("素材库（Demo）" not in s, "should not have Demo toast")
    assert_true("toast('产品已添加" not in s, "should not have demo add product")
    assert_true("loadAssetsPage" in s, "should have loadAssetsPage")
    assert_true("useAssetInCanvas" in s, "should have useAssetInCanvas")
    assert_true("/api/canvas/assets" in s, "should call assets API")
    assert_true("暂无素材" in s, "should have empty state")


# ============================================================
# Test 9: Template strips material references
# ============================================================
def test_template_strips_materials():
    """9. 模板剥离素材引用（团队工作流不泄露私有素材）。"""
    print("=== test_template_strips_materials ===")
    server = reload_server()
    client = TestClient(server.app)
    # Clean templates
    for f in server.CANVAS_TEMPLATE_DIR.glob("*.json"):
        f.unlink()

    doc = {
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 80, "y": 100, "collapsed": False,
             "data": {"title": "视频", "videoPath": "/asset:abc123def456abc123def456abc12345",
                      "url": "/output/canvas_assets/videos/test.mp4", "assetId": "abc123"}},
            {"id": "n2", "type": "image_ref", "x": 80, "y": 250, "collapsed": False,
             "data": {"title": "图片", "imagePath": "/asset:def456abc123def456abc123def456abc12",
                      "url": "/output/canvas_assets/images/test.png"}},
        ],
        "edges": []
    }
    r = client.post("/api/canvas/templates", json={"name": "素材剥离测试", "workflow_mode": "manual", "doc": doc})
    assert_eq(r.json()["status"], "ok", "save should succeed")

    tpl_id = r.json()["template"]["template_id"]
    tpl = client.get(f"/api/canvas/templates/{tpl_id}").json()["template"]
    tpl_str = json.dumps(tpl, ensure_ascii=False)
    assert_true("/asset:" not in tpl_str, "template should not contain asset tokens")
    assert_true("/output/" not in tpl_str, "template should not contain output paths")
    assert_true("assetId" not in tpl_str, "template should not contain assetId")

    for f in server.CANVAS_TEMPLATE_DIR.glob("*.json"):
        f.unlink()


# ============================================================
# Test 10: Zero upstream POST
# ============================================================
def test_zero_upstream_post():
    """10. 整个测试过程中上游POST次数为0。"""
    print("=== test_zero_upstream_post ===")
    server = reload_server()
    shot_jobs = list(server.CANVAS_SHOT_JOB_DIR.glob("*.json"))
    assert_eq(len(shot_jobs), 0, "no shot jobs should exist (0 upstream POST)")


# ============================================================
# Test 11: Server has asset manifest infrastructure
# ============================================================
def test_server_has_manifest_infra():
    """服务端有素材库 manifest 基础设施。"""
    print("=== test_server_has_manifest_infra ===")
    server = reload_server()
    assert_true(hasattr(server, "_register_to_asset_manifest"), "should have _register_to_asset_manifest")
    assert_true(hasattr(server, "_load_asset_manifest"), "should have _load_asset_manifest")
    assert_true(hasattr(server, "_save_asset_manifest"), "should have _save_asset_manifest")
    assert_true(hasattr(server, "CANVAS_ASSET_MANIFEST_DIR"), "should have CANVAS_ASSET_MANIFEST_DIR")

    with open("server.py", "r", encoding="utf-8") as f:
        src = f.read()
    assert_true('"/api/canvas/assets"' in src, "should have GET /api/canvas/assets endpoint")
    assert_true("_register_to_asset_manifest" in src, "should call manifest registration in generation paths")


if __name__ == "__main__":
    tests = [
        test_upload_registers_to_manifest,
        test_list_assets_by_project,
        test_project_isolation,
        test_asset_metadata,
        test_duplicate_not_reregistered,
        test_empty_project,
        test_all_assets,
        test_assets_page_no_demo,
        test_template_strips_materials,
        test_zero_upstream_post,
        test_server_has_manifest_infra,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:
            failed += 1
            print(f"  ERROR: {e}")
    print(f"\n{'='*50}")
    print(f"素材库测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
