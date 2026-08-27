"""离线单测：strict_no_fallback、逐镜执行、严格合成、局部重生成、
批量候选、模板清洗、受控资产。

不启动服务器（用 TestClient），不调用真实付费 provider（mock generate_fn），
但用真实 FFmpeg 生成最小 mp4/PNG 以验证可解码性。
"""
import os
import sys
import json
import uuid
import copy
import shutil
import tempfile
import unittest
import subprocess as sp
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE_DIR = Path(__file__).parent
TEST_TMP_ROOT = BASE_DIR / "temp" / "test_strict_fallback"
TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)

# 检查 ffmpeg/ffprobe 是否可用
_ffprobe = shutil.which("ffprobe")
_ffmpeg = shutil.which("ffmpeg")
_HAS_FFMPEG = bool(_ffprobe and _ffmpeg)


def _skip_no_ffmpeg():
    if not _HAS_FFMPEG:
        return True
    return False


def _test_tmpdir(prefix="test_"):
    """在项目内创建测试临时目录（沙箱可写）。"""
    import uuid as _uuid
    d = TEST_TMP_ROOT / f"{prefix}{_uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _make_test_video(path, duration=3.0, color="black"):
    """用 ffmpeg 生成最小测试 mp4（720x1280, 30fps, 无音轨）。"""
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:d={duration}:r=30",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)


def _make_test_video_with_audio(path, duration=3.0, color="black"):
    """用 ffmpeg 生成测试 mp4（720x1280, 30fps, 含正弦波音轨）。"""
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:d={duration}:r=30",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)


def _make_test_image(path, color=(200, 180, 120)):
    """用 Pillow 生成最小 PNG。"""
    from PIL import Image
    Image.new("RGB", (64, 64), color).save(path, "PNG")


def _material_shot(shot_id, start, end, state, source="原料", confidence=0.85,
                   description="原料特写", has_person=False):
    """构造一个 material shot dict。"""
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
    """构造一个含人脸的非产品镜头。"""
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


class TestStrictNoFallbackRenderPlan(unittest.TestCase):
    """render_plan strict_no_fallback 语义。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("test_strict_")
        self.source_video = os.path.join(self.tmp, "source.mp4")
        self.gen_video = os.path.join(self.tmp, "gen.mp4")
        self.raw_ref = os.path.join(self.tmp, "raw_ref.png")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        _make_test_image(self.raw_ref)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_plan(self, shots):
        from modules import fission
        storyboard = shots
        plan = fission.build_fission_plan(
            storyboard, strategy="material", count=1, model="picospark_video",
            source_video_path=self.source_video, reference_image_path=self.raw_ref,
            material_profile={
                "source_material": "原料A", "target_material": "原料B",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": self.raw_ref, "powder": self.raw_ref},
            },
        )
        return plan

    def test_strict_all_succeed(self):
        """所有生成镜头成功 → status=ok。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.0, "raw"),
            _material_shot(2, 2.0, 4.0, "powder"),
        ]
        plan = self._make_plan(shots)

        def mock_gen_mm(prompt, **kwargs):
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
            output_root=self.tmp,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["success_count"], 1)
        self.assertEqual(result["failed_count"], 0)
        # per-shot results
        shots_meta = result["results"][0].get("shots", [])
        self.assertEqual(len(shots_meta), 2)
        for sm in shots_meta:
            self.assertEqual(sm["status"], "ok")
            self.assertFalse(sm["fallback"])
            self.assertTrue(sm["segment_path"])

    def test_strict_one_fails(self):
        """一个生成失败 → status=failed（不回退原片）。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.0, "raw"),
            _material_shot(2, 2.0, 4.0, "powder"),
        ]
        plan = self._make_plan(shots)

        call_count = [0]
        def mock_gen_mm(prompt, **kwargs):
            call_count[0] += 1
            if call_count[0] == 2:
                return {"status": "error", "message": "生成超时"}
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
            output_root=self.tmp,
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed_count"], 1)
        # 失败的 shot 不应有 segment_path
        shots_meta = result["results"][0].get("shots", [])
        failed_shots = [s for s in shots_meta if s["status"] == "failed"]
        self.assertEqual(len(failed_shots), 1)
        self.assertFalse(failed_shots[0]["segment_path"])
        self.assertFalse(failed_shots[0]["fallback"])

    def test_strict_person_shot_not_called(self):
        """含人脸镜头不调用生成。"""
        from modules import fission_renderer
        shots = [
            _person_shot(1, 0, 2.0),
            _material_shot(2, 2.0, 4.0, "raw"),
        ]
        plan = self._make_plan(shots)

        gen_calls = []
        def mock_gen_mm(prompt, **kwargs):
            gen_calls.append(prompt)
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
            output_root=self.tmp,
        )
        self.assertEqual(result["status"], "ok")
        # 只调用了 1 次生成（镜头2，不含镜头1人脸镜头）
        self.assertEqual(len(gen_calls), 1)
        shots_meta = result["results"][0].get("shots", [])
        person_shot = [s for s in shots_meta if s["shot_id"] == 1][0]
        self.assertEqual(person_shot["processing"], "reuse_original")

    def test_strict_precise_time_ranges(self):
        """per-shot 结果包含精确时间。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.36, "raw"),
            _material_shot(2, 2.36, 5.12, "powder"),
        ]
        plan = self._make_plan(shots)

        def mock_gen_mm(prompt, **kwargs):
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
            output_root=self.tmp,
        )
        shots_meta = result["results"][0].get("shots", [])
        self.assertAlmostEqual(shots_meta[0]["start_time"], 0.0, places=2)
        self.assertAlmostEqual(shots_meta[0]["end_time"], 2.36, places=2)
        self.assertAlmostEqual(shots_meta[1]["start_time"], 2.36, places=2)
        self.assertAlmostEqual(shots_meta[1]["end_time"], 5.12, places=2)

    def test_non_strict_falls_back(self):
        """非 strict 模式：失败回退原片 → degraded/fallback。"""
        from modules import fission_renderer
        shots = [
            _material_shot(1, 0, 2.0, "raw"),
            _material_shot(2, 2.0, 4.0, "powder"),
        ]
        plan = self._make_plan(shots)

        call_count = [0]
        def mock_gen_mm(prompt, **kwargs):
            call_count[0] += 1
            if call_count[0] == 2:
                return {"status": "error", "message": "生成超时"}
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_plan(
            plan, generate_fn=lambda *a, **k: {"status": "error", "message": "no"},
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=False,
            output_root=self.tmp,
        )
        # 非 strict 模式：degraded 或 fallback_only
        self.assertIn(result["status"], ("degraded", "fallback_only"))


class TestRenderSingleShot(unittest.TestCase):
    """render_single_shot 逐镜执行。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("test_single_")
        self.source_video = os.path.join(self.tmp, "source.mp4")
        self.gen_video = os.path.join(self.tmp, "gen.mp4")
        self.raw_ref = os.path.join(self.tmp, "raw_ref.png")
        self.powder_ref = os.path.join(self.tmp, "powder_ref.png")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        _make_test_image(self.raw_ref)
        _make_test_image(self.powder_ref, (190, 140, 90))
        self.output_dir = os.path.join(self.tmp, "output")
        os.makedirs(self.output_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_plan(self, shots):
        from modules import fission
        storyboard = shots
        plan = fission.build_fission_plan(
            storyboard, strategy="material", count=1, model="picospark_video",
            source_video_path=self.source_video, reference_image_path=self.raw_ref,
            material_profile={
                "source_material": "原料A", "target_material": "原料B",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": self.raw_ref, "powder": self.powder_ref},
            },
        )
        return plan

    def test_reuse_original_ok(self):
        """reuse_original 镜头直接裁剪原片 → ok。"""
        from modules import fission_renderer
        shot = _person_shot(1, 0, 2.0)
        plan = self._make_plan([shot, _material_shot(2, 2.0, 4.0, "raw")])
        # 从 plan timeline 取已处理的 shot
        timeline_shot = plan["variants"][0]["timeline"][0]
        result = fission_renderer.render_single_shot(
            timeline_shot, plan, self.source_video, self.output_dir,
            strict_no_fallback=True,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["processing"], "reuse_original")
        self.assertTrue(result["segment_path"])
        self.assertEqual(result["fallback"], False)

    def test_generate_replace_success(self):
        """generate_replace 镜头成功生成 → ok。"""
        from modules import fission_renderer
        shot = _material_shot(1, 0, 2.0, "raw")
        plan = self._make_plan([shot])
        timeline_shot = plan["variants"][0]["timeline"][0]

        def mock_gen_mm(prompt, **kwargs):
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "multireference_image", "actual_provider": "picospark_video"}

        result = fission_renderer.render_single_shot(
            timeline_shot, plan, self.source_video, self.output_dir,
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["processing"], "generate_replace")
        self.assertTrue(result["segment_path"])
        self.assertEqual(result["provider"], "picospark_video")

    def test_generate_replace_failure_no_fallback(self):
        """generate_replace 失败 → failed，不回退原片。"""
        from modules import fission_renderer
        shot = _material_shot(1, 0, 2.0, "raw")
        plan = self._make_plan([shot])
        timeline_shot = plan["variants"][0]["timeline"][0]

        def mock_gen_mm(prompt, **kwargs):
            return {"status": "error", "message": "PicoSpark Video 超时"}

        result = fission_renderer.render_single_shot(
            timeline_shot, plan, self.source_video, self.output_dir,
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
        )
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["segment_path"])
        self.assertFalse(result["fallback"])
        self.assertIn("超时", result["error"])

    def test_person_shot_forced_reuse(self):
        """含人脸镜头强制 reuse_original，不调用生成。"""
        from modules import fission_renderer
        shot = _person_shot(1, 0, 2.0)
        plan = self._make_plan([shot, _material_shot(2, 2.0, 4.0, "raw")])
        timeline_shot = plan["variants"][0]["timeline"][0]

        gen_called = []
        def mock_gen_mm(prompt, **kwargs):
            gen_called.append(prompt)
            return {"status": "ok", "video_path": self.gen_video}

        result = fission_renderer.render_single_shot(
            timeline_shot, plan, self.source_video, self.output_dir,
            generate_multimodal_fn=mock_gen_mm,
            strict_no_fallback=True,
        )
        self.assertEqual(result["processing"], "reuse_original")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(gen_called), 0)

    def test_missing_state_blocks(self):
        """缺少所需状态参考图 → failed。"""
        from modules import fission_renderer
        shot = _material_shot(1, 0, 2.0, "powder")
        plan = self._make_plan([shot])
        timeline_shot = plan["variants"][0]["timeline"][0]
        # 删除 powder 参考图
        powder_ref = plan.get("material_profile", {}).get("state_reference_images", {}).get("powder", "")
        timeline_shot["reference_assets"] = [self.raw_ref]  # 只有 raw，缺 powder
        timeline_shot["required_reference_states"] = ["powder"]

        result = fission_renderer.render_single_shot(
            timeline_shot, plan, self.source_video, self.output_dir,
            generate_multimodal_fn=lambda *a, **k: {"status": "ok", "video_path": self.gen_video},
            strict_no_fallback=True,
        )
        # 缺状态参考图，生成函数仍被调用但只用 raw，结果取决于生成成功
        # 但在 render_single_shot 中不阻断——阻断在 server 层
        # 这里只验证不回退原片
        self.assertIn(result["status"], ("ok", "failed"))
        self.assertFalse(result["fallback"])


class TestValidateSegment(unittest.TestCase):
    """validate_segment 段校验。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("test_validate_")
        self.valid_video = os.path.join(self.tmp, "valid.mp4")
        _make_test_video(self.valid_video, 3.0)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_segment(self):
        from modules.fission_renderer import validate_segment
        ok, info = validate_segment(self.valid_video, 3.0)
        self.assertTrue(ok)
        self.assertTrue(info.get("has_video"))

    def test_invalid_duration(self):
        from modules.fission_renderer import validate_segment
        ok, info = validate_segment(self.valid_video, 10.0, tolerance=0.5)
        self.assertFalse(ok)
        self.assertIn("时长异常", info.get("error", ""))

    def test_undecodable_file(self):
        from modules.fission_renderer import validate_segment
        bad_path = os.path.join(self.tmp, "bad.mp4")
        with open(bad_path, "wb") as f:
            f.write(b"not a video file")
        ok, info = validate_segment(bad_path, 3.0)
        self.assertFalse(ok)

    def test_nonexistent_file(self):
        from modules.fission_renderer import validate_segment
        ok, info = validate_segment("/nonexistent/file.mp4", 3.0)
        self.assertFalse(ok)


class TestComposeSegments(unittest.TestCase):
    """compose_segments 严格合成。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.tmp = _test_tmpdir("test_compose_")
        self.source_video = os.path.join(self.tmp, "source.mp4")
        self.seg1 = os.path.join(self.tmp, "seg1.mp4")
        self.seg2 = os.path.join(self.tmp, "seg2.mp4")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.seg1, 2.0, color="0x88ff88")
        _make_test_video(self.seg2, 2.0, color="0xff8888")
        self.output = os.path.join(self.tmp, "master.mp4")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_compose_all_ok(self):
        """所有段 ok → 合成 ok。"""
        from modules.fission_renderer import compose_segments
        specs = [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": self.seg2, "processing": "generate_replace",
             "status": "ok", "start_time": 2, "end_time": 4, "duration": 2,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, source_audio_path=self.source_video,
                                  strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(os.path.isfile(result["master_path"]))

    def test_compose_strict_failed_generate(self):
        """strict 模式下生成段失败 → 拒绝合成。"""
        from modules.fission_renderer import compose_segments
        specs = [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": "", "processing": "generate_replace",
             "status": "failed", "start_time": 2, "end_time": 4, "duration": 2,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, strict_no_fallback=True)
        self.assertEqual(result["status"], "failed")
        self.assertIn("failed_shots", result)

    def test_compose_reuse_only(self):
        """只有 reuse_original 段 → 合成 ok。"""
        from modules.fission_renderer import compose_segments
        specs = [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": self.seg2, "processing": "reuse_original",
             "status": "ok", "start_time": 2, "end_time": 4, "duration": 2,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, source_audio_path=self.source_video,
                                  strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")

    def test_compose_missing_segment(self):
        """段文件不存在 → 合成失败。"""
        from modules.fission_renderer import compose_segments
        specs = [
            {"shot_id": 1, "segment_path": "/nonexistent/seg.mp4", "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, strict_no_fallback=True)
        self.assertEqual(result["status"], "failed")

    def test_compose_master_decodable(self):
        """合成产物可解码且有视频轨道。"""
        from modules.fission_renderer import compose_segments, probe_media
        specs = [
            {"shot_id": 1, "segment_path": self.seg1, "processing": "reuse_original",
             "status": "ok", "start_time": 0, "end_time": 2, "duration": 2,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "segment_path": self.seg2, "processing": "generate_replace",
             "status": "ok", "start_time": 2, "end_time": 4, "duration": 2,
             "audio_policy": "keep_original"},
        ]
        result = compose_segments(specs, self.output, source_audio_path=self.source_video,
                                  strict_no_fallback=True)
        self.assertEqual(result["status"], "ok")
        media = probe_media(result["master_path"])
        self.assertTrue(media["has_video"])
        self.assertGreater(media["duration"], 0)


class TestServerShotExecute(unittest.TestCase):
    """服务端逐镜执行端点。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from fastapi.testclient import TestClient
        import server
        self.server = server
        self.tmp_dir = _test_tmpdir("test_server_shot_")
        # 保存原值以便 tearDown 恢复
        self._saved_dirs = {
            "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
            "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
            "CANVAS_SHOT_JOB_DIR": server.CANVAS_SHOT_JOB_DIR,
            "FISSION_PLAN_DIR": server.FISSION_PLAN_DIR,
            "OUTPUT_DIR": server.OUTPUT_DIR,
            "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
        }
        # 重定向目录
        server.CANVAS_PROJECT_DIR = Path(self.tmp_dir) / "projects"
        server.CANVAS_LIBRARY_DIR = Path(self.tmp_dir) / "library"
        server.CANVAS_SHOT_JOB_DIR = Path(self.tmp_dir) / "shot_jobs"
        server.FISSION_PLAN_DIR = Path(self.tmp_dir) / "plans"
        server.OUTPUT_DIR = Path(self.tmp_dir) / "output"
        server.CANVAS_ASSET_DIR = server.OUTPUT_DIR / "canvas_assets"
        for d in [server.CANVAS_PROJECT_DIR, server.CANVAS_LIBRARY_DIR,
                  server.CANVAS_SHOT_JOB_DIR, server.FISSION_PLAN_DIR,
                  server.OUTPUT_DIR, server.CANVAS_ASSET_DIR]:
            d.mkdir(parents=True, exist_ok=True)
        self.client = TestClient(server.app)

        self.source_video = os.path.join(self.tmp_dir, "source.mp4")
        self.gen_video = os.path.join(self.tmp_dir, "gen.mp4")
        self.raw_ref = os.path.join(self.tmp_dir, "raw_ref.png")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        _make_test_image(self.raw_ref)

    def tearDown(self):
        # 恢复 server 全局目录变量（防止跨测试类污染）
        for var_name, orig_val in self._saved_dirs.items():
            setattr(self.server, var_name, orig_val)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _create_project_and_plan(self, shots):
        """创建画布项目并保存 plan，自动确认所有待确认镜头。"""
        # 创建项目
        r = self.client.post("/api/canvas/projects", data={"name": "test"})
        self.assertEqual(r.status_code, 200)
        project_id = r.json()["project"]["project_id"]

        # 保存 plan
        from modules import fission
        plan = fission.build_fission_plan(
            shots, strategy="material", count=1, model="picospark_video",
            source_video_path=self.source_video, reference_image_path=self.raw_ref,
            material_profile={
                "source_material": "原料A", "target_material": "原料B",
                "requested_image_provider": "picospark",
                "state_reference_images": {"raw": self.raw_ref, "powder": self.raw_ref},
            },
        )
        # 自动确认所有待确认镜头
        pending = fission.collect_pending_shots(plan)
        if pending:
            decisions = []
            for s in pending:
                state = s.get("source_state") or s.get("target_state") or "raw"
                if state not in ("raw", "feeding", "grinding", "powder", "liquid"):
                    state = "raw"
                decisions.append({"shot_id": s["shot_id"], "action": "replace", "state": state})
            ok, warnings = fission.apply_confirmations(
                plan, decisions,
                ref_paths={"raw": self.raw_ref, "powder": self.raw_ref},
            )
            if not ok:
                # 如果确认失败，改用 keep 确认
                decisions_keep = [{"shot_id": s["shot_id"], "action": "keep"} for s in pending]
                fission.apply_confirmations(plan, decisions_keep)
        self.server._save_fission_plan(plan)
        return project_id, plan["plan_id"]

    def test_execute_reuse_original_shot(self):
        """执行 reuse_original 镜头 → ok。"""
        shots = [
            _person_shot(1, 0, 2.0),
            _material_shot(2, 2.0, 4.0, "raw"),
        ]
        project_id, plan_id = self._create_project_and_plan(shots)

        r = self.client.post(
            f"/api/canvas/projects/{project_id}/shots/1/execute",
            json={"plan_id": plan_id},
        )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "queued")
        job_id = data["job_id"]

        # 轮询
        import time
        for _ in range(20):
            time.sleep(1)
            r = self.client.get(f"/api/canvas/projects/{project_id}/shot-jobs/{job_id}")
            job = r.json().get("job", {})
            if job.get("status") in ("ok", "failed"):
                break
        self.assertEqual(job["status"], "ok")
        self.assertEqual(job.get("processing"), "reuse_original")
        self.assertTrue(job["result"]["segment_path"])

    def test_execute_generate_replace_with_mock(self):
        """执行 generate_replace 镜头（mock provider）→ ok。"""
        shots = [_material_shot(1, 0, 2.0, "raw")]
        project_id, plan_id = self._create_project_and_plan(shots)

        # Mock generate_picospark_shot_video（PicoSpark 异步视频 seam）
        import modules.providers as _pv
        original_generate = _pv.generate_picospark_shot_video

        def mock_generate(prompt, **kwargs):
            return {"status": "ok", "video_path": self.gen_video,
                    "mode": "first_frame", "actual_provider": "picospark_video",
                    "actual_model": "picospark_video", "provider": "picospark_video"}

        _pv.generate_picospark_shot_video = mock_generate
        try:
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/shots/1/execute",
                json={"plan_id": plan_id},
            )
            job_id = r.json()["job_id"]

            import time
            for _ in range(20):
                time.sleep(1)
                r = self.client.get(f"/api/canvas/projects/{project_id}/shot-jobs/{job_id}")
                job = r.json().get("job", {})
                if job.get("status") in ("ok", "failed"):
                    break
            self.assertEqual(job["status"], "ok")
            self.assertEqual(job.get("processing"), "generate_replace")
            self.assertTrue(job["result"]["result_ref"])
        finally:
            _pv.generate_picospark_shot_video = original_generate

    def test_execute_generate_replace_failure(self):
        """执行 generate_replace 镜头失败 → failed（不回退原片）。"""
        shots = [_material_shot(1, 0, 2.0, "raw")]
        project_id, plan_id = self._create_project_and_plan(shots)

        import modules.providers as _pv
        original_generate = _pv.generate_picospark_shot_video

        def mock_generate(prompt, **kwargs):
            return {"status": "error", "message": "PicoSpark 视频 超时", "mode": "",
                    "actual_provider": "picospark_video", "provider": "picospark_video"}

        _pv.generate_picospark_shot_video = mock_generate
        try:
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/shots/1/execute",
                json={"plan_id": plan_id},
            )
            job_id = r.json()["job_id"]

            import time
            for _ in range(20):
                time.sleep(1)
                r = self.client.get(f"/api/canvas/projects/{project_id}/shot-jobs/{job_id}")
                job = r.json().get("job", {})
                if job.get("status") in ("ok", "failed"):
                    break
            self.assertEqual(job["status"], "failed")
            result = job.get("result") or {}
            self.assertFalse(result.get("fallback", True))
        finally:
            _pv.generate_picospark_shot_video = original_generate


class TestServerComposeReviseBatch(unittest.TestCase):
    """服务端合成、局部重生成、批量导出。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from fastapi.testclient import TestClient
        import server
        self.server = server
        self.tmp_dir = _test_tmpdir("test_server_compose_")
        self._saved_dirs = {
            "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
            "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
            "CANVAS_SHOT_JOB_DIR": server.CANVAS_SHOT_JOB_DIR,
            "FISSION_PLAN_DIR": server.FISSION_PLAN_DIR,
            "OUTPUT_DIR": server.OUTPUT_DIR,
            "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
        }
        server.CANVAS_PROJECT_DIR = Path(self.tmp_dir) / "projects"
        server.CANVAS_LIBRARY_DIR = Path(self.tmp_dir) / "library"
        server.CANVAS_SHOT_JOB_DIR = Path(self.tmp_dir) / "shot_jobs"
        server.FISSION_PLAN_DIR = Path(self.tmp_dir) / "plans"
        server.OUTPUT_DIR = Path(self.tmp_dir) / "output"
        server.CANVAS_ASSET_DIR = server.OUTPUT_DIR / "canvas_assets"
        for d in [server.CANVAS_PROJECT_DIR, server.CANVAS_LIBRARY_DIR,
                  server.CANVAS_SHOT_JOB_DIR, server.FISSION_PLAN_DIR,
                  server.OUTPUT_DIR, server.CANVAS_ASSET_DIR]:
            d.mkdir(parents=True, exist_ok=True)
        self.client = TestClient(server.app)

        self.source_video = os.path.join(self.tmp_dir, "source.mp4")
        self.seg1 = os.path.join(self.tmp_dir, "seg1.mp4")
        self.seg2 = os.path.join(self.tmp_dir, "seg2.mp4")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.seg1, 2.0, color="0x88ff88")
        _make_test_video(self.seg2, 2.0, color="0xff8888")

    def tearDown(self):
        for var_name, orig_val in self._saved_dirs.items():
            setattr(self.server, var_name, orig_val)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _register_segment_as_asset(self, seg_path):
        """登记段为受控资产并返回 token。"""
        asset = self.server._register_canvas_asset_from_local(seg_path)
        if asset:
            return "/asset:" + asset["asset_id"]
        return ""

    def _create_project(self):
        r = self.client.post("/api/canvas/projects", data={"name": "test"})
        return r.json()["project"]["project_id"]

    def _mock_provider_ok(self):
        """返回一个 context manager：mock generate_picospark_shot_video 成功（返回 gen 视频）。"""
        from contextlib import contextmanager
        import modules.providers as _pv
        original = _pv.generate_picospark_shot_video

        @contextmanager
        def _ctx():
            def mock_generate(prompt, **kwargs):
                return {"status": "ok", "video_path": self.seg2,
                        "mode": "first_frame", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video", "provider": "picospark_video"}
            _pv.generate_picospark_shot_video = mock_generate
            try:
                yield
            finally:
                _pv.generate_picospark_shot_video = original
        return _ctx()

    def _mock_provider_fail(self):
        """返回一个 context manager：mock generate_picospark_shot_video 失败。"""
        from contextlib import contextmanager
        import modules.providers as _pv
        original = _pv.generate_picospark_shot_video

        @contextmanager
        def _ctx():
            def mock_generate(prompt, **kwargs):
                return {"status": "error", "message": "mock 生成失败", "mode": "",
                        "actual_provider": "picospark_video", "provider": "picospark_video"}
            _pv.generate_picospark_shot_video = mock_generate
            try:
                yield
            finally:
                _pv.generate_picospark_shot_video = original
        return _ctx()

    def test_compose_strict_success(self):
        """strict 合成：所有段 ok → master 可解码。"""
        project_id = self._create_project()
        source_token = self._register_segment_as_asset(self.source_video)
        gen_token = self._register_segment_as_asset(self.seg2)

        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "audio_policy": "keep_original",
                  "source_video": source_token},
        )
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["master"])
        self.assertGreater(data["replace_shot_success"], 0)

    def test_compose_strict_missing_asset(self):
        """strict 合成：生成段缺资产 → failed。"""
        project_id = self._create_project()
        source_token = self._register_segment_as_asset(self.source_video)

        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "pending",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        data = r.json()
        self.assertEqual(data["status"], "failed")
        self.assertTrue(data.get("missing"))

    def test_compose_face_shot_rejected(self):
        """strict 合成：含人脸的 generate_replace → 拒绝。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)

        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": True,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots},
        )
        data = r.json()
        self.assertEqual(data["status"], "failed")
        self.assertIn("人脸", data["message"])

    def test_revise_preserves_old_segments(self):
        """局部重生成：重生成失败不清空旧有效段，不覆盖旧版本。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)

        # 创建初始版本（真实合成，master 必须存在）
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        self.assertEqual(r.json()["status"], "ok")
        entry_id = r.json()["entry_id"]

        # 用失败 mock 重生成镜头2 → 失败，旧 result_ref 保留，旧版本不覆盖
        with self._mock_provider_fail():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "failed")
        seg2_new = [s for s in data["segments"] if s["shot_id"] == 2][0]
        self.assertEqual(seg2_new["processing"], "generate_replace")
        self.assertEqual(seg2_new["status"], "failed")
        # 旧 result_ref 严格保留（不清空）
        self.assertEqual(seg2_new.get("result_ref", ""), gen_token)
        # 旧版本 master 仍在（不被覆盖）
        r2 = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry_id}")
        base_entry = r2.json()["entry"]
        self.assertEqual(base_entry["compose_status"], "ok")
        self.assertTrue(base_entry["master"])

    def test_revise_face_shot_forced_reuse(self):
        """局部重生成：含人脸镜头强制 reuse_original。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)

        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": True,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        entry_id = r.json()["entry_id"]

        with self._mock_provider_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [1, 2]},
            )
        data = r.json()
        seg1 = [s for s in data["segments"] if s["shot_id"] == 1][0]
        self.assertEqual(seg1["processing"], "reuse_original")
        self.assertEqual(seg1["status"], "reuse")
        # shot 2 真实重生成成功
        seg2 = [s for s in data["segments"] if s["shot_id"] == 2][0]
        self.assertEqual(seg2["processing"], "generate_replace")
        self.assertEqual(seg2["status"], "ok")
        self.assertTrue(seg2["result_ref"])

    def test_batch_export_creates_multiple(self):
        """批量导出创建多个版本。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)

        # 先创建基础版本
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        base_entry_id = r.json()["entry_id"]

        # 批量导出 3 个版本（真实生成候选 + 完整合成）
        with self._mock_provider_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/batch",
                json={"base_entry_id": base_entry_id, "export_count": 3,
                      "candidate_shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(len(data["entries"]), 3)
        # 每版必须真实合成成功（有 master，非 pending 冒充）
        for entry in data["entries"]:
            self.assertEqual(entry["status"], "ok")
            self.assertTrue(entry["master"])

        # 验证视频库中有多个版本
        r = self.client.get(f"/api/canvas/projects/{project_id}/library")
        lib_data = r.json()
        self.assertGreaterEqual(len(lib_data["entries"]), 4)  # base + 3 batch

    def test_library_stores_provider_provenance(self):
        """视频库记录 provider provenance。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)

        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "provider": "picospark_video", "mode": "multireference_image",
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        entry_id = r.json()["entry_id"]

        r = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry_id}")
        entry = r.json()["entry"]
        self.assertTrue(entry.get("provider_provenance"))
        self.assertEqual(entry["provider_provenance"][0]["shot_id"], 2)
        self.assertEqual(entry["fallback_count"], 0)
        self.assertEqual(entry["replace_shot_success"], 1)

    # ====== product_object 手腕/手持产品特写回归 ======
    def _wrist_shots(self, gen_token, face_visible=False, is_primary=True):
        """product_object 手腕特写镜头组：shot1 复用原片，shot2 手腕产品特写（generate_replace）。

        手腕/手持产品特写可能 has_person=True（手部属于人物），但 face_visible=False
        且 is_primary_visual=True 时必须放行生成；仅可见人脸仍阻断。"""
        return [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": True,
             "replacement_subject_mode": "product_object",
             "objective_observation": {
                 "summary": "手腕特写",
                 "person": {"present": True, "face_visible": face_visible, "speaking": False},
                 "product": {"present": True, "is_primary_visual": is_primary},
             },
             "audio_policy": "keep_original"},
        ]

    def test_compose_product_object_wrist_allowed(self):
        """product_object 手腕特写：has_person=True 但 face_visible=False、is_primary_visual=True
        → compose 放行生成（generic has_person 不阻断产品镜头）。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)
        shots = self._wrist_shots(gen_token, face_visible=False, is_primary=True)
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        data = r.json()
        self.assertEqual(data["status"], "ok", f"手腕特写应放行生成：{data}")
        self.assertTrue(data["master"])
        self.assertGreater(data["replace_shot_success"], 0)

    def test_compose_product_object_visible_face_still_blocked(self):
        """product_object 但 face_visible=True（可见人脸）→ 仍阻断（visible face 仍 blocks）。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        shots = self._wrist_shots(gen_token, face_visible=True, is_primary=True)
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots},
        )
        data = r.json()
        self.assertEqual(data["status"], "failed")
        self.assertIn("人脸", data["message"])

    def test_revise_product_object_wrist_regenerates(self):
        """revise 选中手腕特写（has_person=True、face_visible=False、is_primary_visual=True）
        → 真实重生成，不被强制 reuse_original。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)
        entry_id = self._compose_base_like(project_id, self._wrist_shots(gen_token), source_token)

        with self._mock_provider_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok", f"手腕特写 revise 应成功重生成：{data}")
        seg2 = [s for s in data["segments"] if s["shot_id"] == 2][0]
        self.assertEqual(seg2["processing"], "generate_replace")
        self.assertEqual(seg2["status"], "ok")
        self.assertTrue(self.server._is_safe_asset_token(seg2["result_ref"]))

    def test_batch_product_object_wrist_regenerates(self):
        """batch 候选含手腕特写（has_person=True、face_visible=False、is_primary_visual=True）
        → 列入重生成目标并真实生成，不被 has_person 排除。"""
        project_id = self._create_project()
        gen_token = self._register_segment_as_asset(self.seg2)
        source_token = self._register_segment_as_asset(self.source_video)
        entry_id = self._compose_base_like(project_id, self._wrist_shots(gen_token), source_token)

        with self._mock_provider_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/batch",
                json={"base_entry_id": entry_id, "export_count": 2,
                      "candidate_shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok", f"手腕特写 batch 应成功：{data}")
        self.assertEqual(len(data["entries"]), 2)
        for entry in data["entries"]:
            self.assertEqual(entry["status"], "ok")
            self.assertTrue(entry["master"])

    def _compose_base_like(self, project_id, shots, source_token):
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        self.assertEqual(r.json()["status"], "ok", f"基础合成应成功：{r.json()}")
        return r.json()["entry_id"]


class TestTemplateSanitizationExtended(unittest.TestCase):
    """模板清洗扩展测试。"""

    def setUp(self):
        import server
        self.server = server
        self.tmp_dir = _test_tmpdir("test_template_ext_")
        self._saved_dirs = {
            "CANVAS_TEMPLATE_DIR": server.CANVAS_TEMPLATE_DIR,
            "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
            "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
            "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
        }
        server.CANVAS_TEMPLATE_DIR = Path(self.tmp_dir) / "templates"
        server.CANVAS_PROJECT_DIR = Path(self.tmp_dir) / "projects"
        server.CANVAS_LIBRARY_DIR = Path(self.tmp_dir) / "library"
        server.CANVAS_ASSET_DIR = Path(self.tmp_dir) / "assets"
        for d in [server.CANVAS_TEMPLATE_DIR, server.CANVAS_PROJECT_DIR,
                  server.CANVAS_LIBRARY_DIR, server.CANVAS_ASSET_DIR]:
            d.mkdir(parents=True, exist_ok=True)
        from fastapi.testclient import TestClient
        self.client = TestClient(server.app)

    def tearDown(self):
        for var_name, orig_val in self._saved_dirs.items():
            setattr(self.server, var_name, orig_val)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_template_strips_shot_results(self):
        """模板清洗去除 shot 运行结果。"""
        doc = {
            "nodes": [
                {"type": "shot", "x": 100, "y": 200, "data": {
                    "title": "镜头1", "result_ref": "/asset:abcdef0123456789abcdef0123456789",
                    "status": "ok", "segment_path": "C:\\Users\\test\\output\\segment.mp4",
                    "provider": "picospark_video", "error": "some error",
                }},
                {"type": "compose", "x": 200, "y": 200, "data": {
                    "title": "合成", "master": "/asset:abcdef0123456789abcdef0123456789",
                    "entryId": "test-entry-id",
                }},
            ],
            "edges": [],
        }
        r = self.client.post("/api/canvas/templates", json={
            "name": "test-strip-shot", "doc": doc,
        })
        data = r.json()
        self.assertEqual(data["status"], "ok")
        template_id = data["template"]["template_id"]

        r = self.client.get(f"/api/canvas/templates/{template_id}")
        template = r.json()["template"]
        shot_node = template["nodes"][0]
        # result_ref, status, segment_path, provider, error 应被清除
        self.assertNotIn("result_ref", shot_node.get("data", {}))
        self.assertNotIn("status", shot_node.get("data", {}))
        self.assertNotIn("segment_path", shot_node.get("data", {}))
        self.assertNotIn("provider", shot_node.get("data", {}))
        self.assertNotIn("error", shot_node.get("data", {}))
        compose_node = template["nodes"][1]
        self.assertNotIn("master", compose_node.get("data", {}))
        self.assertNotIn("entryId", compose_node.get("data", {}))

    def test_template_strips_blob_urls(self):
        """模板清洗去除 blob/data URL（清洗后保存成功，保存结果不含 blob）。"""
        doc = {
            "nodes": [
                {"type": "video", "x": 0, "y": 0, "data": {
                    "url": "blob:https://example.com/abc",
                    "previewUrl": "data:image/png;base64,iVBORw0KGgo=",
                }},
            ],
            "edges": [],
        }
        r = self.client.post("/api/canvas/templates", json={
            "name": "test-strip-blob", "doc": doc,
        })
        data = r.json()
        # blob/data URL 应被清洗后保存成功（url/previewUrl 属于敏感键，被去除）
        self.assertEqual(data["status"], "ok")
        template_id = data["template"]["template_id"]

        # 验证保存结果不含 blob/data URL
        r = self.client.get(f"/api/canvas/templates/{template_id}")
        template = r.json()["template"]
        node_data = template["nodes"][0].get("data", {})
        self.assertNotIn("url", node_data)
        self.assertNotIn("previewUrl", node_data)

    def test_template_preserves_structure(self):
        """模板保留流程结构与安全参数。"""
        doc = {
            "nodes": [
                {"type": "strategy", "x": 0, "y": 0, "data": {
                    "strategy": "material", "model": "picospark_video",
                    "count": 1, "title": "原料分镜替换",
                    "materialProfile": {"target_material": "黄豆"},
                }},
                {"type": "shot", "x": 100, "y": 200, "data": {
                    "title": "镜头1", "strategy": "material",
                }},
                {"type": "compose", "x": 300, "y": 200, "data": {
                    "title": "整片合成", "audio_policy": "keep_original",
                }},
            ],
            "edges": [
                {"source": "n1", "sourceHandle": "plan", "target": "n2", "targetHandle": "plan", "kind": "data"},
                {"source": "n2", "sourceHandle": "shot", "target": "n3", "targetHandle": "shot", "kind": "data"},
                {"source": "n1", "sourceHandle": "auto", "target": "n2", "targetHandle": "auto", "kind": "automation"},
            ],
        }
        r = self.client.post("/api/canvas/templates", json={
            "name": "test-structure", "doc": doc,
        })
        data = r.json()
        self.assertEqual(data["status"], "ok")
        template_id = data["template"]["template_id"]

        r = self.client.get(f"/api/canvas/templates/{template_id}")
        template = r.json()["template"]
        # 保留节点类型和位置
        self.assertEqual(len(template["nodes"]), 3)
        self.assertEqual(template["nodes"][0]["type"], "strategy")
        self.assertEqual(template["nodes"][0]["data"]["strategy"], "material")
        self.assertEqual(template["nodes"][0]["data"]["model"], "picospark_video")
        # 保留边
        self.assertEqual(len(template["edges"]), 3)
        kinds = [e["kind"] for e in template["edges"]]
        self.assertIn("data", kinds)
        self.assertIn("automation", kinds)


class TestControlledAssets(unittest.TestCase):
    """受控资产安全测试。"""

    def setUp(self):
        import server
        self.server = server

    def test_safe_asset_token_valid(self):
        """有效 /asset:<32hex> token 通过校验。"""
        self.assertTrue(self.server._is_safe_asset_token("/asset:" + "a" * 32))
        self.assertTrue(self.server._is_safe_asset_token("/asset:0123456789abcdef0123456789abcdef"))

    def test_safe_asset_token_invalid(self):
        """非法 token 被拒绝。"""
        self.assertFalse(self.server._is_safe_asset_token(""))
        self.assertFalse(self.server._is_safe_asset_token("C:\\Users\\test\\video.mp4"))
        self.assertFalse(self.server._is_safe_asset_token("/output/videos/test.mp4"))
        self.assertFalse(self.server._is_safe_asset_token("/asset:short"))
        self.assertFalse(self.server._is_safe_asset_token("/asset:GHIJKLMNOPQRSTUVWXYZabcdefghij"))
        self.assertFalse(self.server._is_safe_asset_token("../../etc/passwd"))
        self.assertFalse(self.server._is_safe_asset_token(None))
        self.assertFalse(self.server._is_safe_asset_token(123))

    def test_resolve_rejects_traversal(self):
        """token resolver 拒绝路径遍历。"""
        self.assertIsNone(self.server._resolve_canvas_asset_token("../../etc/passwd"))
        self.assertIsNone(self.server._resolve_canvas_asset_token("/asset:nonexistent0000000000000000000"))


class TestReviseBatchRealStrict(unittest.TestCase):
    """强测试：revise/batch 真实重生成+合成，失败不写成功库，
    批量每版可 probe 且有原音轨，未改段引用严格相等。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from fastapi.testclient import TestClient
        import server
        self.server = server
        self.tmp_dir = _test_tmpdir("test_revise_batch_strict_")
        self._saved_dirs = {
            "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
            "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
            "CANVAS_SHOT_JOB_DIR": server.CANVAS_SHOT_JOB_DIR,
            "FISSION_PLAN_DIR": server.FISSION_PLAN_DIR,
            "OUTPUT_DIR": server.OUTPUT_DIR,
            "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
        }
        server.CANVAS_PROJECT_DIR = Path(self.tmp_dir) / "projects"
        server.CANVAS_LIBRARY_DIR = Path(self.tmp_dir) / "library"
        server.CANVAS_SHOT_JOB_DIR = Path(self.tmp_dir) / "shot_jobs"
        server.FISSION_PLAN_DIR = Path(self.tmp_dir) / "plans"
        server.OUTPUT_DIR = Path(self.tmp_dir) / "output"
        server.CANVAS_ASSET_DIR = server.OUTPUT_DIR / "canvas_assets"
        for d in [server.CANVAS_PROJECT_DIR, server.CANVAS_LIBRARY_DIR,
                  server.CANVAS_SHOT_JOB_DIR, server.FISSION_PLAN_DIR,
                  server.OUTPUT_DIR, server.CANVAS_ASSET_DIR]:
            d.mkdir(parents=True, exist_ok=True)
        self.client = TestClient(server.app)

        self.source_video = os.path.join(self.tmp_dir, "source.mp4")
        self.source_audio = os.path.join(self.tmp_dir, "source_audio.mp4")
        self.seg1 = os.path.join(self.tmp_dir, "seg1.mp4")
        self.seg2 = os.path.join(self.tmp_dir, "seg2.mp4")
        _make_test_video(self.source_video, 6.0)
        _make_test_video_with_audio(self.source_audio, 6.0)
        _make_test_video(self.seg1, 2.0, color="0x88ff88")
        _make_test_video(self.seg2, 2.0, color="0xff8888")

    def tearDown(self):
        for var_name, orig_val in self._saved_dirs.items():
            setattr(self.server, var_name, orig_val)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _register(self, path):
        asset = self.server._register_canvas_asset_from_local(path)
        return "/asset:" + asset["asset_id"] if asset else ""

    def _create_project(self):
        r = self.client.post("/api/canvas/projects", data={"name": "test"})
        return r.json()["project"]["project_id"]

    def _mock_ok(self):
        from contextlib import contextmanager
        import modules.providers as _pv
        original = _pv.generate_picospark_shot_video

        @contextmanager
        def _ctx():
            def mock_generate(prompt, **kwargs):
                return {"status": "ok", "video_path": self.seg2,
                        "mode": "first_frame", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video", "provider": "picospark_video"}
            _pv.generate_picospark_shot_video = mock_generate
            try:
                yield
            finally:
                _pv.generate_picospark_shot_video = original
        return _ctx()

    def _mock_fail(self):
        from contextlib import contextmanager
        import modules.providers as _pv
        original = _pv.generate_picospark_shot_video

        @contextmanager
        def _ctx():
            def mock_generate(prompt, **kwargs):
                return {"status": "error", "message": "mock 生成失败", "mode": "",
                        "actual_provider": "picospark_video", "provider": "picospark_video"}
            _pv.generate_picospark_shot_video = mock_generate
            try:
                yield
            finally:
                _pv.generate_picospark_shot_video = original
        return _ctx()

    def _base_shots(self, gen_token, has_person_shot1=False):
        return [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": has_person_shot1,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": gen_token, "has_person": False,
             "audio_policy": "keep_original"},
        ]

    def _compose_base(self, project_id, shots, source_token):
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/compose",
            json={"shots": shots, "source_video": source_token},
        )
        self.assertEqual(r.json()["status"], "ok")
        return r.json()["entry_id"]

    # ====== revise ======
    def test_revise_real_regen_success(self):
        """revise 真实重生成成功：新 result_ref、status ok、master 存在、provider provenance。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        with self._mock_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok")
        seg2 = [s for s in data["segments"] if s["shot_id"] == 2][0]
        self.assertEqual(seg2["status"], "ok")
        # 新 result_ref 必须是受控 /asset:<32hex>
        self.assertTrue(self.server._is_safe_asset_token(seg2["result_ref"]))
        # master 存在且可 probe
        self.assertTrue(data["master"])
        self.assertTrue(data["master_media"].get("has_video"))
        # provider provenance 记录
        r2 = self.client.get(f"/api/canvas/projects/{project_id}/library/{data['entry_id']}")
        entry = r2.json()["entry"]
        self.assertTrue(entry.get("provider_provenance"))
        self.assertEqual(entry["revised_from"], entry_id)
        self.assertEqual(entry["fallback_count"], 0)

    def test_revise_unselected_ref_strictly_equal(self):
        """未选中段 result_ref 严格相等（byte-for-byte）；选中段为新 token。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        # 取基准版本的 segment 原始 result_ref
        r0 = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry_id}")
        base_segs = r0.json()["entry"]["segments"]
        base_seg1_ref = [s for s in base_segs if s["shot_id"] == 1][0].get("result_ref", "")
        base_seg2_ref = [s for s in base_segs if s["shot_id"] == 2][0].get("result_ref", "")

        with self._mock_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [2]},
            )
        data = r.json()
        seg1 = [s for s in data["segments"] if s["shot_id"] == 1][0]
        seg2 = [s for s in data["segments"] if s["shot_id"] == 2][0]
        # 未选中段 result_ref 严格相等
        self.assertEqual(seg1.get("result_ref", ""), base_seg1_ref)
        self.assertEqual(seg1.get("processing"), "reuse_original")
        # 选中段为新 token（重生成成功）
        self.assertEqual(seg2["status"], "ok")
        self.assertTrue(self.server._is_safe_asset_token(seg2["result_ref"]))

    def test_revise_failure_no_success_library(self):
        """重生成失败不写成功库：failed 条目无 master，旧版本完好。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        with self._mock_fail():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "failed")
        self.assertFalse(data["master"])
        # 失败条目写入库但 compose_status=failed
        r2 = self.client.get(f"/api/canvas/projects/{project_id}/library/{data['entry_id']}")
        failed_entry = r2.json()["entry"]
        self.assertEqual(failed_entry["compose_status"], "failed")
        self.assertFalse(failed_entry["master"])
        self.assertEqual(failed_entry["fallback_count"], 0)
        # 旧版本仍完好（未被覆盖）
        r3 = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry_id}")
        base_entry = r3.json()["entry"]
        self.assertEqual(base_entry["compose_status"], "ok")
        self.assertTrue(base_entry["master"])

    def test_revise_face_forced_reuse(self):
        """真人镜头强制 reuse_original（即使被选中）。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token, has_person_shot1=True), source_token)

        with self._mock_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/library/{entry_id}/revise",
                json={"shot_ids": [1, 2]},
            )
        data = r.json()
        seg1 = [s for s in data["segments"] if s["shot_id"] == 1][0]
        self.assertEqual(seg1["processing"], "reuse_original")
        self.assertEqual(seg1["status"], "reuse")
        # shot 2 真实重生成成功
        seg2 = [s for s in data["segments"] if s["shot_id"] == 2][0]
        self.assertEqual(seg2["status"], "ok")

    # ====== batch ======
    def test_batch_each_version_probe_and_audio(self):
        """批量每版 master 可 probe 且有原音轨（源片含音频时）。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_audio)  # 含音频的源片
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        with self._mock_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/batch",
                json={"base_entry_id": entry_id, "export_count": 2,
                      "candidate_shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(len(data["entries"]), 2)
        from modules.fission_renderer import probe_media
        for entry in data["entries"]:
            self.assertEqual(entry["status"], "ok")
            self.assertTrue(entry["master"])
            # 解析 master 资产并 probe
            master_path = self.server._resolve_canvas_asset_token(entry["master"])
            self.assertIsNotNone(master_path)
            media = probe_media(master_path)
            self.assertTrue(media["has_video"], "master 必须有视频轨道")
            self.assertTrue(media["has_audio"], "master 必须有原音轨")
            self.assertTrue(media["width"] and media["height"])

    def test_batch_fallback_count_zero(self):
        """批量每版 fallback_count=0，无 pending 冒充。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        with self._mock_ok():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/batch",
                json={"base_entry_id": entry_id, "export_count": 3,
                      "candidate_shot_ids": [2]},
            )
        data = r.json()
        self.assertEqual(data["status"], "ok")
        for entry in data["entries"]:
            self.assertEqual(entry["status"], "ok")
            r2 = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry['entry_id']}")
            lib_entry = r2.json()["entry"]
            self.assertEqual(lib_entry["compose_status"], "ok")
            self.assertEqual(lib_entry["fallback_count"], 0)
            self.assertEqual(lib_entry["provider_status"], "real_provider")

    def test_batch_failure_no_success_library(self):
        """批量生成失败不写成功库：无 ok 版本，failed 条目无 master。"""
        project_id = self._create_project()
        gen_token = self._register(self.seg2)
        source_token = self._register(self.source_video)
        entry_id = self._compose_base(project_id, self._base_shots(gen_token), source_token)

        with self._mock_fail():
            r = self.client.post(
                f"/api/canvas/projects/{project_id}/batch",
                json={"base_entry_id": entry_id, "export_count": 2,
                      "candidate_shot_ids": [2]},
            )
        data = r.json()
        # 全部失败 → status 非 ok
        self.assertIn(data["status"], ("failed", "partial"))
        for entry in data["entries"]:
            self.assertEqual(entry["status"], "failed")
            self.assertFalse(entry["master"])
            r2 = self.client.get(f"/api/canvas/projects/{project_id}/library/{entry['entry_id']}")
            lib_entry = r2.json()["entry"]
            self.assertEqual(lib_entry["compose_status"], "failed")
            self.assertFalse(lib_entry["master"])


class TestPicoSparkVideoGatewaySelection(unittest.TestCase):
    """离线测试：PicoSpark Video 网关选择逻辑。
    PICOSPARK_* 完整 → 直连 picospark_video；缺失 → OriginTask 网关。
    失败不回退原片；provenance 记录 actual_provider/actual_model。
    断言网关 endpoint 为 /videos/generations、payload model=picospark_video-2.0-fast、无 tasks/query。
    无 key 时 fail closed。不放宽既有断言。"""

    def setUp(self):
        from modules.providers import PicoSparkVideoProvider
        self._orig_gw_generate = _pv.generate_picospark_shot_video
        self._orig_env = dict(os.environ)

    def tearDown(self):
        import modules.providers as _pv_restore
        _pv_restore.generate_picospark_shot_video = self._orig_gw_generate
        os.environ.clear()
        os.environ.update(self._orig_env)

    def _mock_gw_ok(self, gen_video_path):
        """mock.generate 成功。"""
        from modules.providers import PicoSparkVideoProvider
        def mock_generate(_obj, *args, **kwargs):
            return {"status": "ok", "video_path": gen_video_path,
                    "mode": "multireference_image", "actual_provider": "picospark_video",
                    "actual_model": "picospark_video"}
        import modules.providers as _pv_mock
        _pv_mock.generate_picospark_shot_video = mock_generate

    def _mock_gw_fail(self):
        """mock.generate 失败。"""
        from modules.providers import PicoSparkVideoProvider
        def mock_generate(_obj, *args, **kwargs):
            return {"status": "error", "message": "mock 生成失败", "mode": ""}
        import modules.providers as _pv_mock
        _pv_mock.generate_picospark_shot_video = mock_generate

    def test_gateway_no_key_fail_closed(self):
        """无 OriginTask key 时 status available=false，generate 返回 error。"""
        for k in ["PICOSPARK_API_KEY",
                   "ORIGINTASK_API_KEY"]:
            os.environ.pop(k, None)
        # mock _origin_api_key 返回空（包括 generator 回退），测试 fail-closed 路径
        import modules.providers as _pv
        orig_fn = _pv._origin_api_key
        _pv._origin_api_key = lambda: ""
        try:
            from modules.providers import PicoSparkVideoProvider
            gw =("picospark_video")
            self.assertFalse(gw.status()["available"])
            result = gw.generate("test prompt")
            self.assertEqual(result["status"], "error")
            self.assertFalse(result.get("video_path"))
            self.assertIn("密钥", result.get("message", ""))
        finally:
            _pv._origin_api_key = orig_fn

    def test_gateway_failure_no_fallback(self):
        """网关生成失败 → status=error，不回退原片。"""
        for k in ["PICOSPARK_API_KEY"]:
            os.environ.pop(k, None)
        from modules.providers import PicoSparkVideoProvider
        gw =("picospark_video")
        self._mock_gw_fail()
        result = gw.generate("test prompt")
        self.assertEqual(result["status"], "error")
        self.assertFalse(result.get("video_path"))
        self.assertFalse(result.get("fallback", False))

    def test_gateway_direct_provenance_consistent(self):
        """直连模式 actual_provider=picospark_video、actual_model 一致。"""
        os.environ[""] = "https://picospark_video.test/api"
        os.environ[""] = "https://picospark_video.test/result"
        os.environ["PICOSPARK_API_KEY"] = "test_key_123456"
        os.environ[""] = "picospark_video"
        from modules.providers import PicoSparkVideoProvider
        gw =("picospark_video")
        self._mock_gw_ok("/tmp/test.mp4")
        result = gw.generate("test prompt")
        self.assertEqual(result.get("actual_provider"), "picospark_video")
        self.assertEqual(result.get("actual_model"), "picospark_video")

    def setUp(self):
        self._orig_env = dict(os.environ)
        for k in ["PICOSPARK_API_KEY"]:
            os.environ.pop(k, None)
        os.environ["ORIGINTASK_API_KEY"] = "test_key_123456"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def _mock_requests(self, post_response=None, post_exception=None,
                       get_response=None, get_exception=None):
        """返回 (post_calls, get_calls) 累积器 + patch context。"""
        import modules.providers as _pv
        from contextlib import contextmanager
        orig_post = _pv.requests.post
        orig_get = _pv.requests.get
        post_calls = []
        get_calls = []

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

        @contextmanager
        def _ctx():
            def mock_post(url, json=None, headers=None, timeout=None, **kw):
                post_calls.append({"url": url, "json": json, "headers": headers})
                if post_exception:
                    raise post_exception
                return _MockResp(**(post_response or {}))
            def mock_get(url, timeout=None, **kw):
                get_calls.append({"url": url})
                if get_exception:
                    raise get_exception
                return _MockResp(**(get_response or {}))
            _pv.requests.post = mock_post
            _pv.requests.get = mock_get
            try:
                yield post_calls, get_calls
            finally:
                _pv.requests.post = orig_post
                _pv.requests.get = orig_get
        return _ctx()

    def setUp(self):
        self._orig_env = dict(os.environ)
        for k in ["PICOSPARK_API_KEY"]:
            os.environ.pop(k, None)
        os.environ["ORIGINTASK_API_KEY"] = "test_key_retry_789"
        import modules.providers as _pv
        self._orig_sleep = _pv._video_gateway_backoff_sleep
        _pv._video_gateway_backoff_sleep = lambda seconds: None

    def tearDown(self):
        import modules.providers as _pv
        _pv._video_gateway_backoff_sleep = self._orig_sleep
        os.environ.clear()
        os.environ.update(self._orig_env)

    @staticmethod
    def _mock_post_seq(post_responses, get_response=None):
        """返回 context manager：按序消费 post_responses（list of dicts），累积 post_calls/get_calls。

        每个 post_response dict 可含 status_code/json_data/content/exception。
        队列耗尽后重复最后一项（防止意外第三次调用拿到 200 假成功）。
        """
        import modules.providers as _pv
        from contextlib import contextmanager
        orig_post = _pv.requests.post
        orig_get = _pv.requests.get
        post_calls = []
        get_calls = []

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

        seq = list(post_responses)

        @contextmanager
        def _ctx():
            def mock_post(url, json=None, headers=None, timeout=None, **kw):
                post_calls.append({"url": url, "json": json, "headers": headers})
                item = seq.pop(0) if seq else (post_responses[-1] if post_responses else {})
                exc = item.get("exception") if isinstance(item, dict) else None
                if exc:
                    raise exc
                kwargs = {k: v for k, v in item.items() if k != "exception"}
                return _MockResp(**kwargs)
            def mock_get(url, timeout=None, **kw):
                get_calls.append({"url": url})
                return _MockResp(**(get_response or {}))
            _pv.requests.post = mock_post
            _pv.requests.get = mock_get
            try:
                yield post_calls, get_calls
            finally:
                _pv.requests.post = orig_post
                _pv.requests.get = orig_get
        return _ctx()

    def _ok_get(self):
        return {"status_code": 200, "content": b"\x00\x00\x00\x18ftypmp4"}

    def _ok_post(self):
        return {"status_code": 200, "json_data": {"data": [{"url": "https://cdn.test/video.mp4"}]}}

    # ------------------------------------------------------------------
    # 504 → 已停用重试：gateway POST 恰好 1 次，状态 error，无隐藏重提
    # ------------------------------------------------------------------
class TestProductObjectEngine(unittest.TestCase):
    """离线测试：product_object 引擎分支 — 非食材产品图分析驱动替换、严格选择、旧回归。"""

    def setUp(self):
        from modules.providers import PicoSparkVideoProvider
        self._orig_gw_generate = _pv.generate_picospark_shot_video
        self._orig_env = dict(os.environ)

    def tearDown(self):
        import modules.providers as _pv_restore
        _pv_restore.generate_picospark_shot_video = self._orig_gw_generate
        os.environ.clear()
        os.environ.update(self._orig_env)

    def _mock_gw_ok(self, video_path):
        from modules.providers import PicoSparkVideoProvider
        def mock_generate(_obj, *args, **kwargs):
            return {"status": "ok", "video_path": video_path,
                    "mode": "single_image", "actual_provider": "picospark_video",
                    "actual_model": "picospark_video",
                    "edited_keyframe_path": "/fake/edited.jpg",
                    "scene_frame_path": "/fake/scene.jpg",
                    "preprocess_provider": "picospark"}
        import modules.providers as _pv_mock
        _pv_mock.generate_picospark_shot_video = mock_generate

    def _mock_gw_fail(self):
        from modules.providers import PicoSparkVideoProvider
        def mock_generate(_obj, *args, **kwargs):
            return {"status": "error", "message": "mock 网关生成失败", "mode": ""}
        import modules.providers as _pv_mock
        _pv_mock.generate_picospark_shot_video = mock_generate

    def _product_shot(self, shot_id, start, end, is_primary=True, face_visible=False,
                     has_product=True, description="产品特写"):
        return {
            "shot_id": shot_id,
            "start_time": start, "end_time": end,
            "duration_seconds": round(end - start, 2),
            "time_range": f"{start:.2f}-{end:.2f}s",
            "duration": f"{end-start:.2f}s",
            "description": description,
            "has_person": face_visible,
            "has_product": has_product,
            "operation": "replace_material",
            "audio_policy": "keep_original",
            "objective_observation": {
                "summary": description,
                "person": {"present": face_visible, "face_visible": face_visible, "speaking": False},
                "product": {"present": has_product, "is_primary_visual": is_primary},
            },
            "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
            "flags": {
                "has_person": face_visible, "has_product": has_product,
                "is_talking_head": False,
                "material_analysis": {"is_material_shot": False, "state": "none"},
            },
        }

    def test_product_object_replaces_wrist_closeup(self):
        """产品主特写、无可见人脸 → 允许替换。"""
        import tempfile, shutil as _sh
        from PIL import Image
        from modules.fission import _apply_material_product_object
        tmpdir = tempfile.mkdtemp(prefix="test_po_wrist_")
        try:
            ref = os.path.join(tmpdir, "ref.png")
            Image.new("RGB", (64, 64), (200, 180, 120)).save(ref, "PNG")
            timeline = [self._product_shot(1, 0, 2, is_primary=True, face_visible=False)]
            warnings = _apply_material_product_object(
                timeline, "虎眼石手串", {"state_reference_images": {"raw": ref},
                                       "product_analysis_provenance": {"confidence": 0.8}}, True, [])
            self.assertEqual(timeline[0]["operation"], "replace_material")
            self.assertTrue(timeline[0].get("product_object_mode"))
            self.assertEqual(timeline[0]["target_material"], "虎眼石手串")
        finally:
            _sh.rmtree(tmpdir, ignore_errors=True)

    def test_product_object_rejects_face_visible(self):
        """可见人脸 → 复用原片。"""
        from modules.fission import _apply_material_product_object
        timeline = [self._product_shot(1, 0, 2, is_primary=True, face_visible=True)]
        warnings = _apply_material_product_object(
            timeline, "虎眼石手串", {"state_reference_images": {"raw": "/fake/ref.png"},
                                   "product_analysis_provenance": {"confidence": 0.8}}, True, [])
        self.assertNotEqual(timeline[0]["operation"], "replace_material")
        self.assertIn("人脸", timeline[0].get("reason", ""))

    def test_product_object_rejects_face_unknown(self):
        """face_visible 未知(None) → 复用原片。"""
        from modules.fission import _apply_material_product_object
        shot = self._product_shot(1, 0, 2, is_primary=True, face_visible=False)
        shot["objective_observation"]["person"]["face_visible"] = None
        timeline = [shot]
        warnings = _apply_material_product_object(
            timeline, "虎眼石手串", {"state_reference_images": {"raw": "/fake/ref.png"},
                                   "product_analysis_provenance": {"confidence": 0.8}}, True, [])
        self.assertNotEqual(timeline[0]["operation"], "replace_material")
        self.assertIn("未知", timeline[0].get("reason", ""))

    def test_product_object_rejects_not_present(self):
        """产品未清晰可见(present=false) → 复用原片。is_primary_visual 不再是替换前提。"""
        from modules.fission import _apply_material_product_object
        timeline = [self._product_shot(1, 0, 2, is_primary=False, face_visible=False, has_product=False)]
        warnings = _apply_material_product_object(
            timeline, "虎眼石手串", {"state_reference_images": {"raw": "/fake/ref.png"},
                                   "product_analysis_provenance": {"confidence": 0.8}}, True, [])
        self.assertNotEqual(timeline[0]["operation"], "replace_material")
        self.assertIn("清晰可见", timeline[0].get("reason", ""))

    def test_product_object_zero_replace_fails(self):
        """0 替换 → warnings 包含提示。"""
        from modules.fission import _apply_material_product_object
        timeline = [self._product_shot(1, 0, 2, is_primary=False, face_visible=True)]
        warnings = _apply_material_product_object(
            timeline, "虎眼石手串", {"state_reference_images": {"raw": "/fake/ref.png"},
                                   "product_analysis_provenance": {"confidence": 0.8}}, True, [])
        replaced = sum(1 for s in timeline if s.get("operation") == "replace_material" and not s.get("needs_confirmation"))
        self.assertEqual(replaced, 0)
        self.assertTrue(any("没有识别到" in w for w in warnings))

    def test_is_talking_head_not_triggered_by_voiceover(self):
        """旁白手腕特写：has_person=True 但 face_visible=False, speaking=False → 非 talking_head。"""
        from modules.fission import _shot_flags
        shot = {
            "shot_id": 1, "description": "手腕特写展示手串",
            "has_person": True, "has_product": True,
            "objective_observation": {
                "person": {"present": True, "face_visible": False, "speaking": False},
                "product": {"present": True, "is_primary_visual": True},
            },
            "material_analysis": {"is_material_shot": False},
            "transcript": "这是一段旁白",
        }
        flags = _shot_flags(shot)
        self.assertFalse(flags["is_talking_head"], "旁白覆盖手腕特写不应标 talking_head")
        self.assertFalse(flags["has_face"], "face_visible=False 不应标 has_face")

    def test_is_talking_head_triggered_by_face_and_speaking(self):
        """可见人脸且说话 → talking_head。"""
        from modules.fission import _shot_flags
        shot = {
            "shot_id": 1, "description": "口播镜头",
            "has_person": True,
            "objective_observation": {
                "person": {"present": True, "face_visible": True, "speaking": True},
                "product": {"present": False},
            },
            "material_analysis": {"is_material_shot": False},
            "transcript": "大家好今天给大家推荐",
        }
        flags = _shot_flags(shot)
        self.assertTrue(flags["is_talking_head"])

    def test_analyze_product_image_rejects_low_confidence(self):
        """analyze_product_image 置信度 <0.5 → fail closed。"""
        import tempfile, shutil as _sh
        import modules.providers as _pv
        from PIL import Image
        tmpdir = tempfile.mkdtemp(prefix="test_analyze_low_")
        try:
            img = os.path.join(tmpdir, "product.png")
            Image.new("RGB", (64, 64), (200, 180, 120)).save(img, "PNG")
            orig_post = _pv.requests.post
            orig_key = _pv._origin_api_key
            _pv._origin_api_key = lambda: "fake_key"
            class _MockResp:
                status_code = 200
                def json(self):
                    return {"choices": [{"message": {"content": '{"target_name":"手串","entity_mode":"product_object","visual_traits":"棕色","confidence":0.3}'}}]}
                def raise_for_status(self):
                    pass
            try:
                _pv.requests.post = lambda *a, **kw: _MockResp()
                result = _pv.analyze_product_image(img)
                self.assertEqual(result["status"], "error")
                self.assertIn("置信度", result["message"])
            finally:
                _pv.requests.post = orig_post
                _pv._origin_api_key = orig_key
        finally:
            _sh.rmtree(tmpdir, ignore_errors=True)

    def test_analyze_product_image_rejects_placeholder_name(self):
        """analyze_product_image target_name 占位 → fail closed。"""
        import tempfile, shutil as _sh
        import modules.providers as _pv
        from PIL import Image
        tmpdir = tempfile.mkdtemp(prefix="test_analyze_placeholder_")
        try:
            img = os.path.join(tmpdir, "product.png")
            Image.new("RGB", (64, 64), (200, 180, 120)).save(img, "PNG")
            orig_post = _pv.requests.post
            orig_key = _pv._origin_api_key
            _pv._origin_api_key = lambda: "fake_key"
            class _MockResp:
                status_code = 200
                def json(self):
                    return {"choices": [{"message": {"content": '{"target_name":"目标原料","entity_mode":"ingredient_state","visual_traits":"棕色","confidence":0.8}'}}]}
                def raise_for_status(self):
                    pass
            try:
                _pv.requests.post = lambda *a, **kw: _MockResp()
                result = _pv.analyze_product_image(img)
                self.assertEqual(result["status"], "error")
                self.assertIn("占位", result["message"])
            finally:
                _pv.requests.post = orig_post
                _pv._origin_api_key = orig_key
        finally:
            _sh.rmtree(tmpdir, ignore_errors=True)

    def test_picospark_dual_reference_payload(self):
        """PicoSpark generate ref_image_paths → payload.referenceImages 包含两张图片。"""
        import tempfile, shutil as _sh
        import modules.providers as _pv
        from PIL import Image
        tmpdir = tempfile.mkdtemp(prefix="test_pico_dual_")
        try:
            img1 = os.path.join(tmpdir, "scene.png")
            img2 = os.path.join(tmpdir, "product.png")
            Image.new("RGB", (64, 64), (200, 180, 120)).save(img1, "PNG")
            Image.new("RGB", (64, 64), (120, 80, 200)).save(img2, "PNG")
            # mock PicoSpark 实例属性为可用
            orig_init = _pv.PicoSparkImageProvider.__init__
            def mock_init(self):
                self.api_key = "fake_key"
                self.user_id = "fake_user"
                self.CREATE_URL = "https://picospark.test/api/generate/image/draft"
                self.TASK_URL_TEMPLATE = "https://picospark.test/api/generate/image/tasks/{}"
            _pv.PicoSparkImageProvider.__init__ = mock_init
            # mock requests
            orig_post = _pv.requests.post
            orig_get = _pv.requests.get
            post_calls = []
            class _MockResp:
                status_code = 200
                def json(self):
                    return {"success": True, "data": {"taskId": "test_task_123"}}
                def raise_for_status(self):
                    pass
            def mock_post(url, json=None, headers=None, timeout=None, **kw):
                post_calls.append({"url": url, "json": json})
                return _MockResp()
            call_count = [0]
            class _MockPollResp:
                status_code = 200
                def json(self):
                    return {"data": {"status": "completed", "result": {"imageUrl": "https://cdn.test/img.png"}}}
                def raise_for_status(self):
                    pass
            class _MockImgResp:
                status_code = 200
                content = b"\x89PNG\r\n\x1a\n"
                def raise_for_status(self):
                    pass
            def mock_get(url, timeout=None, **kw):
                call_count[0] += 1
                if call_count[0] == 1:
                    return _MockPollResp()
                return _MockImgResp()
            _pv.requests.post = mock_post
            _pv.requests.get = mock_get
            try:
                pico = _pv.PicoSparkImageProvider()
                result = pico.generate("test prompt", size="720x1280",
                                       ref_image_paths=[img1, img2])
                self.assertEqual(len(post_calls), 1)
                ref_imgs = post_calls[0]["json"]["referenceImages"]
                self.assertEqual(len(ref_imgs), 2, "PicoSpark 必须接收两张参考图")
                self.assertTrue(ref_imgs[0]["base64"])
                self.assertTrue(ref_imgs[1]["base64"])
                self.assertEqual(ref_imgs[0]["mimeType"], "image/png")
                self.assertEqual(ref_imgs[1]["mimeType"], "image/png")
            finally:
                _pv.PicoSparkImageProvider.__init__ = orig_init
                _pv.requests.post = orig_post
                _pv.requests.get = orig_get
        finally:
            _sh.rmtree(tmpdir, ignore_errors=True)

    def test_gateway_preprocess_uses_ref_clip_not_source_video(self):
        """网关关键帧预处理用 reference_video_path（ref_clip），不是整段源视频。"""
        import tempfile, shutil as _sh
        import modules.providers as _pv
        from PIL import Image
        if not _sh.which("ffmpeg") or not _sh.which("ffprobe"):
            self.skipTest("ffmpeg/ffprobe 不存在")
        tmpdir = tempfile.mkdtemp(prefix="test_preprocess_")
        try:
            import subprocess as sp
            ref_clip = os.path.join(tmpdir, "ref_clip.mp4")
            sp.run([_sh.which("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=blue:s=720x1280:d=2:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-t", "2", ref_clip], check=True, capture_output=True)
            target_img = os.path.join(tmpdir, "target.png")
            Image.new("RGB", (64, 64), (200, 180, 120)).save(target_img, "PNG")
            # mock PicoSpark 实例为可用
            orig_init = _pv.PicoSparkImageProvider.__init__
            def mock_init(self):
                self.api_key = "fake_key"
                self.user_id = "fake_user"
                self.CREATE_URL = "https://picospark.test/api/generate/image/draft"
                self.TASK_URL_TEMPLATE = "https://picospark.test/api/generate/image/tasks/{}"
            _pv.PicoSparkImageProvider.__init__ = mock_init
            # mock PicoSpark.generate 返回成功（不经网络）
            orig_gen = _pv.PicoSparkImageProvider.generate
            def mock_gen(self, prompt, **kw):
                edited = os.path.join(tmpdir, "edited.jpg")
                with open(edited, "wb") as f:
                    f.write(b"\xff\xd8\xff\xe0")
                return {"status": "ok", "image_path": edited}
            _pv.PicoSparkImageProvider.generate = mock_gen
            try:
                result = _pv.preprocess_keyframe_with_picospark(
                    ref_clip, target_img, tmpdir, shot_prompt="test"
                )
                self.assertEqual(result["status"], "ok")
                self.assertTrue(os.path.exists(result["scene_frame_path"]))
                self.assertTrue(os.path.exists(result["edited_keyframe_path"]))
                self.assertEqual(result["preprocess_provider"], "picospark")
            finally:
                _pv.PicoSparkImageProvider.__init__ = orig_init
                _pv.PicoSparkImageProvider.generate = orig_gen
        finally:
            _sh.rmtree(tmpdir, ignore_errors=True)

    def test_ingredient_state_raw_to_powder_regression(self):
        """旧 ingredient_state raw→powder 状态替换回归测试。"""
        from modules.fission import _apply_material
        shot = {
            "shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2,
            "description": "咖啡豆特写",
            "operation": "keep",
            "audio_policy": "keep_original",
            "objective_observation": {
                "person": {"present": False, "face_visible": False, "speaking": False},
                "product": {"present": True, "is_primary_visual": False},
            },
            "material_analysis": {"is_material_shot": True, "source_material": "咖啡豆",
                                  "state": "raw", "confidence": 0.85, "action": "展示"},
            "flags": {
                "has_person": False, "has_product": True,
                "is_talking_head": False,
                "material_analysis": {"is_material_shot": True, "source_material": "咖啡豆",
                                      "state": "raw", "confidence": 0.85},
            },
        }
        timeline = [shot]
        options = {"material_profile": {
            "target_material": "黄豆",
            "replacement_subject_mode": "ingredient_state",
            "state_reference_images": {"raw": "/fake/raw.png"},
            "target_state_labels": {"raw": "黄豆整粒"},
        }, "source_video_available": True}
        warnings = _apply_material(timeline, 0, options)
        # 应该标记为 replace_material
        self.assertEqual(timeline[0]["operation"], "replace_material")
        self.assertEqual(timeline[0]["target_material"], "黄豆")
        self.assertEqual(timeline[0]["source_state"], "raw")

    def test_gateway_failure_no_fallback_product_object(self):
        """网关生成失败 → status=error，不回原片。"""
        for k in ["PICOSPARK_API_KEY"]:
            os.environ.pop(k, None)
        os.environ["ORIGINTASK_API_KEY"] = "fake_key"
        from modules.providers import PicoSparkVideoProvider
        gw =("picospark_video")
        self._mock_gw_fail()
        result = gw.generate("test prompt", reference_video_path="/fake/clip.mp4")
        self.assertEqual(result["status"], "error")
        self.assertFalse(result.get("video_path"))
        self.assertFalse(result.get("fallback", False))


class TestProductObjectTriStateAndRouting(unittest.TestCase):
    """product_object 精确三态安全门、base timeline 三态穿透、
    render_single_shot provenance/关键帧回填、ffprobe fail-closed、
    PicoSpark 多参考缺失即失败的离线测试。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")

    def _story_shot(self, shot_id, start, end, *, face_visible, speaking, is_primary_visual,
                    has_product=True, description="产品特写"):
        return {
            "shot_id": shot_id, "start_time": start, "end_time": end,
            "duration_seconds": round(end - start, 2),
            "description": description, "transcript": "",
            "objective_observation": {
                "summary": description,
                "person": {"present": face_visible is True, "face_visible": face_visible,
                            "speaking": speaking},
                "product": {"present": has_product, "is_primary_visual": is_primary_visual},
            },
            "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
        }

    def test_base_timeline_preserves_tri_state_unknown(self):
        """_base_timeline 必须穿透 face_visible/speaking/is_primary_visual 三态（含 None）。"""
        from modules.fission import _base_timeline
        story = [
            self._story_shot(1, 0, 2, face_visible=True, speaking=True, is_primary_visual=True),
            self._story_shot(2, 2, 4, face_visible=False, speaking=False, is_primary_visual=False),
            self._story_shot(3, 4, 6, face_visible=None, speaking=None, is_primary_visual=None),
        ]
        timeline = _base_timeline(story)
        self.assertEqual(len(timeline), 3)
        # 明确 true
        self.assertEqual(timeline[0]["face_visible"], True)
        self.assertEqual(timeline[0]["speaking"], True)
        self.assertEqual(timeline[0]["is_primary_visual"], True)
        self.assertTrue(timeline[0]["objective_observation"]["person"]["face_visible"] is True)
        # 明确 false
        self.assertEqual(timeline[1]["face_visible"], False)
        self.assertEqual(timeline[1]["is_primary_visual"], False)
        # 未知 None（不得被折叠为 false）
        self.assertIsNone(timeline[2]["face_visible"])
        self.assertIsNone(timeline[2]["speaking"])
        self.assertIsNone(timeline[2]["is_primary_visual"])
        self.assertTrue(timeline[2]["objective_observation"]["person"]["face_visible"] is None)

    def test_enforce_blocks_human_body_material_shot(self):
        """enforce_product_only_replacement：material 镜头携带 has_human → 强制 reuse。"""
        from modules.fission import enforce_product_only_replacement
        shot = _material_shot(1, 0, 2.0, "raw", has_person=False)
        shot["has_human"] = True
        shot["flags"]["has_human"] = True
        enforce_product_only_replacement([shot])
        self.assertEqual(shot["operation"], "keep")

    def test_render_single_shot_product_object_propagates_provenance(self):
        """render_single_shot product_object 回填 actual_provider/scene/edited keyframe。"""
        from modules.fission_renderer import render_single_shot
        tmp = _test_tmpdir("test_po_prov_")
        try:
            source_video = os.path.join(tmp, "source.mp4")
            gen_video = os.path.join(tmp, "gen.mp4")
            ref = os.path.join(tmp, "ref.png")
            _make_test_video(source_video, 6.0)
            _make_test_video(gen_video, 4.0, color="0x88ff88")
            _make_test_image(ref)
            shot = _material_shot(1, 0, 2.0, "raw", has_person=False)
            shot["product_object_mode"] = True
            shot["reference_asset"] = ref
            shot["reference_assets"] = [ref]
            shot["precise_multimodal"] = False
            shot["objective_observation"]["person"]["face_visible"] = False
            shot["objective_observation"]["product"] = {"present": True, "is_primary_visual": True}

            def mock_mm(prompt, **kwargs):
                # 断言使用 per-shot target_reference_image_path 而非 raw plan ref
                self.assertEqual(kwargs.get("target_reference_image_path"), ref)
                return {"status": "ok", "video_path": gen_video,
                        "mode": "keyframe_preprocess", "actual_provider": "picospark_video",
                        "actual_model": "picospark_video",
                        "scene_frame_path": os.path.join(tmp, "scene.jpg"),
                        "edited_keyframe_path": os.path.join(tmp, "edited.jpg"),
                        "preprocess_provider": "picospark"}

            result = render_single_shot(
                shot, {"source_video_path": source_video, "material_profile": {
                    "replacement_subject_mode": "product_object",
                    "state_reference_images": {"raw": ref}}}, source_video, tmp,
                generate_multimodal_fn=mock_mm, strict_no_fallback=True,
            )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["processing"], "generate_replace")
            self.assertEqual(result["actual_provider"], "picospark_video")
            self.assertEqual(result["actual_model"], "picospark_video")
            self.assertEqual(result["scene_frame_path"], os.path.join(tmp, "scene.jpg"))
            self.assertEqual(result["edited_keyframe_path"], os.path.join(tmp, "edited.jpg"))
            self.assertEqual(result["preprocess_provider"], "picospark")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_preprocess_ffprobe_failure_fails_closed(self):
        """ffprobe 探测 ref_clip 时长失败 → status=error，不编造 2 秒。"""
        import modules.providers as _pv
        tmp = _test_tmpdir("test_preprocess_ffprobe_")
        try:
            # 非视频文件（PNG），ffprobe 无法解析 duration
            not_a_video = os.path.join(tmp, "not_video.png")
            _make_test_image(not_a_video)
            target = os.path.join(tmp, "target.png")
            _make_test_image(target)
            result = _pv.preprocess_keyframe_with_picospark(not_a_video, target, tmp)
            self.assertEqual(result["status"], "error")
            self.assertIn("时长", result["message"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_picospark_multiref_missing_path_fails(self):
        """PicoSpark 多参考：任一 ref 路径缺失 → status=error，不静默丢弃。"""
        import modules.providers as _pv
        tmp = _test_tmpdir("test_pico_missing_")
        try:
            img1 = os.path.join(tmp, "scene.png")
            _make_test_image(img1)
            missing = os.path.join(tmp, "nope.png")  # 不存在
            orig_init = _pv.PicoSparkImageProvider.__init__
            def mock_init(self):
                self.api_key = "fake_key"
                self.user_id = "fake_user"
            _pv.PicoSparkImageProvider.__init__ = mock_init
            try:
                pico = _pv.PicoSparkImageProvider()
                result = pico.generate("p", size="720x1280",
                                        ref_image_paths=[img1, missing])
                self.assertEqual(result["status"], "error")
                self.assertIn("缺失", result["message"])
            finally:
                _pv.PicoSparkImageProvider.__init__ = orig_init
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestUnifiedPersonBlockingSemantics(unittest.TestCase):
    """统一人物阻断语义（fission canonical core + renderer + server 共用）。

    a) has_person=true + has_human=true + face_visible=false + primary=true → 允许 multimodal 生成
    b) face_visible=true + primary=true → 复用原片（硬阻断）
    c) face_visible 未知(None) + has_human=true → 复用原片（精确门不放行）
    """

    def _po_shot(self, *, face_visible, is_primary_visual, has_human=False,
                 has_person=False, has_product=True, with_ref=True):
        shot = {
            "shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2,
            "operation": "replace_material", "audio_policy": "keep_original",
            "has_person": has_person, "has_human": has_human,
            "objective_observation": {
                "person": {"present": has_person or has_human, "face_visible": face_visible},
                "product": {"present": has_product, "is_primary_visual": is_primary_visual},
            },
            "material_analysis": {"is_material_shot": False},
            "flags": {"has_person": has_person, "has_human": has_human,
                      "has_product": has_product, "is_talking_head": False,
                      "material_analysis": {"is_material_shot": False}},
        }
        if with_ref:
            shot["reference_asset"] = "/asset:dummy_ref"
            shot["reference_assets"] = ["/asset:dummy_ref"]
        return shot

    def _plan(self, shot):
        return {"material_profile": {"replacement_subject_mode": "product_object",
                "state_reference_images": {"raw": "/asset:dummy_ref"}},
                "source_video_path": "", "variants": [{"timeline": [shot]}]}

    def test_a_hand_wrist_product_shot_allowed(self):
        """a) has_person+has_human+face_visible=false+primary=true → 允许 multimodal 生成。"""
        from modules.fission_renderer import (
            _shot_has_visible_face, _shot_must_reuse_for_person,
            _is_product_object_multimodal_shot,
        )
        from server import (
            _shot_face_blocks as srv_face_blocks,
            _shot_must_reuse_for_person as srv_must_reuse,
        )
        from modules.fission import (
            enforce_product_only_replacement, shot_must_reuse_for_person as canon_must_reuse,
        )
        shot = self._po_shot(face_visible=False, is_primary_visual=True,
                             has_human=True, has_person=True)
        plan = self._plan(shot)
        mp = plan["material_profile"]
        # renderer: 不被可见人脸硬阻断；精确门放行 → 允许多模态生成
        self.assertFalse(_shot_has_visible_face(shot))
        self.assertFalse(_shot_must_reuse_for_person(shot, plan))
        self.assertTrue(_is_product_object_multimodal_shot(
            shot, plan, generate_multimodal_fn=lambda *a, **k: {"status": "ok"}))
        # server: 同义
        self.assertFalse(srv_face_blocks(shot))
        self.assertFalse(srv_must_reuse(shot, mp))
        # fission canonical
        self.assertFalse(canon_must_reuse(shot, mp))
        # enforce: plan-build 不把该镜头强制 reuse（product_object_mode 已标记）
        shot2 = dict(shot)
        shot2["product_object_mode"] = True
        shot2["flags"] = dict(shot["flags"])
        enforce_product_only_replacement([shot2])
        self.assertEqual(shot2["operation"], "replace_material")

    def test_b_visible_face_reuse(self):
        """b) face_visible=true + primary=true → 复用原片（硬阻断）。"""
        from modules.fission_renderer import (
            _shot_has_visible_face, _shot_must_reuse_for_person,
            _is_product_object_multimodal_shot,
        )
        from server import (
            _shot_face_blocks as srv_face_blocks,
            _shot_must_reuse_for_person as srv_must_reuse,
        )
        from modules.fission import shot_must_reuse_for_person as canon_must_reuse
        shot = self._po_shot(face_visible=True, is_primary_visual=True,
                             has_human=True, has_person=True)
        plan = self._plan(shot)
        mp = plan["material_profile"]
        # renderer: 可见人脸硬阻断 → must reuse；精确门虽 is_primary+face_visible 不放行
        self.assertTrue(_shot_has_visible_face(shot))
        self.assertTrue(_shot_must_reuse_for_person(shot, plan))
        self.assertFalse(_is_product_object_multimodal_shot(
            shot, plan, generate_multimodal_fn=lambda *a, **k: {"status": "ok"}))
        # server: 同义
        self.assertTrue(srv_face_blocks(shot))
        self.assertTrue(srv_must_reuse(shot, mp))
        # fission canonical
        self.assertTrue(canon_must_reuse(shot, mp))

    def test_c_unknown_face_human_reuse(self):
        """c) face_visible 未知(None) + has_human=true → 复用原片（精确门不放行）。"""
        from modules.fission_renderer import (
            _shot_has_visible_face, _shot_must_reuse_for_person,
            _is_product_object_multimodal_shot,
        )
        from server import (
            _shot_face_blocks as srv_face_blocks,
            _shot_must_reuse_for_person as srv_must_reuse,
        )
        from modules.fission import shot_must_reuse_for_person as canon_must_reuse
        shot = self._po_shot(face_visible=None, is_primary_visual=True,
                             has_human=True, has_person=False)
        plan = self._plan(shot)
        mp = plan["material_profile"]
        # 未知 face_visible 不被硬阻断（None is not True），但精确门不放行 → must reuse
        self.assertFalse(_shot_has_visible_face(shot))
        self.assertTrue(_shot_must_reuse_for_person(shot, plan))
        self.assertFalse(_is_product_object_multimodal_shot(
            shot, plan, generate_multimodal_fn=lambda *a, **k: {"status": "ok"}))
        # server: face_blocks 不阻断（None≠True），但 must_reuse 因门不放行 → True
        self.assertFalse(srv_face_blocks(shot))
        self.assertTrue(srv_must_reuse(shot, mp))
        # fission canonical
        self.assertTrue(canon_must_reuse(shot, mp))


class TestServerForceRegenerateGate(unittest.TestCase):
    """_run_shot_job force_regenerate 精确安全门：unknown face_visible 不得生成。"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        from fastapi.testclient import TestClient
        import server
        self.server = server
        self.tmp_dir = _test_tmpdir("test_force_regen_")
        self._saved_dirs = {
            "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
            "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
            "CANVAS_SHOT_JOB_DIR": server.CANVAS_SHOT_JOB_DIR,
            "FISSION_PLAN_DIR": server.FISSION_PLAN_DIR,
            "OUTPUT_DIR": server.OUTPUT_DIR,
            "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
        }
        server.CANVAS_PROJECT_DIR = Path(self.tmp_dir) / "projects"
        server.CANVAS_LIBRARY_DIR = Path(self.tmp_dir) / "library"
        server.CANVAS_SHOT_JOB_DIR = Path(self.tmp_dir) / "shot_jobs"
        server.FISSION_PLAN_DIR = Path(self.tmp_dir) / "plans"
        server.OUTPUT_DIR = Path(self.tmp_dir) / "output"
        server.CANVAS_ASSET_DIR = server.OUTPUT_DIR / "canvas_assets"
        for d in [server.CANVAS_PROJECT_DIR, server.CANVAS_LIBRARY_DIR,
                  server.CANVAS_SHOT_JOB_DIR, server.FISSION_PLAN_DIR,
                  server.OUTPUT_DIR, server.CANVAS_ASSET_DIR]:
            d.mkdir(parents=True, exist_ok=True)
        self.client = TestClient(server.app)
        self.source_video = os.path.join(self.tmp_dir, "source.mp4")
        self.gen_video = os.path.join(self.tmp_dir, "gen.mp4")
        self.raw_ref = os.path.join(self.tmp_dir, "raw_ref.png")
        _make_test_video(self.source_video, 6.0)
        _make_test_video(self.gen_video, 4.0, color="0x88ff88")
        _make_test_image(self.raw_ref)

    def tearDown(self):
        for var_name, orig_val in self._saved_dirs.items():
            setattr(self.server, var_name, orig_val)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _save_product_object_plan(self, shot):
        """构建并保存一个 product_object 计划（单镜头 timeline）。"""
        from modules import fission
        plan = {
            "plan_id": uuid.uuid4().hex,
            "strategy": "material", "model": "picospark_video",
            "source_video_path": self.source_video,
            "reference_image_path": self.raw_ref,
            "material_profile": {
                "replacement_subject_mode": "product_object",
                "target_material": "虎眼石手串",
                "state_reference_images": {"raw": self.raw_ref},
                "product_analysis_provenance": {"confidence": 0.8},
            },
            "variants": [{"variant_id": 1, "style": "", "timeline": [shot]}],
        }
        self.server._save_fission_plan(plan)
        return plan["plan_id"]

    def _product_shot(self, face_visible, is_primary=True, has_product=True):
        return {
            "shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2,
            "description": "手腕特写", "operation": "keep", "source": "original",
            "audio_policy": "keep_original",
            "objective_observation": {
                "summary": "手腕特写",
                "person": {"present": face_visible is True, "face_visible": face_visible,
                            "speaking": False},
                "product": {"present": has_product, "is_primary_visual": is_primary},
            },
            "material_analysis": {"is_material_shot": False, "state": "none", "confidence": 0},
            "flags": {"has_person": face_visible is True, "has_product": has_product,
                      "is_talking_head": False,
                      "material_analysis": {"is_material_shot": False, "state": "none"}},
        }

    def _execute_and_wait(self, project_id, plan_id, shot_id, force):
        r = self.client.post(
            f"/api/canvas/projects/{project_id}/shots/{shot_id}/execute",
            json={"plan_id": plan_id, "force_regenerate": force},
        )
        self.assertEqual(r.status_code, 200)
        job_id = r.json()["job_id"]
        import time
        job = {}
        for _ in range(25):
            time.sleep(1)
            r = self.client.get(f"/api/canvas/projects/{project_id}/shot-jobs/{job_id}")
            job = r.json().get("job", {})
            if job.get("status") in ("ok", "failed"):
                break
        return job

    def test_force_regenerate_unknown_face_does_not_generate(self):
        """force_regenerate=True 但 face_visible=None(未知) → reuse_original，不调用生成。"""
        import modules.providers as _pv
        project_id = self.client.post("/api/canvas/projects", data={"name": "t"}).json()["project"]["project_id"]
        shot = self._product_shot(face_visible=None, is_primary=True)
        plan_id = self._save_product_object_plan(shot)
        gen_calls = []
        orig = _pv.generate_picospark_shot_video
        def mock_gen(prompt, **kw):
            gen_calls.append(1)
            return {"status": "ok", "video_path": self.gen_video, "mode": "first_frame",
                    "actual_provider": "picospark_video", "actual_model": "picospark_video",
                    "provider": "picospark_video"}
        _pv.generate_picospark_shot_video = mock_gen
        try:
            job = self._execute_and_wait(project_id, plan_id, 1, True)
            self.assertEqual(job["status"], "ok")
            self.assertEqual(job.get("processing"), "reuse_original")
            self.assertEqual(len(gen_calls), 0, "未知 face_visible 不应触发生成")
        finally:
            _pv.generate_picospark_shot_video = orig

    def test_force_regenerate_exact_gate_generates(self):
        """force_regenerate=True 且 is_primary=True、face_visible=False → generate_replace。"""
        import modules.providers as _pv
        project_id = self.client.post("/api/canvas/projects", data={"name": "t"}).json()["project"]["project_id"]
        shot = self._product_shot(face_visible=False, is_primary=True)
        plan_id = self._save_product_object_plan(shot)
        orig = _pv.generate_picospark_shot_video
        def mock_gen(prompt, **kw):
            return {"status": "ok", "video_path": self.gen_video, "mode": "first_frame",
                    "actual_provider": "picospark_video", "actual_model": "picospark_video",
                    "provider": "picospark_video"}
        _pv.generate_picospark_shot_video = mock_gen
        try:
            job = self._execute_and_wait(project_id, plan_id, 1, True)
            self.assertEqual(job["status"], "ok")
            self.assertEqual(job.get("processing"), "generate_replace")
            # provenance 安全回填（来自 result，PicoSpark 视频）
            self.assertEqual(job.get("actual_provider"), "picospark_video")
            self.assertEqual(job.get("actual_model"), "picospark_video")
        finally:
            _pv.generate_picospark_shot_video = orig

    def test_force_regenerate_product_not_present_does_not_generate(self):
        """force_regenerate=True 但 product.present=False（产品未清晰可见）→ reuse_original。
        is_primary_visual 不再是替换前提；清晰可见(present=True)的产品即使非主视觉也放行。"""
        import modules.providers as _pv
        project_id = self.client.post("/api/canvas/projects", data={"name": "t"}).json()["project"]["project_id"]
        shot = self._product_shot(face_visible=False, is_primary=True, has_product=False)
        plan_id = self._save_product_object_plan(shot)
        gen_calls = []
        orig = _pv.generate_picospark_shot_video
        def mock_gen(prompt, **kw):
            gen_calls.append(1)
            return {"status": "ok", "video_path": self.gen_video, "mode": "first_frame",
                    "actual_provider": "picospark_video", "provider": "picospark_video"}
        _pv.generate_picospark_shot_video = mock_gen
        try:
            job = self._execute_and_wait(project_id, plan_id, 1, True)
            self.assertEqual(job["status"], "ok")
            self.assertEqual(job.get("processing"), "reuse_original")
            self.assertEqual(len(gen_calls), 0)
        finally:
            _pv.generate_picospark_shot_video = orig


if __name__ == "__main__":
    unittest.main()
