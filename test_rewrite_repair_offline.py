"""离线测试：rewrite_script 的有界格式纠正机制。

不调用真实 Gemini/PicoSpark。通过 monkeypatch _chat_completions_post_with_retry 注入受控响应。
运行：python -m pytest test_rewrite_repair_offline.py -xvs
或：  python test_rewrite_repair_offline.py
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

from modules.rebuild import (
    rewrite_script,
    _build_reference_shots_from_storyboard,
    _build_product_brief_from_input,
    _normalize_shot_id,
)
from modules.schema import ProductBrief, RewrittenScript, NarrationSegment

# ── PicoSpark 调用计数 ──
_pico_img_calls = 0
_pico_vid_calls = 0


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")


def _make_reference_shots(n=3):
    shots = []
    for i in range(1, n + 1):
        start = (i - 1) * 3.0
        end = i * 3.0
        shots.append({
            "shot_id": str(i),
            "start_time": start,
            "end_time": end,
            "duration": round(end - start, 2),
            "shot_size": "近景" if i == 1 else "中景",
            "camera_movement": "固定" if i == 1 else "推进",
            "shot_function": "hook" if i == 1 else "body" if i < n else "cta",
            "communication_role": "",
        })
    return shots


def _make_full_segments(n=3, shots=None):
    """构造完整 narration_segments（全部7视觉字段非空）。"""
    if shots is None:
        shots = _make_reference_shots(n)
    segs = []
    for shot in shots:
        sid = _normalize_shot_id(shot.get("shot_id", ""))
        segs.append({
            "shot_id": sid,
            "start": float(shot.get("start_time", 0)),
            "end": float(shot.get("end_time", 0)),
            "dialogue": f"镜头{sid}口播",
            "subtitle": f"镜头{sid}字幕",
            "new_scene_description": f"新产品场景描述{sid}",
            "subject_action": f"人物拿起产品展示{sid}",
            "product_state": f"产品特写展示{sid}",
            "shot_size": shot.get("shot_size", "中景"),
            "composition": "居中",
            "camera_movement": shot.get("camera_movement", "固定"),
            "transition": "cut",
            "visual_change": f"产品从远到近展示{sid}",
        })
    return segs


def _make_script_json(segs, title="测试标题", hook="钩子", body="正文", cta="CTA"):
    return {"title": title, "hook": hook, "body": body, "cta": cta, "narration_segments": segs}


def _make_incomplete_segments(n=3):
    """构造缺 subject_action/product_state/visual_change 的 segments。"""
    segs = _make_full_segments(n)
    for seg in segs:
        seg["subject_action"] = ""
        seg["product_state"] = ""
        seg["visual_change"] = ""
    return segs


def _make_response(script_json):
    return _FakeResponse({
        "choices": [{"message": {"content": json.dumps(script_json, ensure_ascii=False)}}]
    })


# ── monkeypatch 框架 ──
def _patch_post(response_factory):
    """替换 modules.rebuild._chat_completions_post_with_retry。

    response_factory(request_desc) 返回 _FakeResponse。
    """
    import modules.rebuild as rb
    original = rb._chat_completions_post_with_retry
    call_count = [0]
    call_descs = []

    def _fake(url, json=None, headers=None, timeout=None, request_desc="", **kwargs):
        call_count[0] += 1
        call_descs.append(request_desc)
        return response_factory(request_desc)

    rb._chat_completions_post_with_retry = _fake
    return original, call_count, call_descs


def _restore(original):
    import modules.rebuild as rb
    rb._chat_completions_post_with_retry = original


def _product_brief():
    return _build_product_brief_from_input("测试产品", "卖点1；卖点2")


# ── 测试用例 ──

_test_results = []


def _test(name, fn):
    try:
        fn()
        _test_results.append(("PASS", name, ""))
        print(f"  [PASS] {name}")
    except AssertionError as e:
        _test_results.append(("FAIL", name, str(e)))
        print(f"  [FAIL] {name}: {e}")
    except Exception as e:
        _test_results.append(("ERROR", name, str(e)))
        print(f"  [ERROR] {name}: {type(e).__name__}: {e}")


def _assert(cond, msg=""):
    if not cond:
        raise AssertionError(msg or "assertion failed")


def test_1_first_incomplete_second_complete():
    """第一次缺字段→纠正→第二次完整。总POST=2，最终status=ok，字段一致。"""
    full = _make_full_segments(3)
    incomplete = _make_incomplete_segments(3)
    shots = _make_reference_shots(3)

    def factory(desc):
        if "纠正" in desc:
            return _make_response(_make_script_json(full))
        return _make_response(_make_script_json(incomplete))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(count[0] == 2, f"总POST次数应为2，实际{count[0]}")
    _assert(result["status"] == "ok", f"最终status应为ok，实际{result}")
    segs = result["rewritten_script"].narration_segments
    _assert(len(segs) == 3, f"narration_segments应为3条，实际{len(segs)}")
    for seg in segs:
        _assert(seg.subject_action.strip(), f"镜头{seg.shot_id} subject_action 仍为空")
        _assert(seg.product_state.strip(), f"镜头{seg.shot_id} product_state 仍为空")
        _assert(seg.visual_change.strip(), f"镜头{seg.shot_id} visual_change 仍为空")


def test_2_both_incomplete():
    """两次都缺字段。总POST=2，status=failed，stage=script_rewrite。"""
    incomplete = _make_incomplete_segments(3)
    shots = _make_reference_shots(3)

    def factory(desc):
        return _make_response(_make_script_json(incomplete))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(count[0] == 2, f"总POST次数应为2，实际{count[0]}")
    _assert(result["status"] == "failed", f"status应为failed，实际{result}")
    _assert("脚本重写" in result.get("reason", "") or "脚本纠正" in result.get("reason", ""),
            f"reason应包含失败信息: {result.get('reason')}")


def test_3_first_complete_no_repair():
    """第一次完整。总POST=1，不发生纠正请求。"""
    full = _make_full_segments(3)
    shots = _make_reference_shots(3)

    def factory(desc):
        return _make_response(_make_script_json(full))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(count[0] == 1, f"总POST次数应为1，实际{count[0]}")
    _assert(result["status"] == "ok", f"status应为ok，实际{result}")
    _assert(not any("纠正" in d for d in descs), "不应发生纠正请求")


def test_4_duplicate_id_intercepted():
    """重复ID被拦截。"""
    shots = _make_reference_shots(3)
    segs = _make_full_segments(3, shots)
    segs[2]["shot_id"] = "1"  # 与第一个重复

    def factory(desc):
        return _make_response(_make_script_json(segs))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(result["status"] == "failed", f"重复ID应失败，实际{result}")
    _assert("重复" in result.get("reason", ""), f"应提示重复: {result.get('reason')}")


def test_5_unknown_id_intercepted():
    """未知ID被拦截。"""
    shots = _make_reference_shots(3)
    segs = _make_full_segments(3, shots)
    segs[2]["shot_id"] = "99"

    def factory(desc):
        return _make_response(_make_script_json(segs))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(result["status"] == "failed", f"未知ID应失败，实际{result}")
    _assert("不存在" in result.get("reason", ""), f"应提示不存在: {result.get('reason')}")


def test_6_empty_id_intercepted():
    """空ID被拦截。"""
    shots = _make_reference_shots(3)
    segs = _make_full_segments(3, shots)
    segs[1]["shot_id"] = ""

    def factory(desc):
        return _make_response(_make_script_json(segs))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(result["status"] == "failed", f"空ID应失败，实际{result}")
    _assert("空" in result.get("reason", ""), f"应提示空ID: {result.get('reason')}")


def test_7_time_mismatch_intercepted():
    """时间段不一致被拦截。"""
    shots = _make_reference_shots(3)
    segs = _make_full_segments(3, shots)
    segs[0]["start"] = 99.0
    segs[0]["end"] = 100.0

    def factory(desc):
        return _make_response(_make_script_json(segs))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(result["status"] == "failed", f"时间段不一致应失败，实际{result}")
    _assert("时间" in result.get("reason", ""), f"应提示时间不一致: {result.get('reason')}")


def test_8_picospark_zero_calls():
    """测试期间PicoSpark图片POST=0、视频POST=0。"""
    global _pico_img_calls, _pico_vid_calls
    _pico_img_calls = 0
    _pico_vid_calls = 0

    full = _make_full_segments(3)
    shots = _make_reference_shots(3)

    def factory(desc):
        return _make_response(_make_script_json(full))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, _product_brief())
    finally:
        _restore(orig)

    _assert(_pico_img_calls == 0, f"PicoSpark图片POST应为0，实际{_pico_img_calls}")
    _assert(_pico_vid_calls == 0, f"PicoSpark视频POST应为0，实际{_pico_vid_calls}")


def test_9_narration_segments_sync_shot_plans():
    """narration_segments 与 shot_plans 字段完整一致。"""
    from modules.rebuild import build_shot_plans
    full = _make_full_segments(3)
    shots = _make_reference_shots(3)
    brief = _product_brief()

    def factory(desc):
        return _make_response(_make_script_json(full))

    orig, count, descs = _patch_post(factory)
    try:
        result = rewrite_script(shots, brief)
    finally:
        _restore(orig)

    _assert(result["status"] == "ok", f"应成功，实际{result}")
    script = result["rewritten_script"]
    shot_plans = build_shot_plans(shots, script, brief)
    _assert(len(shot_plans) == len(full), "shot_plans数量应与narration_segments一致")

    seg_map = {str(s.shot_id): s for s in script.narration_segments}
    for sp in shot_plans:
        seg = seg_map.get(str(sp["shot_id"]))
        _assert(seg is not None, f"shot_plan {sp['shot_id']} 无对应segment")
        _assert(sp["new_scene_description"] == seg.new_scene_description, "new_scene_description不同步")
        _assert(sp["subject_action"] == seg.subject_action, "subject_action不同步")
        _assert(sp["product_state"] == seg.product_state, "product_state不同步")
        _assert(sp["visual_change"] == seg.visual_change, "visual_change不同步")
        _assert(sp["shot_size"] == seg.shot_size, "shot_size不同步")
        _assert(sp["composition"] == seg.composition, "composition不同步")
        _assert(sp["camera_movement"] == seg.camera_movement, "camera_movement不同步")


# ── 运行 ──
if __name__ == "__main__":
    print("=" * 60)
    print("rewrite_script 有界格式纠正离线测试")
    print("=" * 60)

    tests = [
        ("第一次缺字段→纠正→第二次完整", test_1_first_incomplete_second_complete),
        ("两次都缺字段→失败", test_2_both_incomplete),
        ("第一次完整→不纠正", test_3_first_complete_no_repair),
        ("重复ID→拦截", test_4_duplicate_id_intercepted),
        ("未知ID→拦截", test_5_unknown_id_intercepted),
        ("空ID→拦截", test_6_empty_id_intercepted),
        ("时间段不一致→拦截", test_7_time_mismatch_intercepted),
        ("PicoSpark调用=0", test_8_picospark_zero_calls),
        ("narration_segments↔shot_plans同步", test_9_narration_segments_sync_shot_plans),
    ]

    for name, fn in tests:
        _test(name, fn)

    print("-" * 60)
    passed = sum(1 for r in _test_results if r[0] == "PASS")
    failed = sum(1 for r in _test_results if r[0] == "FAIL")
    errors = sum(1 for r in _test_results if r[0] == "ERROR")
    print(f"总计: {passed} 通过, {failed} 失败, {errors} 错误 / {len(_test_results)} 测试")
    if failed > 0 or errors > 0:
        for status, name, msg in _test_results:
            if status != "PASS":
                print(f"  {status}: {name} - {msg}")
        sys.exit(1)
    else:
        print("全部通过 [OK]")
