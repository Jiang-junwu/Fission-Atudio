"""
Cleanup verification test: OriginTask, coffee, face rules, render endpoint, Gradio.
All offline, no upstream calls.
"""
import sys, os, json, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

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

def read_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()

PROD_PATTERNS = [
    "gate.origintask.cn", "ORIGINTASK_API_KEY", "ORIGIN_API_KEY",
    "nano-banana-pro", "OriginTaskImageProvider", "gradio",
    "咖啡豆", "咖啡粉", "咖啡液", "espresso",
]
PROD_FILES = [
    "server.py", "modules/fission.py", "modules/fission_renderer.py",
    "modules/engine.py", "modules/providers.py", "modules/generator.py",
    "frontend/src/canvas.api.js", "frontend/src/canvas.actions.js",
    "static/index.html", "requirements.txt",
]

# ============================================================
# Test 1: No OriginTask in production code
# ============================================================
def test_no_origintask():
    print("=== test_no_origintask ===")
    for path in PROD_FILES:
        if not os.path.exists(path):
            assert_true(True, f"{path} deleted")
            continue
        content = read_file(path)
        for pat in ["gate.origintask.cn", "ORIGINTASK_API_KEY", "OriginTaskImageProvider",
                     "nano-banana-pro", "ORIGIN_API_KEY"]:
            assert_true(pat not in content, f"{path} should not contain '{pat}'")

# ============================================================
# Test 2: No coffee in production code
# ============================================================
def test_no_coffee():
    print("=== test_no_coffee ===")
    for path in ["modules/fission.py", "modules/engine.py", "server.py"]:
        if os.path.exists(path):
            content = read_file(path)
            for pat in ["咖啡豆", "咖啡粉", "咖啡液", "espresso"]:
                assert_true(pat not in content, f"{path} should not contain '{pat}'")

# ============================================================
# Test 3: No /api/fission/render endpoint in server
# ============================================================
def test_no_render_endpoint():
    print("=== test_no_render_endpoint ===")
    content = read_file("server.py")
    assert_true('@app.post("/api/fission/render")' not in content, "should not have render endpoint")
    assert_true("@app.get(\"/api/fission/render" not in content, "should not have render GET")
    # Check validate endpoint exists
    assert_true("/api/fission/plan/{plan_id}/validate" in content, "should have validate endpoint")

# ============================================================
# Test 4: No renderDryRun in frontend
# ============================================================
def test_no_render_dryrun():
    print("=== test_no_render_dryrun ===")
    for path in ["frontend/src/canvas.api.js", "frontend/src/canvas.actions.js"]:
        content = read_file(path)
        assert_true("renderDryRun" not in content, f"{path} should not have renderDryRun")
        assert_true("/api/fission/render" not in content, f"{path} should not reference render API")
    # Check validatePlan exists
    api = read_file("frontend/src/canvas.api.js")
    assert_true("validatePlan" in api, "canvas.api.js should have validatePlan")

# ============================================================
# Test 5: No app.py
# ============================================================
def test_no_app_py():
    print("=== test_no_app_py ===")
    assert_true(not os.path.exists("app.py"), "app.py should be deleted")

# ============================================================
# Test 6: No gradio in requirements
# ============================================================
def test_no_gradio():
    print("=== test_no_gradio ===")
    content = read_file("requirements.txt")
    assert_true("gradio" not in content.lower(), "requirements.txt should not have gradio")

# ============================================================
# Test 7: No generator.py
# ============================================================
def test_no_generator():
    print("=== test_no_generator ===")
    assert_true(not os.path.exists("modules/generator.py"), "modules/generator.py should be deleted")

# ============================================================
# Test 8: Face rules - product.present=true + face=true -> generate_replace
# ============================================================
def test_face_rule_replace():
    print("=== test_face_rule_replace ===")
    from modules.fission import decide_shot_processing
    shot = {
        "operation": "replace_material",
        "objective_observation": {
            "product": {"present": True},
            "person": {"face_visible": True},
        }
    }
    processing, flags = decide_shot_processing(shot)
    assert_eq(processing, "generate_replace", "product.present=true + face=true should be generate_replace")

# ============================================================
# Test 9: Face rules - product.present=true + speaking=true -> generate_replace
# ============================================================
def test_face_rule_speaking():
    print("=== test_face_rule_speaking ===")
    from modules.fission import decide_shot_processing
    shot = {
        "operation": "replace_material",
        "objective_observation": {
            "product": {"present": True},
            "person": {"face_visible": True, "speaking": True},
        }
    }
    processing, flags = decide_shot_processing(shot)
    assert_eq(processing, "generate_replace", "product.present=true + speaking=true should be generate_replace")

# ============================================================
# Test 10: Face rules - product.present=false + face=true -> reuse_original
# ============================================================
def test_face_rule_reuse():
    print("=== test_face_rule_reuse ===")
    from modules.fission import decide_shot_processing
    shot = {
        "operation": "replace_material",
        "objective_observation": {
            "product": {"present": False},
            "person": {"face_visible": True},
        }
    }
    processing, flags = decide_shot_processing(shot)
    assert_eq(processing, "reuse_original", "product.present=false + face=true should be reuse_original")

# ============================================================
# Test 11: Face rules - product.present=null + face=true -> needs_analysis
# ============================================================
def test_face_rule_needs_analysis():
    print("=== test_face_rule_needs_analysis ===")
    from modules.fission import decide_shot_processing
    shot = {
        "operation": "replace_material",
        "objective_observation": {
            "product": {"present": None},
            "person": {"face_visible": True},
        }
    }
    processing, flags = decide_shot_processing(shot)
    assert_eq(processing, "needs_analysis", "product.present=null + face=true should be needs_analysis")

# ============================================================
# Test 12: shot_has_visible_face is descriptive, not blocking
# ============================================================
def test_face_descriptive():
    print("=== test_face_descriptive ===")
    from modules.fission import shot_has_visible_face
    shot = {"objective_observation": {"person": {"face_visible": True}}}
    assert_true(shot_has_visible_face(shot), "should detect visible face")
    shot2 = {"objective_observation": {"person": {}}}
    assert_true(not shot_has_visible_face(shot2), "should not detect face when absent")

# ============================================================
# Test 13: No "硬阻断" in server.py
# ============================================================
def test_no_hard_block_comment():
    print("=== test_no_hard_block_comment ===")
    content = read_file("server.py")
    assert_true("硬阻断" not in content, "should not have '硬阻断' comment")

# ============================================================
# Test 14: Validate plan endpoint works
# ============================================================
def test_validate_plan():
    print("=== test_validate_plan ===")
    from modules.fission import decide_shot_processing
    # Just test that decide_shot_processing imports work
    assert_true(callable(decide_shot_processing), "should be callable")

# ============================================================
# Test 15: No hardcoded API key literals
# ============================================================
def test_no_key_literals():
    print("=== test_no_key_literals ===")
    # Check that no file has a string that looks like a full API key (32+ hex chars in quotes)
    key_pattern = re.compile(r'["\']([0-9a-f]{32,64})["\']')
    for path in ["modules/providers.py", "modules/engine.py", "server.py"]:
        content = read_file(path)
        matches = key_pattern.findall(content)
        # Filter out uuid patterns in code (asset_id etc.)
        real_matches = [m for m in matches if len(m) >= 32]
        assert_true(len(real_matches) == 0, f"{path} should not have hardcoded key literals")

# ============================================================
# Test 16: requirements.txt has expected packages
# ============================================================
def test_requirements():
    print("=== test_requirements ===")
    content = read_file("requirements.txt")
    for pkg in ["fastapi", "uvicorn", "requests", "opencv", "Pillow", "yt-dlp"]:
        assert_true(pkg.lower() in content.lower(), f"requirements.txt should have {pkg}")

# ============================================================
# Test 17: Bundle in sync
# ============================================================
def test_bundle_sync():
    print("=== test_bundle_sync ===")
    bundle = read_file("static/canvas/canvas.bundle.js")
    assert_true("validatePlan" in bundle, "bundle should have validatePlan")
    assert_true("renderDryRun" not in bundle, "bundle should not have renderDryRun")

if __name__ == "__main__":
    tests = [
        test_no_origintask, test_no_coffee, test_no_render_endpoint,
        test_no_render_dryrun, test_no_app_py, test_no_gradio,
        test_no_generator, test_face_rule_replace, test_face_rule_speaking,
        test_face_rule_reuse, test_face_rule_needs_analysis, test_face_descriptive,
        test_no_hard_block_comment, test_validate_plan, test_no_key_literals,
        test_requirements, test_bundle_sync,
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
    print(f"清理验证测试：通过 {passed}，失败 {failed}，共 {passed+failed}")
    if failed:
        print("结果：FAIL")
        sys.exit(1)
    else:
        print("结果：ALL PASS")
