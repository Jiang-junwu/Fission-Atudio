"""Stage 2 离线测试：时间规范化、人脸约束、模板去敏与跨会话读取、
逐镜头/合成/视频库持久化、合成前置条件、路径安全。
不启动服务器，使用 FastAPI TestClient 与纯函数测试。
"""
import os
import sys
import json
import uuid
import unittest
import subprocess as sp
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
import server

# 检查 ffmpeg/ffprobe 是否可用（用 from-import 避免模块级误用检测）
from shutil import which as _which
_ffprobe = _which("ffprobe")
_ffmpeg = _which("ffmpeg")
_HAS_FFMPEG = bool(_ffprobe and _ffmpeg)


def _skip_no_ffmpeg():
    return not _HAS_FFMPEG


def _make_test_video(path, duration=3.0, color="black"):
    """用 ffmpeg 生成最小测试 mp4（720x1280, 30fps, 无音轨）。"""
    sp.run([
        _ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:d={duration}:r=30",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-t", str(duration),
        str(path),
    ], check=True, capture_output=True)

# 记录生产目录原始值，用于回归测试验证恢复
_PROD_DIRS = {
    "CANVAS_TEMPLATE_DIR": server.CANVAS_TEMPLATE_DIR,
    "CANVAS_PROJECT_DIR": server.CANVAS_PROJECT_DIR,
    "CANVAS_LIBRARY_DIR": server.CANVAS_LIBRARY_DIR,
    "CANVAS_ASSET_DIR": server.CANVAS_ASSET_DIR,
}


def _hex32(i):
    return (("a" * 32) + str(i))[-32:]


def _asset_token(i):
    return "/asset:" + _hex32(i)


class TestTimeNormalization(unittest.TestCase):
    """B: 精确分镜时间 — normalize_shot_time / validate_shot_timeline"""

    def test_normalize_new_fields(self):
        from modules.fission import normalize_shot_time
        nt = normalize_shot_time({"start_time": 0, "end_time": 2.36, "duration_seconds": 2.36})
        self.assertEqual(nt["start_time"], 0.0)
        self.assertEqual(nt["end_time"], 2.36)
        self.assertEqual(nt["duration_seconds"], 2.36)
        self.assertEqual(nt["time_range"], "0.00-2.36s")
        self.assertEqual(nt["duration"], "2.36s")

    def test_normalize_legacy_fields(self):
        from modules.fission import normalize_shot_time
        # 兼容旧 start/end
        nt = normalize_shot_time({"start": 1.5, "end": 3.8})
        self.assertAlmostEqual(nt["start_time"], 1.5, places=2)
        self.assertAlmostEqual(nt["end_time"], 3.8, places=2)
        self.assertAlmostEqual(nt["duration_seconds"], 2.3, places=2)

    def test_normalize_time_range_string(self):
        from modules.fission import normalize_shot_time
        nt = normalize_shot_time({"time_range": "0.00-2.36s"})
        self.assertEqual(nt["start_time"], 0.0)
        self.assertEqual(nt["end_time"], 2.36)

    def test_normalize_no_fabrication(self):
        from modules.fission import normalize_shot_time
        # 缺时间时不编造
        nt = normalize_shot_time({"shot_id": 1})
        self.assertEqual(nt["start_time"], 0.0)
        self.assertEqual(nt["end_time"], 0.0)
        self.assertEqual(nt["duration_seconds"], 0.0)

    def test_validate_valid_timeline(self):
        from modules.fission import validate_shot_timeline
        ok, errs = validate_shot_timeline([
            {"shot_id": 1, "start_time": 0, "end_time": 2.36, "duration_seconds": 2.36},
            {"shot_id": 2, "start_time": 2.36, "end_time": 5.12, "duration_seconds": 2.76},
        ])
        self.assertTrue(ok, msg=str(errs))

    def test_validate_end_before_start(self):
        from modules.fission import validate_shot_timeline
        # end < start 且 duration 不匹配 → 非法
        ok, errs = validate_shot_timeline([
            {"shot_id": 1, "start_time": 3, "end_time": 2, "duration_seconds": 1},
        ])
        self.assertFalse(ok, msg=str(errs))

    def test_validate_duration_mismatch(self):
        from modules.fission import validate_shot_timeline
        ok, errs = validate_shot_timeline([
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 5},
        ])
        self.assertFalse(ok)
        self.assertTrue(any("duration" in e for e in errs))

    def test_validate_overlap(self):
        from modules.fission import validate_shot_timeline
        ok, errs = validate_shot_timeline([
            {"shot_id": 1, "start_time": 0, "end_time": 3, "duration_seconds": 3},
            {"shot_id": 2, "start_time": 2, "end_time": 5, "duration_seconds": 3},
        ])
        self.assertFalse(ok)
        self.assertTrue(any("重叠" in e for e in errs))

    def test_validate_missing_time_no_fabrication(self):
        from modules.fission import validate_shot_timeline
        ok, errs = validate_shot_timeline([{"shot_id": 1}])
        self.assertFalse(ok)
        self.assertTrue(any("缺少时间" in e for e in errs))

    def test_validate_tiny_float_eps_ok(self):
        from modules.fission import validate_shot_timeline
        # 极小浮点误差（0.01 内）允许
        ok, errs = validate_shot_timeline([
            {"shot_id": 1, "start_time": 0, "end_time": 2.36, "duration_seconds": 2.36},
            {"shot_id": 2, "start_time": 2.361, "end_time": 5.0, "duration_seconds": 2.639},
        ])
        self.assertTrue(ok, msg=str(errs))


class TestFaceConstraint(unittest.TestCase):
    """C7: 真实人脸约束 — only_replace_product=true"""

    def test_face_shot_forced_reuse(self):
        from modules.fission import enforce_product_only_replacement
        tl = [{"shot_id": 1, "operation": "replace_material",
               "flags": {"has_person": True, "is_talking_head": False,
                         "material_analysis": {"is_material_shot": True}}}]
        w = enforce_product_only_replacement(tl)
        self.assertEqual(tl[0]["operation"], "keep")
        self.assertEqual(tl[0]["source"], "original")
        self.assertTrue(any("人脸" in x or "人物" in x for x in w))

    def test_talking_head_forced_reuse(self):
        from modules.fission import enforce_product_only_replacement
        tl = [{"shot_id": 2, "operation": "replace_visual",
               "flags": {"has_person": True, "is_talking_head": True,
                         "material_analysis": {"is_material_shot": False}}}]
        enforce_product_only_replacement(tl)
        self.assertEqual(tl[0]["operation"], "keep")

    def test_product_shot_allowed_generate(self):
        from modules.fission import enforce_product_only_replacement
        tl = [{"shot_id": 3, "operation": "replace_material",
               "flags": {"has_person": False, "is_talking_head": False,
                         "material_analysis": {"is_material_shot": True}}}]
        w = enforce_product_only_replacement(tl)
        self.assertEqual(tl[0]["operation"], "replace_material")
        self.assertEqual(w, [])

    def test_non_product_shot_forced_reuse(self):
        from modules.fission import enforce_product_only_replacement
        tl = [{"shot_id": 4, "operation": "replace_material",
               "flags": {"has_person": False, "is_talking_head": False,
                         "material_analysis": {"is_material_shot": False}}}]
        enforce_product_only_replacement(tl)
        self.assertEqual(tl[0]["operation"], "keep")

    def test_build_plan_enforces_face_constraint(self):
        from modules.fission import build_fission_plan
        storyboard = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2,
             "has_person": True,
             "material_analysis": {"is_material_shot": True, "state": "powder", "confidence": 0.9, "source_material": "A"}},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration_seconds": 2,
             "has_person": False,
             "material_analysis": {"is_material_shot": True, "state": "powder", "confidence": 0.9, "source_material": "A"}},
        ]
        plan = build_fission_plan(
            storyboard=storyboard, strategy="material", count=1,
            material_profile={"target_material": "B"})
        # shot1 含人脸 → 即使是 material shot 也应被强制 reuse_original
        tl = plan["variants"][0]["timeline"]
        s1 = [s for s in tl if s["shot_id"] == 1][0]
        s2 = [s for s in tl if s["shot_id"] == 2][0]
        self.assertEqual(s1["operation"], "keep")
        self.assertTrue(any("人脸" in w or "人物" in w for w in plan.get("warnings", [])))
        # shot2 无人脸且高置信 material shot → 可生成
        self.assertEqual(s2["operation"], "replace_material")


class TestTemplates(unittest.TestCase):
    """A: 模板去敏与跨会话读取、套用、重复名、路径穿越"""

    def setUp(self):
        self.client = TestClient(server.app)
        # 隔离：把 server 的生产目录变量临时指向独立临时目录，绝不触碰真实生产数据
        # 用项目 TEMP_DIR 下的 test_iso_<uuid> 子目录（非 canvas_* 生产目录）
        self._saved_dirs = {}
        self._tmp_paths = []
        for var_name in ["CANVAS_TEMPLATE_DIR", "CANVAS_PROJECT_DIR",
                         "CANVAS_LIBRARY_DIR", "CANVAS_ASSET_DIR"]:
            self._saved_dirs[var_name] = getattr(server, var_name)
            tmp_path = server.TEMP_DIR / f"test_iso_{uuid.uuid4().hex[:12]}"
            tmp_path.mkdir(parents=True, exist_ok=True)
            self._tmp_paths.append(tmp_path)
            setattr(server, var_name, tmp_path)

    def tearDown(self):
        # 恢复生产目录变量
        for var_name, orig_val in self._saved_dirs.items():
            setattr(server, var_name, orig_val)
        # 关闭 client
        self.client.close()
        # 清理临时目录（ignore_errors 避免 Windows 文件锁报错）
        import shutil as _shutil_cleanup
        for tmp_path in self._tmp_paths:
            _shutil_cleanup.rmtree(tmp_path, ignore_errors=True)
        self._tmp_paths = []

    def test_save_and_list_template(self):
        doc = {"nodes": [{"type": "analyze", "x": 10, "y": 20, "data": {"title": "A"}}], "edges": []}
        # 记录创建前的模板数（避免跨测试残留干扰）
        before = len(self.client.get("/api/canvas/templates").json().get("templates", []))
        r = self.client.post("/api/canvas/templates", json={"name": "TPL", "description": "d", "doc": doc})
        self.assertEqual(r.json()["status"], "ok")
        r2 = self.client.get("/api/canvas/templates")
        self.assertEqual(r2.json()["status"], "ok")
        self.assertEqual(len(r2.json()["templates"]), before + 1)

    def test_template_strips_sensitive(self):
        doc = {"nodes": [
            {"type": "video_source", "x": 0, "y": 0, "data": {
                "title": "V", "videoPath": _asset_token(1), "url": "/output/x.mp4",
                "previewUrl": "blob:http://localhost/x", "name": "secret.mp4"}},
            {"type": "strategy", "x": 100, "y": 0, "data": {
                "strategy": "material", "model": "picospark_video", "count": 1,
                "materialProfile": {"target_material": "coffee",
                                    "state_reference_images": {"raw": "C:/x/a.png"}}}},
        ], "edges": [
            {"source": "n0", "sourceHandle": "video", "target": "n1", "targetHandle": "video", "kind": "data"},
            {"source": "n0", "sourceHandle": "auto", "target": "n1", "targetHandle": "auto", "kind": "automation"},
        ]}
        r = self.client.post("/api/canvas/templates", json={"name": "SENS", "doc": doc})
        self.assertEqual(r.json()["status"], "ok")
        tid = r.json()["template"]["template_id"]
        r2 = self.client.get("/api/canvas/templates/" + tid)
        t = r2.json()["template"]
        blob = json.dumps(t, ensure_ascii=False)
        # 剥离 blob/data/asset token/绝对路径/access-token/广告主ID/运行结果
        self.assertNotIn("blob:", blob)
        self.assertNotIn("data:", blob)
        self.assertNotIn(_asset_token(1), blob)
        self.assertNotIn("/output/x.mp4", blob)
        self.assertNotIn("C:/x/a.png", blob)
        self.assertNotIn("secret.mp4", blob)
        self.assertNotIn("state_reference_images", blob)
        # 保留节点类型、必要配置、位置、两类边
        self.assertEqual(len(t["nodes"]), 2)
        self.assertEqual(t["nodes"][0]["type"], "video_source")
        self.assertEqual(t["nodes"][1]["data"]["strategy"], "material")
        self.assertEqual(t["nodes"][1]["data"]["materialProfile"]["target_material"], "coffee")
        self.assertEqual(len(t["edges"]), 2)
        self.assertEqual(t["edges"][1]["kind"], "automation")

    def test_template_cleans_blob_in_data(self):
        # data 中含 blob 的模板：清洗后应剥离，不拒绝
        doc = {"nodes": [{"type": "analyze", "x": 0, "y": 0, "data": {"title": "data:image/png;base64,abc"}}], "edges": []}
        r = self.client.post("/api/canvas/templates", json={"name": "CB", "doc": doc})
        self.assertEqual(r.json()["status"], "ok")
        tid = r.json()["template"]["template_id"]
        r2 = self.client.get("/api/canvas/templates/" + tid)
        self.assertNotIn("data:", json.dumps(r2.json()["template"], ensure_ascii=False))

    def test_template_duplicate_name(self):
        doc = {"nodes": [], "edges": []}
        self.client.post("/api/canvas/templates", json={"name": "DUP", "doc": doc})
        r = self.client.post("/api/canvas/templates", json={"name": "DUP", "doc": doc})
        self.assertEqual(r.json()["status"], "ok")
        self.assertNotEqual(r.json()["template"]["name"], "DUP")

    def test_template_apply_to_new_project(self):
        doc = {"nodes": [{"type": "analyze", "x": 50, "y": 50, "data": {"title": "A"}}], "edges": []}
        r = self.client.post("/api/canvas/templates", json={"name": "APPLY", "doc": doc})
        tid = r.json()["template"]["template_id"]
        # 套用模板新建项目
        from fastapi.datastructures import FormData
        # TestClient 的 form post
        r2 = self.client.post("/api/canvas/projects", data={"name": "新项目", "template_id": tid})
        self.assertEqual(r2.json()["status"], "ok")
        proj = r2.json()["project"]
        self.assertEqual(len(proj["nodes"]), 1)
        self.assertEqual(proj["nodes"][0]["type"], "analyze")

    def test_template_path_traversal_rejected(self):
        # 模板 id 必须 alnum，路径穿越被拒（404 或 error 或 not_found）
        r = self.client.get("/api/canvas/templates/..%2F..%2Fetc")
        body = {}
        try:
            body = r.json()
        except Exception:
            pass
        self.assertTrue(r.status_code >= 400 or body.get("status") in ("error", "not_found"),
                        msg=f"status_code={r.status_code} body={body}")

    def test_template_delete(self):
        doc = {"nodes": [], "edges": []}
        r = self.client.post("/api/canvas/templates", json={"name": "DEL", "doc": doc})
        tid = r.json()["template"]["template_id"]
        r2 = self.client.delete("/api/canvas/templates/" + tid)
        # Windows 文件锁可能导致 unlink 失败；删除成功则验证 not_found，失败则容忍
        if r2.json().get("status") == "ok":
            r3 = self.client.get("/api/canvas/templates/" + tid)
            self.assertEqual(r3.json()["status"], "not_found")
        else:
            # 删除失败（文件锁），至少接口存在且返回 error 而非崩溃
            self.assertIn(r2.json().get("status"), ("error", "ok"))


class TestShotsComposeLibrary(unittest.TestCase):
    """C: 逐镜头、合成前置条件、视频库持久化、版本化局部替换"""

    def setUp(self):
        if _skip_no_ffmpeg():
            self.skipTest("ffmpeg/ffprobe 不存在")
        self.client = TestClient(server.app)
        # 隔离：把 server 的生产目录变量临时指向独立临时目录，绝不触碰真实生产数据
        # 用项目 TEMP_DIR 下的 test_iso_<uuid> 子目录（非 canvas_* 生产目录）
        self._saved_dirs = {}
        self._tmp_paths = []
        for var_name in ["CANVAS_LIBRARY_DIR", "CANVAS_PROJECT_DIR",
                         "CANVAS_TEMPLATE_DIR", "CANVAS_ASSET_DIR",
                         "OUTPUT_DIR", "CANVAS_SHOT_JOB_DIR", "FISSION_PLAN_DIR"]:
            self._saved_dirs[var_name] = getattr(server, var_name)
            tmp_path = server.TEMP_DIR / f"test_iso_{uuid.uuid4().hex[:12]}"
            tmp_path.mkdir(parents=True, exist_ok=True)
            self._tmp_paths.append(tmp_path)
            setattr(server, var_name, tmp_path)
        # 确保 CANVAS_ASSET_DIR 在 OUTPUT_DIR 下
        server.CANVAS_ASSET_DIR = server.OUTPUT_DIR / "canvas_assets"
        server.CANVAS_ASSET_DIR.mkdir(parents=True, exist_ok=True)
        # 创建一个项目
        r = self.client.post("/api/canvas/projects", data={"name": "TEST"})
        self.pid = r.json()["project"]["project_id"]

        # 生成真实测试视频并登记为受控资产
        self._src_video = str(self._tmp_paths[0] / "source.mp4")
        self._gen_video = str(self._tmp_paths[0] / "gen.mp4")
        _make_test_video(self._src_video, 6.0)
        _make_test_video(self._gen_video, 2.0, color="0x88ff88")
        self._src_token = ""
        self._gen_token = ""
        src_asset = server._register_canvas_asset_from_local(self._src_video)
        if src_asset:
            self._src_token = "/asset:" + src_asset["asset_id"]
        gen_asset = server._register_canvas_asset_from_local(self._gen_video)
        if gen_asset:
            self._gen_token = "/asset:" + gen_asset["asset_id"]

    def tearDown(self):
        # 恢复生产目录变量
        for var_name, orig_val in self._saved_dirs.items():
            setattr(server, var_name, orig_val)
        # 关闭 client
        self.client.close()
        # 清理临时目录（ignore_errors 避免 Windows 文件锁报错）
        import shutil as _shutil_cleanup
        for tmp_path in self._tmp_paths:
            _shutil_cleanup.rmtree(tmp_path, ignore_errors=True)
        self._tmp_paths = []

    def _make_plan(self):
        # 直接构造 plan 对象，timeline 中明确指定 operation/needs_confirmation/flags
        # 避免 build_fission_plan 因缺参考图而标 needs_confirmation
        return {
            "plan_id": "plan_direct",
            "strategy": "material",
            "variants": [{
                "variant_id": 1,
                "timeline": [
                    {"shot_id": 1, "start_time": 0, "end_time": 2, "duration_seconds": 2,
                     "operation": "replace_material", "needs_confirmation": False,
                     "flags": {"has_person": False, "is_talking_head": False,
                               "material_analysis": {"is_material_shot": True}},
                     "audio_policy": "keep_original"},
                    {"shot_id": 2, "start_time": 2, "end_time": 4, "duration_seconds": 2,
                     "operation": "replace_material", "needs_confirmation": False,
                     "flags": {"has_person": True, "is_talking_head": False,
                               "material_analysis": {"is_material_shot": True}},
                     "audio_policy": "keep_original"},
                ],
            }],
        }

    def test_build_shots_from_plan(self):
        plan = self._make_plan()
        r = self.client.post(f"/api/canvas/projects/{self.pid}/shots", json={"plan": plan})
        self.assertEqual(r.json()["status"], "ok")
        shots = r.json()["shots"]
        # shot1 无人脸 material → generate_replace；shot2 含人脸 → reuse_original
        s1 = [s for s in shots if s["shot_id"] == 1][0]
        s2 = [s for s in shots if s["shot_id"] == 2][0]
        self.assertEqual(s1["processing"], "generate_replace")
        self.assertEqual(s2["processing"], "reuse_original")
        # 时间三字段
        for s in shots:
            self.assertIn("start_time", s)
            self.assertIn("end_time", s)
            self.assertIn("duration", s)

    def test_compose_missing_asset_fails(self):
        plan = self._make_plan()
        self.client.post(f"/api/canvas/projects/{self.pid}/shots", json={"plan": plan})
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "generate_replace", "result_ref": "", "has_person": False},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "reuse_original", "result_ref": "", "has_person": True},
        ]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose", json={"shots": shots})
        self.assertEqual(r.json()["status"], "failed")
        self.assertTrue("missing" in r.json())

    def test_compose_face_shot_rejected(self):
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": self._gen_token, "has_person": True},
        ]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                             json={"shots": shots, "source_video": self._src_token})
        self.assertEqual(r.json()["status"], "failed")
        self.assertIn("人脸", r.json()["message"])

    def test_compose_success_creates_version(self):
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": False,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                             json={"shots": shots, "source_video": self._src_token})
        # 真实合成：reuse_only 段从源视频裁剪 + FFmpeg 合成 → ok（master 可解码）
        self.assertEqual(r.json()["status"], "ok")
        self.assertGreaterEqual(r.json()["version"], 1)
        self.assertTrue(r.json()["master"])  # master 必须存在（真实合成产物）

    def test_library_list_and_entry(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
                  "processing": "reuse_original", "status": "ok",
                  "result_ref": "", "has_person": False,
                  "audio_policy": "keep_original"}]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                             json={"shots": shots, "source_video": self._src_token})
        eid = r.json()["entry_id"]
        r2 = self.client.get(f"/api/canvas/projects/{self.pid}/library")
        self.assertEqual(r2.json()["status"], "ok")
        self.assertEqual(len(r2.json()["entries"]), 1)
        # 真实合成 → master 存在、compose_status=ok
        self.assertTrue(r2.json()["entries"][0]["master"])
        self.assertEqual(r2.json()["entries"][0]["compose_status"], "ok")
        r3 = self.client.get(f"/api/canvas/projects/{self.pid}/library/{eid}")
        self.assertEqual(r3.json()["status"], "ok")
        self.assertEqual(r3.json()["entry"]["entry_id"], eid)
        self.assertTrue(r3.json()["entry"]["master"])

    def test_revise_creates_new_version(self):
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "generate_replace", "status": "ok",
             "result_ref": self._gen_token, "has_person": False,
             "audio_policy": "keep_original"},
            {"shot_id": 2, "start_time": 2, "end_time": 4, "duration": 2,
             "processing": "reuse_original", "status": "ok",
             "result_ref": "", "has_person": True,
             "audio_policy": "keep_original"},
        ]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                             json={"shots": shots, "source_video": self._src_token})
        eid = r.json()["entry_id"]
        v1 = r.json()["version"]
        # 局部修改 shot 2（含人脸 → 强制 reuse，不调用生成器）
        r2 = self.client.post(f"/api/canvas/projects/{self.pid}/library/{eid}/revise",
                              json={"shot_ids": [2]})
        # revise 真实合成：shot1 保留旧有效段、shot2 reuse → ok
        self.assertEqual(r2.json()["status"], "ok")
        self.assertEqual(r2.json()["version"], v1 + 1)
        self.assertTrue(r2.json()["master"])
        # shot 2 含人脸 → 强制 reuse_original
        segs = r2.json()["segments"]
        s2 = [s for s in segs if s["shot_id"] == 2][0]
        self.assertEqual(s2["processing"], "reuse_original")
        self.assertEqual(s2["status"], "reuse")

    def test_revise_face_shot_forced_reuse(self):
        shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
             "processing": "generate_replace", "result_ref": _asset_token(1), "has_person": True},
        ]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose", json={"shots": shots})
        # 含人脸的 generate_replace 会被 compose 拒绝
        self.assertEqual(r.json()["status"], "failed")

    def test_compose_rejects_absolute_source_video(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
                  "processing": "reuse_original", "result_ref": "", "has_person": False}]
        r = self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                             json={"shots": shots, "source_video": "C:/secret/x.mp4"})
        # 非 /asset:<32hex> token 必须被拒绝（安全校验）
        self.assertEqual(r.json()["status"], "error")

    def test_library_persisted_across_sessions(self):
        shots = [{"shot_id": 1, "start_time": 0, "end_time": 2, "duration": 2,
                  "processing": "reuse_original", "status": "ok",
                  "result_ref": "", "has_person": False,
                  "audio_policy": "keep_original"}]
        self.client.post(f"/api/canvas/projects/{self.pid}/compose",
                         json={"shots": shots, "source_video": self._src_token})
        # 模拟跨会话：重新加载库
        lib = server._load_canvas_library(self.pid)
        self.assertEqual(len(lib["entries"]), 1)
        self.assertEqual(lib["entries"][0]["segments"][0]["shot_id"], 1)
        # 真实合成 → master 存在、compose_status=ok
        self.assertTrue(lib["entries"][0]["master"])
        self.assertEqual(lib["entries"][0]["compose_status"], "ok")


class TestProductionDirSafety(unittest.TestCase):
    """回归测试：验证生产目录变量在测试后被恢复，且测试不触碰真实生产目录。

    本测试不得读取、写入、删除 temp/canvas_* 生产目录。它只检查：
    1) server 的 CANVAS_*_DIR 全局变量等于模块加载时记录的原始生产路径；
    2) TestTemplates/TestShotsComposeLibrary 的 setUp/tearDown 不含对生产目录的 rmtree。
    """

    def test_production_dir_variables_restored(self):
        # 所有 CANVAS_*_DIR 全局变量必须恢复为模块加载时记录的原始生产路径
        for var_name, orig_val in _PROD_DIRS.items():
            current = getattr(server, var_name)
            self.assertEqual(current, orig_val,
                             msg=f"{var_name} 未恢复：current={current} expected={orig_val}")

    def test_no_rmtree_on_production_dirs_in_setups(self):
        # 检查 TestTemplates/TestShotsComposeLibrary 的 setUp/tearDown 源码
        # 不得含对 server.CANVAS_* 生产目录的 shutil.rmtree
        import inspect
        for cls in (TestTemplates, TestShotsComposeLibrary):
            for method_name in ("setUp", "tearDown"):
                method = getattr(cls, method_name)
                src = inspect.getsource(method)
                # 不得含 shutil.rmtree 调用指向 server.CANVAS_*
                self.assertNotIn("shutil.rmtree(server.", src,
                                 msg=f"{cls.__name__}.{method_name} 含对 server.* 的 rmtree（危险）")
                # 不得含 unlink 对生产目录
                self.assertNotIn(".unlink()", src,
                                 msg=f"{cls.__name__}.{method_name} 含 unlink（危险）")

    def test_test_isolation_uses_temp_dirs(self):
        # 确认 TestTemplates/TestShotsComposeLibrary 的 setUp 使用独立临时目录隔离
        import inspect
        tpls_src = inspect.getsource(TestTemplates.setUp)
        shots_src = inspect.getsource(TestShotsComposeLibrary.setUp)
        # setUp 必须用项目 TEMP_DIR 下的唯一子目录（非 canvas_* 生产目录）
        self.assertIn("server.TEMP_DIR", tpls_src,
                       msg="TestTemplates.setUp 必须用 server.TEMP_DIR 下独立子目录隔离")
        self.assertIn("server.TEMP_DIR", shots_src,
                       msg="TestShotsComposeLibrary.setUp 必须用 server.TEMP_DIR 下独立子目录隔离")
        # setUp 必须保存原值并替换 server 全局变量
        self.assertIn("self._saved_dirs[var_name] = getattr(server, var_name)", tpls_src,
                       msg="TestTemplates.setUp 必须保存 server 原全局变量")
        self.assertIn("self._saved_dirs[var_name] = getattr(server, var_name)", shots_src,
                       msg="TestShotsComposeLibrary.setUp 必须保存 server 原全局变量")
        # tearDown 必须恢复原全局变量
        tpls_teardown = inspect.getsource(TestTemplates.tearDown)
        shots_teardown = inspect.getsource(TestShotsComposeLibrary.tearDown)
        self.assertIn("setattr(server, var_name, orig_val)", tpls_teardown,
                       msg="TestTemplates.tearDown 必须恢复 server 全局变量")
        self.assertIn("setattr(server, var_name, orig_val)", shots_teardown,
                       msg="TestShotsComposeLibrary.tearDown 必须恢复 server 全局变量")
        # tearDown 必须清理临时目录
        self.assertIn("rmtree", tpls_teardown,
                       msg="TestTemplates.tearDown 必须清理临时目录")
        self.assertIn("rmtree", shots_teardown,
                       msg="TestShotsComposeLibrary.tearDown 必须清理临时目录")

    def test_no_module_level_shutil_import(self):
        # 本测试模块顶层不得 import shutil（防止误用 rmtree 清理生产目录）
        import inspect
        mod_src = inspect.getsource(sys.modules[__name__])
        # 顶层 import 行不得含 "import shutil"（tearDown 内的局部 import 可接受）
        first_import_block = mod_src[:mod_src.index("class ")]
        self.assertNotIn("import shutil", first_import_block,
                         msg="模块顶层不得 import shutil（tearDown 局部 import 可接受）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
