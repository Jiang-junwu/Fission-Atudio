"""PicoSpark 异步视频生成路径聚焦离线测试。

覆盖用户硬性要求：
1. 垂直项目固定 payload：duration=5 / resolution=720p / ratio=9:16 / generateAudio=false，不传 model
2. first_frame inputs 格式（type=image_url, image_url.url=data URL, role=first_frame），不发送参考视频
3. POST 单次提交：超时/5xx/畸形/无 taskId → submission_unknown，零隐藏重提
4. taskId 在首次 GET 前已原子持久化
5. 恢复：零 POST，按已保存 taskId GET
6. 轮询最大次数/绝对截止时间终止（无无限循环）
7. completed 下载到本地且非空
8. 5s 生成片裁回原镜头时长（~3.33s / 4.04s）
9. 原始音轨复用策略（generateAudio=false，renderer 复用源音）
10. 无密钥/base64/prompt 泄漏（日志/记录/响应）
11. strict_no_fallback + 人脸安全门保留

不发起真实付费调用（mock requests / generate seam）；用真实 FFmpeg 验证裁剪/音轨。
"""
import os
import sys
import io
import json
import time
import base64
import unittest
import contextlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_strict_fallback_offline import (
    _skip_no_ffmpeg, _test_tmpdir, _make_test_video, _make_test_video_with_audio, _make_test_image,
)
from test_product_object_gate_offline import _product_object_shot

import modules.providers as _pv
from modules.providers import (
    PicoSparkVideoProvider, PicoSparkVideoTask, generate_picospark_shot_video,
)

FAKE_KEY = "user_2044005440009797632.testsecret123"
FAKE_USER_ID = "2044005440009797632"


class _MockResp:
    def __init__(self, status_code=200, json_data=None, content=b""):
        self.status_code = status_code
        self._json = json_data or {}
        self.content = content

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")


class _ProviderEnvMixin:
    def setUpEnv(self):
        self._orig_env = dict(os.environ)
        os.environ["PICOSPARK_API_KEY"] = FAKE_KEY
        self._orig_post = _pv.requests.post
        self._orig_get = _pv.requests.get

    def tearDownEnv(self):
        _pv.requests.post = self._orig_post
        _pv.requests.get = self._orig_get
        os.environ.clear()
        os.environ.update(self._orig_env)


# ============================================================
# 1 & 2. 固定 payload + first_frame inputs 格式（不发送参考视频/model）
# ============================================================
class TestPayloadAndFirstFrame(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_exact_vertical_payload_with_first_frame(self):
        tmp = _test_tmpdir("pico_payload_")
        ff = os.path.join(tmp, "ff.png")
        _make_test_image(ff)
        p = PicoSparkVideoProvider()
        self.assertEqual(p.user_id, FAKE_USER_ID)
        payload = p.build_payload("a product video", first_frame_path=ff)
        # 固定垂直参数
        self.assertEqual(payload["duration"], 5)
        self.assertEqual(payload["resolution"], "720p")
        self.assertEqual(payload["ratio"], "9:16")
        self.assertEqual(payload["generateAudio"], False)
        # 不传 model（除非显式配置）
        self.assertNotIn("model", payload)
        # 不发送参考视频/参考图集
        self.assertNotIn("referenceImages", payload)
        self.assertNotIn("referenceVideo", payload)
        self.assertNotIn("imageInputs", payload)
        # first_frame inputs 格式
        inp = payload["inputs"]
        self.assertEqual(len(inp), 1)
        self.assertEqual(inp[0]["type"], "image_url")
        self.assertEqual(inp[0]["role"], "first_frame")
        url = inp[0]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"), "first_frame 必须为 data URL")

    def test_no_inputs_without_first_frame(self):
        p = PicoSparkVideoProvider()
        payload = p.build_payload("a video")
        self.assertNotIn("inputs", payload)
        self.assertEqual(payload["generateAudio"], False)
        self.assertEqual(payload["ratio"], "9:16")


# ============================================================
# 3. POST 单次提交：504/5xx/超时/畸形/无 taskId → submission_unknown，零重提
# ============================================================
class TestSubmitSingleAttempt(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def _provider(self):
        return PicoSparkVideoProvider()

    def test_504_single_post_submission_unknown(self):
        calls = []
        def mp(url, json=None, headers=None, timeout=None, **kw):
            calls.append(url)
            return _MockResp(504)
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(len(calls), 1, "504 不得重提，POST 恰好 1 次")
        self.assertEqual(r["submission_state"], "submission_unknown")
        self.assertFalse(r["taskId"])

    def test_5xx_single_post_submission_unknown(self):
        calls = []
        def mp(url, json=None, headers=None, timeout=None, **kw):
            calls.append(url)
            return _MockResp(503)
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(len(calls), 1)
        self.assertEqual(r["submission_state"], "submission_unknown")

    def test_timeout_single_post_submission_unknown(self):
        import requests
        calls = []
        def mp(url, json=None, headers=None, timeout=None, **kw):
            calls.append(url)
            raise requests.exceptions.ReadTimeout("read timed out")
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(len(calls), 1, "超时不得重提，POST 恰好 1 次")
        self.assertEqual(r["submission_state"], "submission_unknown")

    def test_malformed_no_taskid_submission_unknown(self):
        calls = []
        def mp(url, json=None, headers=None, timeout=None, **kw):
            calls.append(url)
            return _MockResp(200, json_data={"data": {}})
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(len(calls), 1)
        self.assertEqual(r["submission_state"], "submission_unknown")

    def test_non_json_submission_unknown(self):
        calls = []
        class _Bad:
            status_code = 200
            def json(self_):
                raise ValueError("not json")
        def mp(url, json=None, headers=None, timeout=None, **kw):
            calls.append(url)
            return _Bad()
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(len(calls), 1)
        self.assertEqual(r["submission_state"], "submission_unknown")

    def test_success_returns_taskid(self):
        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_OK"}})
        _pv.requests.post = mp
        r = self._provider().submit("p")
        self.assertEqual(r["submission_state"], "submitted")
        self.assertEqual(r["taskId"], "T_OK")


# ============================================================
# 4. taskId 在首次 GET 前已原子持久化
# ============================================================
class TestTaskIdPersistedBeforeGet(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_taskid_persisted_before_first_get(self):
        tmp = _test_tmpdir("pico_persist_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        provider = PicoSparkVideoProvider()
        post_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            post_calls.append(1)
            return _MockResp(200, json_data={"data": {"taskId": "T_P"}})

        seen = []

        def mg(url, timeout=None, **kw):
            # 首次 GET：记录必须已含 taskId（提交后、轮询前持久化）
            try:
                with open(rec, encoding="utf-8") as f:
                    seen.append(json.load(f).get("task_id", ""))
            except Exception as e:
                seen.append(f"ERR:{e}")
            return _MockResp(200, json_data={"data": {"status": "failed", "result": {"error": "x"}}})

        _pv.requests.post = mp
        _pv.requests.get = mg
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", max_polls=2, deadline_seconds=30,
                                  sleep_fn=lambda s: None)
        task.submit_and_wait("prompt")
        self.assertEqual(post_calls, [1])
        self.assertTrue(seen, "GET 必须被调用")
        self.assertEqual(seen[0], "T_P", "taskId 必须在首次 GET 前已持久化")


# ============================================================
# 5. 恢复：零 POST，按已保存 taskId GET
# ============================================================
class TestResumeGetOnly(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def _write_record(self, rec, task_id, status, first_frame=""):
        now = int(time.time())
        with open(rec, "w", encoding="utf-8") as f:
            json.dump({
                "task_id": task_id, "provider": "picospark_video", "plan_id": "P1",
                "variant_id": 1, "shot_id": "S1", "payload_fingerprint": "x",
                "request_params": {}, "first_frame_path": first_frame, "scene_frame_path": "",
                "status": status, "poll_count": 3, "poll_deadline": now + 300,
                "created_at": now, "updated_at": now, "result_url": "", "result_path": "",
                "failure_stage": "", "error": "",
            }, f)

    def test_resume_zero_post_get_by_taskid(self):
        tmp = _test_tmpdir("pico_resume_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        self._write_record(rec, "T_RESUME", "polling")
        provider = PicoSparkVideoProvider()
        post_calls = []
        get_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            post_calls.append(url)
            return _MockResp(200)

        def mg(url, timeout=None, **kw):
            get_calls.append(url)
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
            return _MockResp(200, content=b"\x00\x00\x00\x18ftypmp4DATA")

        _pv.requests.post = mp
        _pv.requests.get = mg
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", sleep_fn=lambda s: None)
        result = task.resume_and_wait()
        self.assertEqual(post_calls, [], "恢复绝不 POST")
        self.assertTrue(get_calls, "恢复必须按已保存 taskId GET")
        self.assertIn("T_RESUME", get_calls[0])
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["video_path"])
        self.assertEqual(result["task_id"], "T_RESUME")

    def test_resume_submission_unknown_no_taskid_no_post(self):
        tmp = _test_tmpdir("pico_resume_su_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        self._write_record(rec, "", "submission_unknown")
        provider = PicoSparkVideoProvider()
        post_calls = []
        _pv.requests.post = lambda *a, **kw: post_calls.append(1) or _MockResp(200)
        _pv.requests.get = lambda *a, **kw: _MockResp(200)
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", sleep_fn=lambda s: None)
        result = task.resume_and_wait()
        self.assertEqual(post_calls, [], "submission_unknown 无 taskId 不得 POST/轮询")
        self.assertEqual(result["submission_state"], "submission_unknown")


# ============================================================
# 6. 轮询最大次数/绝对截止终止（无无限循环）
# ============================================================
class TestPollTermination(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_poll_max_terminates(self):
        tmp = _test_tmpdir("pico_max_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        provider = PicoSparkVideoProvider()
        get_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_MAX"}})

        def mg(url, timeout=None, **kw):
            get_calls.append(1)
            return _MockResp(200, json_data={"data": {"status": "pending"}})

        _pv.requests.post = mp
        _pv.requests.get = mg
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", max_polls=3, deadline_seconds=300,
                                  sleep_fn=lambda s: None)
        result = task.submit_and_wait("p")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["failure_stage"], "picospark_video_poll_timeout")
        self.assertLessEqual(len(get_calls), 3, "轮询不超过最大次数")
        self.assertLessEqual(task.read_record()["poll_count"], 3)

    def test_poll_deadline_terminates(self):
        tmp = _test_tmpdir("pico_dead_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        provider = PicoSparkVideoProvider()
        get_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_D"}})

        def mg(url, timeout=None, **kw):
            get_calls.append(1)
            return _MockResp(200, json_data={"data": {"status": "pending"}})

        _pv.requests.post = mp
        _pv.requests.get = mg
        # 绝对截止时间已过 → 立即终止
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", max_polls=100, deadline_seconds=-1,
                                  sleep_fn=lambda s: None)
        result = task.submit_and_wait("p")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["failure_stage"], "picospark_video_poll_timeout")
        self.assertEqual(len(get_calls), 0, "截止时间已过不得轮询")


# ============================================================
# 7. completed 下载到本地且非空
# ============================================================
class TestCompletedDownload(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_completed_download_nonempty(self):
        tmp = _test_tmpdir("pico_dl_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        provider = PicoSparkVideoProvider()

        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_DL"}})

        def mg(url, timeout=None, **kw):
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
            return _MockResp(200, content=b"\x00\x00\x00\x18ftypmp4DATA")

        _pv.requests.post = mp
        _pv.requests.get = mg
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", max_polls=5, deadline_seconds=300,
                                  sleep_fn=lambda s: None)
        result = task.submit_and_wait("p")
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["video_path"])
        self.assertGreater(os.path.getsize(result["video_path"]), 0, "下载文件必须非空")
        r = task.read_record()
        self.assertEqual(r["status"], "completed")
        self.assertEqual(r["result_path"], result["video_path"])
        self.assertEqual(r["result_url"], "https://cdn.test/v.mp4")
        self.assertEqual(r["task_id"], "T_DL")

    def test_empty_download_fails(self):
        tmp = _test_tmpdir("pico_emptydl_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        provider = PicoSparkVideoProvider()

        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_E"}})

        def mg(url, timeout=None, **kw):
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/e.mp4"}}})
            return _MockResp(200, content=b"")

        _pv.requests.post = mp
        _pv.requests.get = mg
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path="", max_polls=5, deadline_seconds=300,
                                  sleep_fn=lambda s: None)
        result = task.submit_and_wait("p")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["failure_stage"], "picospark_video_download")


# ============================================================
# 8 & 9. 5s 裁回原时长 + 原始音轨复用（generateAudio=false）
# ============================================================
class TestTrimAndOriginalAudio(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")

    def test_5s_clip_trimmed_to_3_33(self):
        from modules.fission_renderer import _trim_to_duration, probe_media
        tmp = _test_tmpdir("pico_trim33_")
        src = os.path.join(tmp, "gen5.mp4")
        _make_test_video(src, 5.0)
        out = os.path.join(tmp, "trimmed.mp4")
        _trim_to_duration(src, out, 3.33)
        self.assertAlmostEqual(probe_media(out)["duration"], 3.33, delta=0.2)

    def test_5s_clip_trimmed_to_4_04(self):
        from modules.fission_renderer import _trim_to_duration, probe_media
        tmp = _test_tmpdir("pico_trim404_")
        src = os.path.join(tmp, "gen5b.mp4")
        _make_test_video(src, 5.0)
        out = os.path.join(tmp, "trimmed.mp4")
        _trim_to_duration(src, out, 4.04)
        self.assertAlmostEqual(probe_media(out)["duration"], 4.04, delta=0.2)

    def test_render_reuses_original_audio_and_trims_to_shot_duration(self):
        """生成 5s（generateAudio=false，无音轨）→ renderer 裁回 3.33s 并复用源音。"""
        from modules.fission_renderer import render_single_shot, probe_media
        tmp = _test_tmpdir("pico_audio_")
        source = os.path.join(tmp, "source.mp4")
        _make_test_video_with_audio(source, 6.0)
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        gen5 = os.path.join(tmp, "gen5.mp4")
        _make_test_video(gen5, 5.0)  # 5s 无音轨（generateAudio=false）
        shot = _product_object_shot(1, 0, 3.33, face_visible=False, is_primary=True, ref_asset=ref)
        plan = {
            "source_video_path": source,
            "material_profile": {
                "replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": ref},
                "product_analysis_provenance": {"confidence": 0.8},
            },
        }

        def mock_mm(prompt, **kw):
            return {"status": "ok", "video_path": gen5, "mode": "first_frame",
                    "actual_provider": "picospark_video", "actual_model": "picospark_video",
                    "provider": "picospark_video"}

        result = render_single_shot(shot, plan, source, tmp, generate_fn=None,
                                     generate_multimodal_fn=mock_mm, strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        seg = result["segment_path"]
        m = probe_media(seg)
        self.assertAlmostEqual(m["duration"], 3.33, delta=0.3, msg="裁回原镜头时长 ~3.33s")
        self.assertTrue(m["has_audio"], "必须复用原始源音轨（generateAudio=false，不用生成音）")
        self.assertEqual(result.get("actual_provider"), "picospark_video")
        self.assertEqual(result.get("task_id"), "")  # mock 未带 task_id


# ============================================================
# 10. 无密钥/base64/prompt 泄漏（日志/记录）
# ============================================================
class TestNoSecretLeak(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_record_and_logs_have_no_key_or_base64(self):
        tmp = _test_tmpdir("pico_leak_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        ff = os.path.join(tmp, "ff.png")
        _make_test_image(ff)
        with open(ff, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        provider = PicoSparkVideoProvider()

        def mp(url, json=None, headers=None, timeout=None, **kw):
            return _MockResp(200, json_data={"data": {"taskId": "T_LEAK"}})

        def mg(url, timeout=None, **kw):
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
            return _MockResp(200, content=b"\x00\x00\x00\x18ftypmp4DATA")

        _pv.requests.post = mp
        _pv.requests.get = mg
        buf = io.StringIO()
        task = PicoSparkVideoTask(provider, rec, {"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
                                  first_frame_path=ff, max_polls=3, deadline_seconds=300,
                                  sleep_fn=lambda s: None)
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            result = task.submit_and_wait("sensitive prompt text")
        self.assertEqual(result["status"], "ok")

        logtext = buf.getvalue()
        # 日志：无完整 key、无 base64
        self.assertNotIn(FAKE_KEY, logtext)
        self.assertNotIn(b64, logtext)

        # 任务记录：无 key、无 base64、无 prompt、无 inputs
        with open(rec, encoding="utf-8") as f:
            recstr = f.read()
        self.assertNotIn(FAKE_KEY, recstr)
        self.assertNotIn(b64, recstr)
        self.assertNotIn("sensitive prompt text", recstr)
        self.assertNotIn("inputs", recstr)
        recdata = json.loads(recstr)
        self.assertNotIn("api_key", recdata)
        self.assertNotIn("prompt", recdata)
        self.assertEqual(recdata["task_id"], "T_LEAK")
        self.assertEqual(recdata["request_params"]["duration"], 5)
        self.assertEqual(recdata["request_params"]["generateAudio"], False)
        self.assertIn("payload_fingerprint", recdata)
        self.assertTrue(recdata["first_frame_path"])  # 路径可保留（非密钥/base64）


# ============================================================
# 11. strict_no_fallback + 人脸安全门保留
# ============================================================
class TestStrictNoFallbackAndFaceSafety(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")

    def test_generation_failure_no_fallback_strict(self):
        """PicoSpark 生成失败 → failed，不回退原片。"""
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("pico_nofb_")
        source = os.path.join(tmp, "source.mp4")
        _make_test_video_with_audio(source, 6.0)
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        shot = _product_object_shot(1, 0, 3.33, face_visible=False, is_primary=True, ref_asset=ref)
        plan = {
            "source_video_path": source,
            "material_profile": {
                "replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": ref},
                "product_analysis_provenance": {"confidence": 0.8},
            },
        }

        def mock_mm(prompt, **kw):
            return {"status": "error", "video_path": "", "message": "PicoSpark 视频失败",
                    "actual_provider": "picospark_video", "provider": "picospark_video",
                    "failure_stage": "picospark_video_task_failed"}

        result = render_single_shot(shot, plan, source, tmp, generate_fn=None,
                                     generate_multimodal_fn=mock_mm, strict_no_fallback=True)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result.get("fallback", False))
        self.assertEqual(result.get("actual_provider"), "picospark_video")
        self.assertEqual(result.get("failure_stage"), "picospark_video_task_failed")

    def test_face_visible_shot_reuses_original_not_generated(self):
        """可见人脸镜头 → 复用原片，不调用生成。"""
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("pico_face_")
        source = os.path.join(tmp, "source.mp4")
        _make_test_video_with_audio(source, 6.0)
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True, ref_asset=ref)
        plan = {
            "source_video_path": source,
            "material_profile": {
                "replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": ref},
                "product_analysis_provenance": {"confidence": 0.8},
            },
        }
        gen_calls = []

        def mock_mm(prompt, **kw):
            gen_calls.append(1)
            return {"status": "ok", "video_path": ref, "actual_provider": "picospark_video"}

        result = render_single_shot(shot, plan, source, tmp, generate_fn=None,
                                     generate_multimodal_fn=mock_mm, strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["processing"], "reuse_original")
        self.assertEqual(gen_calls, [], "可见人脸镜头不得触发生成")


# ============================================================
# seam（generate_picospark_shot_video）恢复 vs 提交决策
# ============================================================
class TestSeamResumeVsSubmit(_ProviderEnvMixin, unittest.TestCase):
    def setUp(self):
        self.setUpEnv()

    def tearDown(self):
        self.tearDownEnv()

    def test_seam_resumes_without_post_when_record_nonterminal(self):
        """存在非终态记录 → seam 走恢复（零 POST），按已保存 taskId GET。"""
        tmp = _test_tmpdir("pico_seam_res_")
        rec = os.path.join(tmp, "picospark_video_task.json")
        ff = os.path.join(tmp, "ff.png")
        _make_test_image(ff)
        now = int(time.time())
        with open(rec, "w", encoding="utf-8") as f:
            json.dump({"task_id": "T_SEAM", "provider": "picospark_video", "plan_id": "P1",
                       "variant_id": 1, "shot_id": "S1", "payload_fingerprint": "x",
                       "request_params": {}, "first_frame_path": ff, "scene_frame_path": "",
                       "status": "polling", "poll_count": 2, "poll_deadline": now + 300,
                       "created_at": now, "updated_at": now, "result_url": "", "result_path": "",
                       "failure_stage": "", "error": ""}, f)
        post_calls = []
        get_calls = []
        pp_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            post_calls.append(url)
            return _MockResp(200)

        def mg(url, timeout=None, **kw):
            get_calls.append(url)
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
            return _MockResp(200, content=b"\x00\x00\x00\x18ftypmp4DATA")

        def mock_pp(*a, **kw):
            pp_calls.append(1)
            return {"status": "ok"}

        _pv.requests.post = mp
        _pv.requests.get = mg
        result = generate_picospark_shot_video(
            "p", reference_video_path="/fake/clip.mp4", target_reference_image_path=ff,
            output_dir=tmp, ids={"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
            sleep_fn=lambda s: None, preprocess_fn=mock_pp)
        self.assertEqual(post_calls, [], "非终态记录 → 恢复零 POST")
        self.assertEqual(pp_calls, [], "恢复时复用 first_frame，不重跑关键帧预处理")
        self.assertTrue(get_calls)
        self.assertIn("T_SEAM", get_calls[0])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["task_id"], "T_SEAM")
        self.assertEqual(result["actual_provider"], "picospark_video")

    def test_seam_submits_when_no_record(self):
        """无记录 → seam 全新提交（单次 POST）。"""
        tmp = _test_tmpdir("pico_seam_sub_")
        ff = os.path.join(tmp, "ff.png")
        _make_test_image(ff)
        post_calls = []
        get_calls = []

        def mp(url, json=None, headers=None, timeout=None, **kw):
            post_calls.append(url)
            return _MockResp(200, json_data={"data": {"taskId": "T_NEW"}})

        def mg(url, timeout=None, **kw):
            get_calls.append(url)
            if "/api/generate/tasks/" in url:
                return _MockResp(200, json_data={"data": {"status": "completed",
                                                          "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
            return _MockResp(200, content=b"\x00\x00\x00\x18ftypmp4DATA")

        def mock_pp(ref_clip, target, out_dir, shot_prompt="", timeout=120):
            return {"status": "ok", "edited_keyframe_path": ff,
                    "scene_frame_path": ff, "preprocess_provider": "picospark", "message": ""}

        _pv.requests.post = mp
        _pv.requests.get = mg
        result = generate_picospark_shot_video(
            "p", reference_video_path="/fake/clip.mp4", target_reference_image_path=ff,
            output_dir=tmp, ids={"plan_id": "P1", "variant_id": 1, "shot_id": "S1"},
            sleep_fn=lambda s: None, preprocess_fn=mock_pp)
        self.assertEqual(len(post_calls), 1, "全新提交单次 POST")
        self.assertTrue(get_calls)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["task_id"], "T_NEW")
        self.assertEqual(result["actual_provider"], "picospark_video")
        self.assertEqual(result["mode"], "first_frame")


if __name__ == "__main__":
    unittest.main()
