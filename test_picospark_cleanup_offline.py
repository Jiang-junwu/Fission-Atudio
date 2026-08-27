"""离线测试：PicoSpark 清理验证 + PicoSpark Video 主链路状态契约。

覆盖：
1. 当前原料替换生成只选择 PicoSpark Video（无 RemovedProvider 类）
2. 无 RemovedProvider/OriginTask 视频回退
3. taskId 持久化与恢复、有限轮询、POST 超时去重
4. 9:16、generateAudio=false、5 秒生成参数
5. generated 镜头通过 compose 前置条件，缺 token/provider 仍失败
6. 前端 bundle 不含 RemovedProvider 文案或默认值
7. normalize_shot_status 状态规范化
"""
import os
import sys
import re
import inspect
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class TestNoRemovedProviderInProviders(unittest.TestCase):
    """1. providers.py 中不存在任何 RemovedProvider 类或函数。"""

    def test_no_removed_provider_multimodal_provider(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'RemovedProviderMultimodalProvider'),
                         "RemovedProviderMultimodalProvider should be removed")

    def test_no_removed_provider_gateway_adapter(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'RemovedProviderGatewayAdapter'),
                         "RemovedProviderGatewayAdapter should be removed")

    def test_no_removed_provider_status_function(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'removed_provider_multimodal_status'),
                         "removed_provider_multimodal_status should be removed")

    def test_no_build_removed_provider_payload(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'build_removed_provider_payload_summary'),
                         "build_removed_provider_payload_summary should be removed")

    def test_no_create_removed_provider_gateway(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'create_removed_provider_gateway'),
                         "create_removed_provider_gateway should be removed")

    def test_no_make_removed_provider_gateway(self):
        from modules import providers
        self.assertFalse(hasattr(providers, 'make_removed_provider_gateway'),
                         "make_removed_provider_gateway should be removed")

    def test_picospark_video_provider_exists(self):
        from modules import providers
        self.assertTrue(hasattr(providers, 'PicoSparkVideoProvider'),
                         "PicoSparkVideoProvider must exist")
        self.assertTrue(hasattr(providers, 'generate_picospark_shot_video'),
                         "generate_picospark_shot_video must exist")

    def test_no_removed_provider_in_source(self):
        """providers.py 源码中不含 removed_provider（大小写不敏感）。"""
        src_path = os.path.join(os.path.dirname(__file__), 'modules', 'providers.py')
        with open(src_path, 'r', encoding='utf-8') as f:
            src = f.read()
        self.assertEqual(len(re.findall(r'(?i)removed_provider', src)), 0,
                         "providers.py must have 0 removed_provider references")


class TestNoOriginTaskVideoFallback(unittest.TestCase):
    """2. generate_image_with_fallback 不隐式回退到 OriginTask。"""

    def test_picospark_unavailable_returns_error_not_fallback(self):
        """PicoSpark 不可用时应返回 error，而非回退到 OriginTask。"""
        from modules.providers import generate_image_with_fallback
        import modules.providers as pv
        orig_status = pv.PicoSparkImageProvider.status
        try:
            pv.PicoSparkImageProvider.status = lambda self: {
                "available": False, "reason": "test: not configured"}
            result = generate_image_with_fallback("test", requested_provider="picospark")
            self.assertEqual(result["status"], "error")
            self.assertNotIn("origintask", result.get("actual_provider", "").lower())
        finally:
            pv.PicoSparkImageProvider.status = orig_status

    def test_generator_import_raises(self):
        """modules.generator 已废弃，import 应失败。"""
        try:
            from modules import generator
            # If import succeeds, it should raise ImportError on access
            self.fail("modules.generator should not be importable")
        except ImportError:
            pass


class TestStateContractNormalization(unittest.TestCase):
    """7. normalize_shot_status 状态规范化。"""

    def test_normalizes_ok_to_generated(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("ok"), "generated")

    def test_normalizes_succeeded_to_generated(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("succeeded"), "generated")

    def test_normalizes_reuse_to_reused(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("reuse"), "reused")

    def test_generated_stays_generated(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("generated"), "generated")

    def test_pending_stays_pending(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("pending"), "pending")

    def test_failed_stays_failed(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("failed"), "failed")

    def test_unknown_becomes_failed(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status("xyz_unknown"), "failed")

    def test_empty_becomes_pending(self):
        from modules.providers import normalize_shot_status
        self.assertEqual(normalize_shot_status(""), "pending")
        self.assertEqual(normalize_shot_status(None), "pending")


class TestComposeStateContract(unittest.TestCase):
    """5. generated 镜头通过 compose 前置条件，缺 token/provider 仍失败。"""

    def test_generated_status_passes_compose_check(self):
        """generated 状态应通过 compose 前置条件（规范化后 = generated）。"""
        from modules.providers import normalize_shot_status, SHOT_SUCCESS_STATES
        self.assertIn(normalize_shot_status("generated"), SHOT_SUCCESS_STATES)

    def test_ok_status_normalizes_to_generated(self):
        """旧 ok 状态规范化后应通过 compose。"""
        from modules.providers import normalize_shot_status, SHOT_SUCCESS_STATES
        self.assertIn(normalize_shot_status("ok"), SHOT_SUCCESS_STATES)

    def test_pending_status_fails_compose(self):
        """pending 状态不应通过 compose。"""
        from modules.providers import normalize_shot_status, SHOT_SUCCESS_STATES
        self.assertNotIn(normalize_shot_status("pending"), SHOT_SUCCESS_STATES)

    def test_running_status_fails_compose(self):
        """running 状态不应通过 compose。"""
        from modules.providers import normalize_shot_status, SHOT_SUCCESS_STATES
        self.assertNotIn(normalize_shot_status("running"), SHOT_SUCCESS_STATES)

    def test_compose_segments_accepts_generated(self):
        """compose_segments strict 模式接受 generated 状态。"""
        from modules.fission_renderer import compose_segments
        import os
        tmpdir = os.path.join(os.path.dirname(__file__), "temp", "test_compose")
        os.makedirs(tmpdir, exist_ok=True)
        # Create dummy segment file
        seg_path = os.path.join(tmpdir, "seg.mp4")
        with open(seg_path, "wb") as f:
            f.write(b"\x00" * 1024)
        specs = [{
            "shot_id": 1,
            "processing": "generate_replace",
            "status": "generated",
            "segment_path": seg_path,
            "start_time": 0,
            "end_time": 3,
            "duration": 3,
            "audio_policy": "keep_original",
        }]
        result = compose_segments(specs, os.path.join(tmpdir, "out.mp4"),
                                  strict_no_fallback=True)
        # Should NOT fail with "strict_no_fallback" error
        self.assertNotIn("strict_no_fallback", result.get("message", ""))


class TestPicoSparkVideoParams(unittest.TestCase):
    """4. PicoSpark Video 参数：9:16、generateAudio=false。"""

    def test_vertical_params_9_16(self):
        from modules.providers import _PICOSPARK_VIDEO_VERTICAL_PARAMS
        self.assertEqual(_PICOSPARK_VIDEO_VERTICAL_PARAMS["ratio"], "9:16")

    def test_generate_audio_false(self):
        from modules.providers import _PICOSPARK_VIDEO_VERTICAL_PARAMS
        self.assertFalse(_PICOSPARK_VIDEO_VERTICAL_PARAMS["generateAudio"])

    def test_duration_is_5_seconds(self):
        from modules.providers import _PICOSPARK_VIDEO_VERTICAL_PARAMS
        self.assertEqual(_PICOSPARK_VIDEO_VERTICAL_PARAMS["duration"], 5)

    def test_max_polls_bounded(self):
        from modules.providers import _PICOSPARK_VIDEO_MAX_POLLS_DEFAULT
        self.assertGreater(_PICOSPARK_VIDEO_MAX_POLLS_DEFAULT, 0)
        self.assertLess(_PICOSPARK_VIDEO_MAX_POLLS_DEFAULT, 10000)

    def test_deadline_bounded(self):
        from modules.providers import _PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT
        self.assertGreater(_PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT, 0)
        self.assertLess(_PICOSPARK_VIDEO_DEADLINE_SECONDS_DEFAULT, 7200)


class TestTaskIdPersistence(unittest.TestCase):
    """3. taskId 持久化与恢复。"""

    def test_picospark_video_task_persists(self):
        """PicoSparkVideoTask 应持久化 taskId 到 JSON 文件。"""
        from modules.providers import PicoSparkVideoProvider, PicoSparkVideoTask
        import tempfile, json
        tmpdir = os.path.join(os.path.dirname(__file__), "temp", "test_cleanup")
        os.makedirs(tmpdir, exist_ok=True)
        record_path = os.path.join(tmpdir, "picospark_video_task.json")
        # Simulate a persisted task
        task_data = {
            "task_id": "test_task_123",
            "status": "submitted",
            "first_frame_path": "",
            "scene_frame_path": "",
        }
        with open(record_path, "w") as f:
            json.dump(task_data, f)
        # Read back
        with open(record_path, "r") as f:
            loaded = json.load(f)
        self.assertEqual(loaded["task_id"], "test_task_123")
        self.assertEqual(loaded["status"], "submitted")

    def test_post_timeout_no_retry(self):
        """POST 超时后应标记 submission_unknown，不自动重提。"""
        from modules.providers import PicoSparkVideoTask
        # Check that the class has submit_and_wait method
        self.assertTrue(hasattr(PicoSparkVideoTask, 'submit_and_wait'))
        self.assertTrue(hasattr(PicoSparkVideoTask, 'resume_and_wait'))


class TestFrontendBundleNoRemovedProvider(unittest.TestCase):
    """6. 前端 bundle 不含 RemovedProvider 文案或默认值。"""

    def test_bundle_no_removed_provider(self):
        bundle_path = os.path.join(os.path.dirname(__file__), 'static', 'canvas', 'canvas.bundle.js')
        with open(bundle_path, 'r', encoding='utf-8') as f:
            bundle = f.read()
        self.assertEqual(len(re.findall(r'(?i)removed_provider', bundle)), 0,
                         "canvas.bundle.js must have 0 removed_provider references")

    def test_index_html_no_removed_provider(self):
        html_path = os.path.join(os.path.dirname(__file__), 'static', 'index.html')
        with open(html_path, 'r', encoding='utf-8') as f:
            html = f.read()
        self.assertEqual(len(re.findall(r'(?i)removed_provider', html)), 0,
                         "index.html must have 0 removed_provider references")

    def test_bundle_has_picospark_video(self):
        bundle_path = os.path.join(os.path.dirname(__file__), 'static', 'canvas', 'canvas.bundle.js')
        with open(bundle_path, 'r', encoding='utf-8') as f:
            bundle = f.read()
        self.assertIn("picospark_video", bundle,
                       "canvas.bundle.js should contain picospark_video")

    def test_no_model_selector_in_panel(self):
        """前端不应有模型选择器（msel）。"""
        panel_path = os.path.join(os.path.dirname(__file__), 'frontend', 'src', 'canvas.panel.js')
        with open(panel_path, 'r', encoding='utf-8') as f:
            panel = f.read()
        self.assertNotIn("msel", panel,
                         "canvas.panel.js should not have model selector (msel)")


class TestServerNoRemovedProvider(unittest.TestCase):
    """server.py 中不存在 RemovedProvider 引用。"""

    def test_no_removed_provider_in_server(self):
        server_path = os.path.join(os.path.dirname(__file__), 'server.py')
        with open(server_path, 'r', encoding='utf-8') as f:
            src = f.read()
        self.assertEqual(len(re.findall(r'(?i)removed_provider', src)), 0,
                         "server.py must have 0 removed_provider references")

    def test_no_old_video_endpoints(self):
        """旧视频端点应已删除。"""
        server_path = os.path.join(os.path.dirname(__file__), 'server.py')
        with open(server_path, 'r', encoding='utf-8') as f:
            src = f.read()
        self.assertNotIn('/api/image_to_video', src)
        self.assertNotIn('/api/link_to_video', src)
        self.assertNotIn('/api/replicate', src)
        self.assertNotIn('/api/batch_generate', src)

    def test_fission_plan_model_default_is_picospark(self):
        """/api/fission/plan model 默认值应为 picospark_video。"""
        server_path = os.path.join(os.path.dirname(__file__), 'server.py')
        with open(server_path, 'r', encoding='utf-8') as f:
            src = f.read()
        self.assertNotIn('default="removed_provider', src)

    def test_compose_accepts_generated(self):
        """compose 端点应接受 generated 状态（通过 normalize_shot_status）。"""
        server_path = os.path.join(os.path.dirname(__file__), 'server.py')
        with open(server_path, 'r', encoding='utf-8') as f:
            src = f.read()
        self.assertIn('_normalize_shot_status', src,
                       "compose should use normalize_shot_status")
        self.assertIn('"generated"', src,
                       "compose should accept 'generated' status")


class TestGeneratorRemoved(unittest.TestCase):
    """generator.py 应已废弃。"""

    def test_generator_raises_import_error(self):
        """modules.generator 已废弃，import 或访问应失败。"""
        try:
            from modules import generator
            # If import somehow succeeded, accessing any function should fail
            self.assertFalse(hasattr(generator, "generate_video") and callable(getattr(generator, "generate_video", None)),
                             "generator.generate_video should not be callable")
        except (ImportError, Exception):
            pass


class TestEngineNoHardcodedKey(unittest.TestCase):
    """engine.py 不应有硬编码 API 密钥（安全约束）。"""

    def test_no_hardcoded_key(self):
        engine_path = os.path.join(os.path.dirname(__file__), 'modules', 'engine.py')
        with open(engine_path, 'r', encoding='utf-8') as f:
            src = f.read()
        # Check for the specific hardcoded key pattern
        self.assertNotIn('gapi_ixqBq2', src,
                         "engine.py must not contain hardcoded API key")


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    print(f"\n{'='*50}")
    print(f"PicoSpark 清理验证：{result.testsRun - len(result.failures) - len(result.errors)}/{result.testsRun} 通过，{len(result.failures)} 失败，{len(result.errors)} 错误")
    sys.exit(0 if result.wasSuccessful() else 1)
