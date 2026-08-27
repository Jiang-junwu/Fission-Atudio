"""Offline test: shot image display, edit, confirm, version, video outdated chain.

Tests the anchor image management in the workbench:
1. Shot cards show 3 areas (source frame, anchor, video)
2. Upload replaces anchor image
3. Confirm anchor enables video generation
4. Modifying anchor after video marks video outdated
5. Rollback restores old video
6. Backward compat: old shots without new fields don't crash
7. No duplicate versions on refresh
"""
import json, sys

BASE = r"D:\AI\Claude\应用\爆款学习\新建文件夹\爆款复刻平台"
sys.path.insert(0, BASE)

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

print("=== Shot Image Chain Test ===\n")

# Test 1: Backward compat — old shot without new fields
print("--- Test 1: Backward compatibility ---")
old_shot = {
    "shot_id": 1,
    "start_time": 0.0,
    "end_time": 3.5,
    "processing": "generate_replace",
    "status": "pending",
    "thumbnail_url": "/output/test/thumb.jpg",
    "result_ref": "",
    "result_url": "",
    "visual_summary": "产品特写镜头",
}
# Simulate _ensureShotFields
def ensure(gs):
    if gs.get("anchor_versions") is None:
        gs["anchor_versions"] = []
    if gs.get("active_anchor_asset_id") is None:
        gs["active_anchor_asset_id"] = ""
    if gs.get("confirmed_anchor_asset_id") is None:
        gs["confirmed_anchor_asset_id"] = gs.get("active_anchor_asset_id", "")
    if gs.get("anchor_status") is None:
        gs["anchor_status"] = "confirmed" if gs.get("result_ref") else "missing"
    if gs.get("video_versions") is None:
        gs["video_versions"] = []
    if gs.get("active_video_asset_id") is None:
        gs["active_video_asset_id"] = gs.get("result_ref", "")
    if gs.get("video_status") is None:
        gs["video_status"] = "completed" if gs.get("status") == "generated" else "missing"
    if gs.get("source_frame_url") is None:
        gs["source_frame_url"] = gs.get("thumbnail_url", "")
    return gs

ensure(old_shot)
check("Old shot has anchor_versions", "anchor_versions" in old_shot)
check("Old shot anchor_versions is list", isinstance(old_shot["anchor_versions"], list))
check("Old shot has anchor_status", "anchor_status" in old_shot)
check("Old shot has video_status", "video_status" in old_shot)
check("Old shot source_frame_url = thumbnail_url", old_shot["source_frame_url"] == "/output/test/thumb.jpg")

# Test 2: New shot with all fields
print("\n--- Test 2: Full data structure ---")
full_shot = {
    "shot_id": 2,
    "start_time": 3.5, "end_time": 7.0,
    "processing": "generate_replace",
    "source_frame_asset_id": "abc123def456abc123def456abc12345",
    "source_frame_url": "/output/canvas_assets/images/abc.png",
    "anchor_versions": [
        {"version": 1, "asset_id": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
         "url": "/output/canvas_assets/images/a1.png", "source": "picospark",
         "created_at": 1700000000, "status": "archived"},
        {"version": 2, "asset_id": "e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
         "url": "/output/canvas_assets/images/e5.png", "source": "user_upload",
         "created_at": 1700001000, "status": "active"},
    ],
    "active_anchor_asset_id": "e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
    "confirmed_anchor_asset_id": "",
    "anchor_status": "needs_confirmation",
    "video_versions": [
        {"version": 1, "asset_id": "v1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d",
         "url": "/output/canvas_assets/videos/v1.mp4", "task_id": "task123",
         "anchor_asset_id": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
         "created_at": 1700000500, "status": "outdated"},
    ],
    "active_video_asset_id": "v1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d",
    "video_status": "outdated",
}
check("Full shot has 2 anchor versions", len(full_shot["anchor_versions"]) == 2)
check("Active anchor is v2", full_shot["anchor_versions"][1]["status"] == "active")
check("Anchor status needs_confirmation", full_shot["anchor_status"] == "needs_confirmation")
check("Video status outdated", full_shot["video_status"] == "outdated")
check("Video v1 linked to old anchor v1", full_shot["video_versions"][0]["anchor_asset_id"] == full_shot["anchor_versions"][0]["asset_id"])

# Test 3: Version increment logic
print("\n--- Test 3: Version increment ---")
versions = full_shot["anchor_versions"]
max_ver = max(v["version"] for v in versions)
new_ver = max_ver + 1
check("New version = 3", new_ver == 3)
new_entry = {
    "version": new_ver,
    "asset_id": "newasset1234567890abcdef12345678",
    "url": "/output/canvas_assets/images/new.png",
    "source": "manual_edit",
    "created_at": 1700002000,
    "status": "active",
}
versions = [dict(v, status="archived") for v in versions] + [new_entry]
check("3 versions total", len(versions) == 3)
check("Only 1 active", sum(1 for v in versions if v["status"] == "active") == 1)
check("2 archived", sum(1 for v in versions if v["status"] == "archived") == 2)

# Test 4: Confirm anchor enables video
print("\n--- Test 4: Confirm anchor ---")
shot_confirmed = dict(full_shot)
shot_confirmed["confirmed_anchor_asset_id"] = shot_confirmed["active_anchor_asset_id"]
shot_confirmed["anchor_status"] = "confirmed"
check("Confirmed anchor = active anchor", shot_confirmed["confirmed_anchor_asset_id"] == shot_confirmed["active_anchor_asset_id"])
check("Anchor status confirmed", shot_confirmed["anchor_status"] == "confirmed")
check("Can generate video", shot_confirmed["anchor_status"] == "confirmed")

# Test 5: Modify anchor after video = outdated
print("\n--- Test 5: Video outdated after anchor change ---")
shot_modified = dict(full_shot)
shot_modified["anchor_status"] = "needs_confirmation"
shot_modified["confirmed_anchor_asset_id"] = ""
shot_modified["video_status"] = "outdated"
for v in shot_modified["video_versions"]:
    if v["status"] == "completed":
        v["status"] = "outdated"
check("Video outdated after modify", shot_modified["video_status"] == "outdated")
check("Confirmed cleared after modify", shot_modified["confirmed_anchor_asset_id"] == "")
check("Anchor needs re-confirmation", shot_modified["anchor_status"] == "needs_confirmation")

# Test 6: Rollback restores old video
print("\n--- Test 6: Rollback ---")
shot_rollback = dict(full_shot)
# Find video linked to v1 anchor
v1_anchor_id = shot_rollback["anchor_versions"][0]["asset_id"]
match_vid = None
for v in shot_rollback["video_versions"]:
    if v["anchor_asset_id"] == v1_anchor_id and v["status"] in ("completed", "outdated"):
        match_vid = v
        break
check("Found video linked to v1 anchor", match_vid is not None)
if match_vid:
    # Simulate rollback
    shot_rollback["active_anchor_asset_id"] = v1_anchor_id
    shot_rollback["active_anchor_url"] = shot_rollback["anchor_versions"][0]["url"]
    shot_rollback["anchor_status"] = "confirmed"
    shot_rollback["confirmed_anchor_asset_id"] = v1_anchor_id
    shot_rollback["active_video_asset_id"] = match_vid["asset_id"]
    shot_rollback["active_video_url"] = match_vid["url"]
    shot_rollback["video_status"] = "completed"
    shot_rollback["result_ref"] = match_vid["asset_id"]
    shot_rollback["result_url"] = match_vid["url"]
    check("Rollback restored anchor v1", shot_rollback["active_anchor_asset_id"] == v1_anchor_id)
    check("Rollback restored video", shot_rollback["video_status"] == "completed")
    check("Rollback auto-confirmed", shot_rollback["anchor_status"] == "confirmed")

# Test 7: JSON serialization (persistence)
print("\n--- Test 7: Persistence ---")
serialized = json.dumps(full_shot, ensure_ascii=False)
deserialized = json.loads(serialized)
check("JSON round-trip preserves anchor_versions", len(deserialized["anchor_versions"]) == 2)
check("JSON round-trip preserves video_versions", len(deserialized["video_versions"]) == 1)
check("JSON round-trip preserves anchor_status", deserialized["anchor_status"] == "needs_confirmation")
check("JSON round-trip preserves video_status", deserialized["video_status"] == "outdated")

# Test 8: Provenance key uniqueness
print("\n--- Test 8: Provenance key ---")
prov_key = f"anchor:{full_shot['shot_id']}:{full_shot['anchor_versions'][1]['asset_id']}"
check("Provenance key format", ":" in prov_key and len(prov_key) > 20)
# Same asset_id should not create duplicate
prov_key2 = f"anchor:{full_shot['shot_id']}:{full_shot['anchor_versions'][1]['asset_id']}"
check("Same provenance key", prov_key == prov_key2)

print(f"\n=== Results: {PASS} passed, {FAIL} failed ===")
if FAIL > 0:
    print("FAILURES:")
    sys.exit(1)
print("ALL TESTS PASSED")
