"""离线测试：修正产品可见性证据闭环（确定性规则 + 复核合并单调性）。

不访问网络、不生成图片/视频、不产生费用。覆盖任务单要求的 1-8 全部断言：

1. expected_count=3、0 条记录，无论模型汇总为 false/true，结果都为 None。
2. expected_count=3、只有 2 条 false，结果 None。
3. expected_count=3、3 条 false，结果 False。
4. 数量不完整但其中一条 true，结果 True。
5. 复核前已有一条 true，复核返回对应 false，合并后仍为 true。
6. 首轮为空，复核返回完整 3 条，合并后确实生成 3 条记录并可 canonical。
7. 首轮 1 条、复核只返回 1/3 条，最终 canonical 为 None 而不是 false。
8. _normalize_shot 对逐帧数量不足但模型汇总 product.present=false 的镜头，
   最终 product.present is None、has_product is False，下游 needs_analysis，
   不能 reuse_original。
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None)

from modules import engine


def _detected(frame_count=3):
    """构造 detected shot，含 frame_count 个采样帧。"""
    return {
        "shot_id": 1, "start_time": 0.0, "end_time": 8.0,
        "duration_seconds": 8.0, "transcript": "", "transcript_segments": [],
        "frames": [{"position": f"f{i + 1}", "sample_index": i + 1, "time": float(i)}
                   for i in range(frame_count)],
    }


def _false_frame(label):
    return {"sample_label": label, "product_present": False,
            "product_position": "无", "judgment_basis": "未见"}


# ============================================================
# 1-4. _canonical_product_present 确定性三态
# ============================================================
class TestCanonicalDeterministic(unittest.TestCase):
    """canonical 汇总必须显式接收 expected_count，且不再使用模型汇总作 fallback。"""

    def test_1_zero_records_no_fallback(self):
        """断言1：expected_count=3、0 条记录，无论模型汇总 false/true，结果 None。"""
        # 纯函数：0 条记录直接 None
        self.assertIsNone(engine._canonical_product_present([], 3))
        # _normalize_shot：模型汇总 present=True 但缺逐帧证据 -> None（不得 fallback）
        raw_true = {"objective_observation": {"summary": "x",
                      "product": {"present": True},
                      "person": {"present": False, "face_visible": False}}}
        norm_true = engine._normalize_shot(raw_true, _detected(3), 1,
                                           total_shots=1, video_duration=8.0)
        self.assertIsNone(norm_true["objective_observation"]["product"]["present"],
                          "模型 present=True 不得作为 fallback，缺逐帧证据 -> None")
        # 模型汇总 present=False 同样不得 fallback
        raw_false = {"objective_observation": {"summary": "x",
                       "product": {"present": False},
                       "person": {"present": False, "face_visible": False}}}
        norm_false = engine._normalize_shot(raw_false, _detected(3), 1,
                                            total_shots=1, video_duration=8.0)
        self.assertIsNone(norm_false["objective_observation"]["product"]["present"],
                          "模型 present=False 不得作为 fallback，缺逐帧证据 -> None")

    def test_2_two_false_when_expected_three_is_none(self):
        """断言2：expected_count=3、只有 2 条 false -> None。"""
        obs = [_false_frame("#1"), _false_frame("#2")]
        self.assertIsNone(engine._canonical_product_present(obs, 3),
                          "记录数量不足（2<3）且无 true -> None")

    def test_3_three_false_is_false(self):
        """断言3：expected_count=3、3 条 false -> False。"""
        obs = [_false_frame("#1"), _false_frame("#2"), _false_frame("#3")]
        self.assertIs(engine._canonical_product_present(obs, 3), False,
                      "数量等于 expected_count 且全部明确 false -> False")

    def test_4_incomplete_count_but_one_true_is_true(self):
        """断言4：数量不完整但其中一条 true -> True（True 优先于数量）。"""
        obs = [{"sample_label": "#1", "product_present": True},
               {"sample_label": "#2", "product_present": False}]
        self.assertIs(engine._canonical_product_present(obs, 3), True,
                      "任一有效帧 true -> True，即使数量不足")


# ============================================================
# 5-7. 复核合并单调性与补齐
# ============================================================
class TestRecheckMergeMonotonic(unittest.TestCase):
    """复核合并按 sample_label/序号对应、缺失帧追加、已有 True 不被覆盖。"""

    def test_5_existing_true_not_overwritten_by_recheck_false(self):
        """断言5：复核前已有一条 true，复核返回对应 false，合并后仍为 true。"""
        existing = [{"sample_label": "#1", "product_present": True,
                     "product_position": "手持"}]
        recheck = [{"sample_label": "#1", "product_present": False}]
        detected = [{"sample_index": 1}, {"sample_index": 2}]
        merged = engine._merge_recheck_frame_observations(existing, recheck, detected)
        # #1：existing True OR recheck False -> True（已有 True 不被覆盖）
        self.assertIs(merged[0]["product_present"], True,
                      "已有 true 不能被复核 false 覆盖")
        # canonical 仍为 true
        self.assertIs(engine._canonical_product_present(merged, 2), True)

    def test_6_empty_first_round_full_recheck_appends_and_canonical(self):
        """断言6：首轮为空，复核返回完整 3 条，合并后生成 3 条记录并可 canonical。"""
        existing = []
        recheck = [_false_frame("#1"), _false_frame("#2"), _false_frame("#3")]
        detected = [{"sample_index": 1}, {"sample_index": 2}, {"sample_index": 3}]
        merged = engine._merge_recheck_frame_observations(existing, recheck, detected)
        self.assertEqual(len(merged), 3, "缺失帧必须被追加/补齐到 3 条")
        # 全部明确 false 且数量等于 expected_count -> 可 canonical 为 False（非 None）
        self.assertIs(engine._canonical_product_present(merged, 3), False,
                      "复核补齐后证据完整 -> 可 canonical，不再是 None")

    def test_7_partial_recheck_canonical_none_not_false(self):
        """断言7：首轮 1 条、复核只返回 1/3 条，最终 canonical 为 None 而不是 false。"""
        existing = [{"sample_label": "#1", "product_present": False}]
        recheck = [{"sample_label": "#1", "product_present": False}]
        detected = [{"sample_index": 1}, {"sample_index": 2}, {"sample_index": 3}]
        merged = engine._merge_recheck_frame_observations(existing, recheck, detected)
        # 3 条记录，但 #2/#3 无证据（None）
        self.assertEqual(len(merged), 3)
        self.assertIs(merged[1]["product_present"], None)
        self.assertIs(merged[2]["product_present"], None)
        canonical = engine._canonical_product_present(merged, 3)
        self.assertIsNone(canonical,
                          "证据不完整 -> None，绝不能伪造为 false")

    def test_merge_order_follows_detected_sampling_order(self):
        """合并输出顺序与 detected 采样顺序一致，不依赖返回顺序。"""
        existing = [{"sample_label": "#3", "product_present": False},
                    {"sample_label": "#1", "product_present": True}]
        recheck = [{"sample_label": "#2", "product_present": False}]
        detected = [{"sample_index": 1}, {"sample_index": 2}, {"sample_index": 3}]
        merged = engine._merge_recheck_frame_observations(existing, recheck, detected)
        # 顺序：#1(True), #2(False), #3(False)
        self.assertEqual([m["product_present"] for m in merged], [True, False, False])
        self.assertEqual([m.get("sample_label") for m in merged], ["#1", "#2", "#3"])


# ============================================================
# 8. _normalize_shot 数量不足 + 模型 present=false -> None -> needs_analysis
# ============================================================
class TestNormalizeInsufficientEvidenceRoutesNeedsAnalysis(unittest.TestCase):
    """逐帧数量不足但模型汇总 present=false -> canonical None -> needs_analysis。"""

    def test_8_insufficient_frames_model_false_routes_needs_analysis(self):
        """断言8：逐帧不足 + 模型 present=false -> present None、has_product False、
        下游 needs_analysis，不能 reuse_original。"""
        # detected 采样 3 帧，模型只给 1 条逐帧记录（false），汇总 present=false
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "画面模糊",
                "frame_observations": [
                    {"sample_label": "#1", "product_present": False}],
                "product": {"present": False},
                "person": {"present": False, "face_visible": False},
            },
        }
        norm = engine._normalize_shot(raw, _detected(3), 1,
                                      total_shots=1, video_duration=8.0)
        # 最终 canonical 必须是 None（不得回退模型 false）
        self.assertIsNone(norm["objective_observation"]["product"]["present"],
                          "逐帧不足 -> present None，不能用模型 false 伪造")
        self.assertFalse(norm["has_product"],
                         "has_product 必须为 False")
        # 下游裁决：present=None + 产品链路 -> needs_analysis，不能 reuse_original
        from modules.fission import decide_shot_processing
        norm["operation"] = "replace_material"
        norm["replacement_subject_mode"] = "product_object"
        processing, _ = decide_shot_processing(norm)
        self.assertEqual(processing, "needs_analysis",
                         "present=None 必须进入 needs_analysis，不能复用原片")
        self.assertNotEqual(processing, "reuse_original",
                            "证据不足不得当作正常 reuse_original")


if __name__ == "__main__":
    unittest.main()
