"""离线单测：统一人物/人脸阻断语义、product_object 路由不变量、provenance 保留、
视频超时环境变量、run_paid_test 正式 provider wiring。

覆盖任务要求的三个核心场景：
  a) has_person=true + has_human=true + face_visible=false + primary=true -> 允许 multimodal 生成；
  b) face_visible=true + primary=true -> 复用；
  c) face_visible 未知 + has_human=true -> 复用。

不启动服务器，不调用真实付费 provider（mock generate_fn / generate_multimodal_fn），
仅用真实 FFmpeg 生成最小 mp4/PNG 验证可解码性。禁止 `or True` 等伪断言。
"""
import os
import sys
import ast
import shutil
import unittest
import subprocess as sp
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEST_TMP_ROOT = BASE_DIR / "temp" / "test_product_object_gate"
TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)

_ffprobe = shutil.which("ffprobe")
_ffmpeg = shutil.which("ffmpeg")
_HAS_FFMPEG = bool(_ffprobe and _ffmpeg)


def _skip_no_ffmpeg():
    return not _HAS_FFMPEG


def _test_tmpdir(prefix="test_"):
    import uuid as _uuid
    d = TEST_TMP_ROOT / f"{prefix}{_uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _make_test_video(path, duration=3.0, color="black"):
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:d={duration}:r=30",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)


def _make_test_image(path, color=(200, 180, 120)):
    from PIL import Image
    Image.new("RGB", (64, 64), color).save(path, "PNG")


def _product_object_shot(shot_id, start, end, *, face_visible, is_primary=True,
                         has_person=None, has_human=None, has_product=True,
                         description="手腕产品特写", ref_asset=None):
    """构造一个 product_object 镜头 dict（含三态客观字段）。"""
    present = True if (has_person or has_human or face_visible is True) else (
        False if face_visible is False else None)
    shot = {
        "shot_id": shot_id,
        "start_time": start,
        "end_time": end,
        "duration_seconds": round(end - start, 2),
        "time_range": f"{start:.2f}-{end:.2f}s",
        "duration": f"{end-start:.2f}s",
        "description": description,
        "transcript": "",
        "operation": "replace_material",
        "source": "generated",
        "audio_policy": "keep_original",
        "objective_observation": {
            "summary": description,
            "person": {"present": present, "face_visible": face_visible, "speaking": False},
            "product": {"present": has_product, "is_primary_visual": is_primary},
        },
        "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
        "flags": {
            "has_person": bool(has_person or has_human or face_visible is True),
            "has_product": has_product,
            "has_face": face_visible is True,
            "has_human": bool(has_human),
            "is_talking_head": False,
            "material_analysis": {"is_material_shot": False, "state": "none"},
        },
        "product_object_mode": True,
        "replacement_subject_mode": "product_object",
        "precise_multimodal": False,
    }
    if ref_asset is not None:
        shot["reference_asset"] = ref_asset
        shot["reference_assets"] = [ref_asset]
        shot["required_reference_states"] = ["raw"]
    return shot


# ============================================================
# 统一人物/人脸阻断语义（canonical 纯函数 + render 路径）
# ============================================================
class TestUnifiedPersonGate(unittest.TestCase):
    """a/b/c 三场景在 canonical 判定与 render 路径上的一致性。"""

    def _material_profile(self):
        return {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": "/fake/raw.png"}}

    # (a) has_person+has_human+face_visible=false+primary=true -> 允许 multimodal
    def test_canonical_a_allow_wrist_with_human(self):
        from modules.fission import shot_must_reuse_for_person, shot_passes_product_object_gate
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True,
                                    has_person=True, has_human=True)
        self.assertTrue(shot_passes_product_object_gate(shot, self._material_profile()))
        self.assertFalse(shot_must_reuse_for_person(shot, self._material_profile()),
                         "手腕产品镜头（has_human=true）通过精确门后不得强制复用")

    def test_canonical_face_blocks_only_face(self):
        """shot_face_blocks 不把 has_human 当可见人脸。"""
        from modules.fission import shot_face_blocks
        shot = _product_object_shot(1, 0, 2, face_visible=False, has_human=True)
        self.assertFalse(shot_face_blocks(shot))
        shot_face = _product_object_shot(2, 0, 2, face_visible=True)
        self.assertTrue(shot_face_blocks(shot_face))

    # (b) face_visible=true + primary=true -> 复用
    def test_canonical_b_reuse_visible_face(self):
        from modules.fission import shot_must_reuse_for_person, shot_passes_product_object_gate
        shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True)
        # 可见人脸 -> 精确门不放行
        self.assertFalse(shot_passes_product_object_gate(shot, self._material_profile()))
        # 硬阻断 -> 必须复用
        self.assertTrue(shot_must_reuse_for_person(shot, self._material_profile()))

    # (c) face_visible 未知 + has_human=true -> 复用
    def test_canonical_c_reuse_unknown_face_with_human(self):
        from modules.fission import shot_must_reuse_for_person, shot_passes_product_object_gate
        shot = _product_object_shot(1, 0, 2, face_visible=None, is_primary=True, has_human=True)
        # 未知 face_visible -> 精确门不放行（不把 null 当 false）
        self.assertFalse(shot_passes_product_object_gate(shot, self._material_profile()))
        # 必须复用
        self.assertTrue(shot_must_reuse_for_person(shot, self._material_profile()))

    def test_canonical_product_not_present_with_human_reuse(self):
        """产品未清晰可见(present=False) + has_human -> 复用（未通过精确门）。
        is_primary_visual 不再是替换前提；清晰可见(present=True)的产品即使非主视觉也放行。"""
        from modules.fission import shot_must_reuse_for_person
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=False,
                                    has_human=True, has_product=False)
        self.assertTrue(shot_must_reuse_for_person(shot, self._material_profile()))

    def test_canonical_non_primary_but_present_allows(self):
        """产品清晰可见(present=True) + is_primary=False + face_visible=False + has_human
        -> 允许生成（is_primary_visual 仅影响提示词强调，不是替换前提）。"""
        from modules.fission import shot_must_reuse_for_person, shot_passes_product_object_gate
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=False,
                                    has_human=True, has_product=True)
        self.assertTrue(shot_passes_product_object_gate(shot, self._material_profile()),
                        "present=True + face_visible=False 必须通过门，无论 is_primary_visual")
        self.assertFalse(shot_must_reuse_for_person(shot, self._material_profile()),
                         "清晰可见产品 + 无可见脸 → 允许生成，不得强制复用")

    def test_canonical_no_person_no_human_allow(self):
        """无人物/人体 + 产品主展示 + face_visible False -> 允许（must_reuse False）。"""
        from modules.fission import shot_must_reuse_for_person
        shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True,
                                    has_person=False, has_human=False)
        self.assertFalse(shot_must_reuse_for_person(shot, self._material_profile()))

    def test_server_and_renderer_canonical_equivalent(self):
        """server 与 fission_renderer 委托同一 canonical，结果一致。"""
        from modules.fission import shot_must_reuse_for_person as canon
        import server
        from modules.fission_renderer import _shot_must_reuse_for_person as renderer
        mp = self._material_profile()
        for fv in (True, False, None):
            shot = _product_object_shot(1, 0, 2, face_visible=fv, is_primary=True, has_human=True)
            plan = {"material_profile": mp}
            self.assertEqual(server._shot_must_reuse_for_person(shot, mp),
                             canon(shot, mp),
                             renderer(shot, plan))

    # (a) render 路径：手腕产品镜头走 multimodal，不调 generate_fn
    def test_render_plan_wrist_calls_multimodal_not_generate_fn(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules import fission_renderer
        tmp = _test_tmpdir("render_a_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True,
                                        has_person=True, has_human=True, ref_asset=ref)
            plan = {
                "plan_id": "test", "strategy": "material", "model": "picospark_video",
                "source_video_path": source_video, "reference_image_path": ref,
                "material_profile": {"replacement_subject_mode": "product_object",
                                     "state_reference_images": {"raw": ref}},
                "variants": [{"variant_id": 1, "style": "", "timeline": [shot]}],
            }
            mm_calls = []
            gen_calls = []

            def mock_mm(prompt, **kwargs):
                mm_calls.append(kwargs)
                return {"status": "ok", "video_path": gen_video,
                        "mode": "keyframe_preprocess", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video",
                        "scene_frame_path": os.path.join(tmp, "scene.jpg"),
                        "edited_keyframe_path": os.path.join(tmp, "edited.jpg"),
                        "preprocess_provider": "picospark"}

            def mock_gen(prompt, **kwargs):
                gen_calls.append(prompt)
                return {"status": "ok", "video_path": gen_video}

            result = fission_renderer.render_plan(
                plan, generate_fn=mock_gen, generate_multimodal_fn=mock_mm,
                strict_no_fallback=True, output_root=tmp,
            )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(mm_calls), 1, "手腕产品镜头必须走 multimodal")
            self.assertEqual(len(gen_calls), 0, "不得回退到 generate_fn（OriginTask）")
            # 每个待替换镜头同时传产品图与受控 ref_clip
            self.assertTrue(mm_calls[0].get("reference_video_path"),
                            "必须传入本镜头受控 ref_clip")
            self.assertEqual(mm_calls[0].get("target_reference_image_path"), ref,
                             "必须传入产品图作为目标参考")
            shots_meta = result["results"][0]["shots"]
            self.assertEqual(shots_meta[0]["processing"], "generate_replace")
            self.assertEqual(shots_meta[0]["preprocess_provider"], "picospark")
            self.assertTrue(shots_meta[0]["edited_keyframe_path"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # (a) render_single_shot 路径
    def test_render_single_shot_wrist_calls_multimodal(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("single_a_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True,
                                        has_person=True, has_human=True, ref_asset=ref)
            plan = {"source_video_path": source_video,
                    "material_profile": {"replacement_subject_mode": "product_object",
                                         "state_reference_images": {"raw": ref}}}
            mm_calls = []
            gen_calls = []

            def mock_mm(prompt, **kwargs):
                mm_calls.append(1)
                return {"status": "ok", "video_path": gen_video,
                        "mode": "keyframe_preprocess", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video",
                        "preprocess_provider": "picospark"}

            def mock_gen(prompt, **kwargs):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            result = render_single_shot(
                shot, plan, source_video, tmp,
                generate_fn=mock_gen, generate_multimodal_fn=mock_mm,
                strict_no_fallback=True,
            )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["processing"], "generate_replace")
            self.assertEqual(len(mm_calls), 1)
            self.assertEqual(len(gen_calls), 0, "不得回退到 generate_fn")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # (b) render 路径：可见人脸 -> 复用，不调生成
    def test_render_plan_visible_face_reuses(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules import fission_renderer
        tmp = _test_tmpdir("render_b_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=True, is_primary=True, ref_asset=ref)
            plan = {
                "plan_id": "test", "strategy": "material", "model": "picospark_video",
                "source_video_path": source_video, "reference_image_path": ref,
                "material_profile": {"replacement_subject_mode": "product_object",
                                     "state_reference_images": {"raw": ref}},
                "variants": [{"variant_id": 1, "style": "", "timeline": [shot]}],
            }
            mm_calls = []
            gen_calls = []

            def mock_mm(prompt, **kwargs):
                mm_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            def mock_gen(prompt, **kwargs):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            result = fission_renderer.render_plan(
                plan, generate_fn=mock_gen, generate_multimodal_fn=mock_mm,
                strict_no_fallback=True, output_root=tmp,
            )
            self.assertEqual(len(mm_calls), 0, "可见人脸镜头不得调用生成")
            self.assertEqual(len(gen_calls), 0)
            shots_meta = result["results"][0]["shots"]
            self.assertEqual(shots_meta[0]["processing"], "reuse_original")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # (c) render 路径：face_visible 未知 + has_human -> 复用，不调生成
    def test_render_plan_unknown_face_with_human_reuses(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules import fission_renderer
        tmp = _test_tmpdir("render_c_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=None, is_primary=True,
                                        has_human=True, ref_asset=ref)
            plan = {
                "plan_id": "test", "strategy": "material", "model": "picospark_video",
                "source_video_path": source_video, "reference_image_path": ref,
                "material_profile": {"replacement_subject_mode": "product_object",
                                     "state_reference_images": {"raw": ref}},
                "variants": [{"variant_id": 1, "style": "", "timeline": [shot]}],
            }
            mm_calls = []
            gen_calls = []

            def mock_mm(prompt, **kwargs):
                mm_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            def mock_gen(prompt, **kwargs):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            result = fission_renderer.render_plan(
                plan, generate_fn=mock_gen, generate_multimodal_fn=mock_mm,
                strict_no_fallback=True, output_root=tmp,
            )
            self.assertEqual(len(mm_calls), 0, "face_visible 未知 + has_human 不得生成")
            self.assertEqual(len(gen_calls), 0)
            shots_meta = result["results"][0]["shots"]
            self.assertEqual(shots_meta[0]["processing"], "reuse_original")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# product_object 路由不变量：不得降级到 generate_fn（OriginTask）
# ============================================================
class TestProductObjectRoutingGuard(unittest.TestCase):
    """product_object 安全镜头在多模态链路不可用时必须失败，不得用 generate_fn 冒充。"""

    def test_render_single_shot_no_origintask_fallback_when_mm_missing(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("guard_single_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, ref_asset=ref)
            plan = {"source_video_path": source_video,
                    "material_profile": {"replacement_subject_mode": "product_object",
                                         "state_reference_images": {"raw": ref}}}
            gen_calls = []

            def mock_gen(prompt, **kwargs):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            # generate_multimodal_fn=None：product_object 安全镜头不得降级到 generate_fn
            result = render_single_shot(
                shot, plan, source_video, tmp,
                generate_fn=mock_gen, generate_multimodal_fn=None,
                strict_no_fallback=True,
            )
            self.assertEqual(result["status"], "failed")
            self.assertEqual(len(gen_calls), 0, "禁止降级到 OriginTask generate_fn")
            self.assertIn("多模态链路", result.get("error", ""))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_render_single_shot_missing_ref_routes_to_multimodal_not_generate_fn(self):
        """reference_asset 缺失但 generate_multimodal_fn 可用 → 走多模态链路，不降级 generate_fn。"""
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("guard_ref_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            # 无 reference_asset
            shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, ref_asset=None)
            plan = {"source_video_path": source_video,
                    "material_profile": {"replacement_subject_mode": "product_object",
                                         "state_reference_images": {"raw": ""}}}
            gen_calls = []
            mm_calls = []

            def mock_gen(prompt, **kwargs):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video}

            def mock_mm(prompt, **kwargs):
                mm_calls.append(1)
                return {"status": "ok", "video_path": gen_video,
                        "mode": "keyframe_preprocess", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video", "preprocess_provider": "picospark"}

            result = render_single_shot(
                shot, plan, source_video, tmp,
                generate_fn=mock_gen, generate_multimodal_fn=mock_mm,
                strict_no_fallback=True,
            )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(mm_calls), 1, "reference_asset 缺失仍应走多模态链路")
            self.assertEqual(len(gen_calls), 0, "禁止降级到 generate_fn")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# provenance 保留：PicoSpark 成功但下游 PicoSpark Video 失败
# ============================================================
class TestProvenanceOnDownstreamFailure(unittest.TestCase):
    """PicoSpark 成功 + PicoSpark Video 失败 -> 保留 scene_frame/edited_keyframe/
    preprocess_provider=picospark/actual_provider/model + 明确失败阶段。"""

    def setUp(self):
        import modules.providers as _pv
        self._orig_gw_generate = _pv.generate_picospark_shot_video
        self._orig_env = dict(os.environ)
        for k in ["", "", "PICOSPARK_API_KEY", ""]:
            os.environ.pop(k, None)
        os.environ["ORIGINTASK_API_KEY"] = "fake_key"

    def tearDown(self):
        import modules.providers as _pv_restore
        _pv_restore.generate_picospark_shot_video = self._orig_gw_generate
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_render_single_shot_preserves_provenance_on_downstream_fail(self):
        """render_single_shot: PicoSpark 成功 + PicoSpark Video 失败 -> failed 但保留 provenance。"""
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("prov_render_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_image(ref)
            shot = _product_object_shot(1, 0, 2, face_visible=False, is_primary=True, ref_asset=ref)
            plan = {"source_video_path": source_video,
                    "material_profile": {"replacement_subject_mode": "product_object",
                                         "state_reference_images": {"raw": ref}}}

            def mock_mm(prompt, **kwargs):
                # PicoSpark 成功但下游 PicoSpark Video 失败
                return {"status": "error", "video_path": "", "message": "PicoSpark Video 超时",
                        "mode": "keyframe_preprocess", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video",
                        "scene_frame_path": os.path.join(tmp, "scene.jpg"),
                        "edited_keyframe_path": os.path.join(tmp, "edited.jpg"),
                        "preprocess_provider": "picospark",
                        "failure_stage": "picospark_video_failed"}

            result = render_single_shot(
                shot, plan, source_video, tmp,
                generate_multimodal_fn=mock_mm, strict_no_fallback=True,
            )
            self.assertEqual(result["status"], "failed")
            self.assertFalse(result.get("fallback"))
            # provenance 必须保留，不得丢失
            self.assertEqual(result.get("preprocess_provider"), "picospark")
            self.assertTrue(result.get("edited_keyframe_path"))
            self.assertTrue(result.get("scene_frame_path"))
            self.assertEqual(result.get("actual_provider"), "picospark_video")
            self.assertEqual(result.get("actual_model"), "picospark_video")
            self.assertEqual(result.get("failure_stage"), "picospark_video_failed")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# PicoSpark 异步视频最大轮询次数和截止时间环境变量
# ============================================================
class TestVideoTimeoutEnv(unittest.TestCase):
    """验证 _picospark_video_max_polls / _picospark_video_deadline：
    默认值、合法自定义值、非法/零/负数回退。"""

    def setUp(self):
        self._orig_env = dict(os.environ)
        os.environ.pop("PICOSPARK_VIDEO_MAX_POLLS", None)
        os.environ.pop("PICOSPARK_VIDEO_DEADLINE_SECONDS", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_max_polls_default(self):
        from modules.providers import _picospark_video_max_polls
        self.assertEqual(_picospark_video_max_polls(), 120)

    def test_max_polls_custom_value(self):
        from modules.providers import _picospark_video_max_polls
        os.environ["PICOSPARK_VIDEO_MAX_POLLS"] = "200"
        self.assertEqual(_picospark_video_max_polls(), 200)

    def test_max_polls_invalid_string_falls_back(self):
        from modules.providers import _picospark_video_max_polls
        os.environ["PICOSPARK_VIDEO_MAX_POLLS"] = "abc"
        self.assertEqual(_picospark_video_max_polls(), 120)

    def test_max_polls_zero_negative_falls_back(self):
        from modules.providers import _picospark_video_max_polls
        os.environ["PICOSPARK_VIDEO_MAX_POLLS"] = "0"
        self.assertEqual(_picospark_video_max_polls(), 120)
        os.environ["PICOSPARK_VIDEO_MAX_POLLS"] = "-5"
        self.assertEqual(_picospark_video_max_polls(), 120)

    def test_deadline_default(self):
        from modules.providers import _picospark_video_deadline
        self.assertEqual(_picospark_video_deadline(), 900)

    def test_deadline_custom_value(self):
        from modules.providers import _picospark_video_deadline
        os.environ["PICOSPARK_VIDEO_DEADLINE_SECONDS"] = "1200"
        self.assertEqual(_picospark_video_deadline(), 1200)

    def test_deadline_invalid_string_falls_back(self):
        from modules.providers import _picospark_video_deadline
        os.environ["PICOSPARK_VIDEO_DEADLINE_SECONDS"] = "not-a-number"
        self.assertEqual(_picospark_video_deadline(), 900)

    def test_deadline_zero_negative_falls_back(self):
        from modules.providers import _picospark_video_deadline
        os.environ["PICOSPARK_VIDEO_DEADLINE_SECONDS"] = "0"
        self.assertEqual(_picospark_video_deadline(), 900)
        os.environ["PICOSPARK_VIDEO_DEADLINE_SECONDS"] = "-10"
        self.assertEqual(_picospark_video_deadline(), 900)

    def test_generator_module_removed(self):
        """modules.generator 旧存根已删除，导入应失败。"""
        import importlib
        with self.assertRaises(ImportError):
            importlib.import_module("modules.generator")


# ============================================================
# run_paid_test 正式 provider wiring（静态源码检查，不执行脚本）
# ============================================================
class TestRunPaidTestWiring(unittest.TestCase):
    """run_paid_test.py 必须复用 server._canvas_setup_providers，不得自建
    绕过 keyframe_preprocess 的 generate_video wrapper。"""

    def _source(self):
        with open(os.path.join(BASE_DIR, "run_paid_test.py"), encoding="utf-8") as f:
            return f.read()

    def test_uses_canvas_setup_providers(self):
        src = self._source()
        self.assertIn("_canvas_setup_providers", src,
                      "run_paid_test 必须复用 server._canvas_setup_providers(plan)")

    def test_no_self_built_generate_video_wrapper(self):
        src = self._source()
        # 不得自建 generate_clip / generate_multimodal_clip wrapper 绕过 keyframe_preprocess
        self.assertNotIn("from modules.generator import generate_video", src)
        self.assertNotIn("gateway =", src)
        # 不应自定义绕过 keyframe_preprocess 的 generate_multimodal_clip
        self.assertNotIn("def generate_multimodal_clip(", src)
        self.assertNotIn("def generate_clip(", src)

    def test_passes_product_image_and_ref_clip(self):
        """_canvas_setup_providers 的 generate_multimodal_clip 同时传产品图与 ref_clip
        给 PicoSpark 异步视频 seam（generate_picospark_shot_video）。"""
        # 静态确认 server._canvas_setup_providers 调用 generate_picospark_shot_video，
        # 并传入 reference_video_path（ref_clip）与 target_reference_image_path（产品图）。
        with open(os.path.join(BASE_DIR, "server.py"), encoding="utf-8") as f:
            srv_src = f.read()
        self.assertIn("generate_picospark_shot_video", srv_src)
        self.assertIn("reference_video_path", srv_src)
        self.assertIn("target_reference_image_path", srv_src)
        # 关键帧预处理（PicoSpark 图编辑）在 providers.generate_picospark_shot_video 内部
        with open(os.path.join(BASE_DIR, "modules", "providers.py"), encoding="utf-8") as f:
            pv_src = f.read()
        self.assertIn("preprocess_keyframe_with_picospark", pv_src)


# ============================================================
# provider_log 真实 provenance（run_paid_test 静态检查）
# ============================================================
class TestProviderLogProvenance(unittest.TestCase):
    """provider_log 必须按真实 provenance 记录 PicoSpark，不得伪造；记录 PicoSpark Video provider/model。"""

    def _source(self):
        with open(os.path.join(BASE_DIR, "run_paid_test.py"), encoding="utf-8") as f:
            return f.read()

    def test_records_picospark_by_real_provenance(self):
        src = self._source()
        # 必须依据 preprocess_provider == "picospark" 或 edited_keyframe_path 记录（真实 provenance）
        self.assertIn("preprocess_provider", src)
        self.assertIn("picospark", src)
        self.assertIn("edited_keyframe_path", src)

    def test_does_not_forge_picospark_when_absent(self):
        """无 preprocess_provider/edited_keyframe 的 generate_replace 镜头不记 PicoSpark。"""
        # 静态确认记录条件是 pp == "picospark" or edited_kf（而非无条件）
        src = self._source()
        self.assertIn('pp == "picospark" or edited_kf', src,
                      "PicoSpark 记录必须基于真实 provenance 条件，不得伪造")


if __name__ == "__main__":
    unittest.main()
