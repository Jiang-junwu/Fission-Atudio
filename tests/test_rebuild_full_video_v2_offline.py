import copy
import os
import unittest

from modules.engine import _normalize_visual_blueprint, _visual_blueprint_missing_sections
from modules.providers import _compute_submit_duration
from modules.rebuild import compose_full_video_prompt
from server import app, _compute_rebuild_plan_hash, _validate_final_canonical_plan


def _shot(shot_id="1", start=0.0, end=4.2):
    return {
        "shot_id": shot_id,
        "start": start,
        "end": end,
        "new_scene_description": "室内自然光场景，主体位于画面中央",
        "subject_action": "主体从静止开始，缓慢抬起产品并停留",
        "product_state": "单个产品，外观严格与上传参考图一致",
        "shot_size": "近景",
        "composition": "居中构图，产品占画面约三分之一",
        "camera_movement": "稳定缓慢推近",
        "transition": "cut",
        "visual_change": "从环境建立过渡到产品细节",
        "video_prompt": "9:16竖屏，自然光下主体缓慢展示产品，镜头稳定推近",
        "selected_product_asset_id": "private-product-path",
    }


def _plan():
    shots = [_shot()]
    return {
        "strategy": "rebuild",
        "rebuild_pipeline": "full_video_v2",
        "product_image_paths": ["private-product-path"],
        "shot_plans": shots,
        "rewritten_script": {"title": "通用产品", "hook": "", "body": "", "cta": ""},
        "full_video_prompt": compose_full_video_prompt(shots, "通用产品"),
        "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
    }


class RebuildFullVideoV2Tests(unittest.TestCase):
    def test_provider_duration_uses_supported_buckets(self):
        original = os.environ.pop("PICOSPARK_VIDEO_SUPPORTED_DURATIONS", None)
        try:
            self.assertEqual(_compute_submit_duration(0.8), 5)
            self.assertEqual(_compute_submit_duration(5.1), 10)
            self.assertEqual(_compute_submit_duration(10.1), 15)
            self.assertEqual(_compute_submit_duration(30), 15)
        finally:
            if original is not None:
                os.environ["PICOSPARK_VIDEO_SUPPORTED_DURATIONS"] = original

    def test_full_video_prompt_contains_timecoded_shots_without_image_stage(self):
        prompt = compose_full_video_prompt([_shot("1", 0, 4.17), _shot("2", 4.17, 8.67)])
        self.assertIn("0.00s-4.17s", prompt)
        self.assertIn("4.17s-8.67s", prompt)
        self.assertIn("执行提示词", prompt)
        self.assertNotIn("image_prompt", prompt)

    def test_full_video_plan_validation_does_not_require_image_prompt_or_narration(self):
        ok, error = _validate_final_canonical_plan(_plan())
        self.assertTrue(ok, error)

    def test_full_video_confirmation_hash_changes_when_prompt_changes(self):
        plan = _plan()
        first = _compute_rebuild_plan_hash(plan)
        changed = copy.deepcopy(plan)
        changed["full_video_prompt"] += "\n新的全片约束"
        self.assertNotEqual(_compute_rebuild_plan_hash(changed), first)

    def test_visual_blueprint_is_stable_and_reports_missing_detail(self):
        normalized = _normalize_visual_blueprint({"scene": {"environment": "户外建筑空间"}})
        self.assertEqual(normalized["scene"]["environment"], "户外建筑空间")
        self.assertIn("motion_timeline", normalized)
        self.assertIn("motion_timeline", _visual_blueprint_missing_sections(normalized))

    def test_full_video_routes_are_registered(self):
        paths = app.openapi().get("paths", {})
        self.assertIn("/api/canvas/projects/{project_id}/rebuild/{plan_id}/full-video", paths)
        self.assertIn("/api/canvas/projects/{project_id}/rebuild-full-jobs/{job_id}", paths)


if __name__ == "__main__":
    unittest.main()
