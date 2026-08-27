#!/usr/bin/env python3
"""
离线测试：验证 render_single_shot 在 needs_confirmation=true + product.present=true 时
在任何裁片/生成前返回 blocked，不裁原片、不生成。

测试要点：
- needs_confirmation=true + present=true → processing=needs_confirmation, status=blocked, segment_path=""
- 使用不存在的 source 也应提前返回 blocked（证明没裁片）
- force/regenerate 不得绕过（strict_no_fallback=True 和 False 都不得绕过）
- generate_fn / generate_multimodal_fn 不应被调用
"""
import sys, os, unittest, tempfile, shutil
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add project root to path
PROJECT = Path(__file__).parent.resolve()
sys.path.insert(0, str(PROJECT))

from modules.fission_renderer import render_single_shot


class TestRenderSingleShotNeedsConfirmation(unittest.TestCase):
    """needs_confirmation 必须在任何裁片/生成前返回 blocked。"""

    def setUp(self):
        self.tmpdir = os.path.join(os.path.dirname(__file__), "temp", "test_nc_out")
        os.makedirs(self.tmpdir, exist_ok=True)
        self.fake_source = os.path.join(self.tmpdir, "nonexistent_source.mp4")
        self.output_dir = os.path.join(self.tmpdir, "output")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_shot(self, needs_confirmation=True, present=True, shot_id=3):
        """构造 needs_confirmation=true + product.present=true 的镜头。"""
        return {
            "shot_id": shot_id,
            "operation": "replace_material",
            "needs_confirmation": needs_confirmation,
            "start_time": 0.0,
            "end_time": 5.0,
            "duration_seconds": 5.0,
            "objective_observation": {
                "product": {"present": present}
            },
            "required_reference_states": ["raw"],
            "reference_assets": [],
            "audio_policy": "keep_original",
        }

    def _make_plan(self):
        return {
            "plan_id": "test_plan_001",
            "strategy": "replace",
            "model": "picospark_video",
            "variants": [{"variant_id": 1, "timeline": []}],
            "material_profile": {},
        }

    def test_needs_confirmation_present_true_returns_blocked(self):
        """needs_confirmation=true + present=true → blocked, no crop/generate."""
        shot = self._make_shot(needs_confirmation=True, present=True)
        plan = self._make_plan()

        # generate_fn 和 generate_multimodal_fn 不应被调用
        gen_fn = MagicMock(return_value={"status": "ok", "video_path": "/fake.mp4"})
        mm_fn = MagicMock(return_value={"status": "ok", "video_path": "/fake.mp4"})

        result = render_single_shot(
            shot, plan, self.fake_source, self.output_dir,
            generate_fn=gen_fn,
            generate_multimodal_fn=mm_fn,
            strict_no_fallback=True,
        )

        self.assertEqual(result["processing"], "needs_confirmation",
                         f"processing should be needs_confirmation, got {result.get('processing')}")
        self.assertEqual(result["status"], "blocked",
                         f"status should be blocked, got {result.get('status')}")
        self.assertEqual(result["segment_path"], "",
                         "segment_path should be empty (no crop/generate)")
        self.assertFalse(result.get("fallback", False), "should not be fallback")

        # generate_fn 和 generate_multimodal_fn 不应被调用
        gen_fn.assert_not_called()
        mm_fn.assert_not_called()

    def test_needs_confirmation_nonexistent_source_returns_blocked(self):
        """使用不存在的 source 也应提前返回 blocked（证明没裁片）。"""
        shot = self._make_shot(needs_confirmation=True, present=True)
        plan = self._make_plan()

        result = render_single_shot(
            shot, plan, self.fake_source, self.output_dir,
            generate_fn=None,
            generate_multimodal_fn=None,
            strict_no_fallback=True,
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["processing"], "needs_confirmation")
        self.assertEqual(result["segment_path"], "")
        # 确认没有生成 segment 文件
        seg_files = list(Path(self.output_dir).glob("segment_*.mp4"))
        self.assertEqual(len(seg_files), 0, "no segment file should be created")

    def test_needs_confirmation_strict_false_also_blocked(self):
        """strict_no_fallback=False 时 needs_confirmation 仍应返回 blocked。"""
        shot = self._make_shot(needs_confirmation=True, present=True)
        plan = self._make_plan()

        result = render_single_shot(
            shot, plan, self.fake_source, self.output_dir,
            generate_fn=None,
            generate_multimodal_fn=None,
            strict_no_fallback=False,
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["processing"], "needs_confirmation")
        self.assertEqual(result["segment_path"], "")

    def test_needs_confirmation_with_generate_fn_not_called(self):
        """即使提供了 generate_fn，needs_confirmation 也不应调用它。"""
        shot = self._make_shot(needs_confirmation=True, present=True)
        plan = self._make_plan()

        gen_fn = MagicMock(return_value={"status": "ok", "video_path": "/fake.mp4"})

        result = render_single_shot(
            shot, plan, self.fake_source, self.output_dir,
            generate_fn=gen_fn,
            generate_multimodal_fn=None,
            strict_no_fallback=True,
        )

        self.assertEqual(result["status"], "blocked")
        gen_fn.assert_not_called()

    def test_no_needs_confirmation_proceeds_to_canonical(self):
        """needs_confirmation=false 时不提前返回，继续走 canonical 判定。"""
        shot = self._make_shot(needs_confirmation=False, present=False)
        plan = self._make_plan()

        # present=false → reuse_original → 会尝试裁原片
        # 但 source 不存在，所以应该返回 failed（而非 blocked needs_confirmation）
        result = render_single_shot(
            shot, plan, self.fake_source, self.output_dir,
            generate_fn=None,
            generate_multimodal_fn=None,
            strict_no_fallback=True,
        )

        # present=false → reuse_original → source 不存在 → failed
        self.assertNotEqual(result["processing"], "needs_confirmation",
                           "should not be needs_confirmation when needs_confirmation=false")
        self.assertEqual(result["processing"], "reuse_original")
        self.assertEqual(result["status"], "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
