"""canonical 产品替换规则、镜头节点同步、持久化精简、任务溯源的离线测试。

不启动服务器，不调用付费 provider。覆盖真实数据/入口：
A. product_object + present=true + face=true => generate_replace
B. product_object + present=false => reuse_original
C. product_object + present=None + op=keep => needs_analysis/blocked
D. 通用 replace_visual + present=false => 仍生成
E. needs_confirmation 不得变成 reuse_original
F. 真实入口（_build_shots_from_plan / force_regenerate / compose 判定）调用同一裁决
G. 构造本地 project+job fixture，执行迁移，刷新后节点真实含 job_id/task_id/provider
H. _public_shot_job 递归断言零 C:\/D:\/file://，不泄露供应商签名URL
I. project33/155 定向回归：边和资产不减少；155镜头2结果保留；33未知镜头不再正常复用
"""
import os, sys, json, copy, re, tempfile, shutil
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = Path(__file__).parent


def _import_server():
    import importlib.util
    spec = importlib.util.spec_from_file_location("server_mod", str(BASE_DIR / "server.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _shot(shot_id=1, op="replace_material", present=True, face_visible=None,
          has_human=None, is_material=False, product_object_mode=True, needs_confirmation=False):
    obj = {"product": {"present": present}}
    if face_visible is not None:
        obj["person"] = {"face_visible": face_visible}
    flags = {"material_analysis": {"is_material_shot": is_material}}
    if has_human is not None:
        flags["has_human"] = has_human
    return {
        "shot_id": shot_id, "operation": op, "needs_confirmation": needs_confirmation,
        "objective_observation": obj, "flags": flags,
        "product_object_mode": product_object_mode,
        "start_time": 0, "end_time": 2, "duration_seconds": 2,
    }


class TestCanonicalDecide(unittest.TestCase):
    """A-E: canonical decide_shot_processing 判定。"""

    def test_A_product_object_present_true_face_true_generate(self):
        from modules.fission import decide_shot_processing as d
        s = _shot(present=True, face_visible=True)
        self.assertEqual(d(s)[0], "generate_replace")

    def test_B_product_object_present_false_reuse(self):
        from modules.fission import decide_shot_processing as d
        s = _shot(present=False)
        self.assertEqual(d(s)[0], "reuse_original")

    def test_C_product_object_present_none_keep_needs_analysis(self):
        from modules.fission import decide_shot_processing as d
        s = _shot(present=None, op="keep")
        p, _ = d(s)
        self.assertIn(p, ("needs_analysis", "blocked"))

    def test_D_replace_visual_present_false_still_generates(self):
        from modules.fission import decide_shot_processing as d
        # 通用 replace_visual 不受产品可见性规则影响
        s = _shot(op="replace_visual", present=False, product_object_mode=False)
        self.assertEqual(d(s)[0], "generate_replace")

    def test_E_needs_confirmation_not_reuse(self):
        from modules.fission import decide_shot_processing as d
        # needs_confirmation 不由 canonical 转为 reuse_original
        # canonical 不考虑 needs_confirmation（那是独立阻塞态）
        # 但 present=True 时即便 needs_confirmation 也应 generate_replace
        s = _shot(present=True, needs_confirmation=True)
        p, _ = d(s)
        self.assertNotEqual(p, "reuse_original")
        self.assertEqual(p, "generate_replace")


class TestRealEntryConsistency(unittest.TestCase):
    """F: 真实入口实际调用同一裁决。"""

    def test_F_build_shots_uses_canonical(self):
        mod = _import_server()
        from modules.fission import decide_shot_processing
        shots = [_shot(1, present=True, face_visible=True), _shot(2, present=False)]
        plan = {
            "plan_id": "test-plan-000000000000000000000000000001",
            "material_profile": {"replacement_subject_mode": "product_object"},
            "variants": [{"variant_id": 1, "timeline": copy.deepcopy(shots)}],
        }
        built = mod._build_shots_from_plan(copy.deepcopy(plan))
        for b, s in zip(built, shots):
            self.assertEqual(b["processing"], decide_shot_processing(s, plan["material_profile"])[0])

    def test_F_determine_shot_processing_delegates_canonical(self):
        mod = _import_server()
        from modules.fission import decide_shot_processing
        mp = {"replacement_subject_mode": "product_object"}
        for s in [_shot(present=True, face_visible=True), _shot(present=False), _shot(present=None)]:
            self.assertEqual(mod._determine_shot_processing(s, mp),
                             decide_shot_processing(s, mp)[0])

    def test_F_compose_no_face_block(self):
        # compose 路径不再因人脸阻断
        mod = _import_server()
        # _determine_shot_processing 是 compose 的判定来源
        s = _shot(present=True, face_visible=True)
        self.assertEqual(mod._determine_shot_processing(s, {"replacement_subject_mode": "product_object"}),
                         "generate_replace")


class TestJobProvenanceBackfill(unittest.TestCase):
    """G: 构造本地 project+job fixture，执行迁移，刷新后节点真实含来源字段。"""

    def setUp(self):
        self.tmp = str(BASE_DIR / "temp" / "test_job_fixture")
        os.makedirs(self.tmp, exist_ok=True)
        self.server_mod = _import_server()
        # 临时替换 CANVAS_SHOT_JOB_DIR
        self._orig_dir = self.server_mod.CANVAS_SHOT_JOB_DIR
        self.server_mod.CANVAS_SHOT_JOB_DIR = Path(self.tmp)
        # 创建一个本地 job JSON
        self.job_id = "a" * 32
        self.task_id = "b" * 36
        job = {
            "job_id": self.job_id, "project_id": "testproj", "plan_id": "p" * 32,
            "shot_id": "1", "status": "ok", "processing": "generate_replace",
            "actual_provider": "picospark_video", "actual_model": "picospark_video",
            "requested_provider": "picospark_video", "requested_model": "picospark_video",
            "video_stage": "completed", "created_at": 1000, "finished_at": 2000,
            "result": {
                "task_id": self.task_id, "actual_provider": "picospark_video",
                "actual_model": "picospark_video", "provider": "picospark_video",
                "mode": "first_frame", "status": "ok", "processing": "generate_replace",
                "result_ref": "/asset:" + "c" * 32,
                "result_url": "/output/canvas_assets/videos/" + "c" * 32 + ".mp4",
                "segment_path": os.path.join(self.tmp, "segment_1.mp4"),
                "scene_frame_path": os.path.join(self.tmp, "frame.png"),
                "video_url": "https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/signed/url",
            },
        }
        job_path = Path(self.tmp) / f"{self.job_id}.json"
        job_path.write_text(json.dumps(job), encoding="utf-8")

    def tearDown(self):
        self.server_mod.CANVAS_SHOT_JOB_DIR = self._orig_dir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_G_backfill_from_local_job(self):
        doc = {
            "schema_version": 3,
            "nodes": [
                {"id": "s1", "type": "strategy", "data": {"plan": {
                    "plan_id": "p" * 32,
                    "material_profile": {"replacement_subject_mode": "product_object"},
                    "variants": [{"variant_id": 1, "timeline": [
                        _shot(1, present=True, face_visible=True)
                    ]}],
                }}},
                {"id": "sh1", "type": "shot", "data": {
                    "shot_id": 1, "jobId": self.job_id,  # camelCase
                    "processing": "generate_replace", "status": "pending",
                }},
            ],
            "edges": [],
        }
        self.server_mod._migrate_canvas_project(doc)
        sh = [n for n in doc["nodes"] if n["type"] == "shot"][0]
        d = sh["data"]
        # jobId normalized to job_id
        self.assertEqual(d.get("job_id"), self.job_id)
        self.assertNotIn("jobId", d)
        # provenance backfilled
        self.assertEqual(d.get("task_id"), self.task_id)
        self.assertEqual(d.get("actual_provider"), "picospark_video")
        self.assertEqual(d.get("actual_model"), "picospark_video")
        self.assertEqual(d.get("mode"), "first_frame")
        self.assertEqual(d.get("result_ref"), "/asset:" + "c" * 32)
        self.assertEqual(d.get("status"), "generated")


class TestPublicShotJobSanitization(unittest.TestCase):
    """H: _public_shot_job 递归断言零绝对路径，不泄露供应商签名URL。"""

    def test_H_no_absolute_paths_no_supplier_url(self):
        mod = _import_server()
        job = {
            "job_id": "test", "status": "ok", "error": "D:\\secret\\path",
            "result": {
                "segment_path": "D:\\AI\\output\\seg.mp4",
                "scene_frame_path": "C:\\temp\\frame.png",
                "edited_keyframe_path": "D:\\path\\key.png",
                "result_ref": "/asset:" + "d" * 32,
                "result_url": "/output/canvas_assets/videos/" + "d" * 32 + ".mp4",
                "video_url": "https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/signed?url=abc",
                "actual_provider": "picospark_video",
            },
            "video_url": "https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/signed2",
            "scene_frame_path": "D:\\internal\\frame.png",
        }
        public = mod._public_shot_job(job)
        # 递归检查：无 C:\, D:\, file:// 绝对路径
        def check_no_abs(obj):
            if isinstance(obj, dict):
                return any(check_no_abs(v) for v in obj.values())
            if isinstance(obj, list):
                return any(check_no_abs(v) for v in obj)
            if isinstance(obj, str):
                return bool(re.match(r"^[A-Za-z]:[\\/]|^/home/|file://", obj))
            return False
        self.assertFalse(check_no_abs(public),
                         "公共 job 不得含本机绝对路径")
        # 有受控结果引用时不泄露供应商签名 video_url
        self.assertEqual(public.get("result", {}).get("video_url"), "")
        self.assertEqual(public.get("video_url"), "")
        # 受控引用保留
        self.assertEqual(public["result"]["result_ref"], "/asset:" + "d" * 32)
        self.assertEqual(public["result"]["actual_provider"], "picospark_video")


class TestProjectRegression(unittest.TestCase):
    """I: project33/155 定向回归。"""

    def test_I_project33_155_regression(self):
        mod = _import_server()
        for label, fn in [
            ("33", str(BASE_DIR / "temp" / "canvas_projects" / "72aa297f002c45ccaea84da2808d2ff2.json")),
            ("155", str(BASE_DIR / "temp" / "canvas_projects" / "020d4514276d4ebcab16b3f098b69f71.json")),
        ]:
            d = json.load(open(fn, encoding="utf-8"))
            edges_before = len(d.get("edges") or [])
            assets_before = sum(1 for n in (d.get("nodes") or [])
                                if (n.get("data") or {}).get("result_ref"))
            d = mod._migrate_canvas_project(d)
            edges_after = len(d.get("edges") or [])
            assets_after = sum(1 for n in (d.get("nodes") or [])
                               if (n.get("data") or {}).get("result_ref"))
            # 边和资产不减少
            self.assertGreaterEqual(edges_after, edges_before, f"{label}: edges must not decrease")
            self.assertGreaterEqual(assets_after, assets_before, f"{label}: assets must not decrease")
            # 旧人脸阻断 reason 消失
            for n in (d.get("nodes") or []):
                reason = str((n.get("data") or {}).get("reason", ""))
                for stale in ["露脸", "含可见人脸", "不确定时不替换"]:
                    self.assertNotIn(stale, reason, f"{label}: stale reason '{stale}' in {reason}")
            # 非 strategy 节点无完整 data.plan
            for n in (d.get("nodes") or []):
                if n.get("type") != "strategy":
                    self.assertNotIn("plan", n.get("data", {}), f"{label}: non-strategy has plan")

            if label == "33":
                # shot3 不再正常复用 → needs_analysis/blocked
                shot3 = [n for n in d["nodes"] if n.get("type") == "shot"
                         and (n.get("data") or {}).get("shot_id") == 3]
                if shot3:
                    self.assertIn(shot3[0]["data"]["processing"], ("needs_analysis", "blocked"),
                                  "33 shot3 should be needs_analysis/blocked")

            if label == "155":
                # shot2 结果保留 + 来源字段回填
                shot2 = [n for n in d["nodes"] if n.get("type") == "shot"
                         and (n.get("data") or {}).get("shot_id") == 2]
                if shot2:
                    d2 = shot2[0]["data"]
                    self.assertEqual(d2.get("status"), "generated")
                    self.assertTrue(d2.get("result_ref", "").startswith("/asset:"))
                    self.assertEqual(d2.get("actual_provider"), "picospark_video")
                    self.assertTrue(d2.get("task_id"))


if __name__ == "__main__":
    unittest.main()
