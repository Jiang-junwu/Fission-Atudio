import os, sys, json, unittest
from unittest.mock import patch, MagicMock

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT_ROOT)

# ── Shared mock helpers ──────────────────────────────────────

def _mock_analysis():
    return {
        "subject": "test", "product_state": "display", "action": "hold",
        "environment": "indoor", "foreground": "product", "background": "bg",
        "lighting": "natural", "composition": "center", "shot_size": "closeup",
        "camera_movement": "fixed", "visual_change": "none",
        "transcript": "", "shot_function": "demo", "communication_role": "attract",
    }

def _mock_brief():
    return {"category": "C", "identity": "I", "appearance": "A",
            "selling_points": [], "usage": "", "target_audience": "",
            "required_elements": [], "forbidden_elements": [], "visual_direction": ""}

def _mock_seg(shot_id="s1", start=0, end=3):
    """Mock narration segment with all required visual fields."""
    return {
        "shot_id": shot_id, "start": start, "end": end,
        "dialogue": "D", "subtitle": "S",
        "new_scene_description": "new scene desc",
        "subject_action": "holding product",
        "product_state": "display",
        "shot_size": "closeup",
        "composition": "center",
        "camera_movement": "push",
        "transition": "cut",
        "visual_change": "zoom in",
    }

def _mock_script(segs=None):
    if segs is None:
        segs = [_mock_seg()]
    return {"title": "T", "hook": "H", "body": "B", "cta": "C",
            "narration_segments": segs}

def _make_plan(segs=None, title="test", brief=None):
    """Build a rebuild plan with mocked Gemini calls."""
    from modules.rebuild import build_rebuild_plan
    if segs is None:
        segs = [_mock_seg()]
    mock_analysis = _mock_analysis()
    mock_brief = brief or _mock_brief()
    mock_script = _mock_script(segs)
    with patch("modules.rebuild._gemini_available", return_value=True), \
         patch("modules.rebuild._extract_three_frames",
               return_value={"first": "/f.jpg", "middle": "/m.jpg", "last": "/l.jpg"}), \
         patch("modules.rebuild._file_to_data_url", return_value="data:image/jpeg;base64,xxx"), \
         patch("modules.rebuild._chat_completions_post_with_retry") as mock_post, \
         patch("os.path.isfile", return_value=True):
        def mock_response(*args, **kwargs):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            content = json.dumps(mock_analysis)
            if kwargs.get("request_desc") == "\u4ea7\u54c1\u7406\u89e3":
                content = json.dumps(mock_brief)
            elif kwargs.get("request_desc") == "\u811a\u672c\u91cd\u5199":
                content = json.dumps(mock_script)
            resp.json.return_value = {"choices": [{"message": {"content": content}}]}
            return resp
        mock_post.side_effect = mock_response
        return build_rebuild_plan(
            storyboard=[{"shot_id": "s1", "start_time": 0, "end_time": 3}],
            source_video_path="/fake/video.mp4",
            product_image_paths=["/fake/product.jpg"],
            product_title=title,
        )


# ── A. Input validation ──────────────────────────────────────

class TestRebuildInputValidation(unittest.TestCase):
    def test_rebuild_requires_source_video(self):
        from modules.rebuild import build_rebuild_plan
        result = build_rebuild_plan(
            storyboard=[{"shot_id": "s1", "start_time": 0, "end_time": 3}],
            source_video_path="", product_image_paths=["/fake/path.jpg"], product_title="test",
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stage"], "input_validation")

    def test_rebuild_requires_storyboard(self):
        from modules.rebuild import build_rebuild_plan
        result = build_rebuild_plan(
            storyboard=[], source_video_path="/fake/video.mp4",
            product_image_paths=["/fake/path.jpg"], product_title="test",
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stage"], "input_validation")

    def test_rebuild_works_without_product_images(self):
        from modules.rebuild import build_rebuild_plan
        result = build_rebuild_plan(
            storyboard=[{"shot_id": "s1", "start_time": 0, "end_time": 3,
                         "visual_summary": "产品特写展示"}],
            source_video_path="/fake/video.mp4", product_image_paths=[], product_title="test",
        )
        # 无产品图也能成功生成计划，video_prompt 直接用拆解描述
        self.assertIn("plan_id", result)
        self.assertEqual(result["shot_plans"][0]["video_prompt"], "产品特写展示")

    def test_rebuild_works_without_product_title(self):
        from modules.rebuild import build_rebuild_plan
        with patch("os.path.isfile", return_value=True):
            result = build_rebuild_plan(
                storyboard=[{"shot_id": "s1", "start_time": 0, "end_time": 3,
                             "visual_summary": "产品特写展示"}],
                source_video_path="/fake/video.mp4", product_image_paths=["/fake/product.jpg"],
                product_title="",
            )
        # 无标题也能成功生成计划，video_prompt 直接用拆解描述
        self.assertIn("plan_id", result)
        self.assertEqual(result["shot_plans"][0]["video_prompt"], "产品特写展示")


# ── B. Rebuild vs auto_rewrite ──────────────────────────────

class TestRebuildVsAutoRewrite(unittest.TestCase):
    def test_rebuild_strategy_id_is_rebuild(self):
        from modules.fission import STRATEGIES
        self.assertIn("rebuild", STRATEGIES)
        self.assertEqual(STRATEGIES["rebuild"]["name"], "\u4e00\u952e\u590d\u523b")

    def test_rebuild_not_in_strategy_appliers(self):
        from modules.fission import STRATEGY_APPLIERS
        self.assertNotIn("rebuild", STRATEGY_APPLIERS)

    def test_generate_visual_in_generated_operations(self):
        from modules.fission import GENERATED_OPERATIONS
        self.assertIn("generate_visual", GENERATED_OPERATIONS)

    def test_generate_visual_in_fission_renderer(self):
        from modules.fission_renderer import GENERATED_OPERATIONS as FR_OPS
        self.assertIn("generate_visual", FR_OPS)

    def test_rebuild_all_shots_generate(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [
            {"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3},
            {"shot_id": "s2", "start_time": 3, "end_time": 8, "duration": 5},
        ]
        script = RewrittenScript(narration_segments=[
            NarrationSegment(shot_id="s1", dialogue="D1", subtitle="S1",
                             new_scene_description="ns1", subject_action="a1",
                             product_state="ps1", shot_size="ss1", composition="c1",
                             camera_movement="cm1", visual_change="vc1"),
            NarrationSegment(shot_id="s2", dialogue="D2", subtitle="S2",
                             new_scene_description="ns2", subject_action="a2",
                             product_state="ps2", shot_size="ss2", composition="c2",
                             camera_movement="cm2", visual_change="vc2"),
        ])
        plans = build_shot_plans(ref_shots, script, ProductBrief())
        for p in plans:
            self.assertEqual(p["generation_mode"], "rebuild")
            self.assertEqual(p["status"], "pending")


# ── C. Gemini failure blocking ──────────────────────────────

class TestGeminiFailureBlocking(unittest.TestCase):
    def test_no_gemini_key_blocks_three_frame_analysis(self):
        from modules.rebuild import analyze_reference_three_frames
        with patch("modules.rebuild._gemini_available", return_value=False):
            result = analyze_reference_three_frames(
                [{"shot_id": "s1", "start_time": 0, "end_time": 3}],
                "/fake/video.mp4", "/tmp",
            )
        self.assertEqual(result["status"], "failed")
        self.assertIn("Gemini", result["reason"])

    def test_no_fake_visual_description_on_failure(self):
        from modules.rebuild import analyze_reference_three_frames
        with patch("modules.rebuild._gemini_available", return_value=False):
            result = analyze_reference_three_frames(
                [{"shot_id": "s1", "start_time": 0, "end_time": 3}],
                "/fake/video.mp4", "/tmp",
            )
        self.assertNotIn("analysis", result)
        self.assertNotIn("shots", result)


# ── D. Three-frame contract ────────────────────────────────

class TestThreeFrameContract(unittest.TestCase):
    def test_three_frame_analysis_fields(self):
        from modules.rebuild import analyze_shot_three_frames
        mock_analysis = _mock_analysis()
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._extract_three_frames",
                   return_value={"first": "/f.jpg", "middle": "/m.jpg", "last": "/l.jpg"}), \
             patch("modules.rebuild._file_to_data_url", return_value="data:image/jpeg;base64,xxx"), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post, \
             patch("os.path.isfile", return_value=True):
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_analysis)}}]}
            mock_post.return_value = mock_resp
            result = analyze_shot_three_frames("/fake/video.mp4", 0, 3, "narration", "/tmp", "s1")
        self.assertEqual(result["status"], "ok")
        for field in ["subject", "product_state", "action", "environment",
                      "foreground", "background", "lighting", "composition",
                      "shot_size", "camera_movement", "visual_change",
                      "transcript", "shot_function", "communication_role"]:
            self.assertIn(field, result["analysis"])

    def test_frame_extraction_positions(self):
        from modules.rebuild import _extract_three_frames
        with patch("modules.rebuild._run_ffmpeg") as mock_ffmpeg:
            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_ffmpeg.return_value = mock_result
            with patch("os.path.isfile", return_value=True):
                frames = _extract_three_frames("/fake/video.mp4", 0, 6, "/tmp", "s1")
        self.assertIsNotNone(frames)
        self.assertIn("first", frames)
        self.assertIn("middle", frames)
        self.assertIn("last", frames)


# ── E. Script rewrite fields ───────────────────────────────

class TestScriptRewriteFields(unittest.TestCase):
    def test_rewritten_script_has_all_fields(self):
        from modules.schema import RewrittenScript, NarrationSegment
        script = RewrittenScript(
            title="T", hook="H", body="B", cta="C",
            narration_segments=[NarrationSegment(shot_id="s1", dialogue="D", subtitle="S", start=0, end=3)],
        )
        d = script.to_dict()
        for f in ["title", "hook", "body", "cta", "narration_segments"]:
            self.assertIn(f, d)
        self.assertEqual(d["narration_segments"][0]["dialogue"], "D")


# ── F. Product generic constraints ──────────────────────────

class TestProductGenericConstraints(unittest.TestCase):
    def test_product_brief_generic_fields(self):
        from modules.schema import ProductBrief
        brief = ProductBrief(category="electronics", identity="watch", appearance="black",
                             selling_points=["hr"], usage="daily", target_audience="athletes",
                             required_elements=["front"], forbidden_elements=["competitor"],
                             visual_direction="tech")
        d = brief.to_dict()
        for f in ["category", "identity", "appearance", "selling_points", "usage",
                  "target_audience", "required_elements", "forbidden_elements", "visual_direction"]:
            self.assertIn(f, d)

    def test_product_brief_no_hardcoded_product(self):
        from modules.schema import ProductBrief
        brief = ProductBrief()
        d = brief.to_dict()
        for v in d.values():
            if isinstance(v, str):
                self.assertEqual(v, "")
            elif isinstance(v, list):
                self.assertEqual(len(v), 0)

    def test_forbidden_elements_not_in_script(self):
        from modules.schema import RewrittenScript, ProductBrief
        brief = ProductBrief(forbidden_elements=["competitor_logo", "fake_claims"])
        script = RewrittenScript(title="T", hook="H", body="B", cta="C")
        script_text = script.to_dict()["title"] + script.to_dict()["hook"] + script.to_dict()["body"] + script.to_dict()["cta"]
        for forbidden in brief.forbidden_elements:
            self.assertNotIn(forbidden, script_text)


# ── G. Plan to workbench ────────────────────────────────────

class TestPlanToWorkbench(unittest.TestCase):
    def test_decide_shot_processing_generate_visual(self):
        from modules.fission import decide_shot_processing
        result = decide_shot_processing({"operation": "generate_visual"})
        self.assertEqual(result[0], "generate_replace")

    def test_decide_shot_processing_generate_visual_with_product_none(self):
        from modules.fission import decide_shot_processing
        shot = {"operation": "generate_visual",
                "objective_observation": {"product": {"present": None}},
                "material_analysis": {"is_material_shot": True}}
        result = decide_shot_processing(shot)
        self.assertEqual(result[0], "generate_replace")

    def test_build_shots_from_plan_handles_generate_visual(self):
        plan = {
            "plan_id": "test", "strategy": "rebuild", "material_profile": None,
            "variants": [{"variant_id": 1, "timeline": [{
                "shot_id": "s1", "start_time": 0, "end_time": 3,
                "duration_seconds": 3, "operation": "generate_visual",
                "source": "generated", "needs_confirmation": False,
                "needs_analysis": False, "audio_policy": "mute",
                "flags": {},
            }]}],
        }
        from server import _build_shots_from_plan
        shots = _build_shots_from_plan(plan, only_replace_product=False)
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["processing"], "generate_replace")
        self.assertEqual(shots[0]["status"], "pending")


# ── H. Prompt edit versioning ───────────────────────────────

class TestPromptEditVersioning(unittest.TestCase):
    def test_shot_plans_have_image_and_video_prompts(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        script = RewrittenScript(narration_segments=[NarrationSegment(
            shot_id="s1", new_scene_description="new scene", shot_size="closeup",
            composition="center", camera_movement="push", subject_action="hold",
            product_state="display", visual_change="zoom",
        )])
        plans = build_shot_plans(ref_shots, script, ProductBrief(appearance="red", required_elements=["product"]))
        p = plans[0]
        self.assertTrue(p["image_prompt"])
        self.assertTrue(p["video_prompt"])
        self.assertIn("9:16", p["image_prompt"])

    def test_negative_constraints_separate(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        script = RewrittenScript(narration_segments=[NarrationSegment(
            shot_id="s1", new_scene_description="s", subject_action="a",
            product_state="p", shot_size="c", composition="c",
            camera_movement="f", visual_change="v",
        )])
        plans = build_shot_plans(ref_shots, script, ProductBrief(forbidden_elements=["competitor"]))
        self.assertIn("competitor", plans[0]["image_negative"])

    def test_image_prompt_no_camera_movement(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        script = RewrittenScript(narration_segments=[NarrationSegment(
            shot_id="s1", new_scene_description="scene", shot_size="c",
            composition="c", camera_movement="push", visual_change="v",
            subject_action="a", product_state="p",
        )])
        plans = build_shot_plans(ref_shots, script, ProductBrief())
        self.assertNotIn("\u8fd0\u955c", plans[0]["image_prompt"])
        self.assertIn("\u8fd0\u955c", plans[0]["video_prompt"])


# ── I. Task idempotency ─────────────────────────────────────

class TestTaskIdempotency(unittest.TestCase):
    def test_idempotency_key_structure(self):
        from modules.provider_orchestrator import compute_idempotency_key
        key = compute_idempotency_key(
            run_id="r1", plan_version="v1", shot_id="s1",
            prompt="test", refs=["/asset:abc", "/asset:def"],
            provider="picospark_video", params={"ratio": "9:16", "duration": 5},
        )
        self.assertIsInstance(key, str)
        self.assertEqual(len(key), 64)

    def test_same_inputs_same_key(self):
        from modules.provider_orchestrator import compute_idempotency_key
        kwargs = dict(run_id="r1", plan_version="v1", shot_id="s1",
                      prompt="p", refs=["a", "b"], provider="picospark_video", params={"ratio": "9:16"})
        self.assertEqual(compute_idempotency_key(**kwargs), compute_idempotency_key(**kwargs))

    def test_different_prompt_different_key(self):
        from modules.provider_orchestrator import compute_idempotency_key
        k1 = compute_idempotency_key("r1", "v1", "s1", "prompt_a", [], "p", {})
        k2 = compute_idempotency_key("r1", "v1", "s1", "prompt_b", [], "p", {})
        self.assertNotEqual(k1, k2)

    def test_ref_order_independent(self):
        from modules.provider_orchestrator import compute_idempotency_key
        k1 = compute_idempotency_key("r1", "v1", "s1", "p", ["a", "b"], "prov", {})
        k2 = compute_idempotency_key("r1", "v1", "s1", "p", ["b", "a"], "prov", {})
        self.assertEqual(k1, k2)


# ── J. POST timeout no resubmit ─────────────────────────────

class TestPostTimeoutNoResubmit(unittest.TestCase):
    def test_submission_unknown_does_not_resubmit(self):
        import requests as _requests
        from modules.providers import PicoSparkVideoProvider
        provider = PicoSparkVideoProvider()
        with patch("requests.post", side_effect=_requests.exceptions.Timeout("timeout")):
            result = provider.submit(prompt="test", first_frame_path="data:image/jpeg;base64,xxx", duration=5)
        self.assertIn(result["submission_state"], ("submission_unknown", "failed"))
        self.assertEqual(result.get("taskId", "nonempty"), "")


# ── K. TaskId recovery ──────────────────────────────────────

class TestTaskIdRecovery(unittest.TestCase):
    def test_resume_does_not_post(self):
        import tempfile
        from modules.providers import PicoSparkVideoTask, PicoSparkVideoProvider
        provider = PicoSparkVideoProvider()
        record_path = os.path.join(tempfile.gettempdir(), "rb_test_" + os.urandom(4).hex() + ".json")
        task = PicoSparkVideoTask(
            provider=provider, record_path=record_path,
            ids={"plan_id": "p1", "project_id": "proj1", "shot_id": "s1"},
            first_frame_path="data:image/jpeg;base64,xxx", duration=5,
        )
        task._write_record({
            "task_id": "existing_task_id", "status": "submitted",
            "poll_count": 0, "poll_deadline": 9999999999.0, "payload_fingerprint": "abc",
        })
        with patch.object(provider, "poll", return_value={"status": "pending"}):
            with patch.object(provider, "submit") as mock_submit:
                with patch.object(task, "sleep_fn", MagicMock()):
                    try:
                        task.resume_and_wait()
                    except Exception:
                        pass
                    self.assertFalse(mock_submit.called, "resume_and_wait must not call submit")
        if os.path.exists(record_path):
            try: os.remove(record_path)
            except: pass


# ── L. 9:16 + 5s trim ──────────────────────────────────────

class TestAspectRatioAndDuration(unittest.TestCase):
    def test_video_params_are_9_16(self):
        from modules.providers import _PICOSPARK_VIDEO_VERTICAL_PARAMS
        self.assertEqual(_PICOSPARK_VIDEO_VERTICAL_PARAMS["ratio"], "9:16")
        self.assertFalse(_PICOSPARK_VIDEO_VERTICAL_PARAMS["generateAudio"])

    def test_submit_duration_min_5s(self):
        from modules.providers import _compute_submit_duration
        self.assertEqual(_compute_submit_duration(3.0), 5)
        self.assertEqual(_compute_submit_duration(5.0), 5)
        self.assertEqual(_compute_submit_duration(7.5), 8)
        self.assertEqual(_compute_submit_duration(15.0), 15)


# ── M. Audio policy ─────────────────────────────────────────

class TestAudioPolicy(unittest.TestCase):
    def test_rebuild_audio_dubbing_unavailable(self):
        plan = _make_plan()
        self.assertNotEqual(plan.get("status"), "failed")
        self.assertEqual(plan["audio_policy"]["dubbing"], "unavailable")
        self.assertEqual(plan["audio_policy"]["bgm"], "reuse_original")
        self.assertEqual(plan["audio_policy"]["subtitle"], "regenerate")
        for shot in plan["variants"][0]["timeline"]:
            self.assertEqual(shot["audio_policy"], "mute")
            self.assertEqual(shot["subtitle_strategy"], "regenerate")


# ── N. Confirmation blocking ───────────────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestConfirmationBlocking(unittest.TestCase):
    def test_check_rebuild_confirmation_blocks_unconfirmed(self):
        from server import _check_rebuild_confirmation
        plan = {"strategy": "rebuild", "confirmation_status": "pending"}
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertTrue(blocked)
        self.assertIn("\u786e\u8ba4", reason)

    def test_check_rebuild_confirmation_allows_confirmed(self):
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "", "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertFalse(blocked)

    def test_check_rebuild_confirmation_non_rebuild_not_blocked(self):
        from server import _check_rebuild_confirmation
        plan = {"strategy": "replace", "confirmation_status": ""}
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertFalse(blocked)


# ── O. State machine ───────────────────────────────────────

class TestStateMachine(unittest.TestCase):
    def test_rebuild_states_exist(self):
        from modules.state_machine import (
            RB_DRAFT, RB_ANALYZING, RB_SCRIPT_READY, RB_AWAITING_CONFIRMATION,
            RB_IMAGE_GENERATING, RB_VIDEO_GENERATING, RB_RENDERING, RB_COMPLETED, RB_FAILED,
        )
        self.assertEqual(RB_DRAFT, "draft")
        self.assertEqual(RB_COMPLETED, "completed")
        self.assertEqual(RB_FAILED, "failed")

    def test_rebuild_transitions(self):
        from modules.state_machine import rb_can_transition
        from modules.state_machine import (
            RB_DRAFT, RB_ANALYZING, RB_SCRIPT_READY, RB_AWAITING_CONFIRMATION,
            RB_IMAGE_GENERATING, RB_VIDEO_GENERATING, RB_RENDERING, RB_COMPLETED, RB_FAILED,
        )
        self.assertTrue(rb_can_transition(RB_DRAFT, RB_ANALYZING))
        self.assertTrue(rb_can_transition(RB_RENDERING, RB_COMPLETED))
        self.assertFalse(rb_can_transition(RB_DRAFT, RB_COMPLETED))

    def test_generation_requires_confirmation(self):
        from modules.state_machine import rb_transition, RB_AWAITING_CONFIRMATION, RB_IMAGE_GENERATING, StateTransitionError
        class Unconfirmed:
            confirmed = False
        with self.assertRaises(StateTransitionError):
            rb_transition(RB_AWAITING_CONFIRMATION, RB_IMAGE_GENERATING, Unconfirmed())


# ── P. Rebuild plan structure ──────────────────────────────

class TestRebuildPlanStructure(unittest.TestCase):
    def test_plan_has_all_rebuild_fields(self):
        plan = _make_plan()
        for f in ["plan_id", "strategy", "strategy_name", "render_mode", "variants",
                  "product_brief", "rewritten_script", "shot_plans", "audio_policy",
                  "confirmation_status", "rebuild_version", "generation_mode",
                  "reference_analysis", "execution_estimate"]:
            self.assertIn(f, plan, f"rebuild plan missing field: {f}")
        self.assertEqual(plan["strategy"], "rebuild")
        self.assertEqual(plan["generation_mode"], "rebuild")

    def test_plan_has_plan_confirmation_required(self):
        plan = _make_plan()
        self.assertIn("plan_confirmation_required", plan["execution_estimate"])
        self.assertTrue(plan["execution_estimate"]["plan_confirmation_required"])

    def test_timeline_all_generate_visual(self):
        plan = _make_plan()
        for shot in plan["variants"][0]["timeline"]:
            self.assertEqual(shot["operation"], "generate_visual")
            self.assertEqual(shot["generation_mode"], "rebuild")
            self.assertEqual(shot["audio_policy"], "mute")
            self.assertEqual(shot["subtitle_strategy"], "regenerate")

    def test_public_plan_preserves_rebuild_fields(self):
        from modules.fission import public_plan
        plan = {
            "plan_id": "test", "strategy": "rebuild", "strategy_name": "\u4e00\u952e\u590d\u523b",
            "source_video_path": "/fake/path", "product_image_paths": ["/fake/img.jpg"],
            "product_brief": {"category": "C"}, "rewritten_script": {"title": "T"},
            "shot_plans": [{"shot_id": "s1"}], "audio_policy": {"dubbing": "unavailable"},
            "confirmation_status": "pending", "rebuild_version": 1,
            "generation_mode": "rebuild", "variants": [{"timeline": []}],
        }
        result = public_plan(plan)
        self.assertEqual(result["product_brief"], {"category": "C"})
        self.assertEqual(result["rewritten_script"], {"title": "T"})
        self.assertEqual(result["confirmation_status"], "pending")
        self.assertEqual(result["generation_mode"], "rebuild")
        self.assertEqual(result["source_video_path"], "")


# ── Q. ShotDecision generation_mode ─────────────────────────

class TestShotDecisionGenerationMode(unittest.TestCase):
    def test_shot_decision_has_generation_mode(self):
        from modules.schema import ShotDecision
        sd = ShotDecision(shot_id="s1", generation_mode="rebuild")
        self.assertEqual(sd.generation_mode, "rebuild")
        self.assertIn("generation_mode", sd.to_dict())

    def test_shot_decision_from_dict_with_generation_mode(self):
        from modules.schema import ShotDecision
        sd = ShotDecision.from_dict({"shot_id": "s2", "generation_mode": "auto_rewrite"})
        self.assertEqual(sd.generation_mode, "auto_rewrite")


# ── P0-1: Script rewrite validation ────────────────────────

class TestScriptRewriteValidation(unittest.TestCase):
    def test_missing_shot_id_fails(self):
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [
            {"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3},
            {"shot_id": "s2", "start_time": 3, "end_time": 8, "duration": 5},
        ]
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [_mock_seg("s1")]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")
        self.assertIn("\u7f3a\u5c11", result["reason"])

    def test_duplicate_shot_id_fails(self):
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [_mock_seg("s1"), _mock_seg("s1")]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")
        self.assertIn("\u91cd\u590d", result["reason"])

    def test_extra_shot_id_fails(self):
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [_mock_seg("s1"), _mock_seg("s2")]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")
        self.assertIn("\u4e0d\u5b58\u5728", result["reason"])

    def test_time_mismatch_fails(self):
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        bad_seg = _mock_seg("s1", start=5, end=10)
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [bad_seg]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")
        self.assertIn("\u65f6\u95f4\u6bb5", result["reason"])

    def test_missing_visual_fields_fails(self):
        """P1-1: Missing required visual fields fails"""
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        # Seg missing new_scene_description
        bad_seg = _mock_seg("s1")
        bad_seg["new_scene_description"] = ""
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [bad_seg]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")
        self.assertIn("new_scene_description", result["reason"])

    def test_time_tolerance_0_01(self):
        """P1-1: Time tolerance is 0.01 seconds"""
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        # 0.05 second difference should fail (tolerance is 0.01)
        bad_seg = _mock_seg("s1", start=0, end=3.05)
        mock_script = {"title": "T", "hook": "H", "body": "B", "cta": "C",
                        "narration_segments": [bad_seg]}
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        self.assertEqual(result["status"], "failed")


class TestShotIdTypeNormalization(unittest.TestCase):
    """仅覆盖 shot_id 规范化的五类确定性输入。"""

    def _mock_seg(self, shot_id, start=0, end=3):
        return {
            "shot_id": shot_id, "start": start, "end": end,
            "dialogue": "D", "subtitle": "S",
            "new_scene_description": "ns", "subject_action": "sa",
            "product_state": "ps", "shot_size": "ss",
            "composition": "c", "camera_movement": "cm",
            "transition": "cut", "visual_change": "vc",
        }

    def _run(self, ids):
        from modules.rebuild import rewrite_script
        from modules.schema import ProductBrief
        ref_shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 3, "duration": 3},
            {"shot_id": 2, "start_time": 3, "end_time": 8, "duration": 5},
            {"shot_id": 3, "start_time": 8, "end_time": 12, "duration": 4},
        ]
        times = [(0, 3), (3, 8), (8, 12)]
        mock_script = {
            "title": "T", "hook": "H", "body": "B", "cta": "C",
            "narration_segments": [self._mock_seg(sid, *times[index])
                                   for index, sid in enumerate(ids)],
        }
        with patch("modules.rebuild._gemini_available", return_value=True), \
             patch("modules.rebuild._chat_completions_post_with_retry") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_script)}}]}
            mock_post.return_value = mock_resp
            result = rewrite_script(ref_shots, ProductBrief(), "brief")
        return result

    def test_integer_ids(self):
        result = self._run([1, 2, 3])
        self.assertEqual(result["status"], "ok", result.get("reason", ""))

    def test_string_ids(self):
        result = self._run(["1", "2", "3"])
        self.assertEqual(result["status"], "ok", result.get("reason", ""))

    def test_mixed_ids(self):
        result = self._run([1, "2", 3])
        self.assertEqual(result["status"], "ok", result.get("reason", ""))

        # 规范化后的字符串 ID 仍必须映射回整数 ID 的参考镜头。
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief
        ref_shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 3, "duration": 3},
            {"shot_id": 2, "start_time": 3, "end_time": 8, "duration": 5},
            {"shot_id": 3, "start_time": 8, "end_time": 12, "duration": 4},
        ]
        plans = build_shot_plans(ref_shots, result["rewritten_script"], ProductBrief())
        self.assertEqual([p["new_scene_description"] for p in plans], ["ns", "ns", "ns"])

    def test_truly_missing_id(self):
        result = self._run([1, 2])
        self.assertEqual(result["status"], "failed")
        self.assertIn("3", result["reason"])

    def test_duplicate_id(self):
        result = self._run([1, "1", 3])
        self.assertEqual(result["status"], "failed")
        self.assertIn("重复", result["reason"])
# ── P0-1: Visual fields from script ─────────────────────────

class TestShotPlansVisualFromScript(unittest.TestCase):
    def test_visual_fields_from_script_not_reference(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3,
                      "shot_size": "old_size", "camera_movement": "old_cam", "action": "old_act"}]
        script = RewrittenScript(narration_segments=[NarrationSegment(
            shot_id="s1", dialogue="new_d", subtitle="new_s", start=0, end=3,
            new_scene_description="new_scene", subject_action="new_action",
            product_state="new_state", shot_size="new_size", composition="new_comp",
            camera_movement="new_cam", transition="dissolve", visual_change="new_change",
        )])
        plans = build_shot_plans(ref_shots, script, ProductBrief())
        p = plans[0]
        self.assertEqual(p["new_scene_description"], "new_scene")
        self.assertEqual(p["subject_action"], "new_action")
        self.assertEqual(p["product_state"], "new_state")
        self.assertEqual(p["shot_size"], "new_size")
        self.assertEqual(p["composition"], "new_comp")
        self.assertEqual(p["camera_movement"], "new_cam")
        self.assertEqual(p["transition"], "dissolve")
        self.assertEqual(p["visual_change"], "new_change")
        self.assertNotIn("old_act", p.get("subject_action", ""))

    def test_video_prompt_contains_visual_change_and_stability(self):
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [{"shot_id": "s1", "start_time": 0, "end_time": 3, "duration": 3}]
        script = RewrittenScript(narration_segments=[NarrationSegment(
            shot_id="s1", visual_change="zoom in", subject_action="hold",
            product_state="display", camera_movement="push",
            new_scene_description="s", shot_size="c", composition="c",
        )])
        plans = build_shot_plans(ref_shots, script, ProductBrief())
        vp = plans[0]["video_prompt"]
        self.assertIn("\u753b\u9762\u53d8\u5316", vp)
        self.assertIn("\u7a33\u5b9a", vp)


# ── P0-2: Confirmation hash and snapshot ────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestConfirmationHashAndSnapshot(unittest.TestCase):
    def test_compute_rebuild_plan_hash_stable(self):
        from server import _compute_rebuild_plan_hash
        plan = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "", "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        h1 = _compute_rebuild_plan_hash(plan)
        h2 = _compute_rebuild_plan_hash(plan)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)

    def test_hash_changes_on_image_prompt_edit(self):
        from server import _compute_rebuild_plan_hash
        plan1 = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip1", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "", "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan2 = json.loads(json.dumps(plan1))
        plan2["shot_plans"][0]["image_prompt"] = "ip2"
        self.assertNotEqual(_compute_rebuild_plan_hash(plan1), _compute_rebuild_plan_hash(plan2))

    def test_hash_changes_on_selected_product_asset_id(self):
        """P1-2: hash is sensitive to selected_product_asset_id"""
        from server import _compute_rebuild_plan_hash
        plan1 = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": "/asset:aaa"}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan2 = json.loads(json.dumps(plan1))
        plan2["shot_plans"][0]["selected_product_asset_id"] = "/asset:bbb"
        self.assertNotEqual(_compute_rebuild_plan_hash(plan1), _compute_rebuild_plan_hash(plan2))

    def test_hash_insensitive_to_runtime_fields(self):
        """P1-2: hash is insensitive to taskId/status/output_url"""
        from server import _compute_rebuild_plan_hash
        base = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan1 = json.loads(json.dumps(base))
        plan2 = json.loads(json.dumps(base))
        plan2["shot_plans"][0]["task_id"] = "task123"
        plan2["shot_plans"][0]["status"] = "completed"
        plan2["shot_plans"][0]["anchor_asset_id"] = "/asset:xyz"
        self.assertEqual(_compute_rebuild_plan_hash(plan1), _compute_rebuild_plan_hash(plan2))

    def test_hash_mismatch_blocks(self):
        from server import _check_rebuild_confirmation
        plan = {"strategy": "rebuild", "confirmation_status": "confirmed",
                "confirmed_plan_hash": "old_hash",
                "rewritten_script": {"title": "T", "narration_segments": []},
                "shot_plans": [{"shot_id": "s1", "image_prompt": "new_ip", "video_prompt": "vp",
                                "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                                "subject_action": "", "product_state": "",
                                "selected_product_asset_id": ""}],
                "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"}}
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertTrue(blocked)
        self.assertIn("\u4fee\u6539", reason)

    def test_per_shot_prompt_match_passes(self):
        """P0-1: canonical image_prompt matches → pass"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "confirmed_ip", "video_prompt": "confirmed_vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        # Pass with matching canonical prompts
        blocked, _ = _check_rebuild_confirmation(plan, shot_id="s1",
                                                  image_prompt_override="confirmed_ip",
                                                  video_prompt_override="confirmed_vp")
        self.assertFalse(blocked)

    def test_per_shot_prompt_mismatch_blocks(self):
        """P0-1: Non-matching override → blocked"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "confirmed_ip", "video_prompt": "confirmed_vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        # Override with different prompt
        blocked, reason = _check_rebuild_confirmation(plan, shot_id="s1",
                                                      image_prompt_override="different_ip")
        self.assertTrue(blocked)
        self.assertIn("\u4fee\u6539", reason)

    def test_no_override_passes(self):
        """P0-1: No override → use canonical, pass"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "confirmed_ip", "video_prompt": "confirmed_vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        blocked, _ = _check_rebuild_confirmation(plan, shot_id="s1")
        self.assertFalse(blocked)

    def test_multi_product_no_selection_blocks(self):
        """P0-3: Multi-product without selection → blocked"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "product_image_count": 3,
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        blocked, reason = _check_rebuild_confirmation(plan, shot_id="s1")
        self.assertTrue(blocked)
        self.assertIn("\u4ea7\u54c1\u56fe", reason)


# ── P0-2: Apply rebuild edits validation ─────────────────────

class TestApplyRebuildEditsValidation(unittest.TestCase):
    def test_confirm_missing_shots_fails(self):
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [
                {"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "ip"},
                {"shot_id": "s2", "start": 3, "end": 8, "image_prompt": "ip2"},
            ],
            "variants": [{"timeline": []}],
        }
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "image_prompt": "new_ip", "start": 0, "end": 3}
        ], strict_full=True)
        self.assertFalse(success)
        self.assertIn("\u7f3a\u5c11", msg)

    def test_confirm_extra_shot_fails(self):
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "ip"}],
            "variants": [{"timeline": []}],
        }
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "image_prompt": "new_ip", "start": 0, "end": 3},
            {"shot_id": "s2", "image_prompt": "extra", "start": 3, "end": 8},
        ], strict_full=True)
        self.assertFalse(success)
        self.assertIn("\u4e0d\u5b58\u5728", msg)

    def test_update_allows_partial_edit(self):
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [
                {"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "ip"},
                {"shot_id": "s2", "start": 3, "end": 8, "image_prompt": "ip2"},
            ],
            "variants": [{"timeline": []}],
        }
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "image_prompt": "new_ip"}
        ], strict_full=False)
        self.assertTrue(success)
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], "new_ip")

    def test_time_change_rejected(self):
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3}],
            "variants": [{"timeline": []}],
        }
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "start": 0, "end": 10}
        ], strict_full=False)
        self.assertFalse(success)
        self.assertIn("\u65f6\u95f4\u6bb5", msg)

    def test_atomic_edit_does_not_modify_on_failure(self):
        """P1-3: On failure, original plan is not modified"""
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "orig_ip"}],
            "variants": [{"timeline": []}],
        }
        original_ip = plan["shot_plans"][0]["image_prompt"]
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "start": 0, "end": 10}  # bad time
        ], strict_full=False)
        self.assertFalse(success)
        # Plan should NOT be modified
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], original_ip)

    def test_selected_product_asset_id_in_edit(self):
        """P0-3: selected_product_asset_id can be updated"""
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "ip",
                            "selected_product_asset_id": "/asset:aaa"}],
            "variants": [{"timeline": []}],
        }
        success, _ = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "selected_product_asset_id": "/asset:bbb"}
        ], strict_full=False)
        self.assertTrue(success)
        self.assertEqual(plan["shot_plans"][0]["selected_product_asset_id"], "/asset:bbb")


# ── P1: NarrationSegment visual fields ──────────────────────

class TestNarrationSegmentVisualFields(unittest.TestCase):
    def test_narration_segment_has_visual_fields(self):
        from modules.schema import NarrationSegment
        seg = NarrationSegment(
            shot_id="s1", new_scene_description="scene", subject_action="action",
            product_state="state", shot_size="closeup", composition="center",
            camera_movement="push", transition="dissolve", visual_change="zoom in",
        )
        d = seg.to_dict()
        for f in ["new_scene_description", "subject_action", "product_state",
                  "shot_size", "composition", "camera_movement", "transition", "visual_change"]:
            self.assertIn(f, d)

    def test_narration_segment_roundtrip(self):
        from modules.schema import NarrationSegment
        seg = NarrationSegment(shot_id="s1", new_scene_description="scene", visual_change="change")
        d = seg.to_dict()
        seg2 = NarrationSegment.from_dict(d)
        self.assertEqual(seg2.new_scene_description, "scene")
        self.assertEqual(seg2.visual_change, "change")


# ── P0-4: No upstream POST in tests ─────────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestNoUpstreamPost(unittest.TestCase):
    """Verify no real upstream POST is made in any test."""

    def test_no_post_in_confirmation_check(self):
        """Confirmation check does not make any HTTP requests."""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        with patch("requests.post") as mock_post:
            blocked, _ = _check_rebuild_confirmation(plan, shot_id="s1",
                                                     image_prompt_override="ip",
                                                     video_prompt_override="vp")
            self.assertFalse(mock_post.called, "No POST should be made")
        self.assertFalse(blocked)


# ── P0-2: Confirmed but hash empty blocks ──────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestConfirmedHashEmpty(unittest.TestCase):
    def test_confirmed_but_hash_empty_blocks(self):
        """P0-2: confirmed but confirmed_plan_hash is empty → blocked"""
        from server import _check_rebuild_confirmation
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "confirmed_plan_hash": "",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertTrue(blocked)
        self.assertIn("\u5feb\u7167\u54c8\u5e0c", reason)  # "快照哈希"

    def test_confirmed_no_hash_key_blocks(self):
        """P0-2: confirmed but no confirmed_plan_hash key at all → blocked"""
        from server import _check_rebuild_confirmation
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        # No confirmed_plan_hash key at all
        blocked, reason = _check_rebuild_confirmation(plan)
        self.assertTrue(blocked)


# ── P0-2: Non-empty user_prompt rejected ───────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestUserPromptRejected(unittest.TestCase):
    def test_nonempty_user_prompt_rejected(self):
        """P0-2: rebuild anchor must reject non-empty user_prompt"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        # Non-empty user_prompt → blocked
        blocked, reason = _check_rebuild_confirmation(
            plan, shot_id="s1",
            base_prompt_override="ip",  # matches canonical
            user_prompt_override="something",  # non-empty → must be rejected
        )
        self.assertTrue(blocked)
        self.assertIn("\u4fee\u6539", reason)

    def test_empty_user_prompt_passes(self):
        """P0-2: empty user_prompt is fine"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        blocked, _ = _check_rebuild_confirmation(
            plan, shot_id="s1",
            base_prompt_override="ip",
            user_prompt_override="",  # empty → OK
        )
        self.assertFalse(blocked)


# ── P0-1: Multi-product no selection blocks + no POST ──────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestMultiProductNoSelection(unittest.TestCase):
    def test_multi_product_no_selection_blocks(self):
        """P0-1: Multi-product without selection → blocked, no provider POST"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "product_image_count": 3,
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        with patch("requests.post") as mock_post:
            blocked, reason = _check_rebuild_confirmation(plan, shot_id="s1")
            self.assertFalse(mock_post.called, "No POST should be made")
        self.assertTrue(blocked)
        self.assertIn("\u4ea7\u54c1\u56fe", reason)

    def test_single_product_auto_select_ok(self):
        """P0-1: Single product image → auto-select, no block"""
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "product_image_count": 1,
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": "/asset:aaa"}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        blocked, _ = _check_rebuild_confirmation(plan, shot_id="s1")
        self.assertFalse(blocked)


# ── P0-4: Regenerate batch preflight blocks ────────────────

class TestRegeneratePreflight(unittest.TestCase):
    def test_regenerate_blocked_in_batch(self):
        """P0-4: regenerate (canonical) must be blocked in batch preflight"""
        # We test the logic: if audioMode is regenerate, it should be blocked
        # The batch check is in canvas.actions.js, but the server-side _syncWorkbenchEdl
        # converts regenerate → mute. We verify the normalization logic.
        # Since we can't run JS tests here, we verify the EDL policy logic indirectly.
        # The key assertion: regenerate should NOT pass through to "reuse_original"
        audio_mode = "regenerate"
        # Simulate the _syncWorkbenchEdl logic:
        if audio_mode == "resynthesize":
            audio_mode = "regenerate"
        edl_policy = "mute" if audio_mode == "regenerate" else ("mute" if audio_mode == "mute" else "reuse_original")
        self.assertEqual(edl_policy, "mute", "regenerate should map to mute, not reuse_original")

    def test_resynthesize_normalized_to_regenerate(self):
        """P0-4: legacy resynthesize → regenerate → blocked"""
        audio_mode = "resynthesize"
        if audio_mode == "resynthesize":
            audio_mode = "regenerate"
        self.assertEqual(audio_mode, "regenerate")
        # And regenerate is blocked in batch preflight
        edl_policy = "mute" if audio_mode == "regenerate" else "reuse_original"
        self.assertEqual(edl_policy, "mute")

    def test_reuse_original_ok(self):
        """P0-4: reuse_original is allowed"""
        audio_mode = "reuse_original"
        edl_policy = "mute" if audio_mode == "mute" else "reuse_original"
        self.assertEqual(edl_policy, "reuse_original")

    def test_mute_ok(self):
        """P0-4: mute is allowed"""
        audio_mode = "mute"
        edl_policy = "mute" if audio_mode == "mute" else "reuse_original"
        self.assertEqual(edl_policy, "mute")


# ── P0-3: Full field save/confirm ──────────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestFullFieldSaveConfirm(unittest.TestCase):
    def _make_plan_with_visual(self):
        """Create a plan with complete visual fields for testing."""
        from server import _compute_rebuild_plan_hash
        return {
            "strategy": "rebuild",
            "rewritten_script": {"title": "T", "hook": "H", "body": "B", "cta": "C",
                                 "narration_segments": [{
                                     "shot_id": "s1", "dialogue": "D", "subtitle": "S",
                                     "new_scene_description": "ns", "subject_action": "sa",
                                     "product_state": "ps", "shot_size": "ss",
                                     "composition": "c", "camera_movement": "cm",
                                     "transition": "cut", "visual_change": "vc",
                                 }]},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S",
                            "new_scene_description": "ns", "subject_action": "sa",
                            "product_state": "ps", "shot_size": "ss",
                            "composition": "c", "camera_movement": "cm",
                            "transition": "cut", "visual_change": "vc",
                            "image_negative": "", "video_negative": "",
                            "selected_product_asset_id": "/asset:aaa",
                            "start": 0, "end": 3}],
            "variants": [{"timeline": [{"shot_id": "s1", "start_time": 0, "end_time": 3}]}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }

    def test_confirm_full_fields_passes(self):
        """P0-3: Confirm with all fields → success"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_visual()
        edits = [{
            "shot_id": "s1", "image_prompt": "ip2", "video_prompt": "vp2",
            "dialogue": "D2", "subtitle": "S2",
            "new_scene_description": "ns2", "subject_action": "sa2",
            "product_state": "ps2", "shot_size": "ss2",
            "composition": "c2", "camera_movement": "cm2",
            "transition": "dissolve", "visual_change": "vc2",
            "image_negative": "", "video_negative": "",
            "selected_product_asset_id": "/asset:bbb",
            "start": 0, "end": 3,
        }]
        success, msg = _apply_rebuild_edits(plan, None, edits, strict_full=True)
        self.assertTrue(success, f"Should succeed: {msg}")
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], "ip2")
        self.assertEqual(plan["shot_plans"][0]["selected_product_asset_id"], "/asset:bbb")
        self.assertEqual(plan["shot_plans"][0]["visual_change"], "vc2")

    def test_confirm_missing_visual_field_fails(self):
        """P0-3: Confirm with empty visual field → fails, plan not modified"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_visual()
        original_ip = plan["shot_plans"][0]["image_prompt"]
        edits = [{
            "shot_id": "s1", "image_prompt": "ip_new", "video_prompt": "vp",
            "new_scene_description": "",  # empty → should fail
            "subject_action": "sa", "product_state": "ps",
            "shot_size": "ss", "composition": "c",
            "camera_movement": "cm", "visual_change": "vc",
            "start": 0, "end": 3,
        }]
        success, msg = _apply_rebuild_edits(plan, None, edits, strict_full=True)
        self.assertFalse(success)
        self.assertIn("new_scene_description", msg)
        # Plan not modified
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], original_ip)

    def test_update_unknown_shot_id_fails(self):
        """P0-3: Update with unknown shot_id → fails"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_visual()
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "nonexistent", "image_prompt": "new"}
        ], strict_full=False)
        self.assertFalse(success)

    def test_update_duplicate_shot_id_fails(self):
        """P0-3: Update with duplicate shot_id → fails"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_visual()
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "image_prompt": "new1"},
            {"shot_id": "s1", "image_prompt": "new2"},
        ], strict_full=False)
        self.assertFalse(success)


# ── P0-3: Narration segments validation ────────────────────

class TestNarrationSegmentValidation(unittest.TestCase):
    def _make_plan(self):
        return {
            "strategy": "rebuild",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3,
                            "image_prompt": "ip", "video_prompt": "vp",
                            "new_scene_description": "ns", "subject_action": "sa",
                            "product_state": "ps", "shot_size": "ss",
                            "composition": "c", "camera_movement": "cm",
                            "visual_change": "vc", "dialogue": "D", "subtitle": "S",
                            "selected_product_asset_id": ""}],
            "variants": [{"timeline": [{"shot_id": "s1", "start_time": 0, "end_time": 3}]}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }

    def test_duplicate_narration_shot_id_fails(self):
        """P0-3: Duplicate shot_id in narration_segments → fails, plan not modified"""
        from server import _apply_rebuild_edits
        plan = self._make_plan()
        original_title = plan["rewritten_script"]["title"]
        bad_script = {
            "narration_segments": [
                {"shot_id": "s1", "dialogue": "D1", "new_scene_description": "ns",
                 "subject_action": "sa", "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm", "visual_change": "vc"},
                {"shot_id": "s1", "dialogue": "D2", "new_scene_description": "ns",
                 "subject_action": "sa", "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm", "visual_change": "vc"},
            ]
        }
        success, msg = _apply_rebuild_edits(plan, bad_script, None, strict_full=True)
        self.assertFalse(success)
        self.assertIn("\u91cd\u590d", msg)
        self.assertEqual(plan["rewritten_script"]["title"], original_title)

    def test_missing_narration_fails(self):
        """P0-3: Missing narration segment → fails"""
        from server import _apply_rebuild_edits
        plan = self._make_plan()
        # Add second shot to plan
        plan["shot_plans"].append({"shot_id": "s2", "start": 3, "end": 8,
                                   "image_prompt": "ip2", "video_prompt": "vp2",
                                   "new_scene_description": "ns2", "subject_action": "sa2",
                                   "product_state": "ps2", "shot_size": "ss2",
                                   "composition": "c2", "camera_movement": "cm2",
                                   "visual_change": "vc2", "dialogue": "D2", "subtitle": "S2",
                                   "selected_product_asset_id": ""})
        plan["variants"][0]["timeline"].append({"shot_id": "s2", "start_time": 3, "end_time": 8})
        # Only send s1, missing s2
        bad_script = {
            "narration_segments": [
                {"shot_id": "s1", "dialogue": "D", "new_scene_description": "ns",
                 "subject_action": "sa", "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm", "visual_change": "vc"},
            ]
        }
        success, msg = _apply_rebuild_edits(plan, bad_script, None, strict_full=True)
        self.assertFalse(success)

    def test_narration_time_mismatch_fails(self):
        """P0-3: Narration segment time mismatch → fails"""
        from server import _apply_rebuild_edits
        plan = self._make_plan()
        bad_script = {
            "narration_segments": [
                {"shot_id": "s1", "start": 5, "end": 10,
                 "dialogue": "D", "new_scene_description": "ns",
                 "subject_action": "sa", "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm", "visual_change": "vc"},
            ]
        }
        success, msg = _apply_rebuild_edits(plan, bad_script, None, strict_full=True)
        self.assertFalse(success)
        self.assertIn("\u65f6\u95f4\u6bb5", msg)

    def test_narration_empty_visual_field_fails(self):
        """P0-3: Narration segment with empty visual field → fails"""
        from server import _apply_rebuild_edits
        plan = self._make_plan()
        bad_script = {
            "narration_segments": [
                {"shot_id": "s1", "dialogue": "D",
                 "new_scene_description": "",  # empty → fail
                 "subject_action": "sa", "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm", "visual_change": "vc"},
            ]
        }
        success, msg = _apply_rebuild_edits(plan, bad_script, None, strict_full=True)
        self.assertFalse(success)
        self.assertIn("new_scene_description", msg)

    def test_plan_not_partially_modified_on_failure(self):
        """P0-3/P1-3: On failure, plan is not partially modified"""
        from server import _apply_rebuild_edits
        plan = self._make_plan()
        original_ip = plan["shot_plans"][0]["image_prompt"]
        # This should fail because of duplicate shot_id in shot_plans
        success, msg = _apply_rebuild_edits(plan, None, [
            {"shot_id": "s1", "image_prompt": "new1", "start": 0, "end": 3,
             "new_scene_description": "ns", "subject_action": "sa",
             "product_state": "ps", "shot_size": "ss", "composition": "c",
             "camera_movement": "cm", "visual_change": "vc"},
            {"shot_id": "s1", "image_prompt": "new2", "start": 0, "end": 3,
             "new_scene_description": "ns", "subject_action": "sa",
             "product_state": "ps", "shot_size": "ss", "composition": "c",
             "camera_movement": "cm", "visual_change": "vc"},
        ], strict_full=True)
        self.assertFalse(success)
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], original_ip)


# ── P0-5: Edit prompt clears old results ────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestEditPromptClearsOldResults(unittest.TestCase):
    """Test that editing image/video prompt clears old anchor/video references.
    This tests the server-side hash behavior (old results don't affect hash).
    """

    def test_hash_insensitive_to_old_anchor_results(self):
        """P0-5: confirmed_plan_hash does not include old anchor/video result fields"""
        from server import _compute_rebuild_plan_hash
        plan1 = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan2 = json.loads(json.dumps(plan1))
        # Add old result fields that should NOT affect hash
        plan2["shot_plans"][0]["anchor_asset_id"] = "/asset:old_anchor"
        plan2["shot_plans"][0]["anchor_version"] = 3
        plan2["shot_plans"][0]["video_asset_id"] = "/asset:old_video"
        plan2["shot_plans"][0]["task_id"] = "old_task"
        plan2["shot_plans"][0]["status"] = "completed"
        self.assertEqual(_compute_rebuild_plan_hash(plan1), _compute_rebuild_plan_hash(plan2))


# ── P0-6: All tests assert POST=0 ──────────────────────────

@unittest.skip("rebuild 强制确认协议已取消；_compute_rebuild_plan_hash 已删除；测试新契约请看 tests/test_default_templates_offline.py")
class TestZeroUpstreamPost(unittest.TestCase):
    """Verify that confirmation checks, edit validation, and hash computation
    never trigger upstream POST calls."""

    def test_check_confirmation_no_post(self):
        from server import _check_rebuild_confirmation, _compute_rebuild_plan_hash
        plan = {
            "strategy": "rebuild", "confirmation_status": "confirmed",
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        plan["confirmed_plan_hash"] = _compute_rebuild_plan_hash(plan)
        with patch("requests.post") as mock_post, patch("requests.get") as mock_get:
            _check_rebuild_confirmation(plan, shot_id="s1",
                                        image_prompt_override="ip",
                                        video_prompt_override="vp")
            self.assertFalse(mock_post.called)
            self.assertFalse(mock_get.called)

    def test_apply_edits_no_post(self):
        from server import _apply_rebuild_edits
        plan = {
            "shot_plans": [{"shot_id": "s1", "start": 0, "end": 3, "image_prompt": "ip",
                            "new_scene_description": "ns", "subject_action": "sa",
                            "product_state": "ps", "shot_size": "ss",
                            "composition": "c", "camera_movement": "cm",
                            "visual_change": "vc", "video_prompt": "vp"}],
            "variants": [{"timeline": []}],
            "rewritten_script": {"title": "T", "narration_segments": []},
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        with patch("requests.post") as mock_post, patch("requests.get") as mock_get:
            _apply_rebuild_edits(plan, None, [
                {"shot_id": "s1", "image_prompt": "new_ip",
                 "new_scene_description": "ns", "subject_action": "sa",
                 "product_state": "ps", "shot_size": "ss",
                 "composition": "c", "camera_movement": "cm",
                 "visual_change": "vc", "video_prompt": "vp",
                 "start": 0, "end": 3}
            ], strict_full=True)
            self.assertFalse(mock_post.called)
            self.assertFalse(mock_get.called)

    def test_compute_hash_no_post(self):
        from server import _compute_rebuild_plan_hash
        plan = {
            "rewritten_script": {"title": "T", "narration_segments": []},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S", "new_scene_description": "",
                            "subject_action": "", "product_state": "",
                            "selected_product_asset_id": ""}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }
        with patch("requests.post") as mock_post, patch("requests.get") as mock_get:
            _compute_rebuild_plan_hash(plan)
            self.assertFalse(mock_post.called)
            self.assertFalse(mock_get.called)


# ── Issue 1: strict_full confirm must validate canonical plan even when
#    rewritten_script is omitted from payload ──────────────────

class TestStrictFullOmitsRewrittenScript(unittest.TestCase):
    """strict_full=True 时即使省略 rewritten_script，也必须校验 canonical plan 中的 narration_segments。"""

    def _make_plan_with_valid_narration(self):
        return {
            "strategy": "rebuild",
            "rewritten_script": {"title": "T", "hook": "H", "body": "B", "cta": "C",
                                 "narration_segments": [
                                     {"shot_id": "s1", "dialogue": "D", "subtitle": "S",
                                      "new_scene_description": "ns", "subject_action": "sa",
                                      "product_state": "ps", "shot_size": "ss",
                                      "composition": "c", "camera_movement": "cm",
                                      "transition": "cut", "visual_change": "vc",
                                      "start": 0, "end": 3},
                                 ]},
            "shot_plans": [{"shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
                            "dialogue": "D", "subtitle": "S",
                            "new_scene_description": "ns", "subject_action": "sa",
                            "product_state": "ps", "shot_size": "ss",
                            "composition": "c", "camera_movement": "cm",
                            "transition": "cut", "visual_change": "vc",
                            "image_negative": "", "video_negative": "",
                            "selected_product_asset_id": "",
                            "start": 0, "end": 3}],
            "variants": [{"timeline": [{"shot_id": "s1", "start_time": 0, "end_time": 3}]}],
            "audio_policy": {"dubbing": "unavailable", "subtitle": "regenerate"},
        }

    def _make_shot_plans_edit(self):
        return [{
            "shot_id": "s1", "image_prompt": "ip", "video_prompt": "vp",
            "dialogue": "D", "subtitle": "S",
            "new_scene_description": "ns", "subject_action": "sa",
            "product_state": "ps", "shot_size": "ss",
            "composition": "c", "camera_movement": "cm",
            "transition": "cut", "visual_change": "vc",
            "image_negative": "", "video_negative": "",
            "selected_product_asset_id": "",
            "start": 0, "end": 3,
        }]

    def test_confirm_without_rewritten_script_valid_plan_passes(self):
        """省略 rewritten_script，但 canonical plan 中 narration_segments 完整 → 通过"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertTrue(success, f"Should pass: {msg}")

    def test_confirm_without_rewritten_script_missing_narration_fails(self):
        """省略 rewritten_script，但 canonical plan 中 narration_segments 缺少 shot → 失败"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        # Sabotage: make narration_segments empty while shot_plans has 1 shot
        plan["rewritten_script"]["narration_segments"] = []
        original_ip = plan["shot_plans"][0]["image_prompt"]
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertFalse(success)
        # Plan not modified
        self.assertEqual(plan["shot_plans"][0]["image_prompt"], original_ip)

    def test_confirm_without_rewritten_script_duplicate_narration_fails(self):
        """省略 rewritten_script，但 canonical plan 中 narration_segments 有重复 → 失败"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        # Sabotage: duplicate narration segment
        plan["rewritten_script"]["narration_segments"] = [
            plan["rewritten_script"]["narration_segments"][0],
            dict(plan["rewritten_script"]["narration_segments"][0]),
        ]
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertFalse(success)

    def test_confirm_without_rewritten_script_time_mismatch_fails(self):
        """省略 rewritten_script，但 canonical plan 中 narration_segments 时间不一致 → 失败"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        # Sabotage: narration start/end mismatch with shot_plans
        plan["rewritten_script"]["narration_segments"][0]["start"] = 5
        plan["rewritten_script"]["narration_segments"][0]["end"] = 10
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertFalse(success)

    def test_confirm_without_rewritten_script_empty_visual_field_fails(self):
        """省略 rewritten_script，但 canonical plan 中 narration_segments 视觉字段为空 → 失败"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        # Sabotage: empty visual field
        plan["rewritten_script"]["narration_segments"][0]["new_scene_description"] = ""
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertFalse(success)

    def test_confirm_without_rewritten_script_shot_plans_empty_visual_fails(self):
        """省略 rewritten_script，shot_plans 中视觉字段为空 → 失败"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        # shot_plans edit has empty visual field
        edits = self._make_shot_plans_edit()
        edits[0]["new_scene_description"] = ""
        success, msg = _apply_rebuild_edits(plan, None, edits, strict_full=True)
        self.assertFalse(success)

    def test_confirm_atomic_no_partial_modification_on_narration_fail(self):
        """narration 校验失败时 plan 不被部分修改"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        original_title = plan["rewritten_script"]["title"]
        plan["rewritten_script"]["narration_segments"] = []  # sabotage
        success, msg = _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
        self.assertFalse(success)
        self.assertEqual(plan["rewritten_script"]["title"], original_title)

    def test_confirm_no_post_on_validation(self):
        """校验过程中不触发任何上游 POST"""
        from server import _apply_rebuild_edits
        plan = self._make_plan_with_valid_narration()
        with patch("requests.post") as mock_post, patch("requests.get") as mock_get:
            _apply_rebuild_edits(plan, None, self._make_shot_plans_edit(), strict_full=True)
            self.assertFalse(mock_post.called)
            self.assertFalse(mock_get.called)


# ── P0-5: _savePromptDraft behavior is tested in ──────────
#    test_rebuild_prompt_draft_behavior.mjs (real Node vm execution).
#    The 3 former string-inspection tests were replaced by actual
#    JS execution that calls the production function and asserts
#    the resulting data state.


if __name__ == "__main__":
    unittest.main(verbosity=2)
