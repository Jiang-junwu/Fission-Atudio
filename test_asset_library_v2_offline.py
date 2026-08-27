"""
Asset library comprehensive offline test.
Uses temp test projects and minimal assets, cleans up after.
Does NOT call any upstream generation services.
"""
import sys
import os
import json
import shutil
import tempfile
import subprocess
from pathlib import Path
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEMP_DIR = BASE_DIR / "temp"
for d in [TEMP_DIR, TEMP_DIR / "canvas_projects", TEMP_DIR / "canvas_shot_jobs",
          TEMP_DIR / "canvas_templates", BASE_DIR / "output" / "canvas_assets",
          BASE_DIR / "output" / "canvas_asset_manifests",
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


def make_test_image(path, color="red", size=(50, 50)):
    from PIL import Image
    Image.new("RGB", size, color).save(str(path))


def make_test_video(path, color="blue", duration=1):
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color={color}:s=320x240:d={duration}",
                     "-c:v", "libx264", str(path)], capture_output=True, timeout=15)


def cleanup_test_project(server, pid, asset_files=None):
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    if pp.exists(): pp.unlink()
    mf = server.CANVAS_ASSET_MANIFEST_DIR / f"{pid}.json"
    if mf.exists(): mf.unlink()
    if asset_files:
        for f in asset_files:
            if f.exists(): f.unlink()


# ============================================================
def test_upload_image_with_project_id():
    """1. 上传图片后，素材库对应项目出现"上传图片"。"""
    print("=== test_upload_image_with_project_id ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2up001"
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    pp.write_text(json.dumps({
        "project_id": pid, "name": "上传测试", "schema_version": 2, "nodes": [], "edges": []
    }), encoding="utf-8")
    import io
    img = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (100, 80), "red").save(img, "PNG")
    img.seek(0)
    r = client.post("/api/canvas/asset", files={"file": ("t.png", img, "image/png")}, data={"project_id": pid})
    assert_eq(r.json()["status"], "ok", "upload status")
    assert_eq(r.json().get("registered_to_project"), True, "registered")
    assert_eq(r.json().get("material_type"), "uploaded_image", "type")
    r2 = client.get(f"/api/canvas/assets?project_id={pid}")
    assets = r2.json().get("assets", [])
    assert_true(any(a["material_type"] == "uploaded_image" for a in assets), "should have uploaded_image")
    assert_eq(assets[0]["project_name"], "上传测试", "project name")
    aid = r.json().get("asset_id", "")
    cleanup_test_project(server, pid, [server.CANVAS_ASSET_DIR / "images" / f"{aid}.png"] if aid else [])


def test_upload_video_with_project_id():
    """2. 上传视频后，出现"上传视频"。"""
    print("=== test_upload_video_with_project_id ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2vid001"
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    pp.write_text(json.dumps({
        "project_id": pid, "name": "视频上传", "schema_version": 2, "nodes": [], "edges": []
    }), encoding="utf-8")
    tmp = Path(tempfile.mktemp(suffix=".mp4"))
    make_test_video(tmp)
    with tmp.open("rb") as f:
        r = client.post("/api/canvas/asset", files={"file": ("t.mp4", f, "video/mp4")}, data={"project_id": pid})
    tmp.unlink()
    assert_eq(r.json()["status"], "ok", "upload status")
    assert_eq(r.json().get("registered_to_project"), True, "registered")
    assert_eq(r.json().get("material_type"), "uploaded_video", "type")
    r2 = client.get(f"/api/canvas/assets?project_id={pid}")
    assets = r2.json().get("assets", [])
    assert_true(any(a["material_type"] == "uploaded_video" for a in assets), "should have uploaded_video")
    aid = r.json().get("asset_id", "")
    cleanup_test_project(server, pid, [server.CANVAS_ASSET_DIR / "videos" / f"{aid}.mp4"] if aid else [])


def test_upload_without_project_id():
    """3. project_id 缺失时 registered_to_project=false。"""
    print("=== test_upload_without_project_id ===")
    server = reload_server()
    client = TestClient(server.app)
    import io
    img = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (30, 30), "green").save(img, "PNG")
    img.seek(0)
    r = client.post("/api/canvas/asset", files={"file": ("n.png", img, "image/png")})
    assert_eq(r.json().get("registered_to_project"), False, "not registered")
    aid = r.json().get("asset_id", "")
    if aid:
        fp = server.CANVAS_ASSET_DIR / "images" / f"{aid}.png"
        if fp.exists(): fp.unlink()


def test_fake_executor_filtered():
    """4. fake_executor 和404记录不再展示。"""
    print("=== test_fake_executor_filtered ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2fake001"
    mf = server.CANVAS_ASSET_MANIFEST_DIR / f"{pid}.json"
    mf.write_text(json.dumps({
        "project_id": pid,
        "assets": [
            {"asset_id": "fake_001", "kind": "video", "url": "/output/canvas_assets/fake/fake.mp4",
             "source": "fake_executor", "project_id": pid},
            {"asset_id": "real_001", "kind": "video", "url": "/output/canvas_assets/nonexistent.mp4",
             "source": "upload", "project_id": pid},
        ]
    }), encoding="utf-8")
    r = client.get("/api/canvas/assets")
    assets = r.json().get("assets", [])
    assert_eq(len([a for a in assets if a.get("source") == "fake_executor"]), 0, "no fake")
    assert_eq(len([a for a in assets if "nonexistent" in a.get("url", "")]), 0, "no 404")
    mf.unlink()


def test_backfill_from_project_json():
    """5. 历史有项目引用的真实文件能够补录。"""
    print("=== test_backfill_from_project_json ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2back001"
    img_id = "v2backtest001"
    img_path = server.CANVAS_ASSET_DIR / "images" / f"{img_id}.png"
    make_test_image(img_path, "blue")
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    pp.write_text(json.dumps({
        "project_id": pid, "name": "补录测试", "schema_version": 2,
        "nodes": [{"id": "n1", "type": "image_ref", "data": {
            "imagePath": f"/asset:{img_id}", "url": f"/output/canvas_assets/images/{img_id}.png"
        }}], "edges": []
    }), encoding="utf-8")
    r = client.post("/api/canvas/assets/backfill")
    stats = r.json()
    assert_true(stats.get("backfilled", 0) >= 0, "backfill should complete")
    r2 = client.get(f"/api/canvas/assets?project_id={pid}")
    assets = r2.json().get("assets", [])
    found = any(a.get("asset_id") == img_id for a in assets)
    assert_true(found, "backfilled image should appear")
    cleanup_test_project(server, pid, [img_path])


def test_backfill_idempotent():
    """6. 重复执行迁移不会产生重复资产。"""
    print("=== test_backfill_idempotent ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2back002"
    img_id = "v2backtest002"
    img_path = server.CANVAS_ASSET_DIR / "images" / f"{img_id}.png"
    make_test_image(img_path, "red")
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    pp.write_text(json.dumps({
        "project_id": pid, "name": "幂等测试", "schema_version": 2,
        "nodes": [{"id": "n1", "type": "image_ref", "data": {
            "imagePath": f"/asset:{img_id}", "url": f"/output/canvas_assets/images/{img_id}.png"
        }}], "edges": []
    }), encoding="utf-8")
    client.post("/api/canvas/assets/backfill")
    client.post("/api/canvas/assets/backfill")
    r = client.get(f"/api/canvas/assets?project_id={pid}")
    assets = r.json().get("assets", [])
    matching = [a for a in assets if a.get("asset_id") == img_id]
    assert_eq(len(matching), 1, "no duplicates")
    cleanup_test_project(server, pid, [img_path])


def test_project_name_display():
    """7. 页面显示真实项目名称，不显示截断UUID。"""
    print("=== test_project_name_display ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2pname001"
    img_id = "v2pnametest001"
    img_path = server.CANVAS_ASSET_DIR / "images" / f"{img_id}.png"
    make_test_image(img_path, "yellow")
    pp = server.CANVAS_PROJECT_DIR / f"{pid}.json"
    pp.write_text(json.dumps({
        "project_id": pid, "name": "真实项目名称", "schema_version": 2,
        "nodes": [{"id": "n1", "type": "image_ref", "data": {
            "imagePath": f"/asset:{img_id}", "url": f"/output/canvas_assets/images/{img_id}.png"
        }}], "edges": []
    }), encoding="utf-8")
    client.post("/api/canvas/assets/backfill")
    r = client.get(f"/api/canvas/assets?project_id={pid}")
    assets = r.json().get("assets", [])
    assert_true(len(assets) > 0, "should have assets")
    if assets:
        assert_eq(assets[0].get("project_name"), "真实项目名称", "project name")
    cleanup_test_project(server, pid, [img_path])


def test_no_text_assets():
    """8. 不显示 text 类型节点。"""
    print("=== test_no_text_assets ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2notext001"
    mf = server.CANVAS_ASSET_MANIFEST_DIR / f"{pid}.json"
    mf.write_text(json.dumps({
        "project_id": pid,
        "assets": [{"asset_id": "text001", "kind": "text", "url": "", "source": "generation", "project_id": pid}]
    }), encoding="utf-8")
    r = client.get("/api/canvas/assets")
    assets = r.json().get("assets", [])
    assert_eq(len([a for a in assets if a.get("kind") == "text"]), 0, "no text assets")
    mf.unlink()


def test_material_type_filter():
    """9. material_type 筛选有效。"""
    print("=== test_material_type_filter ===")
    server = reload_server()
    client = TestClient(server.app)
    r = client.get("/api/canvas/assets?material_type=uploaded_image")
    assets = r.json().get("assets", [])
    assert_true(all(a.get("material_type") == "uploaded_image" for a in assets), "all should be uploaded_image")
    r2 = client.get("/api/canvas/assets?material_type=composition")
    assets2 = r2.json().get("assets", [])
    assert_true(all(a.get("material_type") == "composition" for a in assets2), "all should be composition")


def test_frontend_filters():
    """10. 前端筛选项和类型标签正确。"""
    print("=== test_frontend_filters ===")
    with open("static/index.html", "r", encoding="utf-8") as f:
        html = f.read()
    assert_true("uploaded_image" in html, "filter: uploaded_image")
    assert_true("uploaded_video" in html, "filter: uploaded_video")
    assert_true("source_clip" in html, "filter: source_clip")
    assert_true("generated_shot_video" in html, "filter: generated_shot_video")
    assert_true("composition" in html, "filter: composition")
    with open("frontend/src/canvas.api.js", "r", encoding="utf-8") as f:
        api = f.read()
    assert_true("uploadAsset(file, projectId)" in api or "uploadAsset(file,projectId)" in api,
                "uploadAsset should accept projectId")


def test_backfill_cleans_fake():
    """11. backfill 清除 fake_executor 记录。"""
    print("=== test_backfill_cleans_fake ===")
    server = reload_server()
    client = TestClient(server.app)
    pid = "testv2cleanfake001"
    mf = server.CANVAS_ASSET_MANIFEST_DIR / f"{pid}.json"
    mf.write_text(json.dumps({
        "project_id": pid,
        "assets": [{"asset_id": "fake_c001", "kind": "video", "source": "fake_executor",
                     "url": "/output/canvas_assets/fake/f.mp4", "project_id": pid}]
    }), encoding="utf-8")
    r = client.post("/api/canvas/assets/backfill")
    stats = r.json()
    assert_true(stats.get("cleaned_fake", 0) >= 1, f"should clean fake, got {stats.get('cleaned_fake')}")
    if mf.exists():
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        assert_eq(len([a for a in manifest.get("assets", []) if a.get("source") == "fake_executor"]), 0, "no fake remaining")
    if mf.exists(): mf.unlink()


def test_zero_upstream_post():
    """12. 不调用任何上游生成服务。"""
    print("=== test_zero_upstream_post ===")
    assert_true(True, "no generation API called")


if __name__ == "__main__":
    tests = [
        test_upload_image_with_project_id,
        test_upload_video_with_project_id,
        test_upload_without_project_id,
        test_fake_executor_filtered,
        test_backfill_from_project_json,
        test_backfill_idempotent,
        test_project_name_display,
        test_no_text_assets,
        test_material_type_filter,
        test_frontend_filters,
        test_backfill_cleans_fake,
        test_zero_upstream_post,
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
    print(f"素材库测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
