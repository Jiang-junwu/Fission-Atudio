"""Focused regression tests for product_object replacement gate fix.

Business rule: for product_object replacement, any clearly visible target/source
product occurrence must be replaced even when it is not the primary visual.
is_primary_visual may affect prompt emphasis only; it must NOT be a prerequisite
for replacement. Visible human face still reuses original. Uncertain/occluded/
non-clear objects remain conservative and must not be forced to generate.

Ground truth for D:\AI\Claude\视频\爆款学习\素材\微信视频2026-08-19_184045_582.mp4:
- shot 1: 0.00-4.00s — product clearly visible → generate_replace
- shot 2: 4.00-7.33s — product clearly visible → generate_replace
- shot 3: 7.33-11.00s — reuse_original
- shot 4: 11.00-15.04s — product clearly visible → generate_replace
"""
import os
import sys
import json
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_strict_fallback_offline import _skip_no_ffmpeg, _test_tmpdir, _make_test_video_with_audio, _make_test_image
from test_product_object_gate_offline import _product_object_shot

import modules.fission as _fission
from modules.fission import (
    _apply_material_product_object, shot_passes_product_object_gate,
    enforce_product_only_replacement, _shot_flags,
)
from modules.fission_renderer import _decide_shot_processing

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ============================================================
# 1. Clear visible product + is_primary_visual=false + face_visible=false → generate_replace
# ============================================================
class TestClearProductNonPrimaryGenerates(unittest.TestCase):
    """清晰可见产品即使非主视觉也必须替换。is_primary_visual 不是替换前提。"""

    def _mp(self, ref="/fake/ref.png"):
        return {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": ref},
                "product_analysis_provenance": {"confidence": 0.8}}

    def test_gate_passes_with_present_true_non_primary(self):
        """present=True + is_primary_visual=False + face_visible=False → gate passes."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=False, has_product=True)
        self.assertTrue(shot_passes_product_object_gate(shot, self._mp()),
                        "present=True 必须通过门，无论 is_primary_visual")

    def test_apply_replaces_with_present_true_non_primary(self):
        """_apply_material_product_object: present=True + is_primary=False → replace_material."""
        timeline = [_product_object_shot(1, 0, 2, face_visible=False, is_primary=False, has_product=True)]
        warnings = _apply_material_product_object(
            timeline, "手串", self._mp(), True, [])
        self.assertEqual(timeline[0]["operation"], "replace_material",
                         "清晰可见产品即使非主视觉也必须替换")
        self.assertTrue(timeline[0].get("product_object_mode"))

    def test_decide_processing_generates_with_present_true_non_primary(self):
        """_decide_shot_processing: present=True + is_primary=False + face_visible=False → generate_replace."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=False, has_product=True,
                                    has_human=True)
        shot["replacement_subject_mode"] = "product_object"
        shot["operation"] = "replace_material"
        processing, flags = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace",
                         "清晰可见产品 + 无可见脸 → generate_replace，is_primary 不影响")

    def test_enforce_allows_with_present_true_non_primary(self):
        """enforce_product_only_replacement: present=True + is_primary=False → 不阻断。"""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=False, has_product=True,
                                    has_human=True)
        shot["operation"] = "replace_material"
        shot["product_object_mode"] = True
        shot["replacement_subject_mode"] = "product_object"
        enforce_product_only_replacement([shot])
        self.assertEqual(shot["operation"], "replace_material",
                         "enforce 不得把 present=True + face_visible=False 的产品镜头改回 keep")


# ============================================================
# 2. Product not clearly visible or present=false → reuse
# ============================================================
class TestProductNotVisibleReuses(unittest.TestCase):
    """产品不可见/不确定 → 保守复用原片。"""

    def _mp(self):
        return {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": "/fake/ref.png"},
                "product_analysis_provenance": {"confidence": 0.8}}

    def test_gate_rejects_present_false(self):
        """present=False → gate rejects."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, has_product=False)
        self.assertFalse(shot_passes_product_object_gate(shot, self._mp()))

    def test_gate_rejects_present_none(self):
        """present=None(未知) → gate rejects (conservative)."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, has_product=True)
        shot["objective_observation"]["product"]["present"] = None
        shot["flags"]["has_product"] = False
        self.assertFalse(shot_passes_product_object_gate(shot, self._mp()))

    def test_apply_reuses_present_false(self):
        """_apply_material_product_object: present=False → keep."""
        timeline = [_product_object_shot(1, 0, 2, face_visible=False, is_primary=True, has_product=False)]
        warnings = _apply_material_product_object(
            timeline, "手串", self._mp(), True, [])
        self.assertNotEqual(timeline[0]["operation"], "replace_material")
        self.assertIn("清晰可见", timeline[0].get("reason", ""))

    def test_decide_processing_reuses_present_false(self):
        """_decide_shot_processing: present=False → reuse_original."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, has_product=False,
                                    has_human=True)
        shot["replacement_subject_mode"] = "product_object"
        shot["operation"] = "replace_material"
        processing, flags = _decide_shot_processing(shot)
        self.assertEqual(processing, "reuse_original")


# ============================================================
# 3. face_visible=true does NOT block replacement (present=true still generates)
# ============================================================
class TestFaceVisibleDoesNotBlock(unittest.TestCase):
    """可见人脸 + 产品在场 → 仍然 generate_replace。
    人脸/人物只作为生成提示词的"保持人物不变"约束，不阻断替换。"""

    def _mp(self):
        return {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": "/fake/ref.png"},
                "product_analysis_provenance": {"confidence": 0.8}}

    def test_gate_passes_face_visible_true(self):
        """present=True + face_visible=True → gate passes (face does not block)."""
        shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True, has_product=True)
        self.assertTrue(shot_passes_product_object_gate(shot, self._mp()),
                        "present=True 必须通过门，face_visible 不阻断")

    def test_decide_generates_face_visible_true(self):
        """_decide_shot_processing: present=True + face_visible=True → generate_replace."""
        shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True, has_product=True)
        shot["operation"] = "replace_material"
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace",
                         "present=True + face_visible=True → generate_replace，人脸不阻断")

    def test_decide_generates_face_visible_false(self):
        """_decide_shot_processing: present=True + face_visible=False → generate_replace."""
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, has_product=True)
        shot["operation"] = "replace_material"
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace",
                         "present=True + face_visible=False → generate_replace")

    def test_decide_generates_face_visible_none(self):
        """_decide_shot_processing: present=True + face_visible=None → generate_replace."""
        shot = _product_object_shot(1, 0, 2, face_visible=None, is_primary=True, has_product=True)
        shot["operation"] = "replace_material"
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace",
                         "present=True + face_visible=None → generate_replace，人脸三态均不阻断")

    def test_enforce_allows_face_visible_true(self):
        """enforce_product_only_replacement: present=True + face_visible=True → 不降级为 keep。"""
        shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True, has_product=True)
        shot["operation"] = "replace_material"
        shot["product_object_mode"] = True
        shot["replacement_subject_mode"] = "product_object"
        enforce_product_only_replacement([shot])
        self.assertEqual(shot["operation"], "replace_material",
                         "enforce 不得把 present=True + face_visible=True 的产品镜头降级为 keep")


# ============================================================
# 4. Exact four-shot ground truth routing
# ============================================================
class TestFourShotGroundTruth(unittest.TestCase):
    """精确四镜头 ground truth：1,2,4 generate_replace，3 reuse_original。
    时间范围保持 0-4, 4-7.33, 7.33-11, 11-15.04。"""

    GROUND_TRUTH_SHOTS = [
        {"shot_id": 1, "start_time": 0.0, "end_time": 4.0, "duration_seconds": 4.0,
         "present": True, "face_visible": False, "expected_op": "replace_material"},
        {"shot_id": 2, "start_time": 4.0, "end_time": 7.33, "duration_seconds": 3.33,
         "present": True, "face_visible": False, "expected_op": "replace_material"},
        {"shot_id": 3, "start_time": 7.33, "end_time": 11.0, "duration_seconds": 3.67,
         "present": False, "face_visible": True, "expected_op": "keep"},
        {"shot_id": 4, "start_time": 11.0, "end_time": 15.04, "duration_seconds": 4.04,
         "present": True, "face_visible": False, "expected_op": "replace_material"},
    ]

    def _build_timeline(self):
        timeline = []
        for gs in self.GROUND_TRUTH_SHOTS:
            shot = _product_object_shot(
                gs["shot_id"], gs["start_time"], gs["end_time"],
                face_visible=gs["face_visible"], is_primary=None, has_product=gs["present"])
            shot["duration_seconds"] = gs["duration_seconds"]
            shot["operation"] = "replace_material"  # pre-set; canonical will gate
            shot["replacement_subject_mode"] = "product_object"
            timeline.append(shot)
        return timeline

    def _mp(self):
        return {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": "/fake/ref.png"},
                "product_analysis_provenance": {"confidence": 0.8}}

    def test_exact_time_ranges(self):
        """时间范围保持 0-4, 4-7.33, 7.33-11, 11-15.04。"""
        timeline = self._build_timeline()
        for i, gs in enumerate(self.GROUND_TRUTH_SHOTS):
            self.assertEqual(timeline[i]["start_time"], gs["start_time"])
            self.assertEqual(timeline[i]["end_time"], gs["end_time"])
            self.assertEqual(timeline[i]["duration_seconds"], gs["duration_seconds"])

    def test_apply_routes_correctly(self):
        """_apply_material_product_object: shots 1,2,4 → replace, shot 3 → keep。"""
        timeline = self._build_timeline()
        warnings = _apply_material_product_object(
            timeline, "手串", self._mp(), True, [])
        for i, gs in enumerate(self.GROUND_TRUTH_SHOTS):
            self.assertEqual(timeline[i]["operation"], gs["expected_op"],
                             f"shot {gs['shot_id']} 期望 {gs['expected_op']}")

    def test_gate_routes_correctly(self):
        """shot_passes_product_object_gate: shots 1,2,4 → True, shot 3 → False。"""
        timeline = self._build_timeline()
        mp = self._mp()
        for i, gs in enumerate(self.GROUND_TRUTH_SHOTS):
            passes = shot_passes_product_object_gate(timeline[i], mp)
            self.assertEqual(passes, gs["present"],
                             f"shot {gs['shot_id']} gate 期望 {gs['present']}")

    def test_decide_processing_routes_correctly(self):
        """_decide_shot_processing: shots 1,2,4 → generate_replace, shot 3 → reuse_original。"""
        timeline = self._build_timeline()
        for i, gs in enumerate(self.GROUND_TRUTH_SHOTS):
            processing, _ = _decide_shot_processing(timeline[i])
            expected = "generate_replace" if gs["expected_op"] == "replace_material" else "reuse_original"
            self.assertEqual(processing, expected,
                             f"shot {gs['shot_id']} processing 期望 {expected}")

    def test_saved_plan_reflects_ground_truth(self):
        """验证已保存的 plan 文件反映 ground truth。
        关联证据：plan_id=a69c4343ffd44687a5c7754a98ce0657，
        source_video_path=D:\\AI\\Claude\\视频\\爆款学习\\素材\\微信视频2026-08-19_184045_582.mp4。"""
        plan_file = os.path.join(BASE_DIR, "temp", "fission_plans", "a69c4343ffd44687a5c7754a98ce0657.json")
        with open(plan_file, encoding="utf-8") as f:
            plan = json.load(f)
        # 关联证据：source_video_path 确认属于该源视频
        self.assertEqual(plan.get("source_video_path"),
                         r"D:\AI\Claude\视频\爆款学习\素材\微信视频2026-08-19_184045_582.mp4",
                         "plan 必须通过 source_video_path 确认属于该源视频")
        self.assertEqual(plan.get("plan_id"), "a69c4343ffd44687a5c7754a98ce0657")
        mp = plan.get("material_profile", {})
        self.assertEqual(mp.get("replacement_subject_mode"), "product_object")
        for variant in plan.get("variants") or []:
            tl = variant.get("timeline") or []
            for shot in tl:
                sid = shot.get("shot_id")
                gs = next((g for g in self.GROUND_TRUTH_SHOTS if g["shot_id"] == sid), None)
                if not gs:
                    continue
                self.assertEqual(shot["start_time"], gs["start_time"],
                                 f"shot {sid} start_time")
                self.assertEqual(shot["end_time"], gs["end_time"],
                                 f"shot {sid} end_time")
                self.assertEqual(shot["operation"], gs["expected_op"],
                                 f"shot {sid} operation")
                oo = shot.get("objective_observation", {})
                prod = oo.get("product", {})
                pers = oo.get("person", {})
                self.assertEqual(prod.get("present"), gs["present"],
                                 f"shot {sid} product.present")
                # 人物字段沿用真实证据，不得伪造
                self.assertEqual(pers.get("face_visible"), gs["face_visible"],
                                 f"shot {sid} person.face_visible 必须沿用真实证据")


# ============================================================
# 5. force_regenerate consistent with canonical routing
# ============================================================
class TestForceRegenerateConsistency(unittest.TestCase):
    """force_regenerate 安全逻辑与 canonical 路由一致，不再保留旧的 primary-visual 门。"""

    def test_force_regenerate_uses_present_not_primary(self):
        """静态确认 server.py force_regenerate 代码使用 product.present 而非 is_primary_visual。"""
        with open(os.path.join(BASE_DIR, "server.py"), encoding="utf-8") as f:
            src = f.read()
        # 找到 force_regenerate 门段（processing != "generate_replace" and force_regenerate）
        marker = 'processing != "generate_replace" and force_regenerate'
        idx = src.find(marker)
        self.assertGreater(idx, 0, "force_regenerate 门代码必须存在")
        segment = src[idx:idx + 500]
        self.assertIn("present", segment, "force_regenerate 必须使用 product.present")
        self.assertNotIn("is_primary is True", segment,
                         "force_regenerate 不得保留旧的 is_primary_visual 门")


if __name__ == "__main__":
    unittest.main()
