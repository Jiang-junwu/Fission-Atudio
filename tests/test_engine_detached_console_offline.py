import builtins
import unittest
from unittest import mock

from modules import engine


class DetachedConsoleAnalysisTests(unittest.TestCase):
    def test_safe_print_does_not_abort_when_console_is_detached(self):
        with mock.patch.object(
            builtins,
            "print",
            side_effect=OSError(22, "Invalid argument"),
        ):
            engine._safe_print("diagnostic", flush=True)

    def test_analysis_continues_when_diagnostic_output_fails(self):
        shots = [{
            "shot_id": 1,
            "start_time": 0.0,
            "end_time": 1.0,
            "duration_seconds": 1.0,
            "frames": [],
            "transcript": "",
        }]
        normalized = {"warnings": [], "analysis_meta": {}}
        with mock.patch.object(
            builtins,
            "print",
            side_effect=OSError(22, "Invalid argument"),
        ), mock.patch.object(
            engine,
            "_analyze_shot_batch_resilient",
            return_value=([{"shot_id": 1}], []),
        ), mock.patch.object(
            engine,
            "_analyze_global",
            return_value=({}, []),
        ), mock.patch.object(
            engine,
            "_normalize_analysis",
            return_value=normalized,
        ):
            result = engine.analyze_with_gemini(shots, {"available": False}, 1.0)

        self.assertIs(result, normalized)
        self.assertEqual(result["analysis_meta"]["analyzed_shots"], 1)

    def test_degraded_result_exposes_safe_real_reason(self):
        shots = [{
            "shot_id": 1,
            "start_time": 0.0,
            "end_time": 1.0,
            "duration_seconds": 1.0,
            "frames": [],
            "transcript": "",
        }]
        result = engine._build_degraded_result(shots, "HTTP 401", video_duration=1.0)

        self.assertEqual(result["storyboard"][0]["visual_error"], "画面反推失败：HTTP 401")
        self.assertEqual(result["warnings"], ["画面反推失败：HTTP 401"])


if __name__ == "__main__":
    unittest.main()
