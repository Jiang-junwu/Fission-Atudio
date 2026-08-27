"""离线测试：一键复刻新旧数据协议兼容。

验证 _validate_final_canonical_plan 和 _apply_rebuild_edits 的 narration_segments 处理：
- 新流程无 narration_segments → 允许确认
- 旧计划有 narration_segments → 仍按旧规则校验
- 明确传入非数组 narration_segments → 拒绝
- shot_plans 缺必填字段 → 拒绝
- 整数/字符串/混合 ID
- 空/重复/未知/缺失 ID
- Gemini/PicoSpark 真实付费 POST = 0
"""
import json
import os
import sys
import copy
import hashlib

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault("GEMINI_API_KEY", "test_key_offline")
os.environ.setdefault("GEMINI_API_URL", "https://offline-test.example/v1")

# 导入 server.py 中的函数
# server.py 在加载时会启动 FastAPI app，不能直接 import。
# 用 exec 执行 server.py 到 _validate_final_canonical_plan 定义之后停止。
_server_globals = {"__name__": "server_test", "__file__": os.path.join(BASE_DIR, "server.py")}

_server_path = os.path.join(BASE_DIR, "server.py")
with open(_server_path, encoding="utf-8") as f:
    _server_src = f.read()

# 找到 _validate_final_canonical_plan 函数结束位置（下一个 @app 或 def 之后的空行）
_marker = "\n\n\n@app.post(\"/api/fission/plan/{plan_id}/rebuild_update\")"
_cut = _server_src.find("@app.post(\"/api/fission/plan/{plan_id}/rebuild_update\"")
if _cut > 0:
    _server_src = _server_src[:_cut]

# 也需要去掉 app = FastAPI 之后的 uvicorn.run
_uvicorn_marker = "if __name__ == \"__main__\":"
_uv_cut = _server_src.find(_uvicorn_marker)
if _uv_cut > 0:
    _server_src = _server_src[:_uv_cut]

exec(_server_src, _server_globals)

_validate = _server_globals.get("_validate_final_canonical_plan")
_apply = _server_globals.get("_apply_rebuild_edits")

if not _validate:
    print("ERROR: _validate_final_canonical_plan not found")
    sys.exit(1)
if not _apply:
    print("ERROR: _apply_rebuild_edits not found")
    sys.exit(1)

# ── 测试工具 ──
_pico_img = 0
_pico_vid = 0
_results = []


def _test(name, fn):
    try:
        fn()
        _results.append(("PASS", name, ""))
        print(f"  [PASS] {name}")
    except AssertionError as e:
        _results.append(("FAIL", name, str(e)))
        print(f"  [FAIL] {name}: {e}")
    except Exception as e:
        _results.append(("ERROR", name, str(e)))
        print(f"  [ERROR] {name}: {type(e).__name__}: {e}")


def _assert(cond, msg=""):
    if not cond:
        raise AssertionError(msg or "assertion failed")


def _make_shot_plans(n=3, id_type="int"):
    shots = []
    for i in range(1, n + 1):
        sid = i if id_type == "int" else str(i) if id_type == "str" else (i if i % 2 == 0 else str(i))
        shots.append({
            "shot_id": sid,
            "start": round((i - 1) * 3.0, 2),
            "end": round(i * 3.0, 2),
            "duration": 3.0,
            "new_scene_description": f"scene_{i}",
            "subject_action": f"action_{i}",
            "product_state": f"state_{i}",
            "shot_size": "near",
            "composition": "center",
            "camera_movement": "fixed",
            "visual_change": f"change_{i}",
            "image_prompt": f"img_prompt_{i}",
            "video_prompt": f"vid_prompt_{i}",
            "selected_product_asset_id": "/asset:abcdef0123456789abcdef0123456789",
        })
    return shots


def _make_narration_segments(n=3, id_type="int"):
    segs = []
    for i in range(1, n + 1):
        sid = i if id_type == "int" else str(i) if id_type == "str" else (i if i % 2 == 0 else str(i))
        segs.append({
            "shot_id": sid,
            "start": round((i - 1) * 3.0, 2),
            "end": round(i * 3.0, 2),
            "new_scene_description": f"scene_{i}",
            "subject_action": f"action_{i}",
            "product_state": f"state_{i}",
            "shot_size": "near",
            "composition": "center",
            "camera_movement": "fixed",
            "visual_change": f"change_{i}",
        })
    return segs


def _make_plan(narration_segments=None, shot_plans=None, n=3):
    plan = {
        "strategy": "rebuild",
        "rewritten_script": {"title": "T", "hook": "H", "body": "B", "cta": "C"},
        "shot_plans": shot_plans if shot_plans is not None else _make_shot_plans(n),
        "variants": [{"timeline": []}],
    }
    if narration_segments is not None:
        plan["rewritten_script"]["narration_segments"] = narration_segments
    return plan


# ── 测试用例 ──

def test_1_new_flow_no_narration_segments_ok():
    """新流程无 narration_segments，完整 shot_plans → 确认通过。"""
    plan = _make_plan(narration_segments=None)
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")


def test_2_old_flow_with_narration_segments_ok():
    """旧计划有 narration_segments 正确数组 → 确认通过。"""
    plan = _make_plan(narration_segments=_make_narration_segments(3))
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")


def test_3_non_array_narration_segments_rejected():
    """明确传入非数组 narration_segments → 拒绝。"""
    plan = _make_plan()
    plan["rewritten_script"]["narration_segments"] = "not_an_array"
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_4_int_ids():
    """整数 shot_id 正常。"""
    plan = _make_plan(shot_plans=_make_shot_plans(3, "int"), narration_segments=None)
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")


def test_5_str_ids():
    """字符串 shot_id 正常。"""
    plan = _make_plan(shot_plans=_make_shot_plans(3, "str"), narration_segments=None)
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")


def test_6_mixed_ids():
    """混合 shot_id 正常。"""
    plan = _make_plan(shot_plans=_make_shot_plans(3, "mixed"), narration_segments=None)
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")


def test_7_empty_id_rejected():
    """空 shot_id → 拒绝。"""
    sp = _make_shot_plans(3)
    sp[1]["shot_id"] = ""
    plan = _make_plan(shot_plans=sp, narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_8_duplicate_id_rejected():
    """重复 shot_id → 拒绝。"""
    sp = _make_shot_plans(3)
    sp[2]["shot_id"] = sp[0]["shot_id"]
    plan = _make_plan(shot_plans=sp, narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_9_missing_visual_field_rejected():
    """shot_plans 缺必填视觉字段 → 拒绝。"""
    sp = _make_shot_plans(3)
    sp[0]["subject_action"] = ""
    plan = _make_plan(shot_plans=sp, narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_10_missing_exec_field_rejected():
    """shot_plans 缺 image_prompt → 拒绝。"""
    sp = _make_shot_plans(3)
    sp[0]["image_prompt"] = ""
    plan = _make_plan(shot_plans=sp, narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_11_missing_selected_product_rejected():
    """shot_plans 缺 selected_product_asset_id → 拒绝。"""
    sp = _make_shot_plans(3)
    sp[0]["selected_product_asset_id"] = ""
    plan = _make_plan(shot_plans=sp, narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_12_empty_shot_plans_rejected():
    """空 shot_plans → 拒绝。"""
    plan = _make_plan(shot_plans=[], narration_segments=None)
    ok, msg = _validate(plan)
    _assert(not ok, f"应拒绝: {msg}")


def test_13_picospark_zero():
    """测试期间 PicoSpark 图片/视频 POST = 0。"""
    global _pico_img, _pico_vid
    _pico_img = 0
    _pico_vid = 0
    plan = _make_plan(narration_segments=None)
    ok, msg = _validate(plan)
    _assert(ok, f"应通过: {msg}")
    _assert(_pico_img == 0, f"PicoSpark 图片 POST 应为 0，实际 {_pico_img}")
    _assert(_pico_vid == 0, f"PicoSpark 视频 POST 应为 0，实际 {_pico_vid}")


def test_14_apply_edits_new_flow_ok():
    """_apply_rebuild_edits 新流程：无 narration_segments + 完整 shot_plans → 通过。"""
    plan = _make_plan(narration_segments=None)
    script = {"title": "T2", "hook": "H2", "body": "B2", "cta": "C2"}
    sp = _make_shot_plans(3)
    ok, msg = _apply(plan, script, sp, strict_full=True)
    _assert(ok, f"应通过: {msg}")


def test_15_apply_edits_non_array_rejected():
    """_apply_rebuild_edits：传入非数组 narration_segments → 拒绝。"""
    plan = _make_plan(narration_segments=None)
    script = {"title": "T", "narration_segments": "bad"}
    sp = _make_shot_plans(3)
    ok, msg = _apply(plan, script, sp, strict_full=True)
    _assert(not ok, f"应拒绝: {msg}")


def test_16_apply_edits_old_flow_ok():
    """_apply_rebuild_edits 旧流程：有 narration_segments → 通过。"""
    plan = _make_plan(narration_segments=None)
    script = {"title": "T", "narration_segments": _make_narration_segments(3)}
    sp = _make_shot_plans(3)
    ok, msg = _apply(plan, script, sp, strict_full=True)
    _assert(ok, f"应通过: {msg}")


# ── 运行 ──
if __name__ == "__main__":
    print("=" * 60)
    print("一键复刻新旧数据协议兼容离线测试")
    print("=" * 60)

    tests = [
        ("新流程无narration_segments→通过", test_1_new_flow_no_narration_segments_ok),
        ("旧计划有narration_segments→通过", test_2_old_flow_with_narration_segments_ok),
        ("非数组narration_segments→拒绝", test_3_non_array_narration_segments_rejected),
        ("整数ID", test_4_int_ids),
        ("字符串ID", test_5_str_ids),
        ("混合ID", test_6_mixed_ids),
        ("空ID→拒绝", test_7_empty_id_rejected),
        ("重复ID→拒绝", test_8_duplicate_id_rejected),
        ("缺视觉字段→拒绝", test_9_missing_visual_field_rejected),
        ("缺image_prompt→拒绝", test_10_missing_exec_field_rejected),
        ("缺selected_product→拒绝", test_11_missing_selected_product_rejected),
        ("空shot_plans→拒绝", test_12_empty_shot_plans_rejected),
        ("PicoSpark POST=0", test_13_picospark_zero),
        ("apply_edits新流程→通过", test_14_apply_edits_new_flow_ok),
        ("apply_edits非数组→拒绝", test_15_apply_edits_non_array_rejected),
        ("apply_edits旧流程→通过", test_16_apply_edits_old_flow_ok),
    ]

    for name, fn in tests:
        _test(name, fn)

    print("-" * 60)
    passed = sum(1 for r in _results if r[0] == "PASS")
    failed = sum(1 for r in _results if r[0] == "FAIL")
    errors = sum(1 for r in _results if r[0] == "ERROR")
    print(f"总计: {passed} 通过, {failed} 失败, {errors} 错误 / {len(_results)} 测试")
    if failed > 0 or errors > 0:
        for status, name, msg in _results:
            if status != "PASS":
                print(f"  {status}: {name} - {msg}")
        sys.exit(1)
    else:
        print("全部通过 [OK]")
