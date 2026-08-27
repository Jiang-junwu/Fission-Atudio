"""隔离单测：fission_renderer 的 A/B/C/D 严格行为。

A. compose_segments：原片有音频时音频提取/混流任一步失败即 failed；
   最终 master 必须经 probe 校验 has_audio/duration/fps/width/height 与时长容差。
B. render_single_shot：normalise 失败必须 failed（禁止改用 trimmed_path 冒充成功）；
   返回 ok 前严格 probe；shot_id 转安全文件名，支持字符串。
C. 真人/人脸/人物/口播保护：复用 modules.fission 的 canonical _shot_flags +
   enforce_product_only_replacement，覆盖 has_person/has_face/has_human/is_talking_head；
   真人、配音、背景、非产品镜头只能 reuse_original。
D. strict_no_fallback：provider 失败时 fallback_count=0 且总体 failed，不暴露原片为成功。

不启动服务器，不调用真实付费 provider（mock generate_fn），仅用真实 FFmpeg 生成最小 mp4/PNG。
禁止 `or True` 等伪断言。
"""
import os
import sys
import shutil
import unittest
import subprocess as sp
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEST_TMP_ROOT = BASE_DIR / "temp" / "test_fission_renderer_strict"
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
    """最小测试 mp4（720x1280, 30fps, 无音轨）。"""
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:d={duration}:r=30",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)


def _make_test_video_with_audio(path, duration=3.0):
    """最小测试 mp4（720x1280, 30fps, 含正弦音轨）。"""
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=black:s=720x1280:d={duration}:r=30",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)


def _make_test_image(path, color=(200, 180, 120)):
    from PIL import Image
    Image.new("RGB", (64, 64), color).save(path, "PNG")


def _material_shot(shot_id, start, end, state, source="原料", confidence=0.85,
                   description="原料特写", has_person=False):
    return {
        "shot_id": shot_id,
        "start_time": start,
        "end_time": end,
        "duration_seconds": round(end - start, 2),
        "time_range": f"{start:.2f}-{end:.2f}s",
        "duration": f"{end-start:.2f}s",
        "description": description,
        "has_person": has_person,
        "has_product": False,
        "shot_role": "body",
        "operation": "replace_material" if not has_person else "keep",
        "audio_policy": "keep_original",
        "objective_observation": {
            "summary": description,
            "person": {"present": has_person},
            "product": {"present": False, "category": ""},
        },
        "material_analysis": {
            "is_material_shot": True,
            "source_material": source,
            "state": state,
            "action": "展示",
            "evidence": ["测试"],
            "confidence": confidence,
        },
        "flags": {
            "has_person": has_person,
            "is_talking_head": has_person,
            "has_product": False,
            "has_raw_material": True,
            "material_analysis": {
                "is_material_shot": True,
                "source_material": source,
                "state": state,
                "confidence": confidence,
            },
        },
    }


def _person_shot(shot_id, start, end, description="口播镜头"):
    return {
        "shot_id": shot_id,
        "start_time": start,
        "end_time": end,
        "duration_seconds": round(end - start, 2),
        "time_range": f"{start:.2f}-{end:.2f}s",
        "description": description,
        "has_person": True,
        "has_product": False,
        "shot_role": "body",
        "operation": "keep",
        "audio_policy": "keep_original",
        "transcript": "这是一个口播镜头",
        "objective_observation": {
            "summary": description,
            "person": {"present": True},
            "product": {"present": False, "category": ""},
        },
        "flags": {
            "has_person": True,
            "is_talking_head": True,
            "has_product": False,
            "has_raw_material": False,
            "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
        },
    }


def _human_signal_material_shot(shot_id, start, end, state, *, has_face=False, has_human=False):
    """产品/原料镜头但携带 has_face/has_human 额外真人信号（has_person 仍为 False）。"""
    shot = _material_shot(shot_id, start, end, state, has_person=False)
    shot["has_face"] = has_face
    shot["has_human"] = has_human
    shot["flags"]["has_face"] = has_face
    shot["flags"]["has_human"] = has_human
    return shot


def _background_shot(shot_id, start, end, description="环境背景镜头"):
    """非产品/原料镜头，已被标记为生成操作。"""
    return {
        "shot_id": shot_id,
        "start_time": start,
        "end_time": end,
        "duration_seconds": round(end - start, 2),
        "time_range": f"{start:.2f}-{end:.2f}s",
        "description": description,
        "has_person": False,
        "has_product": False,
        "shot_role": "body",
        "operation": "replace_visual",
        "audio_policy": "keep_original",
        "objective_observation": {
            "summary": description,
            "person": {"present": False},
            "product": {"present": False, "category": ""},
        },
        "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
        "flags": {
            "has_person": False,
            "is_talking_head": False,
            "has_product": False,
            "has_raw_material": False,
            "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
        },
    }


def _make_plan(shots, source_video, raw_ref):
    from modules import fission
    return fission.build_fission_plan(
        shots, strategy="material", count=1, model="picospark_video",
        source_video_path=source_video, reference_image_path=raw_ref,
        material_profile={
            "source_material": "原料A", "target_material": "原料B",
            "requested_image_provider": "picospark",
            "state_reference_images": {"raw": raw_ref, "powder": raw_ref},
        },
    )


# ============================================================
# A. compose_segments 音频与 master 校验
# ============================================================
class TestComposeAudioStrict(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("compose_a_")
        self.source_audio = os.path.join(self.tmp, "source_audio.mp4")
        self.source_noaudio = os.path.join(self.tmp, "source_noaudio.mp4")
        self.seg1 = os.path.join(self.tmp, "seg1.mp4")
        self.seg2 = os.path.join(self.tmp, "seg2.mp4")
        _make_test_video_with_audio(self.source_audio, 6.0)
        _make_test_video(self.source_noaudio, 6.0)
        _make_test_video(self.seg1, 2.0, color="0x88ff88")
        _make_test_video(self.seg2, 2.0, color="0xff8888")
        self.output = os.path.join(self.tmp, "master.mp4")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ok_specs(self):
        return [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": self.seg2, "processing": "generate_replace",
             "status": "ok", "start_time": 2, "end_time": 4, "duration": 2,
             "audio_policy": "keep_original"},
        ]

    def test_compose_audio_master_validated_ok(self):
        """原片有音频 → 混流成功 → master 有音频、参数有效、时长在容差内。"""
        from modules.fission_renderer import compose_segments
        result = compose_segments(self._ok_specs(), self.output,
                                  source_audio_path=self.source_audio,
                                  strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(os.path.isfile(result["master_path"]))
        media = result["master_media"]
        self.assertTrue(media["has_audio"], "混流后 master 必须含音轨")
        self.assertTrue(media["has_video"])
        self.assertGreater(media["width"], 0)
        self.assertGreater(media["height"], 0)
        self.assertGreater(media["fps"], 0)
        self.assertLessEqual(abs(media["duration"] - 4.0), 1.0)

    def test_compose_audio_mix_failure_returns_failed(self):
        """原片有音频但混流失败 → failed（禁止 except pass 吞错）。"""
        import modules.fission_renderer as fr
        result = {}
        orig_run = fr._run

        def patched_run(cmd, timeout=900):
            if any(str(a).endswith(".audio_tmp.mp4") for a in cmd):
                raise RuntimeError("混流模拟失败")
            return orig_run(cmd, timeout)

        fr._run = patched_run
        try:
            result = fr.compose_segments(self._ok_specs(), self.output,
                                         source_audio_path=self.source_audio,
                                         strict_no_fallback=True)
        finally:
            fr._run = orig_run
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["master_path"], "")
        self.assertIn("音轨混流失败", result["message"])

    def test_compose_audio_probe_failure_returns_failed(self):
        """原片音轨探测失败（损坏源）→ failed。"""
        from modules.fission_renderer import compose_segments
        corrupt = os.path.join(self.tmp, "corrupt.mp4")
        with open(corrupt, "wb") as f:
            f.write(b"not a video file at all")
        result = compose_segments(self._ok_specs(), self.output,
                                 source_audio_path=corrupt,
                                 strict_no_fallback=True)
        self.assertEqual(result["status"], "failed")
        self.assertIn("音轨探测失败", result["message"])

    def test_compose_duration_tolerance_returns_failed(self):
        """master 时长与分镜总时长超出容差 → failed。"""
        from modules.fission_renderer import compose_segments
        specs = [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 10, "duration": 10,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": self.seg2, "processing": "reuse_original",
             "status": "ok", "start_time": 10, "end_time": 20, "duration": 10,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, strict_no_fallback=True,
                                  duration_tolerance=1.0)
        self.assertEqual(result["status"], "failed")
        self.assertIn("合成时长异常", result["message"])


# ============================================================
# B. render_single_shot normalise/probe/安全文件名
# ============================================================
class TestRenderSingleShotStrict(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("render_b_")
        self.source_video = os.path.join(self.tmp, "source.mp4")
        self.gen_video = os.path.join(self.tmp, "gen.mp4")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        self.output_dir = os.path.join(self.tmp, "output")
        os.makedirs(self.output_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render_normalise_failure_returns_failed(self):
        """normalise 失败必须 failed，禁止改用 trimmed_path 继续成功。"""
        import modules.fission_renderer as fr
        shot = _material_shot(1, 0, 2.0, "raw")
        orig_normalise = fr._normalise_segment

        def boom(*a, **k):
            raise RuntimeError("normalise-boom")

        fr._normalise_segment = boom
        try:
            result = fr.render_single_shot(
                shot, {}, self.source_video, self.output_dir,
                generate_fn=lambda *a, **k: {
                    "status": "ok", "video_path": self.gen_video,
                    "actual_provider": "origintask", "mode": "standard",
                },
                strict_no_fallback=True,
            )
        finally:
            fr._normalise_segment = orig_normalise
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["segment_path"], "")
        self.assertIn("标准化失败", result["error"])
        self.assertFalse(result["fallback"])

    def test_render_bad_segment_probe_returns_failed(self):
        """返回 ok 前严格 probe：标准化段校验失败 → failed。"""
        import modules.fission_renderer as fr
        shot = _material_shot(1, 0, 2.0, "raw")
        orig_validate = fr.validate_segment
        state = {"n": 0}

        def patched(path, expected, tolerance=0.5):
            state["n"] += 1
            # 第二次为标准化段的最终 probe：返回失败以验证返回 ok 前的严格 probe
            if state["n"] >= 2:
                return False, {"error": "final-probe-boom"}
            return orig_validate(path, expected, tolerance)

        fr.validate_segment = patched
        try:
            result = fr.render_single_shot(
                shot, {}, self.source_video, self.output_dir,
                generate_fn=lambda *a, **k: {
                    "status": "ok", "video_path": self.gen_video,
                    "actual_provider": "origintask", "mode": "standard",
                },
                strict_no_fallback=True,
            )
        finally:
            fr.validate_segment = orig_validate
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["segment_path"], "")
        # 最终 probe 的失败原因被透传，证明返回 ok 前确实执行了严格 probe
        self.assertEqual(result["error"], "final-probe-boom")

    def test_render_success_strict_probe(self):
        """生成成功 → ok，且 segment 经严格 probe 可解码。"""
        from modules.fission_renderer import render_single_shot, validate_segment
        shot = _material_shot(1, 0, 2.0, "raw")
        result = render_single_shot(
            shot, {}, self.source_video, self.output_dir,
            generate_fn=lambda *a, **k: {
                "status": "ok", "video_path": self.gen_video,
                "actual_provider": "origintask", "mode": "standard",
            },
            strict_no_fallback=True,
        )
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["segment_path"])
        ok, info = validate_segment(result["segment_path"], 2.0)
        self.assertTrue(ok, f"segment 必须可解码：{info}")

    def test_render_shot_id_string_safe_filename(self):
        """shot_id 为含危险字符的字符串时，转安全文件名且不崩溃。"""
        from modules.fission_renderer import render_single_shot
        shot = _person_shot("shot/1:2", 0, 2.0)
        result = render_single_shot(
            shot, {}, self.source_video, self.output_dir, strict_no_fallback=True,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["processing"], "reuse_original")
        basename = os.path.basename(result["segment_path"])
        self.assertEqual(basename, "segment_shot_1_2.mp4")
        self.assertNotIn("/", basename)
        self.assertNotIn(":", basename)
        self.assertTrue(os.path.isfile(result["segment_path"]))


# ============================================================
# C. 真人/人脸/人物/口播保护（复用 canonical _shot_flags + enforce）
# ============================================================
class TestShotProtection(unittest.TestCase):
    """C：_decide_shot_processing 与 render_single_shot 的保护判定。"""

    def test_decide_face_material_generates(self):
        # 新规则：原料镜头 present=True 含可见人脸也替换（只替换原料，保留人脸），不因 face 退回原片
        from modules.fission_renderer import _decide_shot_processing
        shot = _human_signal_material_shot(1, 0, 2.0, "raw", has_face=True)
        shot["objective_observation"]["product"]["present"] = True  # 原料可见 → present=True
        processing, _reason = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace")

    def test_decide_human_material_generates(self):
        # 新规则：原料镜头 present=True 含人体（手部）也替换，不因 has_human 退回原片
        from modules.fission_renderer import _decide_shot_processing
        shot = _human_signal_material_shot(1, 0, 2.0, "raw", has_human=True)
        shot["objective_observation"]["product"]["present"] = True  # 原料可见 → present=True
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace")

    def test_decide_talking_head_reuse(self):
        from modules.fission_renderer import _decide_shot_processing
        shot = _person_shot(1, 0, 2.0)
        processing, _reason = _decide_shot_processing(shot)
        self.assertEqual(processing, "reuse_original")

    def test_decide_replace_visual_generates(self):
        # 通用 replace_visual 不受产品可见性规则影响，按生成逻辑执行
        from modules.fission_renderer import _decide_shot_processing
        shot = _background_shot(1, 0, 2.0)
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace")

    def test_decide_material_product_allows_generate(self):
        from modules.fission_renderer import _decide_shot_processing
        shot = _material_shot(1, 0, 2.0, "raw", has_person=False)
        shot["objective_observation"]["product"]["present"] = True  # 原料可见 → present=True
        processing, _ = _decide_shot_processing(shot)
        self.assertEqual(processing, "generate_replace")

    def test_render_face_material_generates(self):
        """含可见人脸的原料镜头（present=True）在 render_single_shot 中仍 generate_replace（只替换原料，保留人脸）。"""
        from modules.fission_renderer import render_single_shot
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        tmp = _test_tmpdir("face_material_")
        source_video = os.path.join(tmp, "source.mp4")
        gen_video = os.path.join(tmp, "gen.mp4")
        output_dir = os.path.join(tmp, "output")
        os.makedirs(output_dir, exist_ok=True)
        _make_test_video(source_video, 6.0)
        _make_test_video(gen_video, 4.0, color="0x88ff88")
        try:
            shot = _human_signal_material_shot(1, 0, 2.0, "raw", has_face=True)
            shot["objective_observation"]["product"]["present"] = True  # 原料可见 → present=True
            gen_calls = []

            def fake_gen(*a, **k):
                gen_calls.append(1)
                return {"status": "ok", "video_path": gen_video, "actual_provider": "mock", "mode": "standard"}

            result = render_single_shot(
                shot, {}, source_video, output_dir,
                generate_fn=fake_gen, strict_no_fallback=True,
            )
            self.assertEqual(result["processing"], "generate_replace")
            self.assertGreater(len(gen_calls), 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# D. strict_no_fallback 聚合：provider 失败不暴露原片为成功
# ============================================================
class TestStrictAggregation(unittest.TestCase):
    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("agg_d_")
        self.source_video = os.path.join(self.tmp, "source.mp4")
        self.gen_video = os.path.join(self.tmp, "gen.mp4")
        self.raw_ref = os.path.join(self.tmp, "raw_ref.png")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        _make_test_image(self.raw_ref)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render_plan_strict_provider_fail_no_fallback(self):
        """strict 下 provider 失败：fallback_count=0、总体 failed、原片不暴露为成功。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.0, "raw"),
            _material_shot(2, 2.0, 4.0, "powder"),
        ]
        plan = _make_plan(shots, self.source_video, self.raw_ref)
        call_count = [0]

        def mock_gen_mm(prompt, **kwargs):
            call_count[0] += 1
            if call_count[0] == 2:
                return {"status": "error", "message": "provider 超时"}
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True, output_root=self.tmp,
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["fallback_count"], 0)
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(result["success_count"], 0)
        # 失败变体不暴露原片为成功结果（无 video_path）
        failed_variant = result["results"][0]
        self.assertEqual(failed_variant["status"], "failed")
        self.assertFalse(failed_variant.get("video_path"))
        # 失败 shot 不回退、无 segment
        failed_shots = [s for s in failed_variant["shots"] if s["status"] == "failed"]
        self.assertEqual(len(failed_shots), 1)
        self.assertFalse(failed_shots[0].get("segment_path"))
        self.assertFalse(failed_shots[0].get("fallback"))

    def test_render_plan_strict_all_ok_zero_fallback(self):
        """strict 下全部成功：fallback_count=0、总体 ok。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.0, "raw"),
            _material_shot(2, 2.0, 4.0, "powder"),
        ]
        plan = _make_plan(shots, self.source_video, self.raw_ref)

        def mock_gen_mm(prompt, **kwargs):
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True, output_root=self.tmp,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["fallback_count"], 0)
        self.assertEqual(result["failed_count"], 0)
        self.assertEqual(result["success_count"], 1)


if __name__ == "__main__":
    unittest.main()
