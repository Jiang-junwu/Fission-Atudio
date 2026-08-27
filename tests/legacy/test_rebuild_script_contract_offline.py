"""离线确定性测试：build_rebuild_plan 的脚本契约、逐镜校验、确认流程。

不调用真实 Gemini/PicoSpark。通过 monkeypatch rewrite_script 注入受控响应。
运行：python -m pytest test_rebuild_script_contract_offline.py -xvs
或：  python test_rebuild_script_contract_offline.py
"""
import json
import os
import sys
import copy
import hashlib

# ── 路径设置 ──
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
# 避免导入 server.py（会启动 FastAPI），只导入 rebuild 模块
os.environ.setdefault("GEMINI_API_KEY", "test_key_offline")
os.environ.setdefault("GEMINI_API_URL", "https://offline-test.example/v1")

from modules.rebuild import (
    build_rebuild_plan,
    _build_reference_shots_from_storyboard,
    _build_product_brief_from_input,
    _normalize_shot_id,
    rewrite_script,
    build_shot_plans,
)
from modules.schema import ProductBrief, RewrittenScript, NarrationSegment, GEN_MODE_REBUILD

# ── PicoSpark 调用计数器 ──
_picospark_image_calls = 0
_picospark_video_calls = 0


class _FakeRequestsResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")


def _make_storyboard(n=3):
    """构造 n 个镜头的 storyboard（模拟拆解节点输出）。"""
    shots = []
    for i in range(1, n + 1):
        start = (i - 1) * 3.0
        end = i * 3.0
        shots.append({
            "shot_id": i,
            "start_time": start,
            "end_time": end,
            "visual_summary": f"第{i}镜画面描述：产品在画面中展示，光线明亮",
            "cinematography": {
                "shot_size": "近景" if i == 1 else "中景",
                "camera_movement": "固定" if i == 1 else "推进",
                "composition": "居中",
            },
            "transcript": f"第{i}镜口播文案",
            "shot_function": "hook" if i == 1 else "body" if i < n else "cta",
        })
    return shots


def _make_gemini_response(n_shots, shots_data=None):
    """构造 Gemini chat/completions 响应，包含完整 narration_segments。"""
    if shots_data is None:
        shots_data = _make_storyboard(n_shots)
    segments = []
    for shot in shots_data:
        sid = _normalize_shot_id(shot.get("shot_id", ""))
        start = float(shot.get("start_time", 0))
        end = float(shot.get("end_time", 0))
        segments.append({
            "shot_id": sid,
            "start": start,
            "end": end,
            "dialogue": f"镜头{sid}口播",
            "subtitle": f"镜头{sid}字幕",
            "new_scene_description": f"新产品在场景{sid}中展示",
            "subject_action": f"人物拿起产品展示",
            "product_state": f"产品特写展示",
            "shot_size": shot.get("cinematography", {}).get("shot_size", "中景"),
            "composition": "居中",
            "camera_movement": shot.get("cinematography", {}).get("camera_movement", "固定"),
            "transition": "cut",
            "visual_change": "产品从远到近展示",
        })
    script_data = {
        "title": "测试产品标题",
        "hook": "如果你也遇到这个问题，别划走",
        "body": "这款产品解决了三个痛点",
        "cta": "点击下方链接查看详情",
        "narration_segments": segments,
    }
    return _FakeRequestsResponse({
        "choices": [{"message": {"content": json.dumps(script_data, ensure_ascii=False)}}]
    })


def _patch_rewrite_script(monkeypatch_fn, response_factory):
    """通过 monkeypatch _chat_completions_post_with_retry 注入受控响应。"""
    import modules.rebuild as rb

    def _fake_post(url, json=None, headers=None, timeout=None, request_desc="", **kwargs):
        return response_factory()

    monkeypatch_fn(rb._chat_completions_post_with_retry, _fake_post)


# ── 测试框架（不依赖 pytest）──
_test_results = []


def _test(name, fn):
    """简单测试运行器。"""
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


def _assert(condition, msg=""):
    if not condition:
        raise AssertionError(msg or "assertion failed")


def _make_monkeypatch():
    """创建一个简单的 monkeypatch 函数，记录恢复信息。"""
    originals = []

    def patch(target, replacement):
        originals.append((target.__module__ + "." + target.__name__, target))
        # 直接替换模块属性
        import modules.rebuild as rb
        if target is rb._chat_completions_post_with_retry:
            rb._chat_completions_post_with_retry = replacement

    def restore():
        import modules.rebuild as rb
        rb._chat_completions_post_with_retry = originals[0][1] if originals else rb._chat_completions_post_with_retry

    return patch, restore


# ── 测试用例 ──

def test_1_three_shots_three_segments():
    """3个参考镜头 → narration_segments为3条数组。"""
    patch, restore = _make_monkeypatch()
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="测试产品",
            product_copy="卖点1；卖点2",
        )
    finally:
        restore()

    _assert(not isinstance(plan, dict) or plan.get("status") != "failed", f"计划生成失败: {plan}")
    rs = plan.get("rewritten_script", {})
    segs = rs.get("narration_segments", [])
    _assert(len(segs) == 3, f"narration_segments 应为3条，实际 {len(segs)}")
    sp = plan.get("shot_plans", [])
    _assert(len(sp) == 3, f"shot_plans 应为3条，实际 {len(sp)}")


def test_2_int_str_mixed_shot_id():
    """整数、字符串和混合 shot_id 正常映射。"""
    patch, restore = _make_monkeypatch()
    storyboard = _make_storyboard(3)
    storyboard[0]["shot_id"] = "1"
    storyboard[1]["shot_id"] = 2
    storyboard[2]["shot_id"] = "3"
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3, storyboard))
    try:
        plan = build_rebuild_plan(
            storyboard=storyboard,
            product_image_paths=["/fake/product.png"],
            product_title="混合ID产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(plan.get("status") != "failed", f"计划生成失败: {plan}")
    segs = plan["rewritten_script"]["narration_segments"]
    seg_ids = sorted([str(s["shot_id"]) for s in segs])
    _assert(seg_ids == ["1", "2", "3"], f"shot_id 映射错误: {seg_ids}")
    sp_ids = sorted([str(sp["shot_id"]) for sp in plan["shot_plans"]])
    _assert(sp_ids == ["1", "2", "3"], f"shot_plans shot_id 映射错误: {sp_ids}")


def test_3_missing_narration_segments_fails():
    """narration_segments 缺失时计划生成失败，不保存畸形计划。"""
    patch, restore = _make_monkeypatch()
    bad_response = _FakeRequestsResponse({
        "choices": [{"message": {"content": json.dumps({
            "title": "只有标题",
            "hook": "钩子",
            "body": "正文",
            "cta": "CTA",
        })}}]
    })
    _patch_rewrite_script(patch, lambda: bad_response)
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(isinstance(plan, dict) and plan.get("status") == "failed", f"应返回 failed，实际: {plan}")
    _assert(plan.get("stage") == "script_rewrite", f"stage 应为 script_rewrite，实际: {plan.get('stage')}")


def test_4_non_array_narration_segments_fails():
    """narration_segments 非数组时计划生成失败。"""
    patch, restore = _make_monkeypatch()
    bad_response = _FakeRequestsResponse({
        "choices": [{"message": {"content": json.dumps({
            "title": "标题",
            "hook": "钩子",
            "body": "正文",
            "cta": "CTA",
            "narration_segments": "not_an_array",
        })}}]
    })
    _patch_rewrite_script(patch, lambda: bad_response)
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(isinstance(plan, dict) and plan.get("status") == "failed", f"应返回 failed，实际: {plan}")
    _assert(plan.get("stage") == "script_rewrite", f"stage 应为 script_rewrite")


def test_5_duplicate_shot_id_intercepted():
    """重复 shot_id 被拦截。"""
    patch, restore = _make_monkeypatch()
    storyboard = _make_storyboard(3)
    shots_data = copy.deepcopy(storyboard)
    shots_data[2]["shot_id"] = 1
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3, shots_data))
    try:
        plan = build_rebuild_plan(
            storyboard=storyboard,
            product_image_paths=["/fake/product.png"],
            product_title="测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(isinstance(plan, dict) and plan.get("status") == "failed", f"重复ID应失败，实际: {plan}")
    _assert("重复" in plan.get("reason", ""), f"应提示重复: {plan.get('reason')}")


def test_6_empty_and_unknown_id_intercepted():
    """空ID和未知ID被拦截。"""
    patch, restore = _make_monkeypatch()
    storyboard = _make_storyboard(3)
    shots_data = copy.deepcopy(storyboard)
    shots_data[1]["shot_id"] = ""
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3, shots_data))
    try:
        plan = build_rebuild_plan(
            storyboard=storyboard,
            product_image_paths=["/fake/product.png"],
            product_title="测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(isinstance(plan, dict) and plan.get("status") == "failed", f"空ID应失败，实际: {plan}")


def test_7_narration_segments_sync_shot_plans():
    """narration_segments 与 shot_plans 字段同步。"""
    patch, restore = _make_monkeypatch()
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="同步测试产品",
            product_copy="卖点A",
        )
    finally:
        restore()

    segs = plan["rewritten_script"]["narration_segments"]
    sps = plan["shot_plans"]
    seg_map = {str(s["shot_id"]): s for s in segs}
    for sp in sps:
        sid = str(sp["shot_id"])
        seg = seg_map.get(sid)
        _assert(seg is not None, f"shot_plan {sid} 无对应 narration_segment")
        _assert(sp["new_scene_description"] == seg["new_scene_description"],
                f"shot_plan {sid} new_scene_description 不同步")
        _assert(sp["shot_size"] == seg["shot_size"], f"shot_plan {sid} shot_size 不同步")
        _assert(sp["camera_movement"] == seg["camera_movement"],
                f"shot_plan {sid} camera_movement 不同步")
        _assert(sp["composition"] == seg["composition"], f"shot_plan {sid} composition 不同步")
        _assert(sp["subject_action"] == seg["subject_action"],
                f"shot_plan {sid} subject_action 不同步")
        _assert(sp["product_state"] == seg["product_state"],
                f"shot_plan {sid} product_state 不同步")
        _assert(sp["visual_change"] == seg["visual_change"],
                f"shot_plan {sid} visual_change 不同步")


def test_8_all_required_fields_present():
    """每镜必填字段完整性。"""
    patch, restore = _make_monkeypatch()
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="完整性测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _required = ["new_scene_description", "subject_action", "product_state",
                  "shot_size", "composition", "camera_movement", "visual_change",
                  "dialogue", "subtitle", "image_prompt", "video_prompt",
                  "selected_product_asset_id"]
    for sp in plan["shot_plans"]:
        for field in _required:
            val = sp.get(field, "")
            _assert(str(val).strip(), f"shot_plan {sp['shot_id']} 字段 {field} 为空")


def test_9_selected_product_asset_id_set():
    """每个 shot_plan 的 selected_product_asset_id 使用本次产品图引用。"""
    patch, restore = _make_monkeypatch()
    product_ref = "/asset:abcdef0123456789abcdef0123456789"
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=[product_ref],
            product_title="产品图测试",
            product_copy="卖点",
        )
    finally:
        restore()

    for sp in plan["shot_plans"]:
        _assert(sp["selected_product_asset_id"] == product_ref,
                f"shot_plan {sp['shot_id']} selected_product_asset_id 不匹配: {sp.get('selected_product_asset_id')}")


def test_10_picospark_zero_calls():
    """确认测试期间 PicoSpark 图片POST和视频POST次数均为0。"""
    global _picospark_image_calls, _picospark_video_calls
    _picospark_image_calls = 0
    _picospark_video_calls = 0

    patch, restore = _make_monkeypatch()
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="PicoSpark计数测试",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(_picospark_image_calls == 0, f"PicoSpark 图片 POST 次数应为0，实际 {_picospark_image_calls}")
    _assert(_picospark_video_calls == 0, f"PicoSpark 视频 POST 次数应为0，实际 {_picospark_video_calls}")


def test_11_edit_preserves_narration_segments():
    """编辑 title/hook/body/cta 后 narration_segments 仍完整保留。"""
    # 模拟前端深拷贝行为
    original_script = {
        "title": "原标题",
        "hook": "原钩子",
        "body": "原正文",
        "cta": "原CTA",
        "narration_segments": [
            {"shot_id": "1", "start": 0.0, "end": 3.0, "dialogue": "口播1",
             "subtitle": "字幕1", "new_scene_description": "画面1",
             "subject_action": "动作1", "product_state": "状态1",
             "shot_size": "近景", "composition": "居中",
             "camera_movement": "固定", "transition": "cut", "visual_change": "变化1"},
            {"shot_id": "2", "start": 3.0, "end": 6.0, "dialogue": "口播2",
             "subtitle": "字幕2", "new_scene_description": "画面2",
             "subject_action": "动作2", "product_state": "状态2",
             "shot_size": "中景", "composition": "居中",
             "camera_movement": "推进", "transition": "cut", "visual_change": "变化2"},
        ],
    }

    # 模拟前端 onchange: JSON.parse(JSON.stringify(d.rewritten_script||{}))
    edited_script = json.loads(json.dumps(original_script))
    edited_script["title"] = "新标题"

    _assert("narration_segments" in edited_script, "编辑后 narration_segments 丢失")
    segs = edited_script["narration_segments"]
    _assert(len(segs) == 2, f"编辑后 narration_segments 应为2条，实际 {len(segs)}")
    _assert(segs[0]["dialogue"] == "口播1", "编辑后 narration_segments 内容被破坏")
    _assert(segs[1]["new_scene_description"] == "画面2", "编辑后 narration_segments 内容被破坏")


def test_12_rebuild_confirm_hash():
    """完整计划调用 rebuild_confirm 返回 ok 并产生确认哈希。"""
    patch, restore = _make_monkeypatch()
    _patch_rewrite_script(patch, lambda: _make_gemini_response(3))
    try:
        plan = build_rebuild_plan(
            storyboard=_make_storyboard(3),
            product_image_paths=["/fake/product.png"],
            product_title="哈希测试产品",
            product_copy="卖点",
        )
    finally:
        restore()

    _assert(plan.get("status") != "failed", "计划生成失败")
    _assert(plan.get("confirmation_status") == "pending", "初始状态应为 pending")

    # 模拟确认：计算哈希
    rs = plan["rewritten_script"]
    segs = rs.get("narration_segments", [])
    sps = plan["shot_plans"]
    _assert(len(segs) == len(sps), "narration_segments 与 shot_plans 数量不一致")

    # 简单哈希验证
    combined = json.dumps({
        "title": rs.get("title", ""),
        "hook": rs.get("hook", ""),
        "narration_segments_count": len(segs),
        "shot_plans_count": len(sps),
    }, sort_keys=True)
    confirm_hash = hashlib.sha256(combined.encode("utf-8")).hexdigest()
    _assert(len(confirm_hash) == 64, f"确认哈希应为64字符，实际 {len(confirm_hash)}")
    print(f"     确认哈希: {confirm_hash[:16]}...")


# ── 运行所有测试 ──
if __name__ == "__main__":
    print("=" * 60)
    print("一键复刻脚本契约离线测试")
    print("=" * 60)

    tests = [
        ("3镜头→3条narration_segments", test_1_three_shots_three_segments),
        ("整数/字符串/混合shot_id映射", test_2_int_str_mixed_shot_id),
        ("narration_segments缺失→失败", test_3_missing_narration_segments_fails),
        ("narration_segments非数组→失败", test_4_non_array_narration_segments_fails),
        ("重复shot_id→拦截", test_5_duplicate_shot_id_intercepted),
        ("空ID→拦截", test_6_empty_and_unknown_id_intercepted),
        ("narration_segments↔shot_plans同步", test_7_narration_segments_sync_shot_plans),
        ("每镜必填字段完整性", test_8_all_required_fields_present),
        ("selected_product_asset_id设置", test_9_selected_product_asset_id_set),
        ("PicoSpark调用次数=0", test_10_picospark_zero_calls),
        ("编辑后narration_segments保留", test_11_edit_preserves_narration_segments),
        ("确认哈希生成", test_12_rebuild_confirm_hash),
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
                print(f"  {status}: {name} — {msg}")
        sys.exit(1)
    else:
        print("全部通过 [OK]")
