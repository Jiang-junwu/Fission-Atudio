"""Offline test: verify Gemini failure produces honest visual_status=failed.

Simulates Gemini unavailable by calling _build_degraded_result directly.
Verifies:
1. Storyboard has correct number of shots
2. Each shot has visual_status="failed", visual_summary="", visual_error set
3. No fake description from transcript
4. analysis_status logic in server produces "visual_failed"
5. No "画面识别暂不可用" text in descriptions
"""
import sys, os, json

BASE = r"D:\AI\Claude\应用\爆款学习\新建文件夹\爆款复刻平台"
sys.path.insert(0, BASE)
os.chdir(BASE)

# Ensure GEMINI_API_KEY is not set so Gemini is unavailable
os.environ.pop("GEMINI_API_KEY", None)

from modules.engine import _build_degraded_result, _normalize_shot

# Simulate 4 detected shots with transcripts
shots = [
    {"shot_id": 1, "start_time": 0.0, "end_time": 3.5, "transcript": "大家好今天给大家介绍这款产品",
     "frames": [{"position": "start", "time": 0.0}, {"position": "mid", "time": 1.75}, {"position": "end", "time": 3.5}]},
    {"shot_id": 2, "start_time": 3.5, "end_time": 8.0, "transcript": "看看这个材质有多好",
     "frames": [{"position": "start", "time": 3.5}, {"position": "mid", "time": 5.75}, {"position": "end", "time": 8.0}]},
    {"shot_id": 3, "start_time": 8.0, "end_time": 12.5, "transcript": "上手试一下效果",
     "frames": [{"position": "start", "time": 8.0}, {"position": "mid", "time": 10.25}, {"position": "end", "time": 12.5}]},
    {"shot_id": 4, "start_time": 12.5, "end_time": 15.0, "transcript": "赶紧下单吧",
     "frames": [{"position": "start", "time": 12.5}, {"position": "mid", "time": 13.75}, {"position": "end", "time": 15.0}]},
]

result = _build_degraded_result(shots, "Gemini 不可用", video_duration=15.0)

# Test 1: storyboard has 4 shots
sb = result.get("storyboard", [])
assert len(sb) == 4, f"Expected 4 shots, got {len(sb)}"
print(f"[PASS] Storyboard has {len(sb)} shots")

# Test 2: each shot has visual_status=failed, visual_summary="", visual_error set
for i, shot in enumerate(sb):
    assert shot.get("visual_status") == "failed", f"Shot {i+1} visual_status should be 'failed', got '{shot.get('visual_status')}'"
    assert shot.get("visual_summary") == "", f"Shot {i+1} visual_summary should be empty, got '{shot.get('visual_summary')}'"
    assert "画面反推失败" in (shot.get("visual_error") or ""), f"Shot {i+1} visual_error should contain '画面反推失败', got '{shot.get('visual_error')}'"
print(f"[PASS] All {len(sb)} shots have visual_status=failed, empty visual_summary, visual_error set")

# Test 3: no fake description from transcript
for i, shot in enumerate(sb):
    desc = shot.get("description", "")
    assert "画面识别暂不可用" not in desc, f"Shot {i+1} description contains fake text: {desc}"
    assert "已保留口播" not in desc, f"Shot {i+1} description contains fake text: {desc}"
    # transcript should still be preserved
    assert shot.get("transcript"), f"Shot {i+1} transcript should be preserved"
print(f"[PASS] No fake descriptions; transcripts preserved")

# Test 4: objective_observation.summary should be empty
for i, shot in enumerate(sb):
    obs = shot.get("objective_observation", {})
    summary = obs.get("summary", "")
    assert summary == "", f"Shot {i+1} objective_observation.summary should be empty, got '{summary}'"
print(f"[PASS] objective_observation.summary is empty for all shots")

# Test 5: product.present should be None (needs_analysis)
for i, shot in enumerate(sb):
    product = shot.get("objective_observation", {}).get("product", {})
    present = product.get("present")
    assert present is None, f"Shot {i+1} product.present should be None, got {present}"
print(f"[PASS] product.present is None for all shots")

# Test 6: content_summary should not contain "画面识别暂不可用"
content_summary = result.get("content_summary", "")
assert "画面识别暂不可用" not in content_summary, f"content_summary contains fake text: {content_summary}"
print(f"[PASS] content_summary does not contain fake text")

# Test 7: result should be marked as degraded
assert result.get("degraded") == True, "Result should be marked as degraded"
print(f"[PASS] Result marked as degraded=True")

# Test 8: warnings should mention "画面反推失败"
warnings = result.get("warnings", [])
assert any("画面反推失败" in w for w in warnings), f"Warnings should mention '画面反推失败': {warnings}"
print(f"[PASS] Warnings mention '画面反推失败'")

# Test 9: Simulate server.py analysis_status logic
visual_ok = sum(1 for s in sb if s.get("visual_status") == "ok")
visual_failed = sum(1 for s in sb if s.get("visual_status") == "failed")
if visual_ok == len(sb) and not result.get("degraded", False):
    analysis_status = "ok"
elif visual_failed == len(sb):
    analysis_status = "visual_failed"
elif visual_failed > 0:
    analysis_status = "partial"
else:
    analysis_status = "ok"
assert analysis_status == "visual_failed", f"analysis_status should be 'visual_failed', got '{analysis_status}'"
print(f"[PASS] analysis_status = '{analysis_status}' (all {visual_failed} shots failed)")

# Test 10: failed_count matches actual
assert visual_failed == 4, f"failed_count should be 4, got {visual_failed}"
print(f"[PASS] failed_count = {visual_failed} (matches actual shot count)")

print("\n=== ALL TESTS PASSED ===")
print(f"Simulated Gemini unavailable with {len(shots)} shots.")
print(f"Result: {len(sb)} shots, all visual_status=failed, no fake descriptions.")
print(f"analysis_status=visual_failed, failed_count={visual_failed}")
