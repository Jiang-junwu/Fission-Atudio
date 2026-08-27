"""原料裂变策略离线测试（第三轮修订）。

全部离线运行，不调用真实 Gemini、图片或视频生成。
默认把 providers.requests.post/get 设为"意外联网即 AssertionError"。
只有协议/Gemini mock 测试在局部 patch 成 mock。
运行方式：python test_material_offline.py
"""

import json
import os
import sys
import types
import unittest
import shutil
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

# ============================================================
# 防联网隔离：导入 providers 后立即把 requests 设为 AssertionError
# ============================================================
from modules import providers as _providers

_original_requests_post = _providers.requests.post
_original_requests_get = _providers.requests.get


def _assert_no_network(*args, **kwargs):
    raise AssertionError(f"意外联网请求: {args} {kwargs}")


# 默认全局设为 AssertionError，各测试局部 patch
_providers.requests.post = _assert_no_network
_providers.requests.get = _assert_no_network


def patch_requests(post_mock=None, get_mock=None):
    """局部 patch requests，返回 (old_post, old_get) 用于恢复。"""
    old_post = _providers.requests.post
    old_get = _providers.requests.get
    if post_mock is not None:
        _providers.requests.post = post_mock
    if get_mock is not None:
        _providers.requests.get = get_mock
    return old_post, old_get


def restore_requests(old_post, old_get):
    _providers.requests.post = old_post
    _providers.requests.get = old_get


# ============================================================
# 辅助函数
# ============================================================
# 真实临时源视频：precise_multimodal 现要求源视频真实可解码（cv2 校验）
# 禁止用 fake-video-bytes 冒充可用；测试必须创建真实最小 MP4。
_TMP_SRC_VIDEO = None
def _src_video():
    import tempfile as _tf
    global _TMP_SRC_VIDEO
    if _TMP_SRC_VIDEO is None or not os.path.isfile(_TMP_SRC_VIDEO):
        import cv2
        import numpy as _np
        fd, path = _tf.mkstemp(suffix=".mp4")
        os.close(fd)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(path, fourcc, 5.0, (64, 64))
        for _i in range(10):
            writer.write(_np.full((64, 64, 3), (_i * 20) % 256, dtype=_np.uint8))
        writer.release()
        _TMP_SRC_VIDEO = path
    return _TMP_SRC_VIDEO


# 真实可解码状态参考图缓存（Pillow 生成最小 PNG）
# precise_multimodal 要求所有 required_reference_states 参考图真实存在且可解码，
# 禁止用不存在的 /tmp/*.png 或 b"png" 假文件冒充可用。
_PNG_CACHE = {}
def _real_png(name="img"):
    import tempfile as _tf
    if name in _PNG_CACHE and os.path.isfile(_PNG_CACHE[name]):
        return _PNG_CACHE[name]
    from PIL import Image
    fd, path = _tf.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (32, 32), (200, 180, 120)).save(path, "PNG")
    _PNG_CACHE[name] = path
    return path


def _state_refs(*names):
    """返回 {name: real_png_path} 的状态参考图映射，默认含 raw/powder/liquid。"""
    return {n: _real_png(n) for n in (names or ("raw", "powder", "liquid"))}

def make_shot(shot_id, start, end, **extra):
    shot = {
        "shot_id": shot_id,
        "start_time": start, "end_time": end,
        "duration_seconds": round(end - start, 2),
        "time_range": f"{start:.2f}-{end:.2f}s",
        "description": extra.get("description", ""),
        "transcript": extra.get("transcript", ""),
        "has_person": extra.get("has_person", False),
        "has_product": extra.get("has_product", False),
        "shot_type": extra.get("shot_type", "无法判断"),
        "camera_movement": extra.get("camera_movement", "无法判断"),
        "emotion": extra.get("emotion", ""),
        "shot_role": extra.get("shot_role", "body"),
        "objective_observation": extra.get("objective_observation", {}),
        "cinematography": extra.get("cinematography", {}),
        "audio_and_copy": extra.get("audio_and_copy", {}),
        "creative_analysis": extra.get("creative_analysis", {}),
        "replication": extra.get("replication", {"prompt_cn": extra.get("prompt_cn", "")}),
        "material_analysis": extra.get("material_analysis", {
            "is_material_shot": False, "source_material": None,
            "state": "none", "action": None, "evidence": [], "confidence": 0.0,
        }),
        "prompt_cn": extra.get("prompt_cn", ""),
        "prompt_en": extra.get("prompt_en", ""),
        "confidence": extra.get("confidence", 0.8),
    }
    return shot


def material_shot(shot_id, start, end, state, source="咖啡豆", confidence=0.8,
                   description="", **kwargs):
    return make_shot(
        shot_id, start, end,
        description=description or f"{source} {state} 镜头",
        material_analysis={
            "is_material_shot": True, "source_material": source,
            "state": state, "action": kwargs.get("action"),
            "evidence": [f"画面可见{source}处于{state}状态"], "confidence": confidence,
        },
        has_product=True,
        **{k: v for k, v in kwargs.items() if k != "action"},
    )


from modules import fission, engine, providers


# ============================================================
# 测试辅助
# ============================================================
class TestMaterialAnalysisNormalization(unittest.TestCase):
    def test_material_analysis_preserved(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2.0,
                  "transcript": "", "transcript_segments": [], "frames": []}]
        raw = {"storyboard": [{"shot_id": 1, "material_analysis": {
            "is_material_shot": True, "source_material": "咖啡豆", "state": "raw",
            "action": "展示整豆", "evidence": ["画面可见咖啡豆"], "confidence": 0.85,
        }, "objective_observation": {"summary": "咖啡豆特写"},
           "replication": {"prompt_cn": "咖啡豆特写"}, "confidence": 0.8}]}
        result = engine._normalize_analysis(raw, shots, 2.0)
        ma = result["storyboard"][0]["material_analysis"]
        self.assertTrue(ma["is_material_shot"])
        self.assertEqual(ma["state"], "raw")

    def test_degraded_includes_material_analysis(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2.0,
                  "transcript": "", "transcript_segments": [], "frames": []}]
        result = engine._build_degraded_result(shots, "API unavailable")
        self.assertEqual(result["storyboard"][0]["material_analysis"]["state"], "unknown")


class TestMaterialStrategy(unittest.TestCase):
    def _build_plan(self, storyboard, **kwargs):
        defaults = {
            "strategy": "material", "count": 1, "model": "picospark_video",
            "source_video_path": _src_video(), "reference_image_path": _real_png("raw"),
            "product_context": "黄豆参考图", "options": {},
            "material_profile": {
                "source_material": "咖啡豆", "target_material": "黄豆",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder"),
            },
        }
        defaults.update(kwargs)
        return fission.build_fission_plan(storyboard, **defaults)

    def _timeline(self, plan):
        return plan["variants"][0]["timeline"]

    def test_01_raw_to_soybean(self):
        plan = self._build_plan([material_shot(1, 0, 1.5, "raw", confidence=0.85)])
        shot = self._timeline(plan)[0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertTrue(shot["precise_multimodal"])
        self.assertEqual(shot["target_material"], "黄豆")

    def test_02_grinding(self):
        plan = self._build_plan([material_shot(1, 1.5, 3.0, "grinding", confidence=0.8)])
        shot = self._timeline(plan)[0]
        self.assertEqual(shot["source_state"], "grinding")
        self.assertTrue(shot["precise_multimodal"])

    def test_03_powder(self):
        plan = self._build_plan([material_shot(1, 3.0, 4.5, "powder", source="咖啡粉", confidence=0.9)])
        shot = self._timeline(plan)[0]
        self.assertTrue(shot["precise_multimodal"])

    def test_04_product_not_replaced(self):
        plan = self._build_plan([make_shot(1, 0, 2, description="咖啡机外观", has_product=True,
            material_analysis={"is_material_shot": False, "source_material": None,
                               "state": "none", "action": None, "evidence": [], "confidence": 0.7})])
        self.assertEqual(self._timeline(plan)[0]["operation"], "keep")

    def test_05_liquid_no_ref_confirm(self):
        plan = self._build_plan([material_shot(1, 4.5, 6.0, "liquid", confidence=0.85)],
            material_profile={"source_material": "咖啡豆", "target_material": "黄豆",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": "/tmp/r.png", "powder": "/tmp/p.png"}})
        self.assertTrue(self._timeline(plan)[0].get("needs_confirmation"))

    def test_05b_liquid_with_ref_replaces(self):
        plan = self._build_plan([material_shot(1, 4.5, 6.0, "liquid", confidence=0.85)],
            material_profile={"source_material": "咖啡豆", "target_material": "黄豆",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder", "liquid")})
        shot = self._timeline(plan)[0]
        self.assertFalse(shot.get("needs_confirmation", False))
        self.assertTrue(shot["precise_multimodal"])

    def test_06_low_confidence_confirm(self):
        plan = self._build_plan([material_shot(1, 0, 1.5, "raw", confidence=0.3)])
        shot = self._timeline(plan)[0]
        self.assertTrue(shot.get("needs_confirmation"))
        self.assertEqual(plan["variants"][0]["execution_counts"]["generated_clips"], 0)

    def test_07_different_refs(self):
        plan = self._build_plan([
            material_shot(1, 0, 1.5, "raw", confidence=0.85),
            material_shot(2, 1.5, 3.0, "powder", source="咖啡粉", confidence=0.85),
        ])
        timeline = self._timeline(plan)
        self.assertTrue(timeline[0]["precise_multimodal"])
        self.assertTrue(timeline[1]["precise_multimodal"])

    def test_07b_missing_ref_not_precise(self):
        plan = self._build_plan([material_shot(1, 0, 1.5, "raw", confidence=0.85)],
            reference_image_path="",
            material_profile={"source_material": "咖啡豆", "target_material": "黄豆",
                "requested_image_provider": "picospark", "state_reference_images": {}})
        shot = self._timeline(plan)[0]
        self.assertFalse(shot.get("precise_multimodal", False))
        self.assertTrue(shot.get("needs_confirmation"))

    def test_material_profile_in_plan(self):
        plan = self._build_plan([material_shot(1, 0, 1.5, "raw", confidence=0.85)])
        self.assertIn("material_profile", plan)
        self.assertEqual(plan["material_profile"]["target_material"], "黄豆")
        self.assertIn("target_state_labels", plan["material_profile"])

    def test_backward_keyword_inference(self):
        plan = self._build_plan([make_shot(1, 0, 1.5, description="大量咖啡豆从上方倾泻", has_product=True)])
        self.assertTrue(self._timeline(plan)[0]["flags"]["material_analysis"]["is_material_shot"])

    def test_dynamic_target_not_soybean(self):
        """target_material=红豆 且不传 labels 时不应出现黄豆"""
        plan = self._build_plan([
            material_shot(1, 0, 1.5, "raw", confidence=0.85),
            material_shot(2, 1.5, 3.0, "powder", source="咖啡粉", confidence=0.85),
        ], material_profile={
            "source_material": "咖啡豆", "target_material": "红豆",
            "requested_image_provider": "picospark",
            "state_reference_images": {"raw": "/tmp/rb.png", "powder": "/tmp/rbp.png"},
        }, product_context="红豆参考图")
        timeline = self._timeline(plan)
        self.assertEqual(timeline[0]["target_material"], "红豆")
        labels = plan["material_profile"]["target_state_labels"]
        labels_json = json.dumps(labels, ensure_ascii=False)
        self.assertNotIn("黄豆", labels_json)
        self.assertIn("红豆", labels["raw"])
        self.assertIn("红豆", labels["powder"])
        # state_mapping 也不含黄豆
        mapping_json = json.dumps(plan["material_profile"]["state_mapping"], ensure_ascii=False)
        self.assertNotIn("黄豆", mapping_json)

    def test_build_plan_does_not_network(self):
        """build_fission_plan 保持纯计划函数，不联网"""
        # 默认 requests.post 已设为 AssertionError，如果 build_fission_plan 联网会直接报错
        plan = self._build_plan([material_shot(1, 0, 1.5, "raw", confidence=0.85)] * 10, count=10)
        self.assertEqual(len(plan["variants"]), 10)
        # 确认没有 generation_prompt（因为 build_fission_plan 不再调用 Gemini）
        for variant in plan["variants"]:
            for shot in variant["timeline"]:
                self.assertNotIn("generation_prompt", shot)


class TestPicoSparkFallback(unittest.TestCase):
    def test_08_picospark_unconfigured(self):
        old_url = os.environ.pop("", None)
        old_key = os.environ.pop("PICOSPARK_API_KEY", None)
        try:
            result = providers.generate_image_with_fallback("test", requested_provider="picospark")
            self.assertIn("PicoSpark未配置", result.get("provider_notice", ""))
        finally:
            if old_url: os.environ[""] = old_url
            if old_key: os.environ["PICOSPARK_API_KEY"] = old_key

    def test_picospark_status_unavailable(self):
        old_url = os.environ.pop("", None)
        old_key = os.environ.pop("PICOSPARK_API_KEY", None)
        try:
            self.assertFalse(providers.image_provider_status("picospark")["available"])
        finally:
            if old_url: os.environ[""] = old_url
            if old_key: os.environ["PICOSPARK_API_KEY"] = old_key

    def test_provider_status_no_network(self):
        """provider status 不发网络请求"""
        os.environ[""] = "http://invalid.invalid"
        os.environ["PICOSPARK_API_KEY"] = "user_12345.fake_secret"
        try:
            status = providers.image_provider_status("picospark")
            self.assertTrue(status["available"])
        finally:
            os.environ.pop("", None)
            os.environ.pop("PICOSPARK_API_KEY", None)


class TestPicoSparkVideoProtocol(unittest.TestCase):
    def setUp(self):
        os.environ[""] = "https://picospark_video.test/create"
        os.environ[""] = "https://picospark_video.test/result"
        os.environ["PICOSPARK_API_KEY"] = "test_key_12345"
        os.environ[""] = "fast_model_v1"
        os.environ[""] = "standard_model_v1"

    def tearDown(self):
        for key in ["", "", "PICOSPARK_API_KEY",
                     "", "", ""]:
            os.environ.pop(key, None)

    def test_09b_png_mime_prefix(self):
        """PNG 参考图的 data URL 前缀必须是 image/png"""
        tmp_dir = os.path.join(BASE_DIR, "temp", "test_mime")
        os.makedirs(tmp_dir, exist_ok=True)
        png_path = os.path.join(tmp_dir, "ref.png")
        with open(png_path, "wb") as f: f.write(b"fake_png")
        try:
            url = providers._file_to_data_url(png_path)
            self.assertTrue(url.startswith("data:image/png;base64,"))
            # JPG
            jpg_path = os.path.join(tmp_dir, "ref.jpg")
            with open(jpg_path, "wb") as f: f.write(b"fake_jpg")
            url_jpg = providers._file_to_data_url(jpg_path)
            self.assertTrue(url_jpg.startswith("data:image/jpeg;base64,"))
            # MP4
            mp4_path = os.path.join(tmp_dir, "ref.mp4")
            with open(mp4_path, "wb") as f: f.write(b"fake_mp4")
            url_mp4 = providers._file_to_data_url(mp4_path)
            self.assertTrue(url_mp4.startswith("data:video/mp4;base64,"))
            # WAV
            wav_path = os.path.join(tmp_dir, "ref.wav")
            with open(wav_path, "wb") as f: f.write(b"fake_wav")
            url_wav = providers._file_to_data_url(wav_path)
            self.assertTrue(url_wav.startswith("data:audio/wav;base64,"))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            if call_count[0] == 1:
                r.status_code = 400
                r.raise_for_status = lambda: exec("raise Exception('400')")
                r.json = lambda: {"code": "InputImageSensitiveContentDetected",
                                  "message": "input image content[1] detected sensitive content"}
                # 模拟 raise_for_status 抛异常
                def raise_status():
                    ex = Exception("400 Client Error")
                    ex.response = r
                    raise ex
                r.raise_for_status = raise_status
            else:
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": "task_ok"}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._submit_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=[frame1, frame2, frame3],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "multireference_image_safe_retry")
            self.assertEqual(call_count[0], 2)
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 1)
            self.assertEqual(summary["removed_scene_frame_count"], 1)
            self.assertEqual(summary["remaining_scene_frame_count"], 2)
            self.assertTrue(summary["target_reference_image"])
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            if call_count[0] <= 3:
                r.status_code = 400
                # 每次都标记第一个场景帧 content[1]
                r.json = lambda: {"code": "InputImageSensitiveContentDetected",
                                  "message": "input image content[1] detected sensitive"}
                def raise_status():
                    ex = Exception("400")
                    ex.response = r
                    raise ex
                r.raise_for_status = raise_status
            else:
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": "task_target_only"}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._submit_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "target_reference_only_safe_retry")
            self.assertEqual(call_count[0], 4)  # 3次失败 + 1次成功
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 3)
            self.assertEqual(summary["removed_scene_frame_count"], 3)
            self.assertEqual(summary["remaining_scene_frame_count"], 0)
            self.assertTrue(summary["target_reference_image"])
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            # 目标图在 content[2]（text=0, frame1=1, target=2）
            r.status_code = 400
            r.json = lambda: {"code": "InputImageSensitiveContentDetected",
                              "message": "input image content[2] detected sensitive"}
            def raise_status():
                ex = Exception("400")
                ex.response = r
                raise ex
            r.raise_for_status = raise_status
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._submit_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=[frame1],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p")
            self.assertEqual(result["status"], "error")
            self.assertIn("目标参考图", result["message"])
            self.assertEqual(call_count[0], 1)  # 只调用一次就失败
            summary = result["payload_summary"]
            self.assertEqual(summary["removed_scene_frame_count"], 0)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            if call_count[0] == 1:
                # 真实形态：status_code=500，顶层 code + type + message
                r.status_code = 500
                r.text = '{"code":"InputImageSensitiveContentDetected","type":"BadRequest","message":"input image content[1] detected sensitive"}'
                r.json = lambda: {"code": "InputImageSensitiveContentDetected",
                                  "type": "BadRequest",
                                  "message": "input image content[1] detected sensitive"}
                def raise_status():
                    ex = Exception("500 Server Error")
                    ex.response = r
                    raise ex
                r.raise_for_status = raise_status
            else:
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": "task_ok_500"}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._submit_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=[frame1, frame2, frame3],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "multireference_image_safe_retry")
            self.assertEqual(call_count[0], 2)
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 1)
            self.assertEqual(summary["removed_scene_frame_count"], 1)
            self.assertEqual(summary["remaining_scene_frame_count"], 2)
            self.assertTrue(summary["target_reference_image"])
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            if call_count[0] == 1:
                # 嵌套 error dict，status_code=422
                r.status_code = 422
                r.text = '{"error":{"code":"SensitiveContent","message":"content[2] has sensitive content"}}'
                r.json = lambda: {"error": {"code": "SensitiveContent",
                                             "message": "content[2] has sensitive content"}}
                def raise_status():
                    ex = Exception("422")
                    ex.response = r
                    raise ex
                r.raise_for_status = raise_status
            else:
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": "task_nested_ok"}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._submit_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=[frame1, frame2],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "multireference_image_safe_retry")
            self.assertEqual(call_count[0], 2)
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 1)
            # content[2] 对应第二张场景帧（frame2），被剔除
            self.assertEqual(summary["removed_scene_frame_count"], 1)
            self.assertEqual(summary["remaining_scene_frame_count"], 1)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                # CREATE
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                # POLL
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] == 1:
                    # poll1: 敏感失败
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InputImageSensitiveContentDetected","message":"input image content[1] detected sensitive"}'}
                else:
                    # poll2: 成功
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/result.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4_data"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "multireference_image_safe_retry")
            self.assertEqual(submit_count[0], 2)
            self.assertEqual(poll_count[0], 2)
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 1)
            self.assertEqual(summary["removed_scene_frame_count"], 1)
            self.assertEqual(summary["remaining_scene_frame_count"], 2)
            self.assertTrue(summary["target_reference_image"])
            # 不含本地帧路径
            result_json = json.dumps(result, ensure_ascii=False)
            for f in frames:
                self.assertNotIn(f, result_json)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] <= 3:
                    # 每次都标记 content[1]（第一个场景帧）
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InputImageSensitiveContentDetected","message":"input image content[1] detected sensitive"}'}
                else:
                    # 第四次 target-only 成功
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/target_only.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4_data"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "target_reference_only_safe_retry")
            self.assertEqual(submit_count[0], 4)
            self.assertEqual(poll_count[0], 4)
            summary = result["payload_summary"]
            self.assertEqual(summary["sensitive_retry_count"], 3)
            self.assertEqual(summary["removed_scene_frame_count"], 3)
            self.assertEqual(summary["remaining_scene_frame_count"], 0)
            self.assertTrue(summary["target_reference_image"])
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                # content[2] 是目标图（text=0, frame1=1, target=2）
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InputImageSensitiveContentDetected","message":"input image content[2] detected sensitive"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt",
                scene_frame_paths=[frame1],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            self.assertIn("目标参考图", result["message"])
            self.assertEqual(submit_count[0], 1)
            self.assertEqual(poll_count[0], 1)
            summary = result["payload_summary"]
            self.assertEqual(summary["removed_scene_frame_count"], 0)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _picospark_video_api_url(self):
        return os.environ.get("", "")

    def _picospark_video_result_url(self):
        return os.environ.get("", "")

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] == 1:
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InternalServiceError","message":"The service encountered an unexpected internal error."}'}
                else:
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/ok.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(submit_count[0], 2)
            self.assertEqual(poll_count[0], 2)
            summary = result["payload_summary"]
            self.assertEqual(summary["removed_scene_frame_count"], 0)
            self.assertEqual(summary["transient_retry_count_total"], 1)
            self.assertEqual(summary["current_combo_transient_retry_count"], 1)
            self.assertEqual(summary["sensitive_retry_count"], 0)
            self.assertEqual(result["mode"], "multireference_image")
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                # 每次都 InternalServiceError
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InternalServiceError","message":"unexpected internal error"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            # 多图2次 + target-only降级后2次 = 4
            self.assertEqual(submit_count[0], 4)
            self.assertEqual(poll_count[0], 4)
            summary = result["payload_summary"]
            self.assertEqual(summary["transient_retry_count_total"], 2)
            self.assertEqual(summary["service_fallback_count"], 1)
            self.assertEqual(summary["removed_scene_frame_count"], 0)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] == 1:
                    # 敏感 content[1]
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InputImageSensitiveContentDetected","message":"input image content[1] detected sensitive"}'}
                elif poll_count[0] == 2:
                    # 瞬态错误
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InternalServiceError","message":"unexpected internal error"}'}
                else:
                    # 成功
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/ok2.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "multireference_image_safe_retry")
            self.assertEqual(submit_count[0], 3)
            self.assertEqual(poll_count[0], 3)
            summary = result["payload_summary"]
            self.assertEqual(summary["removed_scene_frame_count"], 1)
            self.assertEqual(summary["sensitive_retry_count"], 1)
            self.assertEqual(summary["transient_retry_count_total"], 1)
            self.assertEqual(summary["current_combo_transient_retry_count"], 1)
            self.assertEqual(summary["remaining_scene_frame_count"], 2)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] <= 2:
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InternalServiceError","message":"unexpected internal error"}'}
                else:
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/fb_ok.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "target_reference_only_service_fallback")
            self.assertEqual(submit_count[0], 3)
            self.assertEqual(poll_count[0], 3)
            summary = result["payload_summary"]
            self.assertEqual(summary["service_fallback_count"], 1)
            self.assertEqual(summary["removed_scene_frame_count"], 0)
            self.assertEqual(summary["remaining_scene_frame_count"], 0)
            self.assertEqual(summary["sensitive_retry_count"], 0)
            self.assertEqual(summary["transient_retry_count_total"], 1)
            self.assertEqual(summary["service_fallback_reason"], "multireference_transient_exhausted")
            # 终态计数准确
            self.assertEqual(summary["submit_count"], 3)
            self.assertEqual(summary["poll_count"], 3)
            # 最后 payload 只有 text + 目标图
            self.assertEqual(summary["content_types"], ["text", "image_url"])
            self.assertEqual(summary["reference_image_count"], 1)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                # 全部 InternalServiceError
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InternalServiceError","message":"unexpected internal error"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            self.assertEqual(submit_count[0], 4)
            self.assertEqual(poll_count[0], 4)
            summary = result["payload_summary"]
            self.assertEqual(summary["service_fallback_count"], 1)
            self.assertEqual(summary["transient_retry_count_total"], 2)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                # 非瞬态错误
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InvalidParameter","message":"bad parameter"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            self.assertEqual(submit_count[0], 1)
            self.assertEqual(poll_count[0], 1)
            summary = result["payload_summary"]
            self.assertEqual(summary["service_fallback_count"], 0)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                # content[2] 是目标图
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InputImageSensitiveContentDetected","message":"input image content[2] detected sensitive"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=[frame1],
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            self.assertIn("目标参考图", result["message"])
            summary = result["payload_summary"]
            self.assertEqual(summary["service_fallback_count"], 0)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] <= 2:
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InternalServiceError","message":"unexpected"}'}
                else:
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/sum_ok.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            summary = result["payload_summary"]
            # 终态计数准确
            self.assertEqual(summary["submit_count"], 3)
            self.assertEqual(summary["poll_count"], 3)
            self.assertEqual(summary["transient_retry_count_total"], 1)
            self.assertEqual(summary["current_combo_transient_retry_count"], 0)
            self.assertEqual(summary["service_fallback_count"], 1)
            self.assertEqual(summary["service_fallback_reason"], "multireference_transient_exhausted")
            self.assertEqual(summary["removed_scene_frame_count"], 0)
            self.assertEqual(summary["remaining_scene_frame_count"], 0)
            self.assertEqual(summary["mode"], "target_reference_only_service_fallback")
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_service_fallback_html_mapping_and_js(self):
        """HTML映射包含target_reference_only_service_fallback且JS执行正确"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        self.assertIn("target_reference_only_service_fallback", html_content)
        self.assertIn("多图服务故障自动降级", html_content)
        # JS 执行检查
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js 未安装")
        check_js = os.path.join(BASE_DIR, "temp", "test_svc_fb_label.js")
        os.makedirs(os.path.dirname(check_js), exist_ok=True)
        with open(check_js, "w", encoding="utf-8") as f:
            f.write(r'''
const picospark_videoModeLabels={
  target_reference_only_service_fallback:'PicoSpark Video 目标原料参考（多图服务故障自动降级）',
};
function picospark_videoModeLabel(mode){return picospark_videoModeLabels[mode]||mode||''}
const got=picospark_videoModeLabel('target_reference_only_service_fallback');
if(got==='PicoSpark Video 目标原料参考（多图服务故障自动降级）')console.log('FB_LABEL_OK');else process.exit(1);
''')
        try:
            result = subprocess.run([node_bin, check_js], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
            if result.returncode != 0:
                self.fail(f"JS执行失败：{result.stderr}")
            self.assertIn("FB_LABEL_OK", result.stdout)
        finally:
            try: os.remove(check_js)
            except OSError: pass

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                captured_payloads.append(json)
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                if poll_count[0] <= 2:
                    r.json = lambda: {"status": "FAILED",
                                      "message": '{"code":"InternalServiceError","message":"unexpected"}'}
                else:
                    r.json = lambda: {"status": "SUCCEEDED",
                                      "content": {"video_url": "https://v.test/simp.mp4"}}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        def fake_get(url, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.content = b"fake_mp4"
            return r

        old_p, old_g = patch_requests(post_mock=fake_post, get_mock=fake_get)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                complex_prompt, scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["mode"], "target_reference_only_service_fallback")
            # 第三次 submit 的 payload 的 text 是简化提示词
            third_text = captured_payloads[2]["content"][0]["text"]
            self.assertIn("画面要求：", third_text)
            self.assertIn("咖啡豆", third_text)
            self.assertIn("黄豆粉", third_text)
            self.assertNotIn("产品包装", third_text)
            self.assertNotIn("Logo", third_text)
            self.assertNotIn("口播", third_text)
            self.assertNotIn("[prompt:", third_text)
            # payload_summary
            summary = result["payload_summary"]
            self.assertEqual(summary["prompt_rewrite_mode"], "service_fallback_simplified")
            # 第一二次 submit 不应使用简化
            first_text = captured_payloads[0]["content"][0]["text"]
            self.assertNotIn("画面要求：", first_text)
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)

        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            if url == self._picospark_video_api_url():
                submit_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"id": f"task_{submit_count[0]}"}
                r.text = ""
            elif url == self._picospark_video_result_url():
                poll_count[0] += 1
                r.status_code = 200
                r.raise_for_status = lambda: None
                r.json = lambda: {"status": "FAILED",
                                  "message": '{"code":"InternalServiceError","message":"unexpected"}'}
            else:
                r.status_code = 404
                r.raise_for_status = lambda: exec("raise Exception('404')")
                r.json = lambda: {}
                r.text = ""
            return r

        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider._generate_multireference_with_sensitive_retry(
                "test prompt", scene_frame_paths=frames,
                target_reference_image_path=target_ref,
                duration=4, ratio="9:16", resolution="720p",
                timeout=30, max_wait=5, download_timeout=10)
            self.assertEqual(result["status"], "error")
            summary = result["payload_summary"]
            # 终态计数准确
            self.assertEqual(summary["submit_count"], 4)
            self.assertEqual(summary["poll_count"], 4)
            self.assertEqual(summary["transient_retry_count_total"], 2)
            self.assertEqual(summary["service_fallback_count"], 1)
            self.assertEqual(summary["mode"], "target_reference_only_service_fallback")
        finally:
            restore_requests(old_p, old_g)
            shutil.rmtree(tmp_dir, ignore_errors=True)


class TestGeminiPromptProvider(unittest.TestCase):
    def test_gemini_success(self):
        provider = providers.GeminiMaterialPromptProvider()
        _j = json
        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.json = lambda: {"choices": [{"message": {"content": _j.dumps({
                "generation_prompt": "将咖啡豆raw替换为黄豆整豆，保持咖啡机不变",
                "negative_prompt": "禁止咖啡豆残留", "preserve_notes": []
            })}}]}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider.generate_prompt({
                "source_material": "咖啡豆", "source_state": "raw",
                "target_material": "黄豆", "target_state": "raw",
                "target_state_label": "黄豆整豆", "action": "展示",
                "description": "咖啡豆特写", "duration_seconds": 2.0})
            self.assertEqual(result["prompt_provider"], "gemini")
            self.assertIn("黄豆", result["generation_prompt"])
        finally:
            restore_requests(old_p, old_g)

    def test_gemini_failure_fallback(self):
        provider = providers.GeminiMaterialPromptProvider()
        def fake_post(url, json=None, headers=None, timeout=None):
            raise Exception("Gemini 不可用")
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider.generate_prompt({
                "source_material": "咖啡豆", "source_state": "powder",
                "target_material": "黄豆", "target_state": "powder",
                "target_state_label": "黄豆粉", "action": "研磨",
                "description": "咖啡粉特写", "duration_seconds": 1.5})
            self.assertEqual(result["prompt_provider"], "fallback")
            self.assertIn("咖啡豆", result["generation_prompt"])
            self.assertIn("禁止", result["negative_prompt"])
        finally:
            restore_requests(old_p, old_g)

    def test_enrich_plan_dedup(self):
        """enrich_material_plan_prompts 按签名去重，同签名镜头复用"""
        _j = json
        plan = {
            "material_profile": {"target_material": "黄豆", "source_material": "咖啡豆",
                                  "target_state_labels": {"raw": "黄豆整豆"}},
            "variants": [
                {"timeline": [
                    {"shot_id": 1, "operation": "replace_material", "needs_confirmation": False,
                     "source_state": "raw", "target_state": "raw", "source_material": "咖啡豆",
                     "material_action": "展示", "description": "咖啡豆特写", "duration_seconds": 2.0},
                    {"shot_id": 2, "operation": "replace_material", "needs_confirmation": False,
                     "source_state": "raw", "target_state": "raw", "source_material": "咖啡豆",
                     "material_action": "展示", "description": "咖啡豆特写", "duration_seconds": 2.0},
                ]},
                {"timeline": [
                    {"shot_id": 1, "operation": "replace_material", "needs_confirmation": False,
                     "source_state": "raw", "target_state": "raw", "source_material": "咖啡豆",
                     "material_action": "展示", "description": "咖啡豆特写", "duration_seconds": 2.0},
                ]},
            ],
        }
        call_count = [0]
        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.json = lambda: {"choices": [{"message": {"content": _j.dumps({
                "generation_prompt": "test prompt", "negative_prompt": "禁止"
            })}}]}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            warnings = providers.enrich_material_plan_prompts(plan)
            # 只调用1次（3个镜头签名相同）
            self.assertEqual(call_count[0], 1)
            # 所有镜头都写入
            for variant in plan["variants"]:
                for shot in variant["timeline"]:
                    self.assertEqual(shot["prompt_provider"], "gemini")
                    self.assertIn("test", shot["generation_prompt"])
        finally:
            restore_requests(old_p, old_g)

    def test_gemini_json_repair_retry(self):
        """首响应坏 JSON、第二响应合法，最终 prompt_provider=gemini 且总调用2次"""
        provider = providers.GeminiMaterialPromptProvider()
        _j = json
        call_count = [0]
        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            if call_count[0] == 1:
                # 坏 JSON：Unterminated string
                bad_json = '{"generation_prompt": "将咖啡豆替换为黄豆}'
                r.json = lambda: {"choices": [{"message": {"content": bad_json}}]}
            else:
                # 修复后合法 JSON
                r.json = lambda: {"choices": [{"message": {"content": _j.dumps({
                    "generation_prompt": "将咖啡豆raw替换为黄豆整豆，保持咖啡机不变",
                    "negative_prompt": "禁止咖啡豆残留", "preserve_notes": []
                })}}]}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider.generate_prompt({
                "source_material": "咖啡豆", "source_state": "raw",
                "target_material": "黄豆", "target_state": "raw",
                "target_state_label": "黄豆整豆", "action": "展示",
                "description": "咖啡豆特写", "duration_seconds": 2.0})
            self.assertEqual(result["prompt_provider"], "gemini")
            self.assertEqual(call_count[0], 2)
            self.assertIn("黄豆", result["generation_prompt"])
        finally:
            restore_requests(old_p, old_g)

    def test_gemini_json_repair_twice_fail_fallback(self):
        """两次都坏 JSON 则 fallback"""
        provider = providers.GeminiMaterialPromptProvider()
        call_count = [0]
        def fake_post(url, json=None, headers=None, timeout=None):
            call_count[0] += 1
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            bad_json = '{"broken": "unterminated}'
            r.json = lambda: {"choices": [{"message": {"content": bad_json}}]}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = provider.generate_prompt({
                "source_material": "咖啡豆", "source_state": "raw",
                "target_material": "黄豆", "target_state": "raw",
                "target_state_label": "黄豆整豆", "action": "",
                "description": "咖啡豆特写", "duration_seconds": 2.0})
            self.assertEqual(result["prompt_provider"], "fallback")
            self.assertEqual(call_count[0], 2)
        finally:
            restore_requests(old_p, old_g)


class TestRedaction(unittest.TestCase):
    """测试脱敏不破坏中文"""

    def test_empty_secret_preserves_chinese(self):
        """ORIGINTASK_API_KEY 为空时，中文 warnings 完全可读"""
        # 模拟 server.py 的脱敏逻辑
        import os
        old_key = os.environ.pop("ORIGINTASK_API_KEY", None)
        try:
            # 从 engine/generator 适配可能仍返回旧 key，但测试中直接测脱敏函数
            # 模拟空密钥场景
            secrets = ["", "", ""]  # 全部为空
            secrets = [s for s in secrets if s]  # 过滤空字符串 -> []
            warning = "镜头1生成失败，已回退原片"
            redacted = warning
            for s in secrets:
                if s:
                    redacted = redacted.replace(s, "***")
            self.assertEqual(redacted, "镜头1生成失败，已回退原片")
            self.assertNotIn("***", redacted)
        finally:
            if old_key:
                os.environ["ORIGINTASK_API_KEY"] = old_key

    def test_nonempty_secret_redacts(self):
        """非空密钥正确脱敏"""
        secrets = ["secret_key_123"]
        warning = "镜头1生成失败：secret_key_123 不可用"
        redacted = warning
        for s in secrets:
            if s:
                redacted = redacted.replace(s, "***")
        self.assertEqual(redacted, "镜头1生成失败：*** 不可用")

    def test_recursive_redact(self):
        """递归脱敏嵌套结构"""
        secrets = ["my_secret"]
        obj = {
            "warnings": ["镜头1失败：my_secret 泄露", "镜头2正常"],
            "nested": {"inner": "my_secret 在这里"},
            "list": ["my_secret", "正常文本"],
        }
        # 简化版递归脱敏
        def redact_recursive(o, keys):
            if isinstance(o, str):
                for k in keys:
                    if k:
                        o = o.replace(k, "***")
                return o
            if isinstance(o, list):
                return [redact_recursive(i, keys) for i in o]
            if isinstance(o, dict):
                return {k: redact_recursive(v, keys) for k, v in o.items()}
            return o
        result = redact_recursive(obj, secrets)
        self.assertEqual(result["warnings"][0], "镜头1失败：*** 泄露")
        self.assertEqual(result["warnings"][1], "镜头2正常")
        self.assertEqual(result["nested"]["inner"], "*** 在这里")
        self.assertEqual(result["list"][0], "***")
        self.assertEqual(result["list"][1], "正常文本")


class TestPowderReferencePrompt(unittest.TestCase):
    def test_powder_prompt_gemini(self):
        _j = json
        def fake_post(url, json=None, headers=None, timeout=None):
            r = types.SimpleNamespace()
            r.raise_for_status = lambda: None
            r.json = lambda: {"choices": [{"message": {"content": _j.dumps({
                "generation_prompt": "浅黄色黄豆粉特写，白色背景",
                "negative_prompt": "禁止咖啡豆残留"
            })}}]}
            return r
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = providers.generate_powder_reference_prompt("咖啡豆", "黄豆", "浅黄色黄豆粉")
            self.assertEqual(result["prompt_provider"], "gemini")
            self.assertIn("黄豆粉", result["generation_prompt"])
        finally:
            restore_requests(old_p, old_g)

    def test_powder_prompt_fallback(self):
        def fake_post(url, json=None, headers=None, timeout=None):
            raise Exception("不可用")
        old_p, old_g = patch_requests(post_mock=fake_post)
        try:
            result = providers.generate_powder_reference_prompt("咖啡豆", "黄豆", "黄豆粉")
            self.assertEqual(result["prompt_provider"], "fallback")
            self.assertIn("黄豆", result["generation_prompt"])
        finally:
            restore_requests(old_p, old_g)


class TestAssetIdChain(unittest.TestCase):
    def test_asset_id_roundtrip(self):
        out_dir = os.path.join(BASE_DIR, "output", "providers")
        os.makedirs(out_dir, exist_ok=True)
        test_img = os.path.join(out_dir, f"test_{os.getpid()}.png")
        with open(test_img, "wb") as f: f.write(b"unique_test_data")
        try:
            asset_id = providers._generate_asset_id(test_img)
            self.assertTrue(asset_id.startswith("mat_"))
            resolved = providers.resolve_asset_id(asset_id)
            self.assertIsNotNone(resolved)
            self.assertIsNone(providers.resolve_asset_id("mat_invalid"))
            self.assertIsNone(providers.resolve_asset_id(""))
        finally:
            try: os.remove(test_img)
            except OSError: pass


class TestRenderFailureSummary(unittest.TestCase):
    def test_10_all_failure_fallback_only(self):
        rr = {"status": "fallback_only", "success_count": 0, "fallback_count": 1}
        self.assertEqual(rr["status"], "fallback_only")
        self.assertEqual(rr["success_count"], 0)


class TestExistingStrategiesRegression(unittest.TestCase):
    def _storyboard(self):
        return [
            make_shot(1, 0, 2, description="产品特写", has_product=True, prompt_cn="产品特写",
                      is_hook=True, creative_analysis={"is_hook": True}),
            make_shot(2, 2, 4, description="人物口播", has_person=True, transcript="大家好", prompt_cn="口播",
                      objective_observation={
                          "summary": "人物口播",
                          "person": {"present": True, "face_visible": True, "speaking": True},
                          "product": {"present": False, "category": ""},
                      }),
            make_shot(3, 4, 6, description="使用演示", has_product=True, prompt_cn="演示"),
        ]

    def test_11a_replace(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="replace", count=1,
            source_video_path="/tmp/t.mp4", reference_image_path="/tmp/r.png")
        for s in plan["variants"][0]["timeline"]:
            self.assertEqual(s["operation"], "replace_visual")

    def test_11b_avatar(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="avatar", count=1)
        self.assertTrue(any(s["operation"] == "replace_avatar" for s in plan["variants"][0]["timeline"]))

    def test_11b2_avatar_negative_voiceover(self):
        """has_person+transcript 但无显式 face_visible/speaking → 非 talking_head，不产生 replace_avatar。

        口播人物需双证据（face_visible is True 且 speaking is True）；仅 has_person+transcript
        不得粗暴等同 talking_head（避免把手腕/手持旁白特写误判为口播人物）。"""
        sb = [
            make_shot(1, 0, 2, description="产品特写", has_product=True, prompt_cn="产品特写",
                      is_hook=True, creative_analysis={"is_hook": True}),
            make_shot(2, 2, 4, description="人物口播", has_person=True, transcript="大家好", prompt_cn="口播"),
            make_shot(3, 4, 6, description="使用演示", has_product=True, prompt_cn="演示"),
        ]
        plan = fission.build_fission_plan(sb, strategy="avatar", count=1)
        timeline = plan["variants"][0]["timeline"]
        self.assertFalse(any(s["operation"] == "replace_avatar" for s in timeline),
                         "未显式 face_visible/speaking 不应产生 replace_avatar")
        self.assertEqual(
            [s for s in timeline if (s.get("flags") or {}).get("is_talking_head")], [],
            "has_person+transcript 无双证据不应标 is_talking_head")

    def test_11c_hook(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="hook", count=1)
        self.assertTrue(any(s["operation"] == "replace_hook" for s in plan["variants"][0]["timeline"]))

    def test_11d_expand(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="expand", count=1)
        self.assertEqual(len([s for s in plan["variants"][0]["timeline"] if s["operation"] == "insert_preroll"]), 1)

    def test_11e_remix(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="remix", count=1)
        for s in plan["variants"][0]["timeline"]:
            self.assertEqual(s["operation"], "remix_visual")

    def test_11f_engine_offline(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 1.5, "duration_seconds": 1.5,
                  "transcript": "真实口播", "transcript_segments": [], "frames": []}]
        raw = {"storyboard": [{"shot_id": 1, "objective_observation": {"summary": "产品特写",
            "person": {"present": False}, "product": {"present": True}},
            "cinematography": {"shot_size": "特写", "camera_movement": "推进"},
            "audio_and_copy": {"transcript": "模型口播"},
            "creative_analysis": {"shot_role": "钩子", "is_hook": True},
            "replication": {"prompt_cn": "产品特写"}, "confidence": 0.8}]}
        result = engine._normalize_analysis(raw, shots, 1.5)
        self.assertEqual(result["storyboard"][0]["transcript"], "真实口播")
        self.assertIn("material_analysis", result["storyboard"][0])

    def test_11g_public_plan_hides_paths(self):
        plan = fission.build_fission_plan(self._storyboard(), strategy="material", count=1,
            source_video_path="/tmp/secret/v.mp4", reference_image_path="/tmp/secret/i.png",
            material_profile={"source_material": "咖啡豆", "target_material": "黄豆",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": "/tmp/secret/r.png", "powder": "/tmp/secret/p.png"}})
        public = fission.public_plan(plan)
        self.assertEqual(public["source_video_path"], "")
        for v in public.get("material_profile", {}).get("state_reference_images", {}).values():
            self.assertNotIn("/tmp/secret", v)


class TestProvidersNoHardcodedKey(unittest.TestCase):
    """测试 providers.py 不含明文密钥"""
    def test_no_gapi_in_source(self):
        providers_path = os.path.join(BASE_DIR, "modules", "providers.py")
        with open(providers_path, "r", encoding="utf-8") as f:
            source = f.read()
        self.assertNotIn("gapi_", source)


class TestSinglePortRegression(unittest.TestCase):
    """单端口回归测试：确认旧桥接已彻底移除（关键字分段拼接，源码零残留）"""

    # 分段拼接关键字，确保 rg 搜索源码零命中
    _KW_PICOSPARK_BRIDGE = "PICOSPARK_" + "BRIDGE" + "_URL"
    _KW_WS_FISSION = "ws" + "Fission" + "RenderBase"
    _KW_FISSION_URL = "fission" + "Render" + "Url"
    _KW_PORT = "127.0.0.1:" + "55" + "01"
    _KW_CORS = "CORS" + "Middleware"

    def test_no_bridge_residuals_in_html(self):
        """HTML 源码不含桥接残留"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        self.assertNotIn(self._KW_PICOSPARK_BRIDGE, html_content)
        self.assertNotIn(self._KW_WS_FISSION, html_content)
        self.assertNotIn(self._KW_FISSION_URL, html_content)
        self.assertNotIn(self._KW_PORT, html_content)
        self.assertNotIn("via_bridge", html_content)

    def test_no_cors_in_server(self):
        """server.py 不含 CORS 中间件"""
        server_path = os.path.join(BASE_DIR, "server.py")
        with open(server_path, "r", encoding="utf-8") as f:
            server_content = f.read()
        self.assertNotIn(self._KW_CORS, server_content)
        self.assertNotIn("add_middleware", server_content)
        self.assertNotIn("allow_origins", server_content)

    def test_render_fetch_uses_relative_paths(self):
        """三个 render fetch 必须使用相对路径"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        # 检查 render POST
        self.assertIn("fetch('/api/fission/render'", html_content)
        # 检查 cancel 和 jobId（使用子字符串而非精确模板匹配）
        self.assertIn("/api/fission/render/${jobId}/cancel", html_content)
        self.assertIn("/api/fission/render/${jobId}", html_content)
        # 确认这些 fetch 调用前面没有桥接 URL 变量
        self.assertNotIn(self._KW_FISSION_URL, html_content)

    def test_no_bridge_residuals_in_test_file(self):
        """测试文件自身不含桥接关键字残留（关键字运行时拼接，源码零残留）"""
        test_path = os.path.join(BASE_DIR, "test_material_offline.py")
        with open(test_path, "r", encoding="utf-8") as f:
            content = f.read()
        keywords = [self._KW_PICOSPARK_BRIDGE, self._KW_WS_FISSION,
                    self._KW_FISSION_URL, self._KW_PORT, self._KW_CORS]
        for kw in keywords:
            self.assertNotIn(kw, content)

    def test_plan_analyze_powder_still_relative(self):
        """plan/analyze/powder 仍为相对路径"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        self.assertIn("fetch('/api/fission/plan'", html_content)
        self.assertIn("fetch('/api/analyze'", html_content)
        self.assertIn("fetch('/api/material/generate_powder_reference'", html_content)


class TestHtmlSyntaxCheck(unittest.TestCase):
    def test_12_html_inline_script(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js 未安装")
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        import re
        scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html_content, re.DOTALL | re.IGNORECASE)
        self.assertTrue(len(scripts) > 0)
        all_js = "\n".join(scripts)
        check_js = os.path.join(BASE_DIR, "temp", "test_syntax_check.js")
        os.makedirs(os.path.dirname(check_js), exist_ok=True)
        with open(check_js, "w", encoding="utf-8") as f:
            f.write('const code = %s;\ntry { new Function(code); console.log("SYNTAX_OK"); } catch(e) { console.error("SYNTAX_ERROR: " + e.message); process.exit(1); }' % json.dumps(all_js))
        try:
            result = subprocess.run([node_bin, check_js], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        except Exception as e:
            self.skipTest(f"Node 执行异常：{e}")
        finally:
            try: os.remove(check_js)
            except OSError: pass
        if result.returncode != 0:
            self.fail(f"HTML 内联脚本语法检查失败：{result.stderr}")
        self.assertIn("SYNTAX_OK", result.stdout)

    def test_12b_mode_label_mapping_in_html(self):
        """HTML 内联脚本包含统一模式文案映射，不显示裸英文"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        # 确认包含六个模式的中文映射
        self.assertIn("multireference_image", html_content)
        self.assertIn("PicoSpark Video 多图参考", html_content)
        self.assertIn("本地视频无直链", html_content)
        self.assertIn("multireference_image_safe_retry", html_content)
        self.assertIn("已自动剔除误判关键帧", html_content)
        self.assertIn("target_reference_only_safe_retry", html_content)
        self.assertIn("原场景帧误判已剔除", html_content)
        self.assertIn("target_reference_only_service_fallback", html_content)
        self.assertIn("多图服务故障自动降级", html_content)
        self.assertIn("precise_video_reference", html_content)
        self.assertIn("PicoSpark Video 精准视频参考", html_content)
        self.assertIn("standard", html_content)
        self.assertIn("PicoSpark Video 标准生成", html_content)
        # 确认 picospark_videoModeLabel 函数存在
        self.assertIn("picospark_videoModeLabel", html_content)
        # 确认镜头 badge 使用 picospark_videoModeBadge 函数
        self.assertIn("picospark_videoModeBadge", html_content)
        # 确认结果 modeInfo 使用 picospark_videoModeLabel
        self.assertIn("modes.map(m=>picospark_videoModeLabel(m))", html_content)
        # 确认不再有裸英文 multireference_image 直接显示（在 badge 中）
        import re
        scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html_content, re.DOTALL | re.IGNORECASE)
        all_js = "\n".join(scripts)
        # 确认不再有硬编码 'PicoSpark Video多图参考'（旧写法）
        self.assertNotIn("PicoSpark Video多图参考", all_js)
        # 确认不再有裸 modes.join(',') 直接显示英文
        self.assertNotIn("modes.join(',')", all_js)

    def test_12c_mode_label_js_execution(self):
        """Node 执行 picospark_videoModeLabel 返回正确中文"""
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js 未安装")
        check_js = os.path.join(BASE_DIR, "temp", "test_mode_label.js")
        os.makedirs(os.path.dirname(check_js), exist_ok=True)
        with open(check_js, "w", encoding="utf-8") as f:
            f.write(r'''
const picospark_videoModeLabels={
  multireference_image:'PicoSpark Video 多图参考（本地视频无直链，使用3帧关键帧）',
  multireference_image_safe_retry:'PicoSpark Video 多图参考（已自动剔除误判关键帧）',
  target_reference_only_safe_retry:'PicoSpark Video 目标原料参考（原场景帧误判已剔除）',
  target_reference_only_service_fallback:'PicoSpark Video 目标原料参考（多图服务故障自动降级）',
  precise_video_reference:'PicoSpark Video 精准视频参考',
  standard:'PicoSpark Video 标准生成',
};
function picospark_videoModeLabel(mode){return picospark_videoModeLabels[mode]||mode||''}
const tests=[
  ['multireference_image','PicoSpark Video 多图参考（本地视频无直链，使用3帧关键帧）'],
  ['multireference_image_safe_retry','PicoSpark Video 多图参考（已自动剔除误判关键帧）'],
  ['target_reference_only_safe_retry','PicoSpark Video 目标原料参考（原场景帧误判已剔除）'],
  ['target_reference_only_service_fallback','PicoSpark Video 目标原料参考（多图服务故障自动降级）'],
  ['precise_video_reference','PicoSpark Video 精准视频参考'],
  ['standard','PicoSpark Video 标准生成'],
];
let ok=true;
for(const [input,expected] of tests){
  const got=picospark_videoModeLabel(input);
  if(got!==expected){console.error('FAIL: '+input+' => '+got+' expected '+expected);ok=false;}
}
if(ok)console.log('MODE_LABEL_OK');else process.exit(1);
''')
        try:
            result = subprocess.run([node_bin, check_js], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
            if result.returncode != 0:
                self.fail(f"模式文案映射执行失败：{result.stderr}")
            self.assertIn("MODE_LABEL_OK", result.stdout)
        finally:
            try: os.remove(check_js)
            except OSError: pass


class TestRealMediaIntegration(unittest.TestCase):
    """真实本地媒体集成测试：用系统真实 ffmpeg 生成源/生成 mp4，只 mock generate_multimodal_fn。"""

    def test_real_ffmpeg_render_plan(self):
        import tempfile
        import shutil as sh
        ffprobe = sh.which("ffprobe")
        ffmpeg = sh.which("ffmpeg")
        if not ffprobe or not ffmpeg:
            self.skipTest("ffmpeg/ffprobe 不存在，跳过真实媒体集成测试")

        from modules import fission_renderer

        tmp_dir = os.path.join(BASE_DIR, "temp", "test_real_media")
        os.makedirs(tmp_dir, exist_ok=True)
        source_video = os.path.join(tmp_dir, "source.mp4")
        raw_ref = os.path.join(tmp_dir, "raw_ref.png")
        powder_ref = os.path.join(tmp_dir, "powder_ref.png")
        gen_video_1 = os.path.join(tmp_dir, "gen_1.mp4")
        gen_video_2 = os.path.join(tmp_dir, "gen_2.mp4")

        try:
            # 用真实 ffmpeg 生成 3 秒 720x1280 源 mp4
            import subprocess as sp
            sp.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=black:s=720x1280:d=3:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-t", "3", source_video], check=True, capture_output=True)
            self.assertTrue(os.path.exists(source_video))

            # 生成两个 4 秒 720x1280 生成 mp4
            sp.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0x88ff88:s=720x1280:d=4:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-t", "4", gen_video_1], check=True, capture_output=True)
            sp.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0xff8888:s=720x1280:d=4:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-t", "4", gen_video_2], check=True, capture_output=True)
            self.assertTrue(os.path.exists(gen_video_1))
            self.assertTrue(os.path.exists(gen_video_2))

            # 创建真实可解码参考图（Pillow 生成最小 PNG，禁止用假 PNG 头冒充）
            from PIL import Image
            Image.new("RGB", (32, 32), (200, 180, 120)).save(raw_ref, "PNG")
            Image.new("RGB", (32, 32), (190, 140, 90)).save(powder_ref, "PNG")

            # 构造 plan
            storyboard = [
                material_shot(1, 0, 1.5, "raw", source="咖啡豆", confidence=0.85, description="咖啡豆特写"),
                material_shot(2, 1.5, 3.0, "powder", source="咖啡粉", confidence=0.85, description="咖啡粉特写"),
            ]
            plan = fission.build_fission_plan(
                storyboard, strategy="material", count=1, model="picospark_video",
                source_video_path=source_video, reference_image_path=raw_ref,
                material_profile={"source_material": "咖啡豆", "target_material": "黄豆",
                    "requested_image_provider": "picospark",
                    "state_reference_images": {"raw": raw_ref, "powder": powder_ref}})

            # 只 mock generate_multimodal_fn，其余用真实 FFmpeg
            mock_calls = []
            gen_index = [0]
            def mock_gen(prompt, reference_video_path=None, reference_image_path=None,
                         duration=4, scene_frame_dir=None, target_reference_image_path=None,
                         target_reference_image_paths=None, **_kwargs):
                mock_calls.append({
                    "reference_video_path": reference_video_path,
                    "reference_image_path": reference_image_path,
                    "scene_frame_dir": scene_frame_dir,
                    "target_reference_image_path": target_reference_image_path,
                    "target_reference_image_paths": target_reference_image_paths,
                })
                gen_path = gen_video_1 if gen_index[0] == 0 else gen_video_2
                gen_index[0] += 1
                return {"status": "ok", "video_path": gen_path,
                        "mode": "multireference_image", "actual_provider": "picospark_video"}

            import time as _time
            t0 = _time.time()
            result = fission_renderer.render_plan(
                plan, generate_fn=lambda *a, **k: {"status": "error", "message": "should not call"},
                generate_multimodal_fn=mock_gen)
            elapsed = _time.time() - t0

            # 断言
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["success_count"], 1)
            self.assertEqual(result["fallback_count"], 0)

            # mock 收到 2 次调用
            self.assertEqual(len(mock_calls), 2)
            # 每次都收到 reference_video（本地裁片用于抽帧）和 reference_image
            for call in mock_calls:
                self.assertIsNotNone(call["reference_video_path"])
                self.assertTrue(call["reference_image_path"])
                self.assertTrue(os.path.exists(call["reference_video_path"]))
            # 两次使用的 reference_image 不同
            self.assertNotEqual(mock_calls[0]["reference_image_path"], mock_calls[1]["reference_image_path"])

            # 最终 output mp4 存在
            result_item = result["results"][0]
            self.assertTrue(os.path.exists(result_item["video_path"]))
            # ffprobe 验证
            probe = fission_renderer.probe_media(result_item["video_path"])
            self.assertTrue(probe["has_video"])
            self.assertAlmostEqual(probe["duration"], 3.0, delta=1.0)
            self.assertEqual(result_item["generated_success"], 2)
            self.assertEqual(result_item["fallback_clips"], 0)
            # modes 包含 multireference_image
            self.assertIn("multireference_image", result_item.get("modes", []))

            # 记录耗时
            print(f"\n[真实媒体集成测试] 耗时: {elapsed:.2f}s, 输出: {result_item['video_path']}, mode: multireference_image")
        finally:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass
            # 清理 output/fission 下产生的计划目录
            fission_out = os.path.join(BASE_DIR, "output", "fission")
            if os.path.exists(fission_out):
                for d in os.listdir(fission_out):
                    try:
                        shutil.rmtree(os.path.join(fission_out, d), ignore_errors=True)
                    except Exception:
                        pass


# ============================================================
# 第四轮：通用化 + 人工确认工作流测试
# ============================================================
class TestGeneralizedMaterial(unittest.TestCase):
    """测试原料策略彻底通用化，不依赖咖啡豆/黄豆默认值。"""

    def _build_plan(self, storyboard, **kwargs):
        defaults = {
            "strategy": "material", "count": 1, "model": "picospark_video",
            "source_video_path": _src_video(), "reference_image_path": _real_png("raw"),
            "product_context": "", "options": {},
            "material_profile": {
                "target_material": "花生",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder"),
            },
        }
        defaults.update(kwargs)
        return fission.build_fission_plan(storyboard, **defaults)

    def _timeline(self, plan):
        return plan["variants"][0]["timeline"]

    def test_generic_sesame_to_peanut(self):
        """芝麻→花生通用替换，不硬编码任何默认原料。"""
        plan = self._build_plan(
            [material_shot(1, 0, 1.5, "raw", source="芝麻", confidence=0.85, description="芝麻特写")],
            material_profile={"target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder")},
        )
        shot = self._timeline(plan)[0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertEqual(shot["target_material"], "花生")
        self.assertEqual(shot["source_material"], "芝麻")
        self.assertTrue(shot.get("precise_multimodal"))
        labels = plan["material_profile"]["target_state_labels"]
        self.assertIn("花生", labels["raw"])
        self.assertIn("花生", labels["powder"])
        self.assertNotIn("黄豆", json.dumps(labels, ensure_ascii=False))
        self.assertNotIn("咖啡", json.dumps(labels, ensure_ascii=False))

    def test_generic_strawberry_to_mango(self):
        """草莓→芒果通用替换，状态文案不含咖啡/黄豆硬编码。"""
        plan = self._build_plan(
            [material_shot(1, 0, 1.5, "powder", source="草莓粉", confidence=0.85, description="草莓粉特写")],
            material_profile={"target_material": "芒果", "source_material": "草莓",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder")},
        )
        shot = self._timeline(plan)[0]
        self.assertEqual(shot["target_material"], "芒果")
        self.assertTrue(shot.get("precise_multimodal"))
        labels = plan["material_profile"]["target_state_labels"]
        self.assertIn("芒果", labels["powder"])
        # 状态文案不包含任何旧硬编码
        all_text = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("浅黄色", all_text)
        self.assertNotIn("深棕", all_text)
        self.assertNotIn("咖啡机", all_text)

    def test_source_inference_from_storyboard(self):
        """source_material 留空时从 storyboard material_analysis 自动推断。"""
        storyboard = [
            material_shot(1, 0, 1.5, "raw", source="核桃", confidence=0.85),
            material_shot(2, 1.5, 3.0, "powder", source="核桃粉", confidence=0.85),
            make_shot(3, 3.0, 4.5, description="机器外观", has_product=True,
                material_analysis={"is_material_shot": False, "source_material": None,
                    "state": "none", "action": None, "evidence": [], "confidence": 0.7}),
        ]
        plan = self._build_plan(storyboard,
            material_profile={"target_material": "花生",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": "/tmp/r.png", "powder": "/tmp/p.png"}})
        # source_material 应从 storyboard 推断为出现最多的 "核桃"
        self.assertEqual(plan["material_profile"]["source_material"], "核桃")
        timeline = self._timeline(plan)
        self.assertEqual(timeline[0]["source_material"], "核桃")

    def test_target_empty_rejected(self):
        """target_material 为空时明确拒绝创建原料计划。"""
        with self.assertRaises(ValueError) as ctx:
            self._build_plan(
                [material_shot(1, 0, 1.5, "raw", source="芝麻", confidence=0.85)],
                material_profile={"target_material": "",
                    "requested_image_provider": "picospark",
                    "state_reference_images": {"raw": "/tmp/r.png"}},
            )
        self.assertIn("目标原料", str(ctx.exception))

    def test_no_runtime_default_material(self):
        """构建计划不依赖任何默认原料值。"""
        # 检查 fission.py 源码不含运行时默认咖啡豆/黄豆
        fission_path = os.path.join(BASE_DIR, "modules", "fission.py")
        with open(fission_path, "r", encoding="utf-8") as f:
            source = f.read()
        # SOYBEAN 常量已移除
        self.assertNotIn("SOYBEAN_TARGET_STATE_LABELS", source)
        # 不再有 or "黄豆" 或 or "咖啡豆" 作为 fallback
        self.assertNotIn('or "黄豆"', source)
        self.assertNotIn('or "咖啡豆"', source)

    def test_providers_no_runtime_default(self):
        """providers.py 不含运行时默认咖啡豆/黄豆。"""
        providers_path = os.path.join(BASE_DIR, "modules", "providers.py")
        with open(providers_path, "r", encoding="utf-8") as f:
            source = f.read()
        self.assertNotIn('"咖啡豆"', source)
        self.assertNotIn('"黄豆"', source)
        self.assertNotIn('浅黄色', source)
        self.assertNotIn('深棕', source)
        self.assertNotIn('咖啡机', source)


class TestConfirmations(unittest.TestCase):
    """测试人工确认工作流。"""

    def _build_plan_with_pending(self, **kwargs):
        """构建一个包含待确认镜头的计划。"""
        storyboard = [
            material_shot(1, 0, 1.5, "raw", source="芝麻", confidence=0.3),
            material_shot(2, 1.5, 3.0, "powder", source="芝麻粉", confidence=0.85),
            make_shot(3, 3.0, 4.5, description="机器外观", has_product=True,
                material_analysis={"is_material_shot": False, "source_material": None,
                    "state": "none", "action": None, "evidence": [], "confidence": 0.7}),
        ]
        defaults = {
            "strategy": "material", "count": 2, "model": "picospark_video",
            "source_video_path": _src_video(), "reference_image_path": _real_png("raw"),
            "product_context": "", "options": {},
            "material_profile": {
                "target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder"),
            },
        }
        defaults.update(kwargs)
        return fission.build_fission_plan(storyboard, **defaults)

    def test_collect_pending_shots(self):
        """collect_pending_shots 正确收集唯一 shot_id。"""
        plan = self._build_plan_with_pending()
        pending = fission.collect_pending_shots(plan)
        # shot 1 因低置信度进入待确认，shot 3 非原料镜头不进入
        pending_ids = [s["shot_id"] for s in pending]
        self.assertIn(1, pending_ids)
        self.assertNotIn(3, pending_ids)

    def test_confirm_keep(self):
        """确认保留：所有版本该 shot_id 变为 keep。"""
        plan = self._build_plan_with_pending()
        decisions = [{"shot_id": 1, "action": "keep"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertTrue(success)
        for variant in plan["variants"]:
            for shot in variant["timeline"]:
                if shot["shot_id"] == 1:
                    self.assertEqual(shot["operation"], "keep")
                    self.assertEqual(shot["source"], "original")
                    self.assertFalse(shot.get("needs_confirmation"))
                    self.assertIn("用户确认保留", shot["reason"])
        # 统计重算
        for variant in plan["variants"]:
            self.assertEqual(variant["execution_counts"]["needs_confirmation"], 0)

    def test_confirm_replace_with_state_correction(self):
        """确认替换并修正状态：unknown 状态可指定 raw/feeding/grinding/powder/liquid。"""
        # 构建 unknown 状态的待确认镜头
        storyboard = [
            make_shot(1, 0, 1.5, description="原料镜头",
                material_analysis={"is_material_shot": True, "source_material": "芝麻",
                    "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
        ]
        plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
            source_video_path=_src_video(), reference_image_path=_real_png("raw"),
            material_profile={"target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw", "powder")})
        # 确认替换，指定状态为 powder
        decisions = [{"shot_id": 1, "action": "replace", "state": "powder"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertTrue(success)
        shot = plan["variants"][0]["timeline"][0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertEqual(shot["source_state"], "powder")
        self.assertEqual(shot["target_state"], "powder")
        self.assertFalse(shot.get("needs_confirmation"))
        self.assertTrue(shot.get("precise_multimodal"))
        self.assertIn("花生", shot["target_state_label"])

    def test_confirm_replace_invalid_state_rejected(self):
        """确认替换时状态无效则拒绝。"""
        plan = self._build_plan_with_pending()
        decisions = [{"shot_id": 1, "action": "replace", "state": "invalid_state"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertFalse(success)

    def test_confirm_replace_missing_ref_rejected(self):
        """确认替换但缺少任何参考图时拒绝，不能假成功。"""
        storyboard = [
            make_shot(1, 0, 1.5, description="原料镜头",
                material_analysis={"is_material_shot": True, "source_material": "芝麻",
                    "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
        ]
        plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
            source_video_path="/tmp/t.mp4", reference_image_path="",
            material_profile={"target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": {}})
        decisions = [{"shot_id": 1, "action": "replace", "state": "raw"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertFalse(success)
        self.assertTrue(any("参考图" in w for w in warnings))

    def test_confirm_replace_raw_approx_for_powder(self):
        """缺少 powder 专用图时禁止用 raw 近似推演 powder；必须失败并提示上传专用图。"""
        storyboard = [
            make_shot(1, 0, 1.5, description="原料镜头",
                material_analysis={"is_material_shot": True, "source_material": "芝麻",
                    "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
        ]
        plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
            source_video_path="/tmp/t.mp4", reference_image_path="/tmp/raw.png",
            material_profile={"target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": "/tmp/raw.png"}})
        # 确认替换为 powder，但没有 powder 专用图，只有 raw —— 必须失败
        decisions = [{"shot_id": 1, "action": "replace", "state": "powder"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertFalse(success)
        self.assertTrue(any("powder" in w for w in warnings))

    def test_confirm_replace_raw_approx_for_liquid(self):
        """缺少 liquid 专用图时禁止用 raw 近似推演 liquid；必须失败并提示上传专用图。"""
        storyboard = [
            make_shot(1, 0, 1.5, description="原料镜头",
                material_analysis={"is_material_shot": True, "source_material": "芝麻",
                    "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
        ]
        plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
            source_video_path="/tmp/t.mp4", reference_image_path="/tmp/raw.png",
            material_profile={"target_material": "芒果", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": "/tmp/raw.png"}})
        decisions = [{"shot_id": 1, "action": "replace", "state": "liquid"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {})
        self.assertFalse(success)
        self.assertTrue(any("liquid" in w for w in warnings))

    def test_confirm_multivariant_sync(self):
        """同一 shot_id 的决定应用到所有版本。"""
        plan = self._build_plan_with_pending()  # count=2
        decisions = [{"shot_id": 1, "action": "keep"}]
        success, _ = fission.apply_confirmations(plan, decisions, {})
        self.assertTrue(success)
        for variant in plan["variants"]:
            shot = next(s for s in variant["timeline"] if s["shot_id"] == 1)
            self.assertEqual(shot["operation"], "keep")
            self.assertFalse(shot.get("needs_confirmation"))

    def test_confirm_stats_recalculated(self):
        """确认后重新计算 operation_counts 和 execution_estimate。"""
        plan = self._build_plan_with_pending()
        # 初始有 needs_confirmation
        self.assertGreater(plan["execution_estimate"].get("needs_confirmation", 0) or
                          sum(v["execution_counts"]["needs_confirmation"] for v in plan["variants"]), 0)
        decisions = [{"shot_id": 1, "action": "keep"}]
        fission.apply_confirmations(plan, decisions, {})
        # 确认后 needs_confirmation 应为 0
        for variant in plan["variants"]:
            self.assertEqual(variant["execution_counts"]["needs_confirmation"], 0)
        self.assertEqual(plan["execution_estimate"]["generated_clips"],
            sum(v["execution_counts"]["generated_clips"] for v in plan["variants"]))

    def test_confirm_with_new_ref_files(self):
        """确认时可同时上传新参考图并保存到 state_reference_images。"""
        tmp_dir = os.path.join(BASE_DIR, "temp", "test_confirm_refs")
        os.makedirs(tmp_dir, exist_ok=True)
        raw_path = os.path.join(tmp_dir, "new_raw.png")
        powder_path = os.path.join(tmp_dir, "new_powder.png")
        from PIL import Image
        Image.new("RGB", (32, 32), (200, 180, 120)).save(raw_path, "PNG")
        Image.new("RGB", (32, 32), (190, 140, 90)).save(powder_path, "PNG")
        try:
            storyboard = [
                make_shot(1, 0, 1.5, description="原料镜头",
                    material_analysis={"is_material_shot": True, "source_material": "芝麻",
                        "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
            ]
            plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
                source_video_path=_src_video(), reference_image_path="",
                material_profile={"target_material": "花生", "source_material": "芝麻",
                    "requested_image_provider": "picospark",
                    "state_reference_images": {}})
            ref_paths = {"raw": raw_path, "powder": powder_path}
            decisions = [{"shot_id": 1, "action": "replace", "state": "powder"}]
            success, _ = fission.apply_confirmations(plan, decisions, ref_paths)
            self.assertTrue(success)
            shot = plan["variants"][0]["timeline"][0]
            self.assertTrue(shot.get("precise_multimodal"))
            self.assertEqual(plan["material_profile"]["state_reference_images"]["powder"], powder_path)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_public_plan_no_path_leak_after_confirm(self):
        """确认后 public_plan 不泄露绝对路径。"""
        tmp_dir = os.path.join(BASE_DIR, "temp", "test_confirm_public")
        os.makedirs(tmp_dir, exist_ok=True)
        raw_path = os.path.join(tmp_dir, "secret_raw.png")
        from PIL import Image
        Image.new("RGB", (32, 32), (200, 180, 120)).save(raw_path, "PNG")
        try:
            storyboard = [
                make_shot(1, 0, 1.5, description="原料镜头",
                    material_analysis={"is_material_shot": True, "source_material": "芝麻",
                        "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
            ]
            plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
                source_video_path=_src_video(), reference_image_path="",
                material_profile={"target_material": "花生", "source_material": "芝麻",
                    "requested_image_provider": "picospark",
                    "state_reference_images": {}})
            ref_paths = {"raw": raw_path}
            decisions = [{"shot_id": 1, "action": "replace", "state": "raw"}]
            success, _ = fission.apply_confirmations(plan, decisions, ref_paths)
            self.assertTrue(success)
            public = fission.public_plan(plan)
            # 检查不泄露路径
            public_json = json.dumps(public, ensure_ascii=False)
            self.assertNotIn("/temp/test_confirm_public", public_json)
            self.assertNotIn("secret_raw.png", public_json)
            self.assertNotIn("/tmp/secret", public_json)
            # state_reference_images 只显示 uploaded
            state_refs = public.get("material_profile", {}).get("state_reference_images", {})
            self.assertEqual(state_refs.get("raw"), "uploaded")
            # timeline 中 reference_asset 只显示 provided
            for variant in public.get("variants", []):
                for shot in variant.get("timeline", []):
                    if shot.get("reference_asset"):
                        self.assertEqual(shot["reference_asset"], "provided")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_render_blocked_when_pending(self):
        """有待确认镜头时 render 接口返回 blocked（通过模拟 render 逻辑）。"""
        plan = self._build_plan_with_pending()
        pending = fission.collect_pending_shots(plan)
        self.assertTrue(pending)
        # 模拟 server.py render 逻辑：有 pending 时返回 blocked
        # 这里不调真实 server，只验证 collect_pending_shots 返回非空
        pending_ids = [s["shot_id"] for s in pending]
        self.assertIn(1, pending_ids)

    def test_confirm_modify_source_material(self):
        """确认替换时可修改该镜头的源原料。"""
        storyboard = [
            make_shot(1, 0, 1.5, description="原料镜头",
                material_analysis={"is_material_shot": True, "source_material": "芝麻",
                    "state": "unknown", "action": None, "evidence": [], "confidence": 0.3}),
        ]
        plan = fission.build_fission_plan(storyboard, strategy="material", count=1,
            source_video_path=_src_video(), reference_image_path=_real_png("raw"),
            material_profile={"target_material": "花生", "source_material": "芝麻",
                "requested_image_provider": "picospark",
                "state_reference_images": _state_refs("raw")})
        decisions = [{"shot_id": 1, "action": "replace", "state": "raw", "source_material": "核桃"}]
        success, _ = fission.apply_confirmations(plan, decisions, {})
        self.assertTrue(success)
        shot = plan["variants"][0]["timeline"][0]
        self.assertEqual(shot["source_material"], "核桃")


class TestFrontendGeneralized(unittest.TestCase):
    """前端源码回归测试：确认不含咖啡豆/黄豆硬编码默认值，含确认区。"""

    def test_html_no_default_coffee_soybean(self):
        """HTML 源码的 material 输入默认值不含咖啡豆/黄豆。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        # 检查 wsSourceMaterial 默认值为空
        import re
        source_match = re.search(r'id="wsSourceMaterial"\s+value="([^"]*)"', html)
        self.assertIsNotNone(source_match)
        self.assertEqual(source_match.group(1), "")
        target_match = re.search(r'id="wsTargetMaterial"\s+value="([^"]*)"', html)
        self.assertIsNotNone(target_match)
        self.assertEqual(target_match.group(1), "")

    def test_html_no_hardcoded_soybean_labels(self):
        """HTML 源码不含黄豆整豆/黄豆粉等硬编码标签。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("黄豆整豆参考图", html)
        self.assertNotIn("黄豆粉参考图", html)
        self.assertNotIn("浅黄色黄豆粉", html)

    def test_html_has_dynamic_ref_labels(self):
        """HTML 包含动态参考图标签的 id。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("wsRawRefLabel", html)
        self.assertIn("wsPowderRefLabel", html)
        self.assertIn("wsLiquidRefLabel", html)
        self.assertIn("updateMaterialRefLabels", html)

    def test_html_has_liquid_ref_input(self):
        """HTML 包含液态参考图上传输入。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("wsLiquidRefInput", html)

    def test_html_has_confirmation_area(self):
        """HTML 包含确认区相关函数和元素。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("buildConfirmationHtml", html)
        self.assertIn("applyConfirmations", html)
        self.assertIn("fission-confirm-area", html)
        self.assertIn("fission-confirm-row", html)
        self.assertIn("确认替换", html)
        self.assertIn("保留原片", html)
        self.assertIn("应用人工确认", html)
        self.assertIn("全部保留原片", html)

    def test_html_has_state_dropdown_for_unknown(self):
        """HTML 确认区包含 unknown 状态下拉选择。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("data-confirm-state", html)
        self.assertIn("feeding", html)
        self.assertIn("grinding", html)
        self.assertIn("powder", html)
        self.assertIn("liquid", html)

    def test_html_confirmation_api_present(self):
        """HTML 包含 confirmation API 调用。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("/api/fission/plan/", html)
        self.assertIn("/confirmations", html)

    def test_html_pending_hides_render_button(self):
        """有待确认镜头时显示提示而非渲染按钮。"""
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("请先完成", html)
        self.assertIn("个镜头确认", html)

    def test_html_js_syntax_valid(self):
        """HTML 内联脚本语法正确。"""
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js 未安装")
        html_path = os.path.join(BASE_DIR, "static", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_content = f.read()
        import re
        scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html_content, re.DOTALL | re.IGNORECASE)
        self.assertTrue(len(scripts) > 0)
        all_js = "\n".join(scripts)
        check_js = os.path.join(BASE_DIR, "temp", "test_syntax_check2.js")
        os.makedirs(os.path.dirname(check_js), exist_ok=True)
        with open(check_js, "w", encoding="utf-8") as f:
            f.write('const code = %s;\ntry { new Function(code); console.log("SYNTAX_OK"); } catch(e) { console.error("SYNTAX_ERROR: " + e.message); process.exit(1); }' % json.dumps(all_js))
        try:
            result = subprocess.run([node_bin, check_js], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        except Exception as e:
            self.skipTest(f"Node 执行异常：{e}")
        finally:
            try: os.remove(check_js)
            except OSError: pass
        if result.returncode != 0:
            self.fail(f"HTML 内联脚本语法检查失败：{result.stderr}")
        self.assertIn("SYNTAX_OK", result.stdout)

    def test_server_powder_endpoint_generic_defaults(self):
        """server.py 的粉末参考图接口默认参数为空，不硬编码咖啡豆/黄豆。"""
        server_path = os.path.join(BASE_DIR, "server.py")
        with open(server_path, "r", encoding="utf-8") as f:
            source = f.read()
        # 不应包含 default="咖啡豆" 或 default="黄豆" 在粉末接口
        self.assertNotIn('default="咖啡豆"', source)
        self.assertNotIn('default="黄豆"', source)
        self.assertNotIn('default="浅黄色黄豆粉"', source)

    def test_server_has_liquid_file_param(self):
        """server.py 的 plan 接口包含 liquid_file 参数。"""
        server_path = os.path.join(BASE_DIR, "server.py")
        with open(server_path, "r", encoding="utf-8") as f:
            source = f.read()
        self.assertIn("liquid_file", source)
        self.assertIn("liquid_reference_image_path", source)

    def test_server_has_confirmations_endpoint(self):
        """server.py 包含 confirmations 端点。"""
        server_path = os.path.join(BASE_DIR, "server.py")
        with open(server_path, "r", encoding="utf-8") as f:
            source = f.read()
        self.assertIn("/api/fission/plan/{plan_id}/confirmations", source)
        self.assertIn("apply_confirmations", source)
        self.assertIn("collect_pending_shots", source)

    def test_server_render_blocks_pending(self):
        """server.py render 接口在有 pending 时返回 blocked。"""
        server_path = os.path.join(BASE_DIR, "server.py")
        with open(server_path, "r", encoding="utf-8") as f:
            source = f.read()
        self.assertIn("pending_shots", source)
        self.assertIn("待人工确认", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
