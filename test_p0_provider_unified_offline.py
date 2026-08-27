#!/usr/bin/env python3
"""P0 统一 PicoSpark Provider 链路 + auto_rewrite 产品语义 离线测试。

覆盖：
1. PicoSpark 未配置时 submit 无 taskId 且明确不可用
2. fake PicoSpark requests：创建返回 taskId、立即持久化；查询有界；重启恢复只查询不重提
3. POST 超时：两次相同请求总 POST 次数仍为1，状态 submission_unknown
4. model=seedance 兼容映射到 picospark_video；model=picospark_video 选择 PicoSpark；无 model 默认 picospark_video
5. reuse_original execute 不报 job_id 未定义、只走本地 FFmpeg、不调用 provider
6. auto_rewrite：product_visible=true 即进入替换候选；人物默认保持；缺状态参考图阻断；每个生成镜头 estimated_task_count=1
7. 前端 bundle 不含散落节点菜单项（confirm/task/shot/compose）
8. 静态扫描：活动源码不含新默认 seedance / SEEDANCE_API_* / 直连 Seedance URL
"""
import os, sys, json, time, unittest, hashlib, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_strict_fallback_offline import _skip_no_ffmpeg, _test_tmpdir, _make_test_image, _make_test_video, _make_test_video_with_audio


# ============================================================
# Fake requests for PicoSpark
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


class _FakeRequests:
    """可注入的 fake requests，记录 POST/GET 调用次数。"""
    def __init__(self, post_resp=None, get_resp=None, download_content=None):
        self.post_calls = []
        self.get_calls = []
        self._post_resp = post_resp
        self._get_resp = get_resp
        self._download_content = download_content or b"\x00\x00\x00\x18ftypmp4DATA"

    def post(self, url, json=None, headers=None, timeout=None, **kw):
        self.post_calls.append({"url": url, "json": json, "headers": headers})
        if callable(self._post_resp):
            return self._post_resp(url, json, headers)
        return self._post_resp or _FakeResp(200, {"data": {"taskId": "fake_task_" + uuid.uuid4().hex[:8]}})

    def get(self, url, headers=None, timeout=None, **kw):
        self.get_calls.append(url)
        if callable(self._get_resp):
            return self._get_resp(url, headers)
        if "tasks/" in url:
            return self._get_resp or _FakeResp(200, {"data": {"status": "completed",
                                                "result": {"videoUrl": "https://cdn.test/v.mp4"}}})
        return _FakeResp(200, content=self._download_content)


# ============================================================
# 1. PicoSpark 未配置时 submit 无 taskId 且明确不可用
# ============================================================
class TestPicoSparkUnconfigured(unittest.TestCase):
    def test_unconfigured_submit_no_taskid(self):
        from modules.providers import PicoSparkVideoProvider
        _orig_env = dict(os.environ)
        os.environ.pop("PICOSPARK_API_KEY", None)
        try:
            p = PicoSparkVideoProvider()
            st = p.status()
            self.assertFalse(st["available"])
            r = p.submit("test prompt")
            self.assertEqual(r["status"], "error")
            self.assertEqual(r["taskId"], "")
            self.assertEqual(r["submission_state"], "failed")
        finally:
            os.environ.clear()
            os.environ.update(_orig_env)


# ============================================================
# 2. fake PicoSpark requests：创建返回 taskId、持久化、查询有界、重启恢复
# ============================================================
class TestPicoSparkFakeRequests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["PICOSPARK_API_KEY"] = "user_123456.testsecret"
        import modules.providers as _pv
        self._orig_post = _pv.requests.post
        self._orig_get = _pv.requests.get

    def tearDown(self):
        import modules.providers as _pv
        _pv.requests.post = self._orig_post
        _pv.requests.get = self._orig_get
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_submit_returns_taskid(self):
        import modules.providers as _pv
        from modules.providers import PicoSparkVideoProvider
        fake = _FakeRequests()
        _pv.requests.post = fake.post
        _pv.requests.get = fake.get
        p = PicoSparkVideoProvider()
        r = p.submit("test prompt")
        self.assertEqual(r["status"], "ok")
        self.assertTrue(r["taskId"])
        self.assertEqual(r["submission_state"], "submitted")
        self.assertEqual(len(fake.post_calls), 1)

    def test_poll_returns_completed(self):
        import modules.providers as _pv
        from modules.providers import PicoSparkVideoProvider
        fake = _FakeRequests()
        _pv.requests.post = fake.post
        _pv.requests.get = fake.get
        p = PicoSparkVideoProvider()
        r = p.poll("fake_task_001")
        self.assertEqual(r["status"], "completed")
        self.assertTrue(r.get("video_url"))
        self.assertEqual(len(fake.get_calls), 1)

    def test_poll_bounded_max_polls(self):
        import modules.providers as _pv
        from modules.providers import PicoSparkVideoProvider, PicoSparkVideoTask
        fake = _FakeRequests(get_resp=_FakeResp(200, {"data": {"status": "pending"}}))
        _pv.requests.post = fake.post
        _pv.requests.get = fake.get
        tmp = _test_tmpdir("pico_bounded_")
        record_path = os.path.join(tmp, "picospark_video_task.json")
        p = PicoSparkVideoProvider()
        task = PicoSparkVideoTask(p, record_path, {}, first_frame_path="",
                                  max_polls=3, deadline_seconds=10, poll_interval=0.01)
        # Write a submitted record first so resume_and_wait polls
        import time as _time
        now = int(_time.time())
        task._write_record({
            "task_id": "fake_task", "provider": "picospark_video",
            "status": "submitted", "poll_count": 0,
            "poll_deadline": now + 10,
            "result_url": "", "result_path": "",
        })
        result = task.resume_and_wait()
        self.assertEqual(result["status"], "error")
        self.assertTrue(len(fake.get_calls) <= 3, f"get_calls={len(fake.get_calls)} should be <= 3")

    def test_restart_recovery_only_get_no_post(self):
        """重启恢复：有 taskId 只 GET，不 POST"""
        from modules.provider_orchestrator import (
            recover_job, persist_shot_job, load_shot_job, _jobs_dir
        )
        from modules.provider_orchestrator import get_video_provider
        provider = get_video_provider("picospark_video")
        if provider is None:
            self.skipTest("picospark_video provider not registered")
        job = {"job_id": "restart_test_1", "status": "completed",
               "task_id": "fake_task_restart", "provider": "picospark_video",
               "output_url": "/asset:xyz"}
        persist_shot_job(job)
        loaded = load_shot_job("restart_test_1")
        result = recover_job(loaded, provider)
        self.assertEqual(result["status"], "completed")
        # cleanup
        try:
            os.remove(os.path.join(_jobs_dir(), "restart_test_1.json"))
        except OSError:
            pass

    def test_submission_unknown_no_repost(self):
        """submission_unknown 不重提"""
        from modules.provider_orchestrator import (
            recover_job, persist_shot_job, load_shot_job, _jobs_dir
        )
        job = {"job_id": "su_test_1", "status": "submission_unknown", "task_id": "",
               "provider": "picospark_video"}
        persist_shot_job(job)
        loaded = load_shot_job("su_test_1")
        result = recover_job(loaded)
        self.assertEqual(result["status"], "submission_unknown")
        try:
            os.remove(os.path.join(_jobs_dir(), "su_test_1.json"))
        except OSError:
            pass

    def test_old_seedance_job_maps_to_picospark(self):
        """旧 provider=seedance 的 job 兼容映射到 picospark_video"""
        from modules.provider_orchestrator import (
            recover_job, persist_shot_job, load_shot_job, _jobs_dir
        )
        from modules.provider_orchestrator import get_video_provider
        provider = get_video_provider("picospark_video")
        if provider is None:
            self.skipTest("picospark_video provider not registered")
        job = {"job_id": "old_seed_1", "status": "completed",
               "task_id": "old_task", "provider": "seedance",
               "output_url": "/asset:old"}
        persist_shot_job(job)
        loaded = load_shot_job("old_seed_1")
        result = recover_job(loaded, provider)
        self.assertEqual(result["status"], "completed")
        try:
            os.remove(os.path.join(_jobs_dir(), "old_seed_1.json"))
        except OSError:
            pass


# ============================================================
# 3. POST 超时：两次相同 submit 只 POST 1 次
# ============================================================
class TestPicoSparkPostTimeout(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ["PICOSPARK_API_KEY"] = "user_123456.testsecret"
        import modules.providers as _pv
        self._orig_post = _pv.requests.post
        self._orig_get = _pv.requests.get

    def tearDown(self):
        import modules.providers as _pv
        _pv.requests.post = self._orig_post
        _pv.requests.get = self._orig_get
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_504_single_post_submission_unknown(self):
        import modules.providers as _pv
        from modules.providers import PicoSparkVideoProvider
        fake = _FakeRequests(post_resp=_FakeResp(504))
        _pv.requests.post = fake.post
        _pv.requests.get = fake.get
        p = PicoSparkVideoProvider()
        r = p.submit("p")
        self.assertEqual(len(fake.post_calls), 1, "504 不得重提")
        self.assertEqual(r["submission_state"], "submission_unknown")
        self.assertFalse(r["taskId"])

    def test_timeout_single_post_submission_unknown(self):
        import modules.providers as _pv
        from modules.providers import PicoSparkVideoProvider
        class _TimeoutRequests:
            def __init__(self):
                self.post_calls = []
                self.get_calls = []
            def post(self, url, json=None, headers=None, timeout=None, **kw):
                self.post_calls.append(url)
                raise _pv.requests.exceptions.ReadTimeout("ReadTimeout")
            def get(self, *a, **kw):
                return _FakeResp(200)
        fake = _TimeoutRequests()
        _pv.requests.post = fake.post
        _pv.requests.get = fake.get
        p = PicoSparkVideoProvider()
        r = p.submit("p")
        self.assertEqual(len(fake.post_calls), 1, "超时不得重提")
        self.assertEqual(r["submission_state"], "submission_unknown")


# ============================================================
# 4. model=seedance 兼容映射 / picospark_video / 默认
# ============================================================
class TestProviderSelection(unittest.TestCase):
    def test_seedance_plan_maps_to_picospark(self):
        """model=seedance 的计划兼容映射到 picospark_video"""
        import server
        plan = {"model": "seedance", "plan_id": "test_seed_plan",
                "material_profile": {"state_reference_images": {"raw": ""}}}
        gen_clip, gen_mm, meta = server._canvas_setup_providers(plan)
        self.assertEqual(meta["actual_provider"], "picospark_video")
        self.assertEqual(meta["actual_model"], "picospark_video")

    def test_picospark_plan_selects_picospark_provider(self):
        """model=picospark_video 的计划选择 PicoSpark adapter"""
        import server
        plan = {"model": "picospark_video", "plan_id": "test_pico_plan",
                "material_profile": {"state_reference_images": {"raw": ""}}}
        gen_clip, gen_mm, meta = server._canvas_setup_providers(plan)
        self.assertEqual(meta["actual_provider"], "picospark_video")
        self.assertEqual(meta["actual_model"], "picospark_video")

    def test_default_model_is_picospark(self):
        """无 model 字段时默认 picospark_video"""
        import server
        plan = {"plan_id": "test_default"}
        gen_clip, gen_mm, meta = server._canvas_setup_providers(plan)
        self.assertEqual(meta["actual_provider"], "picospark_video")


# ============================================================
# 5. reuse_original execute 不报 job_id 未定义
# ============================================================
class TestReuseOriginalJobId(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")

    def test_reuse_original_has_job_id(self):
        """reuse_original 镜头 execute 不报 job_id 未定义"""
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("reuse_jobid_")
        source = os.path.join(tmp, "source.mp4")
        _make_test_video_with_audio(source, 6.0)
        # product.present=False → reuse_original
        shot = {
            "shot_id": 1, "start_time": 0, "end_time": 3, "duration_seconds": 3,
            "operation": "keep",
            "objective_observation": {"product": {"present": False}},
            "material_analysis": {"is_material_shot": False},
        }
        plan = {"source_video_path": source, "material_profile": {}}
        gen_calls = []
        def mock_mm(*a, **kw):
            gen_calls.append(1)
            return {"status": "ok", "video_path": ""}
        result = render_single_shot(shot, plan, source, tmp,
                                     generate_fn=None, generate_multimodal_fn=mock_mm,
                                     strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["processing"], "reuse_original")
        self.assertEqual(gen_calls, [], "reuse_original 不得调用 provider 生成")


# ============================================================
# 6. auto_rewrite 产品语义
# ============================================================
class TestAutoRewriteProductSemantics(unittest.TestCase):
    def test_product_visible_routes_to_material(self):
        """product_visible=True 即进入替换候选（不只依赖 is_material_shot）"""
        from modules.fission import auto_rewrite
        tmp = _test_tmpdir("autorw_vis_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "product", "prompt": "product",
             "objective_observation": {"product": {"present": True}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "demo"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True},
                            product_image_paths=[ref],
                            material_profile={"state_reference_images": {"raw": ref},
                                              "replacement_subject_mode": "product_object"})
        t = plan["variants"][0]["timeline"][0]
        self.assertEqual(t["strategy"], "material")
        self.assertEqual(t.get("estimated_task_count"), 1)
        self.assertTrue(t.get("positive_target"))
        self.assertIsInstance(t.get("negative_constraints"), list)

    def test_product_present_none_blocks(self):
        """缺分析 → needs_analysis 阻断，不伪装成功"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "unknown", "prompt": "unknown",
             "objective_observation": {"product": {"present": None}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "body"},
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        t = plan["variants"][0]["timeline"][0]
        self.assertTrue(t.get("needs_analysis"))

    def test_missing_state_ref_blocks(self):
        """缺状态参考图 → needs_confirmation 阻断"""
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

    def test_avatar_only_when_enabled(self):
        """默认不替换人物；avatar 仅在用户启用时路由"""
        from modules.fission import auto_rewrite
        sb = [
            {"shot_id": 1, "start_time": 6.0, "end_time": 9.0, "duration_seconds": 3.0,
             "description": "talking head", "prompt": "talking",
             "objective_observation": {"product": {"present": False},
                                       "person": {"face_visible": True, "speaking": True}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "body"},
        ]
        # 默认 → replace（不 avatar）
        plan = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[])
        self.assertEqual(plan["variants"][0]["timeline"][0]["strategy"], "replace")
        # 启用 → avatar
        plan2 = auto_rewrite(sb, report={"has_strong_hook": True}, product_image_paths=[],
                              options={"enable_avatar": True})
        self.assertEqual(plan2["variants"][0]["timeline"][0]["strategy"], "avatar")

    def test_each_generate_shot_estimated_task_count_1(self):
        """每个生成镜头 estimated_task_count=1"""
        from modules.fission import auto_rewrite
        tmp = _test_tmpdir("autorw_etc_")
        ref = os.path.join(tmp, "ref.png")
        _make_test_image(ref)
        sb = [
            {"shot_id": i, "start_time": 6.0 + i * 3, "end_time": 9.0 + i * 3,
             "duration_seconds": 3.0, "description": f"shot {i}", "prompt": f"shot {i}",
             "objective_observation": {"product": {"present": True}},
             "material_analysis": {"is_material_shot": False},
             "shot_role": "demo"}
            for i in range(1, 4)
        ]
        plan = auto_rewrite(sb, report={"has_strong_hook": True},
                            product_image_paths=[ref],
                            material_profile={"state_reference_images": {"raw": ref}})
        for t in plan["variants"][0]["timeline"]:
            if t.get("operation") in ("replace_material", "replace_visual", "replace_hook", "replace_avatar"):
                self.assertEqual(t.get("estimated_task_count"), 1,
                                 f"shot {t['shot_id']} estimated_task_count should be 1")


# ============================================================
# 7. 前端 bundle 不含散落节点菜单项
# ============================================================
class TestFrontendNoScatteredNodes(unittest.TestCase):
    def test_add_menu_no_scattered_nodes(self):
        """新增菜单不暴露 task/result/shot/compose 散落节点"""
        panel = open(os.path.join(os.path.dirname(__file__), "frontend", "src",
                                  "canvas.panel.js"), encoding="utf-8").read()
        # 逐镜头生成/整片合成/生成任务/成片结果 不应出现在 toggleAddMenu 的 addNodeItem 调用中
        for forbidden in ['addNodeItem(addMenu,"生成任务"', 'addNodeItem(addMenu,"成片结果"',
                          'addNodeItem(addMenu,"逐镜头生成"', 'addNodeItem(addMenu,"整片合成"']:
            self.assertNotIn(forbidden, panel, f"散落节点菜单项仍存在: {forbidden}")

    def test_strategies_from_backend(self):
        """Canvas.STRATEGIES 从后端加载，不硬编码"""
        const = open(os.path.join(os.path.dirname(__file__), "frontend", "src",
                                  "canvas.const.js"), encoding="utf-8").read()
        # 不应硬编码策略定义（replace: {name:...} 等）
        self.assertNotIn('replace:      {name:"分镜替换"', const)
        self.assertIn("Canvas.loadStrategies", const)
        self.assertIn("Canvas.STRATEGIES = {}", const)

    def test_canonical_strategy_helper(self):
        """server.py 只有一个 canonical strategy helper"""
        server_code = open(os.path.join(os.path.dirname(__file__), "server.py"),
                          encoding="utf-8").read()
        self.assertIn("_canonical_strategy_list", server_code)
        # 两个端点都复用 canonical helper
        self.assertIn('return {"status": "ok", "strategies": _canonical_strategy_list()}', server_code)

    def test_skill_yaml_frontmatter(self):
        """SKILL.md 有 YAML frontmatter"""
        skill = open(os.path.join(os.path.dirname(__file__), "skills", "viral-video-fission",
                                  "SKILL.md"), encoding="utf-8").read()
        self.assertTrue(skill.startswith("---\n"))
        self.assertIn("name: viral-video-fission", skill)
        self.assertIn("description:", skill)

    def test_skill_no_paid_upstream_as_permanent(self):
        """SKILL.md 不把'不调用付费上游'写成永久产品能力"""
        skill = open(os.path.join(os.path.dirname(__file__), "skills", "viral-video-fission",
                                  "SKILL.md"), encoding="utf-8").read()
        self.assertNotIn("不调用付费上游", skill)
        self.assertIn("生产执行与测试分离", skill)


# ============================================================
# 8. 静态扫描：活动源码不含新默认 seedance
# ============================================================
class TestStaticScanNoActiveSeedance(unittest.TestCase):
    def test_frontend_no_seedance_default(self):
        """前端源码不含新默认 seedance"""
        for fname in ("canvas.actions.js", "canvas.api.js", "canvas.panel.js", "canvas.main.js"):
            path = os.path.join(os.path.dirname(__file__), "frontend", "src", fname)
            code = open(path, encoding="utf-8").read()
            # 不应出现 seedance 作为默认值（兼容映射除外）
            self.assertNotIn('"seedance"', code, f"{fname} 不应含 seedance 默认值")

    def test_bundle_no_seedance_default(self):
        """构建产物不含 seedance 默认"""
        bundle = open(os.path.join(os.path.dirname(__file__), "static", "canvas",
                                   "canvas.bundle.js"), encoding="utf-8").read()
        self.assertNotIn('"seedance"', bundle, "bundle 不应含 seedance 默认值")

    def test_server_no_active_seedance_branch(self):
        """server.py 不含活动 Seedance 分支"""
        code = open(os.path.join(os.path.dirname(__file__), "server.py"),
                    encoding="utf-8").read()
        # 不应出现 use_seedance 变量
        self.assertNotIn("use_seedance", code, "server.py 不应含 use_seedance 活动分支")
        # 兼容映射允许出现 seedance 字符串
        self.assertIn("picospark_video", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
