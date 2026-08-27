#!/usr/bin/env python3
"""P0-A/B/C/D 行为测试：Seedance POST 查询、duration、首帧 data URL、重启安全、auto_rewrite 路由、前端菜单。

所有测试使用 fake transport/fixture，不调用真实上游。
"""
import os, sys, json, time, math, unittest, uuid, base64, tempfile, shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_strict_fallback_offline import _skip_no_ffmpeg, _test_tmpdir, _make_test_image, _make_test_video, _make_test_video_with_audio


# ============================================================
# Fake transport for Seedance (POST create + POST query + GET download)
# ============================================================
class _FakeResp:
    def __init__(self, status_code=200, json_data=None, content=b""):
        self.status_code = status_code
        self._json = json_data or {}
        self.content = content

    def json(self):
        if not self._json:
            raise ValueError("no json")
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")


class _FakeTransport:
    """Fake HTTP transport that records POST/GET calls and distinguishes create vs query."""
    def __init__(self, create_resp=None, query_resp=None, download_content=None):
        self.create_post_calls = []   # POST to create URL
        self.query_post_calls = []    # POST to query URL
        self.get_calls = []            # GET for download
        self._create_resp = create_resp
        self._query_resp = query_resp
        self._download_content = download_content or b"\x00\x00\x00\x18ftypmp4DATA"

    def post(self, url, json=None, headers=None, timeout=None, files=None, **kw):
        if files is not None:
            # Upload POST
            return _FakeResp(200, {"data": {"url": "https://upload.test/file.png"}})
        # Distinguish create vs query by payload
        if json and isinstance(json, dict) and "id" in json:
            # Query POST: payload is {"id": taskId}
            self.query_post_calls.append({"url": url, "json": json, "headers": headers})
            if callable(self._query_resp):
                return self._query_resp(url, json, headers)
            return self._query_resp or _FakeResp(200, {"data": {"status": "SUCCEEDED",
                                                "content": {"video_url": "https://cdn.test/v.mp4"}}})
        # Create POST
        self.create_post_calls.append({"url": url, "json": json, "headers": headers})
        if callable(self._create_resp):
            return self._create_resp(url, json, headers)
        return self._create_resp or _FakeResp(200, {"data": {"taskId": "fake_task_" + uuid.uuid4().hex[:8]}})

    def get(self, url, headers=None, timeout=None, **kw):
        self.get_calls.append(url)
        return _FakeResp(200, content=self._download_content)


# ============================================================
# P0-A.1: Query is POST with {"id": taskId}
# ============================================================
class TestSeedanceQueryPost(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["SEEDANCE_API_KEY"] = "fake_key_offline"
        os.environ["SEEDANCE_API_URL"] = "https://fake.seedance.test/api/create"
        os.environ["SEEDANCE_QUERY_URL"] = "https://fake.seedance.test/api/query"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_query_is_post_with_id_payload(self):
        """查询使用 POST，payload 精确 {id: taskId}"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        transport = _FakeTransport()
        p = SeedanceVideoProvider(transport=transport)
        r = p.poll("task_abc")
        self.assertEqual(r["status"], "completed")
        self.assertTrue(r["result_url"])
        self.assertEqual(len(transport.query_post_calls), 1)
        self.assertEqual(transport.query_post_calls[0]["json"], {"id": "task_abc"})

    def test_query_parses_content_video_url(self):
        """成功响应解析 content.video_url（skill 契约）"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        transport = _FakeTransport(query_resp=_FakeResp(200, {
            "data": {"status": "SUCCEEDED", "content": {"video_url": "https://cdn.skilltest/v.mp4"}}
        }))
        p = SeedanceVideoProvider(transport=transport)
        r = p.poll("task_xyz")
        self.assertEqual(r["status"], "completed")
        self.assertEqual(r["result_url"], "https://cdn.skilltest/v.mp4")

    def test_query_failed_status(self):
        """失败状态按真实响应处理"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        transport = _FakeTransport(query_resp=_FakeResp(200, {
            "data": {"status": "FAILED", "error": "content policy"}
        }))
        p = SeedanceVideoProvider(transport=transport)
        r = p.poll("task_fail")
        self.assertEqual(r["status"], "failed")
        self.assertIn("content policy", r["error"])

    def test_query_pending_status(self):
        """处理中状态返回 pending"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        transport = _FakeTransport(query_resp=_FakeResp(200, {
            "data": {"status": "RUNNING"}
        }))
        p = SeedanceVideoProvider(transport=transport)
        r = p.poll("task_pending")
        self.assertEqual(r["status"], "pending")


# ============================================================
# P0-A.3: model is not literal "seedance", uses SEEDANCE_MODEL_ID
# ============================================================
class TestSeedanceModelId(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["SEEDANCE_API_KEY"] = "fake_key"
        os.environ["SEEDANCE_API_URL"] = "https://fake.test/api"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_default_model_is_valid_id(self):
        """未配置 SEEDANCE_MODEL_ID 时使用 fast 默认值"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        os.environ.pop("SEEDANCE_MODEL_ID", None)
        p = SeedanceVideoProvider()
        model = p._model_id()
        self.assertNotEqual(model, "seedance")
        self.assertTrue(model)  # non-empty valid model ID

    def test_model_from_env(self):
        """SEEDANCE_MODEL_ID 环境变量优先"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        os.environ["SEEDANCE_MODEL_ID"] = "seedance-4-standard"
        p = SeedanceVideoProvider()
        self.assertEqual(p._model_id(), "seedance-4-standard")

    def test_build_payload_uses_model_id(self):
        """build_payload 使用真实模型 ID，不是字面量 seedance"""
        from modules.provider_orchestrator import SeedanceVideoProvider
        os.environ.pop("SEEDANCE_MODEL_ID", None)
        p = SeedanceVideoProvider()
        payload = p.build_payload("test prompt")
        self.assertNotEqual(payload["model"], "seedance")
        self.assertTrue(payload["model"])

    def test_actual_model_in_result(self):
        """generate_seedance_shot_video 返回 actual_model 是有效模型 ID"""
        from modules.provider_orchestrator import generate_seedance_shot_video, register_video_provider, SeedanceVideoProvider
        os.environ.pop("SEEDANCE_MODEL_ID", None)
        transport = _FakeTransport()
        p = SeedanceVideoProvider(transport=transport)
        register_video_provider("seedance", type(p))
        tmp = _test_tmpdir("model_result_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        # Even if it fails (no first_frame URL), actual_model should be valid
        self.assertNotEqual(result.get("actual_model"), "seedance")
        self.assertTrue(result.get("actual_model"))


# ============================================================
# P0-A.6: Duration computation
# ============================================================
class TestSeedanceDuration(unittest.TestCase):
    def test_duration_3_33_to_5(self):
        from modules.provider_orchestrator import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(3.33), 5)

    def test_duration_7_2_to_8(self):
        from modules.provider_orchestrator import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(7.2), 8)

    def test_duration_16_to_15(self):
        from modules.provider_orchestrator import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(16), 15)

    def test_duration_5_stays_5(self):
        from modules.provider_orchestrator import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(5), 5)

    def test_duration_none_defaults_5(self):
        from modules.provider_orchestrator import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(None), 5)


# ============================================================
# P0-A.2/A.5: Unconfigured/no first_frame → taskId empty, create POST=0
# ============================================================
class TestSeedanceFirstFrameBlocked(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["SEEDANCE_API_KEY"] = "fake_key"
        os.environ["SEEDANCE_API_URL"] = "https://fake.test/api"
        os.environ.pop("SEEDANCE_UPLOAD_URL", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_no_first_frame_blocks_create(self):
        """无首帧 → create POST=0, taskId 空, 失败"""
        from modules.provider_orchestrator import generate_seedance_shot_video, register_video_provider, SeedanceVideoProvider
        transport = _FakeTransport()
        p = SeedanceVideoProvider(transport=transport)
        register_video_provider("seedance", type(p))
        tmp = _test_tmpdir("no_ff_")
        result = generate_seedance_shot_video(
            "test", target_reference_image_path="",
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["task_id"], "")
        self.assertEqual(len(transport.create_post_calls), 0, "create POST must be 0")

    def test_data_url_first_frame_not_persisted(self):
        """data URL 首帧不写入 task record、不出现在日志/公开返回"""
        from modules.provider_orchestrator import generate_seedance_shot_video, register_video_provider, SeedanceVideoProvider
        os.environ.pop("SEEDANCE_UPLOAD_URL", None)
        transport = _FakeTransport()
        p = SeedanceVideoProvider(transport=transport)
        register_video_provider("seedance", type(p))
        tmp = _test_tmpdir("data_url_ff_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        # Check record file doesn't contain data: URL
        record_path = os.path.join(tmp, "seedance_video_task.json")
        if os.path.exists(record_path):
            record = json.loads(open(record_path, encoding="utf-8").read())
            ff_url = record.get("first_frame_url", "")
            if ff_url.startswith("data:"):
                # data URL should not be persisted in full
                self.fail("data URL base64 should not be persisted in task record")
        # Public result should not contain data: URL
        result_str = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("data:image/", result_str)


# ============================================================
# P0-A.7: Restart safety — create POST count assertions
# ============================================================
class TestSeedanceRestartSafety(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["SEEDANCE_API_KEY"] = "fake_key"
        os.environ["SEEDANCE_API_URL"] = "https://fake.test/api/create"
        os.environ["SEEDANCE_QUERY_URL"] = "https://fake.test/api/query"
        os.environ.pop("SEEDANCE_UPLOAD_URL", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def _setup_provider(self, transport):
        from modules.provider_orchestrator import register_video_provider, SeedanceVideoProvider
        p = SeedanceVideoProvider(transport=transport)
        register_video_provider("seedance", type(p))
        return p

    def test_submission_unknown_reentry_no_post(self):
        """submission_unknown 重入：不得 create POST"""
        from modules.provider_orchestrator import generate_seedance_shot_video
        transport = _FakeTransport()
        self._setup_provider(transport)
        tmp = _test_tmpdir("su_reentry_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        # First call: create POST succeeds, gets taskId
        result1 = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        create_count_1 = len(transport.create_post_calls)
        # Write a submission_unknown record (no task_id)
        record_path = os.path.join(tmp, "seedance_video_task.json")
        rec = json.loads(open(record_path, encoding="utf-8").read())
        rec["status"] = "submission_unknown"
        rec["task_id"] = ""
        rec["error"] = "POST timeout"
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        # Second call: should NOT create POST
        result2 = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        self.assertEqual(len(transport.create_post_calls), create_count_1,
                         "submission_unknown reentry must not create POST")
        self.assertEqual(result2["submission_state"], "submission_unknown")

    def test_failed_with_taskid_no_post(self):
        """failed 且已有 taskId：不得 create POST"""
        from modules.provider_orchestrator import generate_seedance_shot_video
        transport = _FakeTransport()
        self._setup_provider(transport)
        tmp = _test_tmpdir("failed_tid_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        # Pre-write a failed record with taskId
        record_path = os.path.join(tmp, "seedance_video_task.json")
        rec = {
            "task_id": "existing_failed_task",
            "status": "failed",
            "error": "generation failed",
            "failure_stage": "seedance_video_task_failed",
            "first_frame_url": "",
            "first_frame_path": ref,
            "scene_frame_path": "",
            "preprocess_provider": "",
        }
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        self.assertEqual(len(transport.create_post_calls), 0, "failed+taskId must not create POST")
        self.assertEqual(result["submission_state"], "failed")

    def test_submitted_restart_only_query(self):
        """submitted 且有 taskId：只查询 POST，不 create POST"""
        from modules.provider_orchestrator import generate_seedance_shot_video
        transport = _FakeTransport()
        self._setup_provider(transport)
        tmp = _test_tmpdir("submitted_restart_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        # Pre-write a submitted record with taskId
        record_path = os.path.join(tmp, "seedance_video_task.json")
        deadline = int(time.time()) + 900
        rec = {
            "task_id": "submitted_task_1",
            "status": "submitted",
            "poll_count": 0,
            "poll_deadline": deadline,
            "first_frame_url": "https://upload.test/ff.png",
            "first_frame_path": ref,
            "scene_frame_path": "",
            "preprocess_provider": "",
        }
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        self.assertEqual(len(transport.create_post_calls), 0, "submitted restart must not create POST")
        self.assertTrue(len(transport.query_post_calls) > 0, "submitted restart must query")

    def test_completed_reentry_no_post(self):
        """completed 且本地结果存在：直接复用，不再提交"""
        from modules.provider_orchestrator import generate_seedance_shot_video
        transport = _FakeTransport()
        self._setup_provider(transport)
        tmp = _test_tmpdir("completed_reentry_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        # Create a fake completed result file
        video_path = os.path.join(tmp, "seedance_done.mp4")
        with open(video_path, "wb") as f:
            f.write(b"\x00\x00\x00\x18ftypmp4DATA")
        record_path = os.path.join(tmp, "seedance_video_task.json")
        rec = {
            "task_id": "done_task",
            "status": "completed",
            "result_path": video_path,
            "result_url": "https://cdn.test/v.mp4",
            "first_frame_url": "https://upload.test/ff.png",
            "first_frame_path": ref,
            "scene_frame_path": "",
            "preprocess_provider": "",
        }
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None)
        self.assertEqual(len(transport.create_post_calls), 0, "completed reentry must not POST")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["video_path"], video_path)

    def test_restart_preserves_deadline_poll_count(self):
        """重启后 deadline/poll_count 不重置"""
        from modules.provider_orchestrator import generate_seedance_shot_video
        transport = _FakeTransport(query_resp=_FakeResp(200, {"data": {"status": "RUNNING"}}))
        self._setup_provider(transport)
        tmp = _test_tmpdir("restart_deadline_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        old_deadline = int(time.time()) + 100  # short deadline
        old_poll_count = 5
        record_path = os.path.join(tmp, "seedance_video_task.json")
        rec = {
            "task_id": "polling_task",
            "status": "submitted",
            "poll_count": old_poll_count,
            "poll_deadline": old_deadline,
            "first_frame_url": "https://upload.test/ff.png",
            "first_frame_path": ref,
            "scene_frame_path": "",
            "preprocess_provider": "",
        }
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        result = generate_seedance_shot_video(
            "test", target_reference_image_path=ref,
            output_dir=tmp, transport=transport, duration=5,
            sleep_fn=lambda s: None, max_polls=200, deadline_seconds=900)
        # The deadline should have been the old one (already expired → timeout)
        # Check the record preserves old deadline
        updated_rec = json.loads(open(record_path, encoding="utf-8").read())
        self.assertEqual(int(updated_rec.get("poll_deadline", 0)), old_deadline,
                         "deadline must not be reset on restart")
        self.assertGreaterEqual(int(updated_rec.get("poll_count", 0)), old_poll_count,
                                 "poll_count must not be reset")


# ============================================================
# P0-B: auto_rewrite routing — product visible over hook, present=None blocks
# ============================================================
class TestAutoRewriteRouting(unittest.TestCase):
    def test_hook_with_product_visible_routes_to_material(self):
        """首镜 role=hook 且 product.present=true → material（不是 hook）"""
        from modules.fission import auto_rewrite
        tmp = _test_tmpdir("autorw_hook_prod_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        sb = [
            {"shot_id": 1, "start_time": 0.0, "end_time": 3.0, "duration_seconds": 3.0,
             "description": "hook with product", "prompt": "hook",
             "objective_observation": {"product": {"present": True}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "hook"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True},
                            product_image_paths=[ref],
                            material_profile={"state_reference_images": {"raw": ref},
                                              "replacement_subject_mode": "product_object"})
        t = plan["variants"][0]["timeline"][0]
        self.assertEqual(t["strategy"], "material", "product visible must route to material, not hook")

    def test_present_none_with_hook_blocks(self):
        """present=None+hook → needs_analysis（不被 hook 绕过）"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 0.0, "end_time": 3.0, "duration_seconds": 3.0,
             "description": "hook unknown", "prompt": "hook",
             "objective_observation": {"product": {"present": None}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "hook"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        t = plan["variants"][0]["timeline"][0]
        self.assertTrue(t.get("needs_analysis"), "present=None+hook must go to needs_analysis")
        self.assertNotEqual(t.get("operation"), "keep", "needs_analysis must not write operation=keep")

    def test_needs_confirmation_no_keep(self):
        """needs_confirmation 不得写 operation=keep"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "powder shot", "prompt": "powder",
             "objective_observation": {"product": {"present": True}},
             "material_analysis": {"is_material_shot": True, "state": "powder"},
             "shot_role": "demo"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        t = plan["variants"][0]["timeline"][0]
        self.assertTrue(t.get("needs_confirmation"))
        self.assertNotEqual(t.get("operation"), "keep", "needs_confirmation must not write operation=keep")

    def test_missing_powder_state_ref(self):
        """缺 powder → required/missing 状态准确"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "powder shot", "prompt": "powder",
             "objective_observation": {"product": {"present": True}},
             "material_analysis": {"is_material_shot": True, "state": "powder"},
             "shot_role": "demo"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        t = plan["variants"][0]["timeline"][0]
        self.assertIn("powder", t.get("required_reference_states", []))
        self.assertIn("powder", t.get("missing_reference_states", []))
        self.assertTrue(t.get("positive_target"))

    def test_needs_analysis_in_execution_estimate(self):
        """needs_analysis 计入 execution_estimate"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "unknown", "prompt": "unknown",
             "objective_observation": {"product": {"present": None}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "body"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        self.assertIn("needs_analysis", plan.get("execution_estimate", {}))
        self.assertGreaterEqual(plan["execution_estimate"]["needs_analysis"], 1)


# ============================================================
# P0-A.4: Default provider is Seedance; old picospark_video compat
# ============================================================
class TestDefaultProvider(unittest.TestCase):
    def test_new_plan_defaults_seedance(self):
        """新计划默认 Seedance"""
        import server
        plan = {"plan_id": "test_default"}
        gen_clip, gen_mm, meta = server._canvas_setup_providers(plan)
        self.assertEqual(meta["actual_provider"], "seedance")

    def test_picospark_compat(self):
        """旧计划显式 picospark_video 仍路由 PicoSpark"""
        import server
        plan = {"model": "picospark_video", "plan_id": "test_pico"}
        gen_clip, gen_mm, meta = server._canvas_setup_providers(plan)
        self.assertEqual(meta["actual_provider"], "picospark_video")


# ============================================================
# P0-C: Frontend menu and strategy source
# ============================================================
class TestFrontendMenu(unittest.TestCase):
    def test_add_menu_only_video_and_image(self):
        """添加菜单只有视频素材和产品图"""
        panel = open(os.path.join(os.path.dirname(__file__), "frontend", "src",
                                  "canvas.panel.js"), encoding="utf-8").read()
        # Should contain video_source and image_ref in toggleAddMenu
        self.assertIn('addNodeItem(addMenu,"视频素材","video_source")', panel)
        self.assertIn('addNodeItem(addMenu,"产品图","image_ref")', panel)
        # Should NOT contain AI拆解, strategies, workbench in addNodeItem calls within toggleAddMenu
        self.assertNotIn('addNodeItem(addMenu,"AI拆解"', panel)
        self.assertNotIn('addNodeItem(addMenu,"分镜替换"', panel)
        self.assertNotIn('addNodeItem(addMenu,"剪辑工作台"', panel)

    def test_main_awaits_strategies(self):
        """canvas.main.js await loadStrategies"""
        main = open(os.path.join(os.path.dirname(__file__), "frontend", "src",
                                 "canvas.main.js"), encoding="utf-8").read()
        self.assertIn("await Canvas.loadStrategies()", main)

    def test_strategies_from_backend_only(self):
        """Canvas.STRATEGIES 从后端加载"""
        const = open(os.path.join(os.path.dirname(__file__), "frontend", "src",
                                  "canvas.const.js"), encoding="utf-8").read()
        self.assertIn("Canvas.loadStrategies", const)
        self.assertIn("Canvas.STRATEGIES = {}", const)


# ============================================================
# P0-A.8: Single job directory
# ============================================================
class TestSingleJobDirectory(unittest.TestCase):
    def test_jobs_dir_matches_canvas_shot_job_dir(self):
        """provider_orchestrator _jobs_dir 与 server CANVAS_SHOT_JOB_DIR 同一目录"""
        from modules.provider_orchestrator import _jobs_dir
        import server
        jobs = _jobs_dir()
        canvas_dir = str(server.CANVAS_SHOT_JOB_DIR)
        # Normalize paths for comparison
        self.assertTrue(jobs.replace("\\", "/").endswith("temp/canvas_shot_jobs"),
                        f"_jobs_dir={jobs} should end with temp/canvas_shot_jobs")
        self.assertTrue(canvas_dir.replace("\\", "/").endswith("temp/canvas_shot_jobs"),
                        f"CANVAS_SHOT_JOB_DIR={canvas_dir} should end with temp/canvas_shot_jobs")


if __name__ == "__main__":
    unittest.main(verbosity=2)
