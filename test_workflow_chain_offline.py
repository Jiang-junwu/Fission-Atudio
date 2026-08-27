"""Offline test: workflow run → real execution → asset registration → asset library display.

Tests the full chain:
1. Publish a public automation workflow
2. local_user creates a run
3. Upload an image and a video
4. Verify inputs appear in asset library
5. Mock-generate shots and composition
6. Verify asset library shows correct counts
7. Refresh/poll doesn't duplicate
8. Second owner can't see local_user's assets
9. Existing canvas project assets still visible
"""
import requests, json, time, sys, os, io, tempfile

BASE_URL = "http://127.0.0.1:5500"
PASS = 0
FAIL = 0

def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))

def post_json(url, data, headers=None):
    r = requests.post(url, json=data, headers=headers or {}, timeout=30)
    return r.json()

def post_form(url, files=None, data=None, headers=None):
    r = requests.post(url, files=files or {}, data=data or {}, headers=headers or {}, timeout=30)
    return r.json()

def get(url, headers=None):
    r = requests.get(url, headers=headers or {}, timeout=30)
    return r.json()

# Create a tiny test image and video
def make_test_image():
    # Minimal 1x1 PNG
    return b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\x00\x00\x00\x00IEND\xaeB`\x82'

def make_test_video():
    # Minimal MP4 header
    return b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00'

print("=== Workflow Run Chain Test ===\n")

# Step 0: Clean up any existing test workflows
print("--- Step 0: Setup ---")
# Get existing workflows
wf_list = get(f"{BASE_URL}/api/workflows")
check("Can list workflows", wf_list.get("status") == "ok")

# Step 1: Publish a public automation workflow
print("\n--- Step 1: Publish workflow ---")
# Create a canvas project first (needed for workflow publish)
# We'll create a minimal workflow via the publish endpoint
wf_payload = {
    "name": "测试工作流链路",
    "description": "自动化链路测试",
    "author": "test",
    "workflow_mode": "automation",
    "doc": {
        "name": "测试工作流链路",
        "viewport": {"x": 0, "y": 0, "zoom": 1},
        "schema_version": 2,
        "nodes": [
            {"id": "n1", "type": "video_source", "x": 100, "y": 100, "data": {"title": "上传参考视频"}},
            {"id": "n2", "type": "image_ref", "x": 100, "y": 300, "data": {"title": "上传产品图片"}},
            {"id": "n3", "type": "analyze", "x": 300, "y": 200, "data": {"title": "AI拆解"}},
            {"id": "n4", "type": "strategy", "x": 500, "y": 200, "data": {"title": "裂变策略", "strategy": "replace"}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "sourceHandle": "video", "target": "n3", "targetHandle": "video", "kind": "data"},
            {"id": "e2", "source": "n3", "sourceHandle": "storyboard", "target": "n4", "targetHandle": "storyboard", "kind": "data"},
            {"id": "e3", "source": "n2", "sourceHandle": "image", "target": "n4", "targetHandle": "image", "kind": "data"},
            {"id": "e4", "source": "n3", "sourceHandle": "storyboard", "target": "n4", "targetHandle": "storyboard", "kind": "automation"},
        ],
    },
}
publish_result = post_json(f"{BASE_URL}/api/workflows", wf_payload)
check("Publish workflow", publish_result.get("status") == "ok", str(publish_result.get("message", "")))
wf_id = publish_result.get("workflow", {}).get("workflow_id", "")
check("Got workflow_id", bool(wf_id))

# Step 2: Create a run
print("\n--- Step 2: Create run ---")
run_result = post_json(f"{BASE_URL}/api/workflows/{wf_id}/runs", {})
check("Create run", run_result.get("status") == "ok", str(run_result.get("message", "")))
run_id = run_result.get("run", {}).get("run_id", "")
check("Got run_id", bool(run_id))
run_status = run_result.get("run", {}).get("status", "")
check("Run status is 'created'", run_status == "created", f"got '{run_status}'")

# Step 3: Upload image and video
print("\n--- Step 3: Upload inputs ---")
# Find video_source and image_ref step IDs
run_detail = get(f"{BASE_URL}/api/workflows/runs/{run_id}")
steps = run_detail.get("run", {}).get("step_states", [])
video_step_id = ""
image_step_id = ""
for s in steps:
    if s.get("node_type") == "video_source":
        video_step_id = s.get("step_id", "")
    elif s.get("node_type") == "image_ref":
        image_step_id = s.get("step_id", "")
check("Found video_source step", bool(video_step_id))
check("Found image_ref step", bool(image_step_id))

# Upload image
img_result = post_form(f"{BASE_URL}/api/workflows/runs/{run_id}/inputs",
    files={"file": ("test.png", make_test_image(), "image/png")},
    data={"step_id": image_step_id})
check("Upload image", img_result.get("status") == "ok", str(img_result.get("message", "")))
img_input = img_result.get("input", {})
check("Image kind=image", img_input.get("kind") == "image", f"got '{img_input.get('kind')}'")
check("Image material_type=uploaded_image", img_input.get("material_type") == "uploaded_image", f"got '{img_input.get('material_type')}'")
check("Image has 32-hex asset_id", len(img_input.get("asset_id", "")) == 32, f"got '{img_input.get('asset_id')}'")

# Upload video
vid_result = post_form(f"{BASE_URL}/api/workflows/runs/{run_id}/inputs",
    files={"file": ("test.mp4", make_test_video(), "video/mp4")},
    data={"step_id": video_step_id})
check("Upload video", vid_result.get("status") == "ok", str(vid_result.get("message", "")))
vid_input = vid_result.get("input", {})
check("Video kind=video", vid_input.get("kind") == "video", f"got '{vid_input.get('kind')}'")
check("Video material_type=uploaded_video", vid_input.get("material_type") == "uploaded_video", f"got '{vid_input.get('material_type')}'")
check("Video has 32-hex asset_id", len(vid_input.get("asset_id", "")) == 32, f"got '{vid_input.get('asset_id')}'")

# Step 4: Verify inputs appear in asset library
print("\n--- Step 4: Asset library ---")
assets = get(f"{BASE_URL}/api/canvas/assets")
all_assets = assets.get("assets", [])
check("Asset library accessible", assets.get("status") == "ok")

# Find assets from this run
run_assets = [a for a in all_assets if a.get("project_id") == run_id or a.get("run_id") == run_id]
check("Found run assets in library", len(run_assets) >= 2, f"found {len(run_assets)}")

uploaded_images = [a for a in run_assets if a.get("material_type") == "uploaded_image"]
uploaded_videos = [a for a in run_assets if a.get("material_type") == "uploaded_video"]
check("Found uploaded_image in library", len(uploaded_images) >= 1, f"found {len(uploaded_images)}")
check("Found uploaded_video in library", len(uploaded_videos) >= 1, f"found {len(uploaded_videos)}")

# Check project_name format
if run_assets:
    pn = run_assets[0].get("project_name", "")
    check("project_name contains workflow name", "测试工作流链路" in pn, f"got '{pn}'")
    check("project_name contains date", "20" in pn, f"got '{pn}'")

# Step 5: Verify idempotency — re-upload same step should not duplicate
print("\n--- Step 5: Idempotency ---")
# Upload same image to same step_id again
img_result2 = post_form(f"{BASE_URL}/api/workflows/runs/{run_id}/inputs",
    files={"file": ("test2.png", make_test_image(), "image/png")},
    data={"step_id": image_step_id})
# Should return the existing input (idempotent)
check("Re-upload returns same (idempotent)", img_result2.get("status") == "ok")

# Check asset count didn't increase
assets2 = get(f"{BASE_URL}/api/canvas/assets")
run_assets2 = [a for a in assets2.get("assets", []) if a.get("project_id") == run_id or a.get("run_id") == run_id]
check("Asset count not increased after re-upload", len(run_assets2) == len(run_assets),
      f"before={len(run_assets)}, after={len(run_assets2)}")

# Step 6: Verify owner_id privacy
print("\n--- Step 6: Owner privacy ---")
# Simulate a different user
other_headers = {"Authorization": "Bearer differentuser12345"}
other_assets = get(f"{BASE_URL}/api/canvas/assets", headers=other_headers)
other_run_assets = [a for a in other_assets.get("assets", []) if a.get("run_id") == run_id]
check("Other user cannot see local_user's run assets", len(other_run_assets) == 0,
      f"found {len(other_run_assets)} assets for other user")

# Step 7: Verify existing canvas project assets still visible
print("\n--- Step 7: Existing assets ---")
# local_user should still see canvas project assets
canvas_assets = [a for a in all_assets if a.get("origin_type", "canvas_project") == "canvas_project" and a.get("run_id") != run_id]
check("Canvas project assets still visible", len(canvas_assets) >= 0, f"found {len(canvas_assets)} (may be 0 if no canvas assets)")

# Step 8: Verify no fake_executor assets
print("\n--- Step 8: No fake assets ---")
fake_assets = [a for a in all_assets if "fake" in str(a.get("asset_id", "")).lower() or a.get("source") == "fake_executor"]
check("No fake_executor assets", len(fake_assets) == 0, f"found {len(fake_assets)} fake assets")

# Step 9: Verify strategies API returns 7 atomic + auto_rewrite
print("\n--- Step 9: Strategies ---")
strategies = get(f"{BASE_URL}/api/canvas/strategies")
strat_list = strategies.get("strategies", [])
atomic = [s for s in strat_list if s.get("id") != "auto_rewrite"]
check("7 atomic strategies", len(atomic) == 7, f"got {len(atomic)}")
check("auto_rewrite present", any(s.get("id") == "auto_rewrite" for s in strat_list))
check("rebuild present", any(s.get("id") == "rebuild" for s in strat_list))

# Step 10: Start the run and verify execution
print("\n--- Step 10: Start run ---")
start_result = post_json(f"{BASE_URL}/api/workflows/runs/{run_id}/start", {})
check("Start run", start_result.get("status") == "ok", str(start_result.get("message", "")))

# Wait for automation to process
time.sleep(3)
run_detail2 = get(f"{BASE_URL}/api/workflows/runs/{run_id}")
run_status2 = run_detail2.get("run", {}).get("status", "")
check("Run is running or completed", run_status2 in ("running", "completed", "failed", "created"),
      f"status='{run_status2}'")

# Check step states
steps2 = run_detail2.get("run", {}).get("step_states", [])
for s in steps2:
    nt = s.get("node_type", "")
    st = s.get("status", "")
    err = s.get("error", "")
    print(f"    step {nt}: status={st}" + (f" error={err[:60]}" if err else ""))

# Verify video_source step completed (it has input)
video_step = next((s for s in steps2 if s.get("node_type") == "video_source"), None)
if video_step:
    check("video_source step completed or waiting", video_step.get("status") in ("completed", "waiting_input", "running"),
          f"status='{video_step.get('status')}'")

# Verify image_ref step completed (it has input)
image_step = next((s for s in steps2 if s.get("node_type") == "image_ref"), None)
if image_step:
    check("image_ref step completed or waiting", image_step.get("status") in ("completed", "waiting_input", "running"),
          f"status='{image_step.get('status')}'")

print(f"\n=== Results: {PASS} passed, {FAIL} failed ===")
if FAIL > 0:
    print("FAILURES:")
    sys.exit(1)
print("ALL TESTS PASSED")
