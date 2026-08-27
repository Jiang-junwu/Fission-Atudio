#!/usr/bin/env python3
"""
运行级测试：验证 render_plan 在存在 blocked 镜头（needs_analysis/needs_confirmation）时
不调用 _concat_segments，不生成成片，不标成功。

测试要点：
- mock/最小 plan，含 needs_confirmation 镜头
- assert _concat_segments 未被调用
- assert 无成片成功（overall status != "ok"，variant status != "ok"）
- strict_no_fallback=True 和 False 都应拒绝合成
"""
import sys, os, unittest, shutil
from pathlib import Path
from unittest.mock import patch, MagicMock

PROJECT = Path(__file__).parent.resolve()
sys.path.insert(0, str(PROJECT))

from modules.fission_renderer import render_plan


class TestRenderPlanBlockedShots(unittest.TestCase):
    """blocked 镜头（needs_analysis/needs_confirmation）时不得合成成片。"""

    def setUp(self):
        self.tmpdir = os.path.join(PROJECT, "temp", "test_plan_blocked")
        os.makedirs(self.tmpdir, exist_ok=True)
        self.source_path = os.path.join(self.tmpdir, "source.mp4")
        with open(self.source_path, "wb") as f:
            f.write(b"")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _probe_mock(self):
        return {"has_audio": False, "has_video": True, "duration": 5.0}

    def _make_plan_with_needs_confirmation(self):
        return {
            "plan_id": "test_blocked_001",
            "strategy": "replace",
            "model": "picospark_video",
            "source_video_path": self.source_path,
            "material_profile": {},
            "variants": [{
                "variant_id": 1,
                "style": "",
                "timeline": [
                    {
                        "shot_id": 1,
                        "operation": "replace_material",
                        "needs_confirmation": True,
                        "start_time": 0.0, "end_time": 5.0, "duration_seconds": 5.0,
                        "objective_observation": {"product": {"present": True}},
                        "required_reference_states": ["raw"],
                        "reference_assets": [],
                        "audio_policy": "keep_original",
                    },
                ],
            }],
        }

    def _make_plan_with_needs_analysis(self):
        return {
            "plan_id": "test_blocked_002",
            "strategy": "replace",
            "model": "picospark_video",
            "source_video_path": self.source_path,
            "material_profile": {},
            "variants": [{
                "variant_id": 1,
                "style": "",
                "timeline": [
                    {
                        "shot_id": 2,
                        "operation": "replace_material",
                        "needs_confirmation": False,
                        "start_time": 0.0, "end_time": 5.0, "duration_seconds": 5.0,
                        "objective_observation": {"product": {"present": None}},
                        "required_reference_states": [],
                        "reference_assets": [],
                        "audio_policy": "keep_original",
                    },
                ],
            }],
        }

    def test_needs_confirmation_blocks_concat_strict(self):
        """needs_confirmation 镜头在 strict 模式下不调用 concat，不标成功。"""
        plan = self._make_plan_with_needs_confirmation()
        with patch("modules.fission_renderer._concat_segments") as mock_concat, \
             patch("modules.fission_renderer.probe_media", return_value=self._probe_mock()):
            ret = render_plan(plan, generate_fn=MagicMock(), generate_multimodal_fn=None,
                              strict_no_fallback=True, output_root=self.tmpdir)
            mock_concat.assert_not_called()
            self.assertNotEqual(ret["status"], "ok", "overall status should not be ok")
            variant_results = ret["results"]
            self.assertEqual(len(variant_results), 1)
            vr = variant_results[0]
            self.assertNotEqual(vr["status"], "ok", "variant status should not be ok")
            self.assertEqual(vr["status"], "failed")
            self.assertIn("blocked", vr.get("message", "").lower())

    def test_needs_confirmation_blocks_concat_non_strict(self):
        """needs_confirmation 镜头在非 strict 模式下也不调用 concat，不标成功。"""
        plan = self._make_plan_with_needs_confirmation()
        with patch("modules.fission_renderer._concat_segments") as mock_concat, \
             patch("modules.fission_renderer.probe_media", return_value=self._probe_mock()):
            ret = render_plan(plan, generate_fn=MagicMock(), generate_multimodal_fn=None,
                              strict_no_fallback=False, output_root=self.tmpdir)
            mock_concat.assert_not_called()
            self.assertNotEqual(ret["status"], "ok", "overall status should not be ok (non-strict)")
            variant_results = ret["results"]
            self.assertEqual(len(variant_results), 1)
            vr = variant_results[0]
            self.assertNotEqual(vr["status"], "ok", "variant status should not be ok (non-strict)")
            self.assertEqual(vr["status"], "failed")

    def test_needs_analysis_blocks_concat_non_strict(self):
        """needs_analysis 镜头在非 strict 模式下也不调用 concat，不标成功。"""
        plan = self._make_plan_with_needs_analysis()
        with patch("modules.fission_renderer._concat_segments") as mock_concat, \
             patch("modules.fission_renderer.probe_media", return_value=self._probe_mock()):
            ret = render_plan(plan, generate_fn=MagicMock(), generate_multimodal_fn=None,
                              strict_no_fallback=False, output_root=self.tmpdir)
            mock_concat.assert_not_called()
            self.assertNotEqual(ret["status"], "ok", "overall status should not be ok (non-strict)")
            variant_results = ret["results"]
            self.assertEqual(len(variant_results), 1)
            vr = variant_results[0]
            self.assertNotEqual(vr["status"], "ok", "variant status should not be ok (non-strict)")

    def test_no_blocked_shots_proceeds_to_concat(self):
        """没有 blocked 镜头时正常走 concat（对照组）。"""
        plan = {
            "plan_id": "test_ok_001",
            "strategy": "replace",
            "model": "picospark_video",
            "source_video_path": self.source_path,
            "material_profile": {},
            "variants": [{
                "variant_id": 1,
                "style": "",
                "timeline": [
                    {
                        "shot_id": 1,
                        "operation": "keep",
                        "needs_confirmation": False,
                        "start_time": 0.0, "end_time": 5.0, "duration_seconds": 5.0,
                        "objective_observation": {"product": {"present": False}},
                        "required_reference_states": [],
                        "reference_assets": [],
                        "audio_policy": "keep_original",
                    },
                ],
            }],
        }
        with patch("modules.fission_renderer._concat_segments") as mock_concat, \
             patch("modules.fission_renderer._normalise_segment") as mock_norm, \
             patch("modules.fission_renderer.validate_segment", return_value=(True, {})), \
             patch("modules.fission_renderer.score_output", return_value={"quality_score": 80}), \
             patch("modules.fission_renderer.probe_media", return_value=self._probe_mock()):
            mock_norm.return_value = None
            ret = render_plan(plan, generate_fn=MagicMock(), generate_multimodal_fn=None,
                              strict_no_fallback=True, output_root=self.tmpdir)
            mock_concat.assert_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
