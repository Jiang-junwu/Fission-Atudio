"""拆解引擎离线测试：不读取视频，不调用 Whisper 或外部 API。"""

import sys
import types
import unittest


try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None)

from modules import engine


def detected_shot(shot_id, start, end, transcript=""):
    return {
        "shot_id": shot_id,
        "start_time": start,
        "end_time": end,
        "duration_seconds": round(end - start, 2),
        "transcript": transcript,
        "transcript_segments": [],
        "frames": [
            {"position": "start", "time": start},
            {"position": "middle", "time": (start + end) / 2},
            {"position": "end", "time": end},
        ],
    }


REQUIRED_HOOK_FIELDS = [
    "hook_types", "appear_time", "visual_evidence", "copy_evidence",
    "attraction_mechanism", "replicable_formula", "strength_score",
]

FORBIDDEN_FINAL_TOKENS = ["无法判断", "AI 视觉分析不可用", "AI 综合分析不可用"]


def _no_forbidden_in_shot(shot):
    for token in FORBIDDEN_FINAL_TOKENS:
        for field in ("shot_type", "camera_movement", "emotion", "shot_role", "description"):
            if token in str(shot.get(field, "")):
                return False
    return True


class EngineOfflineTests(unittest.TestCase):
    def test_dynamic_shot_limit(self):
        self.assertEqual(engine._dynamic_max_shots(15), 20)
        self.assertEqual(engine._dynamic_max_shots(45), 30)
        self.assertEqual(engine._dynamic_max_shots(90), 50)

    def test_json_parser_accepts_markdown_fence(self):
        parsed = engine._parse_json_content('```json\n{"storyboard": []}\n```')
        self.assertEqual(parsed, {"storyboard": []})

    def test_transcript_is_aligned_by_time_overlap(self):
        shots = [detected_shot(1, 0, 2), detected_shot(2, 2, 4)]
        segments = [
            {"start": 0.2, "end": 1.8, "text": "第一句"},
            {"start": 2.1, "end": 3.5, "text": "第二句"},
        ]
        aligned = engine.align_transcript_to_shots(shots, segments)
        self.assertEqual(aligned[0]["transcript"], "第一句")
        self.assertEqual(aligned[1]["transcript"], "第二句")

    def test_normalization_preserves_detected_timing_and_transcript(self):
        shots = [
            detected_shot(1, 0, 1.5, "真实口播一"),
            detected_shot(2, 1.5, 3.0, "真实口播二"),
        ]
        raw = {
            "storyboard": [
                {
                    "shot_id": 1,
                    "objective_observation": {
                        "summary": "桌面上出现产品",
                        "frame_observations": [
                            {"sample_label": "#1", "product_present": True}],
                        "person": {"present": False},
                        "product": {"present": True},
                    },
                    "cinematography": {
                        "shot_size": "特写",
                        "camera_movement": "推进",
                    },
                    "audio_and_copy": {"transcript": "模型改写的错误口播"},
                    "creative_analysis": {
                        "shot_role": "钩子",
                        "emotion": "紧迫",
                        "is_hook": True,
                    },
                    "replication": {"prompt_cn": "产品特写，快速推进"},
                    "confidence": 0.8,
                }
            ],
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
        self.assertTrue(result["warnings"])

    # ---- 验收2：Gemini 字段缺失 -> 本地规则推测补齐，禁止"无法判断" ----
    def test_missing_fields_are_inferred_not_unavailable(self):
        shots = [
            detected_shot(1, 0, 1.0, "前3秒强力开场"),
            detected_shot(2, 1.0, 3.5, "看看这款"),
        ]
        # Gemini 只给了第1镜的部分字段；第2镜完全缺失，且第1镜的 shot_type 返回"无法判断"
        raw = {
            "storyboard": [
                {
                    "shot_id": 1,
                    "cinematography": {"shot_size": "无法判断"},
                    "creative_analysis": {"is_hook": True, "shot_role": "钩子"},
                }
            ],
            "hook_analysis": {"summary": "首镜钩子"},
        }
        result = engine._normalize_analysis(raw, shots, 3.5)
        s1, s2 = result["storyboard"]
        # 第1镜 shot_type 缺失被推测补齐，不再为"无法判断"
        self.assertNotEqual(s1["shot_type"], "无法判断")
        self.assertIn("shot_type", s1["inferred_fields"])
        # 第2镜完全缺失：所有导演字段被推测，且不为"无法判断/不可用/分析失败"
        self.assertTrue(_no_forbidden_in_shot(s2))
        self.assertNotEqual(s2["shot_type"], "无法判断")
        self.assertNotEqual(s2["camera_movement"], "无法判断")
        self.assertNotEqual(s2["shot_role"], "无法判断")
        self.assertTrue(s2["inferred_fields"])
        self.assertGreater(s2["confidence"], 0.0)
        # analysis_meta 记录真实 provider 与推测计数，不伪装
        self.assertEqual(result["analysis_meta"]["provider"], "gemini")
        self.assertGreater(result["analysis_meta"]["inferred_field_count"], 0)

    # ---- 验收3：Gemini 全局失败 -> 确定性本地规则降级，结果非空且完整 ----
    def test_degraded_result_is_full_local_script(self):
        shots = [detected_shot(1, 0, 2, "口播")]
        result = engine._build_degraded_result(shots, "API unavailable", video_duration=2.0)
        self.assertTrue(result["degraded"])
        self.assertEqual(result["degraded_reason"], "API unavailable")
        self.assertEqual(result["total_shots"], 1)
        self.assertEqual(result["analysis_meta"]["provider"], "local_rules")
        self.assertTrue(result["analysis_meta"]["degraded"])
        # 关键：降级结果不再是"AI 视觉分析不可用"，而是本地规则推测的完整脚本
        shot = result["storyboard"][0]
        self.assertTrue(_no_forbidden_in_shot(shot))
        self.assertNotEqual(shot["shot_type"], "无法判断")
        self.assertNotIn("AI 视觉分析不可用", shot["description"])
        # 原料状态诚实标记为 unknown（无视觉信息），不伪装已知
        self.assertEqual(shot["material_analysis"]["state"], "unknown")
        # structure/rhythm 不为"无法判断"
        self.assertNotEqual(result["structure"], "无法判断")
        self.assertNotIn("无法判断", result["rhythm"])

    # ---- 验收4：钩子综合分析始终返回并补齐7字段；降级时标记规则/降级 ----
    def test_hook_detail_has_seven_fields_and_degraded_marks(self):
        shots = [detected_shot(1, 0, 1.2, "天哪这款太好用了")]
        degraded = engine._build_degraded_result(shots, "API unavailable", video_duration=1.2)
        hd = degraded["hook_detail"]
        for field in REQUIRED_HOOK_FIELDS:
            self.assertIn(field, hd, "钩子缺少字段：" + field)
        self.assertIn(hd["source"], ("local_rules(降级)", "local_rules"))
        self.assertGreaterEqual(hd["strength_score"], 0.0)
        self.assertTrue(hd["hook_types"])
        self.assertTrue(hd["appear_time"])

    def test_hook_detail_gemini_preserved_and_completed(self):
        shots = [detected_shot(1, 0, 1.5, "前3秒强力开场")]
        raw = {
            "storyboard": [
                {"shot_id": 1, "cinematography": {"shot_size": "特写"},
                 "creative_analysis": {"is_hook": True, "shot_type": "钩子"}}
            ],
            "hook_analysis": {"summary": "首镜钩子", "hook_types": ["视觉冲击型"]},
        }
        result = engine._normalize_analysis(raw, shots, 1.5)
        hd = result["hook_detail"]
        for field in REQUIRED_HOOK_FIELDS:
            self.assertIn(field, hd)
        self.assertEqual(hd["source"], "gemini")
        self.assertEqual(hd["hook_types"], ["视觉冲击型"])

    # ---- 无音轨：空口播降级仍产出完整脚本 ----
    def test_no_audio_degraded_script(self):
        shots = [detected_shot(1, 0, 3, "")]
        result = engine._build_degraded_result(shots, "no audio track", video_duration=3.0)
        shot = result["storyboard"][0]
        self.assertTrue(_no_forbidden_in_shot(shot))
        self.assertEqual(shot["emotion"], "中性")
        # 首镜在前3秒仍推测为钩子
        self.assertTrue(shot["is_hook"])
        self.assertEqual(shot["transcript"], "")
        self.assertTrue(result["storyboard"])

    # ---- 验收5：normalize 兼容旧数据（缺 hook_analysis/structure/rhythm）并补齐 ----
    def test_normalize_compat_old_data(self):
        shots = [detected_shot(1, 0, 2, "看看这款产品")]
        raw = {"storyboard": [{"shot_id": 1, "objective_observation": {"summary": "产品展示"}}]}
        result = engine._normalize_analysis(raw, shots, 2.0)
        # 旧数据缺钩子/结构/节奏：被补齐且不为"无法判断/不可用"
        self.assertIsInstance(result["hook_detail"], dict)
        for field in REQUIRED_HOOK_FIELDS:
            self.assertIn(field, result["hook_detail"])
        self.assertNotEqual(result["structure"], "无法判断")
        self.assertNotIn("无法判断", result["rhythm"])
        self.assertNotIn("不可用", result["hook_analysis"])
        # analysis_meta 真实 provider
        self.assertIn(result["analysis_meta"]["provider"], ("gemini", "local_rules"))

    def test_normalize_shot_preserves_detected_timing(self):
        shot = detected_shot(1, 1.5, 3.0, "真实口播")
        norm = engine._normalize_shot({}, shot, 1, total_shots=1, video_duration=3.0)
        self.assertEqual(norm["time_range"], "1.50-3.00s")
        self.assertEqual(norm["transcript"], "真实口播")
        self.assertNotEqual(norm["shot_type"], "无法判断")


if __name__ == "__main__":
    unittest.main()
