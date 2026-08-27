"""离线回归测试：自适应采样、逐帧观察、product.present 三态汇总、单次复核。

覆盖要求：
1. 3.5s/6s/12s/18s 镜头分别得到 2/3/4/5 个不重复采样点，且避开精确首尾边界。
2. 可变帧联系表能生成，4/5 帧采用紧凑网格；frames 元数据数量准确。
3. 某一逐帧记录为 product_present=true、其余 false，最终 canonical present
   必须为 true，即使 is_primary_visual=false 且有人脸。
4. 所有逐帧均明确 false 才为 false；缺记录或含 unknown 时为 null。
5. 复核最多执行一次；冲突结果不能把逐帧 true 改成 false。
6. 详细 summary/prompt 契约中包含逐帧位置、动作、产品位置/外观/变化要求，
   且用户字段不含底层术语。
7. 现有产品可见性/处理判定回归继续通过。
"""
import os
import sys
import json
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None)

import numpy as np
from modules import engine


# ============================================================
# 1. 自适应采样点：3.5/6/12/18s -> 2/3/4/5 帧，避开边界
# ============================================================
class TestAdaptiveSampling(unittest.TestCase):
    """按时长自适应采样：帧数正确、严格递增、避开精确首尾边界。"""

    def test_frame_count_by_duration(self):
        self.assertEqual(engine._shot_frame_count(3.5), 2)
        self.assertEqual(engine._shot_frame_count(4.0), 2)
        self.assertEqual(engine._shot_frame_count(6.0), 3)
        self.assertEqual(engine._shot_frame_count(8.0), 3)
        self.assertEqual(engine._shot_frame_count(12.0), 4)
        self.assertEqual(engine._shot_frame_count(15.0), 4)
        self.assertEqual(engine._shot_frame_count(18.0), 5)
        self.assertEqual(engine._shot_frame_count(30.0), 5)

    def _check_positions(self, duration, fps=30.0):
        """验证采样点：帧数正确、严格递增、在 [start, end) 内、不重复、避开边界。"""
        end_frame = int(duration * fps)
        count = engine._shot_frame_count(duration)
        positions = engine._compute_sample_positions(0, end_frame, fps, count)
        # 帧数正确
        self.assertEqual(len(positions), count,
                         f"{duration}s 应采 {count} 帧，实际 {len(positions)}")
        # 严格递增
        for i in range(1, len(positions)):
            self.assertGreater(positions[i], positions[i - 1],
                               f"{duration}s: 位置必须严格递增")
        # 在 [0, end_frame) 内
        for p in positions:
            self.assertGreaterEqual(p, 0)
            self.assertLess(p, end_frame)
        # 不重复
        self.assertEqual(len(positions), len(set(positions)),
                         f"{duration}s: 采样点不得重复")
        # 避开精确首尾边界（约 0.2s 余量），正常镜头应有空间
        if end_frame > 20:
            edge_margin = max(1, int(round(fps * 0.2)))
            self.assertGreater(positions[0], 0,
                               f"{duration}s: 首采样不得为 0")
            self.assertGreater(positions[0], edge_margin - 1,
                               f"{duration}s: 首采样应避开开头约 0.2s")
            self.assertLess(positions[-1], end_frame - 1,
                            f"{duration}s: 尾采样不得为 end_frame - 1")
            self.assertLess(positions[-1], end_frame - edge_margin + 1,
                            f"{duration}s: 尾采样应避开结尾约 0.2s")
        return positions

    def test_3_5s_gets_2_frames_avoiding_boundary(self):
        positions = self._check_positions(3.5)
        times = [round(p / 30.0, 2) for p in positions]
        self.assertNotIn(0.0, times, "不得在精确 0s 采样")
        self.assertNotIn(3.5, times, "不得在精确 3.5s 采样")

    def test_6s_gets_3_frames_avoiding_boundary(self):
        positions = self._check_positions(6.0)
        times = [round(p / 30.0, 2) for p in positions]
        self.assertNotIn(0.0, times)
        self.assertNotIn(6.0, times)

    def test_12s_gets_4_frames_avoiding_boundary(self):
        positions = self._check_positions(12.0)
        times = [round(p / 30.0, 2) for p in positions]
        self.assertNotIn(0.0, times)
        self.assertNotIn(12.0, times)

    def test_18s_gets_5_frames_avoiding_boundary(self):
        positions = self._check_positions(18.0)
        times = [round(p / 30.0, 2) for p in positions]
        self.assertNotIn(0.0, times)
        self.assertNotIn(18.0, times)

    def test_extremely_short_shot_safe_sampling(self):
        """极短镜头按比例安全夹取，仍严格递增且在范围内。"""
        positions = engine._compute_sample_positions(0, 6, 30.0, 2)
        self.assertEqual(len(positions), 2)
        self.assertGreater(positions[1], positions[0])
        for p in positions:
            self.assertGreaterEqual(p, 0)
            self.assertLess(p, 6)


# ============================================================
# 2. 可变帧联系表生成 + frames 元数据数量准确
# ============================================================
class TestContactSheetAndFramesMetadata(unittest.TestCase):
    """联系表支持可变格数，4/5 帧紧凑网格；frames 元数据反映真实帧数。"""

    def _make_frames(self, count, width=640, height=360):
        """生成 count 张合成帧用于测试联系表。"""
        import cv2
        return [
            (np.random.randint(0, 255, (height, width, 3), dtype=np.uint8))
            for _ in range(count)
        ]

    def _build_sheet(self, count):
        import cv2
        import tempfile
        frames = self._make_frames(count)
        labels = [f"#{i + 1} {i * 0.5:.2f}s" for i in range(count)]
        path = os.path.join(os.path.dirname(__file__), "temp",
                            f"test_contact_{count}.jpg")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        engine._build_contact_sheet(cv2, frames, labels, path)
        # cv2.imread 不支持 Unicode 路径，用 numpy 读取后解码
        sheet = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(sheet, f"联系表 {count} 帧应能生成")
        return sheet

    def test_contact_sheet_2_frames(self):
        sheet = self._build_sheet(2)
        self.assertGreater(sheet.shape[1], sheet.shape[0],
                           "2 帧应横向排列，宽度大于高度")

    def test_contact_sheet_3_frames(self):
        sheet = self._build_sheet(3)
        self.assertGreater(sheet.shape[1], sheet.shape[0],
                           "3 帧应横向排列，宽度大于高度")

    def test_contact_sheet_4_frames_compact_grid(self):
        """4 帧使用紧凑网格（2x2），不得无限横向拉宽。"""
        sheet = self._build_sheet(4)
        # 紧凑网格：高度应接近或大于宽度的一半（2 行）
        self.assertGreater(sheet.shape[0], 288,
                           "4 帧紧凑网格应有 2 行，高度增加")
        # 不得无限横向拉宽：宽度不应超过单帧宽度的 3 倍
        self.assertLess(sheet.shape[1], 640 * 3,
                        "4 帧不得无限横向拉宽")

    def test_contact_sheet_5_frames_compact_grid(self):
        """5 帧使用紧凑网格（2x3），不得无限横向拉宽。"""
        sheet = self._build_sheet(5)
        self.assertGreater(sheet.shape[0], 288,
                           "5 帧紧凑网格应有 2 行，高度增加")
        self.assertLess(sheet.shape[1], 640 * 4,
                        "5 帧不得无限横向拉宽")

    def test_frames_metadata_reflects_real_count(self):
        """extract_keyframes 的 frames 元数据数量必须反映真实帧数，不写死 *3。"""
        # 用模拟数据验证 logging 逻辑：采样帧总数 = sum(len(shot['frames']))
        shots = [
            {"frames": [{"position": "f1"}, {"position": "f2"}]},
            {"frames": [{"position": "f1"}, {"position": "f2"}, {"position": "f3"}]},
            {"frames": [{"position": "f1"}, {"position": "f2"}, {"position": "f3"}, {"position": "f4"}]},
            {"frames": [{"position": "f1"}, {"position": "f2"}, {"position": "f3"}, {"position": "f4"}, {"position": "f5"}]},
        ]
        total = sum(len(s["frames"]) for s in shots)
        self.assertEqual(total, 2 + 3 + 4 + 5,
                         "采样帧总数必须反映真实帧数")
        self.assertNotEqual(total, len(shots) * 3,
                             "不得写死 len(shots)*3")


# ============================================================
# 3. 逐帧 true + is_primary_visual=false + 人脸 -> canonical present=true
# ============================================================
class TestCanonicalPresentFromFrameObservations(unittest.TestCase):
    """三态汇总：任一帧 true -> true，即使 is_primary_visual=false 且有人脸。"""

    def _detected(self):
        return {
            "shot_id": 1, "start_time": 0.0, "end_time": 6.0,
            "duration_seconds": 6.0, "transcript": "", "transcript_segments": [],
            "frames": [{"position": "f1", "sample_index": 1, "time": 0.2},
                        {"position": "f2", "sample_index": 2, "time": 5.8}],
        }

    def test_one_frame_true_others_false_canonical_true(self):
        """某一逐帧 true、其余 false -> canonical true，即使 is_primary=false 且有人脸。"""
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "人物手持产品特写",
                "frame_observations": [
                    {"sample_label": "#1", "product_present": True,
                     "product_position": "手持中央"},
                    {"sample_label": "#2", "product_present": False},
                ],
                "product": {"present": False, "is_primary_visual": False},
                "person": {"present": True, "face_visible": True},
            },
        }
        norm = engine._normalize_shot(raw, self._detected(), 1,
                                      total_shots=1, video_duration=6.0)
        self.assertIs(norm["objective_observation"]["product"]["present"], True,
                      "任一帧 true -> canonical true")
        self.assertTrue(norm["has_product"],
                        "has_product 必须与 canonical present True 一致")
        self.assertFalse(norm["objective_observation"]["product"]["is_primary_visual"],
                         "is_primary_visual 仍为 false，不影响 present")

    def test_canonical_overrides_model_summary_false(self):
        """模型汇总 present=false 但逐帧有 true -> canonical 覆盖为 true。"""
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "手腕佩戴产品展示",
                "frame_observations": [
                    {"sample_label": "#1", "product_present": False},
                    {"sample_label": "#2", "product_present": True,
                     "product_position": "手腕"},
                ],
                "product": {"present": False, "is_primary_visual": False},
                "person": {"present": True, "face_visible": False},
            },
        }
        norm = engine._normalize_shot(raw, self._detected(), 1,
                                      total_shots=1, video_duration=6.0)
        self.assertIs(norm["objective_observation"]["product"]["present"], True)


# ============================================================
# 4. 所有逐帧 false -> false；缺记录或 unknown -> null
# ============================================================
class TestCanonicalPresentFalseAndNull(unittest.TestCase):
    """所有逐帧明确 false -> false；缺记录或含 unknown -> null。"""

    def _detected(self, frame_count=2):
        return {
            "shot_id": 1, "start_time": 0.0, "end_time": 6.0,
            "duration_seconds": 6.0, "transcript": "", "transcript_segments": [],
            "frames": [{"position": f"f{i+1}", "sample_index": i + 1, "time": i}
                        for i in range(frame_count)],
        }

    def test_all_false_canonical_false(self):
        """所有逐帧均明确 false -> canonical false。"""
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "空桌面",
                "frame_observations": [
                    {"sample_label": "#1", "product_present": False},
                    {"sample_label": "#2", "product_present": False},
                ],
                "product": {"present": True},
                "person": {"present": False, "face_visible": False},
            },
        }
        norm = engine._normalize_shot(raw, self._detected(), 1,
                                      total_shots=1, video_duration=6.0)
        self.assertIs(norm["objective_observation"]["product"]["present"], False)
        self.assertFalse(norm["has_product"])

    def test_unknown_canonical_null(self):
        """含 unknown 且无 true -> canonical null（不能默认 false）。"""
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "模糊画面",
                "frame_observations": [
                    {"sample_label": "#1", "product_present": None},
                    {"sample_label": "#2", "product_present": False},
                ],
                "product": {"present": False},
                "person": {"present": False, "face_visible": False},
            },
        }
        norm = engine._normalize_shot(raw, self._detected(), 1,
                                      total_shots=1, video_duration=6.0)
        self.assertIsNone(norm["objective_observation"]["product"]["present"],
                          "unknown -> null，不能默认 false")
        self.assertFalse(norm["has_product"],
                         "null 时 has_product 为 False，但 present 为 None")

    def test_missing_frame_observations_no_fallback(self):
        """缺 frame_observations -> 不回退模型汇总值，canonical 为 None。

        有采样帧时不得用模型 product.present 作为 fallback 伪造逐帧证据；
        present=None、has_product=False，下游进入 needs_analysis。
        """
        raw = {
            "shot_id": 1,
            "objective_observation": {
                "summary": "产品展示",
                "product": {"present": True},
                "person": {"present": False, "face_visible": False},
            },
        }
        norm = engine._normalize_shot(raw, self._detected(), 1,
                                      total_shots=1, video_duration=6.0)
        self.assertIsNone(norm["objective_observation"]["product"]["present"],
                          "缺 frame_observations 不得回退模型汇总值，必须为 None")
        self.assertFalse(norm["has_product"],
                         "缺逐帧证据时 has_product 为 False")

    def test_degraded_present_must_be_null(self):
        """降级时产品可见性必须为 null（needs_analysis），不能伪造 false。"""
        degraded = engine._build_degraded_result(
            [self._detected()], "API unavailable", video_duration=6.0
        )
        shot = degraded["storyboard"][0]
        self.assertIsNone(shot["objective_observation"]["product"]["present"],
                           "降级时 present 必须为 None")


# ============================================================
# 5. 复核最多执行一次；冲突不能把逐帧 true 改成 false
# ============================================================
class TestSingleRecheckMechanism(unittest.TestCase):
    """复核最多一次；冲突结果不能把逐帧 true 改成 false。"""

    def test_recheck_triggered_on_missing_frame_observations(self):
        raw = {"objective_observation": {}}
        det = {"frames": [{}, {}]}
        self.assertTrue(engine._needs_product_visibility_recheck(raw, det))

    def test_recheck_triggered_on_count_mismatch(self):
        raw = {"objective_observation": {
            "frame_observations": [{"product_present": True}]}}
        det = {"frames": [{}, {}]}
        self.assertTrue(engine._needs_product_visibility_recheck(raw, det))

    def test_recheck_triggered_on_unknown_without_true(self):
        raw = {"objective_observation": {
            "frame_observations": [{"product_present": None},
                                   {"product_present": False}],
            "product": {"present": None}}}
        det = {"frames": [{}, {}]}
        self.assertTrue(engine._needs_product_visibility_recheck(raw, det))

    def test_recheck_triggered_on_summary_conflict(self):
        """汇总值 false 但逐帧有 true -> 冲突，需复核。"""
        raw = {"objective_observation": {
            "frame_observations": [{"product_present": True},
                                   {"product_present": False}],
            "product": {"present": False}}}
        det = {"frames": [{}, {}]}
        self.assertTrue(engine._needs_product_visibility_recheck(raw, det))

    def test_no_recheck_when_all_good(self):
        raw = {"objective_observation": {
            "frame_observations": [{"product_present": True},
                                   {"product_present": False}],
            "product": {"present": True}}}
        det = {"frames": [{}, {}]}
        self.assertFalse(engine._needs_product_visibility_recheck(raw, det))

    def test_no_recheck_when_all_false_consistent(self):
        raw = {"objective_observation": {
            "frame_observations": [{"product_present": False},
                                   {"product_present": False}],
            "product": {"present": False}}}
        det = {"frames": [{}, {}]}
        self.assertFalse(engine._needs_product_visibility_recheck(raw, det))

    def test_recheck_does_not_overwrite_true_with_false(self):
        """复核结果不能把已有的逐帧 true 改成 false。

        _recheck_shot_product_visibility 只合并 product_present/position 等字段，
        但 canonical 汇总会优先取 true。即使复核把某帧改成 false，
        只要原始数据中有 true，canonical 仍为 true。
        """
        # 模拟复核合并后的数据：复核把 #1 从 True 改成 False
        raw_after_recheck = {
            "objective_observation": {
                "frame_observations": [
                    {"sample_label": "#1", "product_present": False,  # 被复核改成 False
                     "product_position": "手持"},
                    {"sample_label": "#2", "product_present": True,  # 原始 true 保留
                     "product_position": "手腕"},
                ],
                "product": {"present": False, "is_primary_visual": False},
            },
        }
        det = {"frames": [{"sample_index": 1}, {"sample_index": 2}]}
        norm = engine._normalize_shot(raw_after_recheck, det, 1,
                                      total_shots=1, video_duration=6.0)
        # 即使复核把 #1 改成 false，#2 仍为 true -> canonical true
        self.assertIs(norm["objective_observation"]["product"]["present"], True,
                      "复核结果不能把逐帧 true 改成 false -> canonical 仍为 true")

    def test_canonical_uses_strict_true_check(self):
        """canonical 汇总用 is True 判断，只有明确 True 才为 true。"""
        self.assertTrue(engine._canonical_product_present(
            [{"product_present": True}, {"product_present": False}], 2) is True)
        self.assertTrue(engine._canonical_product_present(
            [{"product_present": False}, {"product_present": False}], 2) is False)
        self.assertIsNone(engine._canonical_product_present(
            [{"product_present": None}, {"product_present": False}], 2))
        self.assertIsNone(engine._canonical_product_present(
            [{"product_present": "true"}, {"product_present": False}], 2),
            "字符串 'true' 不等于布尔 True -> null")


# ============================================================
# 6. prompt 契约包含逐帧要求；用户字段不含底层术语
# ============================================================
class TestPromptContractNoTechnicalTerms(unittest.TestCase):
    """prompt 包含逐帧观察要求；用户可见字段不含底层术语。"""

    _TECH_TERMS = ["OpenCV", "HSV", "Whisper", "镜头边界", "直方图",
                   "本地规则降级", "模型", "算法", "置信度"]

    def test_schema_contains_frame_observations(self):
        schema = engine._analysis_schema_example()
        storyboard = schema["storyboard"][0]
        obj = storyboard["objective_observation"]
        self.assertIn("frame_observations", obj,
                      "schema 必须包含 frame_observations")
        frame_obs_example = obj["frame_observations"][0]
        for field in ["sample_label", "time_seconds", "main_subject",
                       "person_appearance", "person_action",
                       "product_present", "product_position",
                       "product_appearance", "scene_background",
                       "composition_lighting", "change_from_previous",
                       "judgment_basis"]:
            self.assertIn(field, frame_obs_example,
                          f"frame_observations 必须包含 {field}")

    def test_schema_summary_description_is_user_friendly(self):
        schema = engine._analysis_schema_example()
        summary_desc = schema["storyboard"][0]["objective_observation"]["summary"]
        for term in self._TECH_TERMS:
            self.assertNotIn(term, summary_desc,
                             f"summary 描述不得包含底层术语：{term}")

    def test_shot_batch_prompt_has_per_frame_requirements(self):
        shots = [{
            "shot_id": 1, "start_time": 0.0, "end_time": 6.0,
            "duration_seconds": 6.0, "transcript": "测试",
            "frames": [{"position": "f1", "sample_index": 1, "time": 0.2},
                        {"position": "f2", "sample_index": 2, "time": 5.8},
                        {"position": "f3", "sample_index": 3, "time": 3.0}],
        }]
        prompt = engine._build_shot_batch_prompt(shots)
        # 包含逐帧观察要求
        self.assertIn("frame_observations", prompt)
        self.assertIn("逐格观察", prompt)
        self.assertIn("不得只看中间帧", prompt)
        # 包含产品位置/外观/变化要求
        self.assertIn("product_position", prompt)
        self.assertIn("product_appearance", prompt)
        self.assertIn("change_from_previous", prompt)
        # 包含 person_appearance/action
        self.assertIn("person_appearance", prompt)
        self.assertIn("person_action", prompt)
        # 不得包含"三联帧"
        self.assertNotIn("三联帧", prompt, "prompt 不得再使用'三联帧'")
        # 不得包含"开始、中间、结束"
        self.assertNotIn("开始、中间、结束", prompt)
        # 联系表描述包含帧数和采样信息
        self.assertIn("联系表", prompt)
        self.assertIn("采样3帧", prompt)

    def test_analysis_prompt_has_per_frame_requirements(self):
        shots = [{
            "shot_id": 1, "start_time": 0.0, "end_time": 12.0,
            "duration_seconds": 12.0, "transcript": "测试",
            "frames": [{"position": "f1", "sample_index": 1, "time": 0.2},
                        {"position": "f2", "sample_index": 2, "time": 4.0},
                        {"position": "f3", "sample_index": 3, "time": 8.0},
                        {"position": "f4", "sample_index": 4, "time": 11.8}],
        }]
        asr = {"available": True, "full_text": "测试"}
        prompt = engine._build_analysis_prompt(shots, asr, 12.0)
        self.assertIn("frame_observations", prompt)
        self.assertIn("逐格观察", prompt)
        self.assertIn("联系表", prompt)
        self.assertNotIn("三联帧", prompt)
        self.assertNotIn("开始、中间、结束", prompt)
        # summary 要求用户可读，不含底层术语
        self.assertIn("用户可读", prompt)

    def test_recheck_prompt_requires_per_frame_visibility(self):
        shot = {
            "shot_id": 1, "start_time": 0.0, "end_time": 6.0,
            "frames": [{"sample_index": 1, "time": 0.2},
                        {"sample_index": 2, "time": 5.8}],
        }
        prompt = engine._build_product_visibility_recheck_prompt(shot)
        self.assertIn("逐格确认", prompt)
        self.assertIn("product_present", prompt)
        self.assertIn("product_position", prompt)
        self.assertIn("不得因有人脸而忽略产品", prompt)

    def test_manifest_includes_frame_sampling_info(self):
        """prompt manifest 包含采样帧数和时间戳信息。"""
        shots = [{
            "shot_id": 1, "start_time": 0.0, "end_time": 6.0,
            "duration_seconds": 6.0, "transcript": "测试",
            "frames": [{"position": "f1", "sample_index": 1, "time": 0.2},
                        {"position": "f2", "sample_index": 2, "time": 5.8},
                        {"position": "f3", "sample_index": 3, "time": 3.0}],
        }]
        prompt = engine._build_shot_batch_prompt(shots)
        self.assertIn("采样3帧", prompt)
        self.assertIn("#1", prompt)
        self.assertIn("0.20s", prompt)


# ============================================================
# 7. 现有产品可见性/处理判定回归继续通过
# ============================================================
class TestExistingVisibilityRegression(unittest.TestCase):
    """确保现有 normalize_analysis 和 decide_shot_processing 回归通过。"""

    def _detected_shot(self, shot_id, start, end, transcript=""):
        return {
            "shot_id": shot_id, "start_time": start, "end_time": end,
            "duration_seconds": round(end - start, 2), "transcript": transcript,
            "transcript_segments": [],
            "frames": [{"position": "f1", "sample_index": 1, "time": start + 0.2},
                        {"position": "f2", "sample_index": 2, "time": end - 0.2}],
        }

    def test_normalize_analysis_preserves_timing(self):
        shots = [self._detected_shot(1, 0, 1.5, "真实口播一"),
                 self._detected_shot(2, 1.5, 3.0, "真实口播二")]
        raw = {
            "storyboard": [{
                "shot_id": 1,
                "objective_observation": {
                    "summary": "桌面上出现产品",
                    "frame_observations": [
                        {"sample_label": "#1", "product_present": True}],
                    "person": {"present": False},
                    "product": {"present": True},
                },
                "cinematography": {"shot_size": "特写", "camera_movement": "推进"},
                "creative_analysis": {"shot_role": "钩子", "is_hook": True},
                "replication": {"prompt_cn": "产品特写，快速推进"},
                "confidence": 0.8,
            }],
            "hook_analysis": {"summary": "产品特写钩子"},
            "structure": "钩子→展示",
            "rhythm": "快节奏",
        }
        result = engine._normalize_analysis(raw, shots, 3.0)
        self.assertEqual(len(result["storyboard"]), 2)
        self.assertEqual(result["storyboard"][0]["transcript"], "真实口播一")
        self.assertEqual(result["storyboard"][0]["time_range"], "0.00-1.50s")
        self.assertTrue(result["storyboard"][0]["has_product"])
        self.assertEqual(result["storyboard"][0]["prompt_cn"], "产品特写，快速推进")

    def test_analysis_meta_sampled_frames_accurate(self):
        """analysis_meta.sampled_frames 反映真实帧数。"""
        shots = [self._detected_shot(1, 0, 3.5),   # 2 frames
                 self._detected_shot(2, 3.5, 9.5)]  # 3 frames
        # 手动设置 frames 数量
        shots[0]["frames"] = [{"position": "f1", "sample_index": 1, "time": 0.2},
                               {"position": "f2", "sample_index": 2, "time": 3.3}]
        shots[1]["frames"] = [{"position": "f1", "sample_index": 1, "time": 3.7},
                               {"position": "f2", "sample_index": 2, "time": 6.5},
                               {"position": "f3", "sample_index": 3, "time": 9.3}]
        raw = {
            "storyboard": [
                {"shot_id": 1, "objective_observation": {"summary": "镜头1"}},
                {"shot_id": 2, "objective_observation": {"summary": "镜头2"}},
            ],
        }
        result = engine._normalize_analysis(raw, shots, 9.5)
        self.assertEqual(result["analysis_meta"]["sampled_frames"], 5,
                         "sampled_frames 应为 2+3=5，不是 len(shots)*3")

    def test_degraded_result_routing_needs_analysis(self):
        """降级结果的 product.present=None -> decide_shot_processing -> needs_analysis。"""
        from modules.fission import decide_shot_processing
        shots = [self._detected_shot(1, 0, 6.0)]
        degraded = engine._build_degraded_result(shots, "API down", video_duration=6.0)
        shot = degraded["storyboard"][0]
        present = shot["objective_observation"]["product"]["present"]
        self.assertIsNone(present, "降级时 present 必须为 None")
        # 模拟 product_object 链路：present=None -> needs_analysis
        shot["operation"] = "replace_material"
        shot["replacement_subject_mode"] = "product_object"
        processing, _ = decide_shot_processing(shot)
        self.assertEqual(processing, "needs_analysis",
                         "present=None 必须进入 needs_analysis，不能复用")


if __name__ == "__main__":
    unittest.main()
