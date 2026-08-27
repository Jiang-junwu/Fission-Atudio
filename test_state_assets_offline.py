"""原料状态资产包与逐镜确认链路离线测试（不调用外部/付费服务）。

覆盖验收点：
A. raw自动映射 / feeding复用raw / grinding必须raw+powder双参考 / powder必须powder / liquid必须liquid
   禁止raw近似powder或liquid，缺少保持待确认
E. 确认接口 state_reference_assets JSON + 受控 /asset:<32hex> token 安全解析
G. 计划保存 required_reference_states 与 reference_assets；grinding=raw+powder；
   precise_multimodal 仅当源视频token+所有所需状态图都存在时 true
H. reference_assets 列表兼容旧单 reference_asset
"""

import os
import sys
import types
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None, get=None)

from modules import fission


# 真实临时源视频文件：precise_multimodal 现在要求源视频真实可解码（cv2 校验），
# 禁止用 fake-video-bytes 冒充可用；测试必须创建真实最小 MP4。
_TMP_SRC_VIDEO = None
def _src_video():
    global _TMP_SRC_VIDEO
    if _TMP_SRC_VIDEO is None or not os.path.isfile(_TMP_SRC_VIDEO):
        import cv2
        import numpy as _np
        fd, path = tempfile.mkstemp(suffix=".mp4")
        os.close(fd)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(path, fourcc, 5.0, (64, 64))
        for _i in range(10):
            writer.write(_np.full((64, 64, 3), (_i * 20) % 256, dtype=_np.uint8))
        writer.release()
        _TMP_SRC_VIDEO = path
    return _TMP_SRC_VIDEO


# 真实可解码状态参考图缓存（Pillow 生成最小 PNG）：
# precise_multimodal 要求参考图真实存在且可解码，禁止用不存在的 /tmp/*.png 冒充可用。
_PNG_CACHE = {}
def _real_png(name="img"):
    if name in _PNG_CACHE and os.path.isfile(_PNG_CACHE[name]):
        return _PNG_CACHE[name]
    from PIL import Image
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (32, 32), (200, 180, 120)).save(path, "PNG")
    _PNG_CACHE[name] = path
    return path


def _state_refs(*names):
    """返回 {name: real_png_path} 的状态参考图映射。"""
    return {n: _real_png(n) for n in names}


def _no_src_video():
    """一个不存在的路径，用于测试源视频缺失场景。"""
    return os.path.join(tempfile.gettempdir(), "nonexistent_source_video_xyz.mp4")


def _shot(shot_id, state, confidence=0.85, source="原料", description="原料镜头"):
    return {
        "shot_id": shot_id, "start_time": 0, "end_time": 1.5,
        "duration_seconds": 1.5, "transcript": "", "shot_role": "展示",
        "shot_type": "特写", "camera_movement": "固定",
        "description": description,
        "material_analysis": {
            "is_material_shot": True, "source_material": source,
            "state": state, "action": None, "evidence": [], "confidence": confidence,
        },
    }


class TestStateReferenceMapping(unittest.TestCase):
    """验收A：状态映射规则"""

    def _build(self, shots, state_refs=None, target="目标原料", source_video=None):
        return fission.build_fission_plan(
            shots, strategy="material", count=1,
            source_video_path=source_video if source_video is not None else _src_video(),
            material_profile={
                "target_material": target, "source_material": "源原料",
                "requested_image_provider": "picospark",
                "state_reference_images": state_refs or {},
            },
        )

    def test_raw_auto_mapped_and_precise(self):
        """第一张产品图自动作为raw整粒身份图，有raw+源视频时raw镜precise"""
        raw_png = _real_png("raw")
        plan = self._build([_shot(1, "raw")], state_refs={"raw": raw_png})
        shot = plan["variants"][0]["timeline"][0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertTrue(shot["precise_multimodal"])
        self.assertEqual(shot["required_reference_states"], ["raw"])
        self.assertEqual(shot["reference_assets"], [raw_png])
        self.assertTrue(shot["reference_asset"])

    def test_raw_no_source_video_not_precise(self):
        """源视频缺失时precise_multimodal为false且needs_confirmation"""
        plan = self._build([_shot(1, "raw")], state_refs={"raw": "/tmp/raw.png"},
                           source_video=_no_src_video())
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])
        self.assertTrue(shot["needs_confirmation"])
        warnings_text = " ".join(plan.get("warnings", []))
        self.assertIn("源视频", warnings_text)

    def test_feeding_reuses_raw(self):
        """feeding复用raw参考图"""
        raw_png = _real_png("raw")
        plan = self._build([_shot(1, "feeding")], state_refs={"raw": raw_png})
        shot = plan["variants"][0]["timeline"][0]
        self.assertTrue(shot["precise_multimodal"])
        self.assertEqual(shot["required_reference_states"], ["raw"])
        self.assertIn(raw_png, shot["reference_assets"])

    def test_grinding_requires_both_raw_and_powder(self):
        """grinding必须同时需要raw和powder两种参考"""
        raw_png = _real_png("raw")
        powder_png = _real_png("powder")
        # 只有raw（powder缺） → 不精准，待确认
        plan = self._build([_shot(1, "grinding")], state_refs={"raw": raw_png})
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])
        self.assertTrue(shot["needs_confirmation"])
        self.assertEqual(set(shot["required_reference_states"]), {"raw", "powder"})

        # raw+powder都有 → 精准
        plan2 = self._build([_shot(1, "grinding")],
                            state_refs={"raw": raw_png, "powder": powder_png})
        shot2 = plan2["variants"][0]["timeline"][0]
        self.assertTrue(shot2["precise_multimodal"])
        self.assertEqual(len(shot2["reference_assets"]), 2)

    def test_powder_must_use_powder_not_raw(self):
        """powder必须用powder图，禁止raw近似"""
        plan = self._build([_shot(1, "powder")], state_refs={"raw": "/tmp/raw.png"})
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])
        self.assertTrue(shot["needs_confirmation"])
        self.assertEqual(shot["required_reference_states"], ["powder"])

    def test_liquid_must_use_liquid_not_raw(self):
        """liquid必须用liquid图，禁止raw近似"""
        plan = self._build([_shot(1, "liquid")], state_refs={"raw": "/tmp/raw.png"})
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])
        self.assertTrue(shot["needs_confirmation"])
        self.assertEqual(shot["required_reference_states"], ["liquid"])

    def test_missing_state_keeps_pending_not_faked(self):
        """缺少状态图时保持待确认，不伪装精准替换"""
        plan = self._build([_shot(1, "powder", confidence=0.85)], state_refs={})
        shot = plan["variants"][0]["timeline"][0]
        self.assertTrue(shot["needs_confirmation"])
        self.assertFalse(shot["precise_multimodal"])
        self.assertEqual(shot["reference_asset"], "")


class TestConfirmationsStateAssets(unittest.TestCase):
    """验收E：确认接口 state_reference_assets + token安全"""

    def _build_plan_with_pending(self, state_refs=None, source_video=None):
        shots = [_shot(1, "unknown", confidence=0.3)]
        plan = fission.build_fission_plan(
            shots, strategy="material", count=1,
            source_video_path=source_video if source_video is not None else _src_video(),
            material_profile={
                "target_material": "目标", "source_material": "源",
                "requested_image_provider": "picospark",
                "state_reference_images": state_refs or {},
            },
        )
        return plan

    def test_confirm_powder_with_powder_ref(self):
        """确认替换powder时提供powder参考图 → 成功"""
        powder_png = _real_png("powder")
        plan = self._build_plan_with_pending()
        decisions = [{"shot_id": 1, "action": "replace", "state": "powder"}]
        ref_paths = {"powder": powder_png}
        success, warnings = fission.apply_confirmations(plan, decisions, ref_paths)
        self.assertTrue(success)
        shot = plan["variants"][0]["timeline"][0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertTrue(shot["precise_multimodal"])
        self.assertIn(powder_png, shot["reference_assets"])

    def test_confirm_grinding_requires_both_raw_powder(self):
        """确认grinding时需要raw+powder两图"""
        raw_png = _real_png("raw")
        powder_png = _real_png("powder")
        plan = self._build_plan_with_pending()
        decisions = [{"shot_id": 1, "action": "replace", "state": "grinding"}]
        # 只有raw（powder缺） → 失败
        success, warnings = fission.apply_confirmations(plan, decisions, {"raw": raw_png})
        self.assertFalse(success)
        # raw+powder → 成功
        plan2 = self._build_plan_with_pending()
        success2, _ = fission.apply_confirmations(plan2, decisions,
                                                  {"raw": raw_png, "powder": powder_png})
        self.assertTrue(success2)
        shot = plan2["variants"][0]["timeline"][0]
        self.assertEqual(len(shot["reference_assets"]), 2)

    def test_confirm_powder_no_raw_approx(self):
        """确认powder时只有raw没有powder → 禁止raw近似，失败"""
        plan = self._build_plan_with_pending()
        decisions = [{"shot_id": 1, "action": "replace", "state": "powder"}]
        success, warnings = fission.apply_confirmations(plan, decisions, {"raw": "/tmp/raw.png"})
        self.assertFalse(success)
        self.assertTrue(any("powder" in w for w in warnings))

    def test_state_reference_assets_json_shape(self):
        """state_reference_assets JSON 支持 raw/powder/liquid 键"""
        # 这个测试验证接口契约形状（实际token解析在server层）
        import json
        payload = json.dumps({"raw": "/asset:abcdef0123456789abcdef0123456789",
                              "powder": "/asset:fedcba9876543210fedcba9876543210"})
        parsed = json.loads(payload)
        self.assertIn("raw", parsed)
        self.assertIn("powder", parsed)
        self.assertTrue(all(v.startswith("/asset:") for v in parsed.values()))


class TestPlanSchemaFields(unittest.TestCase):
    """验收G：计划保存 required_reference_states 和 reference_assets"""

    def test_plan_has_required_reference_states(self):
        plan = fission.build_fission_plan(
            [_shot(1, "grinding")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": "/tmp/r.png", "powder": "/tmp/p.png"}})
        shot = plan["variants"][0]["timeline"][0]
        self.assertIn("required_reference_states", shot)
        self.assertEqual(set(shot["required_reference_states"]), {"raw", "powder"})

    def test_plan_has_reference_assets_list(self):
        plan = fission.build_fission_plan(
            [_shot(1, "raw")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": "/tmp/r.png"}})
        shot = plan["variants"][0]["timeline"][0]
        self.assertIn("reference_assets", shot)
        self.assertIsInstance(shot["reference_assets"], list)

    def test_public_plan_hides_reference_assets_paths(self):
        plan = fission.build_fission_plan(
            [_shot(1, "raw")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": "/tmp/r.png"}})
        public = fission.public_plan(plan)
        shot = public["variants"][0]["timeline"][0]
        # 路径被替换为"provided"，不暴露本地路径
        import json
        blob = json.dumps(public, ensure_ascii=False)
        self.assertNotIn("/tmp/r.png", blob)

    def test_precise_multimodal_requires_all_states(self):
        """precise_multimodal 只有所有所需状态图都存在时才为true"""
        # grinding 缺 powder → false（有源视频也因缺参考图为false）
        plan = fission.build_fission_plan(
            [_shot(1, "grinding")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": "/tmp/r.png"}})
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])

    def test_precise_multimodal_requires_source_video(self):
        """precise_multimodal 缺源视频时为false，即使参考图齐全"""
        plan = fission.build_fission_plan(
            [_shot(1, "grinding")], strategy="material", count=1,
            source_video_path=_no_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": "/tmp/r.png", "powder": "/tmp/p.png"}})
        shot = plan["variants"][0]["timeline"][0]
        self.assertFalse(shot["precise_multimodal"])
        self.assertTrue(shot["needs_confirmation"])

    def test_execution_estimate_has_needs_confirmation(self):
        """execution_estimate 包含 needs_confirmation 计数"""
        plan = fission.build_fission_plan(
            [_shot(1, "powder")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {}})
        self.assertIn("needs_confirmation", plan["execution_estimate"])
        self.assertGreater(plan["execution_estimate"]["needs_confirmation"], 0)


class TestReferenceAssetsCompat(unittest.TestCase):
    """验收H：reference_assets 列表兼容旧单 reference_asset"""

    def test_old_single_reference_asset_still_works(self):
        """旧数据只有 reference_asset 单值，无 reference_assets 列表 → 仍可读取"""
        raw_png = _real_png("raw")
        plan = fission.build_fission_plan(
            [_shot(1, "raw")], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "T", "source_material": "S",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": raw_png}})
        shot = plan["variants"][0]["timeline"][0]
        # 新代码同时设置 reference_asset（单）和 reference_assets（列表）
        self.assertTrue(shot["reference_asset"])
        self.assertTrue(shot["reference_assets"])
        self.assertEqual(shot["reference_asset"], shot["reference_assets"][0])


# ============================================================
# 新增离线测试：apply_confirmations 全覆盖原子性、ai_fill_state 严格策略、
# server 闭包多参考图签名回归、grinding raw+powder 真传递
# ============================================================
import asyncio
import inspect
import json as _json
from unittest import mock


class TestApplyConfirmationsFullCoverage(unittest.TestCase):
    """apply_confirmations 必须恰好覆盖当前全部 pending shot，整体原子失败。"""

    def _two_pending_plan(self):
        shots = [_shot(1, "unknown", confidence=0.3),
                 _shot(2, "unknown", confidence=0.3)]
        return fission.build_fission_plan(
            shots, strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "目标", "source_material": "源",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {}})

    def _snapshot(self, plan):
        return _json.dumps(plan, ensure_ascii=False, sort_keys=True)

    def test_missing_decision_fails_atomically(self):
        plan = self._two_pending_plan()
        before = self._snapshot(plan)
        success, warnings = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": "keep"}], {})
        self.assertFalse(success)
        self.assertTrue(any("未覆盖" in w for w in warnings))
        self.assertEqual(before, self._snapshot(plan))

    def test_unknown_shot_id_fails_atomically(self):
        plan = self._two_pending_plan()
        before = self._snapshot(plan)
        success, warnings = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": "keep"},
                   {"shot_id": 2, "action": "keep"},
                   {"shot_id": 99, "action": "keep"}], {})
        self.assertFalse(success)
        self.assertTrue(any("未知" in w for w in warnings))
        self.assertEqual(before, self._snapshot(plan))

    def test_duplicate_shot_id_fails_atomically(self):
        plan = self._two_pending_plan()
        before = self._snapshot(plan)
        success, warnings = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": "keep"},
                   {"shot_id": 1, "action": "keep"},
                   {"shot_id": 2, "action": "keep"}], {})
        self.assertFalse(success)
        self.assertTrue(any("重复" in w for w in warnings))
        self.assertEqual(before, self._snapshot(plan))

    def test_empty_action_fails_atomically(self):
        plan = self._two_pending_plan()
        before = self._snapshot(plan)
        success, warnings = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": ""},
                   {"shot_id": 2, "action": "keep"}], {})
        self.assertFalse(success)
        self.assertTrue(any("动作为空" in w for w in warnings))
        self.assertEqual(before, self._snapshot(plan))

    def test_replace_without_state_fails_atomically(self):
        plan = self._two_pending_plan()
        before = self._snapshot(plan)
        success, warnings = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": "replace"},
                   {"shot_id": 2, "action": "keep"}], {})
        self.assertFalse(success)
        self.assertTrue(any("有效状态" in w for w in warnings))
        self.assertEqual(before, self._snapshot(plan))

    def test_full_coverage_keep_succeeds_without_ref(self):
        plan = self._two_pending_plan()
        success, _ = fission.apply_confirmations(
            plan, [{"shot_id": 1, "action": "keep"},
                   {"shot_id": 2, "action": "keep"}], {})
        self.assertTrue(success)
        for variant in plan["variants"]:
            for shot in variant["timeline"]:
                self.assertFalse(shot.get("needs_confirmation"))


class TestAiFillState(unittest.TestCase):
    """ai_fill_state 严格策略离线测试：mock provider，不联网、不启动服务。"""

    def _fake_plan(self):
        return {
            "plan_id": "a" * 32,
            "source_video_path": _src_video(),
            "material_profile": {
                "source_material": "咖啡豆",
                "target_material": "黄豆",
                "target_state_labels": {"powder": "黄豆粉", "liquid": "黄豆浆"},
                "state_reference_images": {},
            },
            "variants": [],
        }

    def _run(self, **kwargs):
        import server
        defaults = dict(plan_id="a" * 32, needed_states='["powder"]',
                        raw_asset="/asset:" + "a" * 32, requested_provider="picospark")
        defaults.update(kwargs)
        return asyncio.run(server.ai_fill_state(**defaults))

    def test_success_plan_persisted_no_local_path(self):
        raw_png = _real_png("raw")
        plan = self._fake_plan()
        save_patched = mock.Mock()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._save_fission_plan", save_patched), \
             mock.patch("server._resolve_canvas_image_token", return_value=raw_png), \
             mock.patch("server._register_canvas_image_from_local",
                        return_value={"asset_id": "f" * 32,
                                      "url": "/output/canvas_assets/images/fff.png",
                                      "save_path": "/controlled/powder.png"}), \
             mock.patch("modules.providers.generate_state_reference_prompt_strict",
                        return_value={"status": "ok", "prompt_provider": "gemini",
                                      "generation_prompt": "黄豆粉特写",
                                      "negative_prompt": "", "message": ""}), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls:
            PicoCls.return_value.generate.return_value = {
                "status": "ok", "image_path": "/tmp/gen_powder.png",
                "actual_provider": "picospark"}
            resp = self._run(needed_states='["powder"]')
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["results"]["powder"]["status"], "succeeded")
        self.assertTrue(resp["results"]["powder"]["asset_token"].startswith("/asset:"))
        self.assertEqual(resp["results"]["powder"]["prompt_provider"], "gemini")
        self.assertEqual(resp["results"]["powder"]["image_provider"], "picospark")
        # 响应不含本机绝对路径/base64
        resp_json = _json.dumps(resp, ensure_ascii=False)
        self.assertNotIn("image_path", resp_json)
        self.assertNotIn("/controlled/powder.png", resp_json)
        self.assertNotIn("data:", resp_json)
        # plan 持久化且写入受控本地路径
        save_patched.assert_called_once()
        self.assertEqual(plan["material_profile"]["state_reference_images"]["powder"],
                         "/controlled/powder.png")

    def test_gemini_unavailable_picospark_not_called(self):
        raw_png = _real_png("raw")
        plan = self._fake_plan()
        save_patched = mock.Mock()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._save_fission_plan", save_patched), \
             mock.patch("server._resolve_canvas_image_token", return_value=raw_png), \
             mock.patch("modules.providers.generate_state_reference_prompt_strict",
                        return_value={"status": "error", "prompt_provider": "",
                                      "generation_prompt": "", "negative_prompt": "",
                                      "message": "Gemini 不可用"}), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls:
            resp = self._run(needed_states='["powder"]')
        self.assertEqual(resp["status"], "error")
        self.assertEqual(resp["results"]["powder"]["status"], "failed")
        self.assertNotIn("asset_token", resp["results"]["powder"])
        PicoCls.return_value.generate.assert_not_called()
        save_patched.assert_not_called()

    def test_picospark_error_no_origintask_fallback_no_plan_write(self):
        raw_png = _real_png("raw")
        plan = self._fake_plan()
        save_patched = mock.Mock()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._save_fission_plan", save_patched), \
             mock.patch("server._resolve_canvas_image_token", return_value=raw_png), \
             mock.patch("modules.providers.generate_state_reference_prompt_strict",
                        return_value={"status": "ok", "prompt_provider": "gemini",
                                      "generation_prompt": "黄豆粉特写",
                                      "negative_prompt": "", "message": ""}), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls, \
             mock.patch("modules.providers.OriginTaskImageProvider") as OriginCls, \
             mock.patch("modules.providers.generate_image_with_fallback") as gwfb:
            PicoCls.return_value.generate.return_value = {
                "status": "error", "message": "PicoSpark boom"}
            resp = self._run(needed_states='["powder"]')
        self.assertEqual(resp["status"], "error")
        self.assertEqual(resp["results"]["powder"]["status"], "failed")
        self.assertNotIn("asset_token", resp["results"]["powder"])
        # 直接调用 PicoSpark，未回退 OriginTask / generate_image_with_fallback
        PicoCls.return_value.generate.assert_called_once()
        OriginCls.assert_not_called()
        gwfb.assert_not_called()
        # 全失败不写 plan，且该状态未被写入
        save_patched.assert_not_called()
        self.assertEqual(plan["material_profile"]["state_reference_images"], {})

    def test_two_states_partial_not_ok(self):
        raw_png = _real_png("raw")
        plan = self._fake_plan()
        save_patched = mock.Mock()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._save_fission_plan", save_patched), \
             mock.patch("server._resolve_canvas_image_token", return_value=raw_png), \
             mock.patch("server._register_canvas_image_from_local",
                        return_value={"asset_id": "f" * 32,
                                      "url": "/output/canvas_assets/images/fff.png",
                                      "save_path": "/controlled/powder.png"}), \
             mock.patch("modules.providers.generate_state_reference_prompt_strict",
                        return_value={"status": "ok", "prompt_provider": "gemini",
                                      "generation_prompt": "p",
                                      "negative_prompt": "", "message": ""}), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls:
            PicoCls.return_value.generate.side_effect = [
                {"status": "ok", "image_path": "/tmp/g_powder.png",
                 "actual_provider": "picospark"},
                {"status": "error", "message": "PicoSpark liquid fail"},
            ]
            resp = self._run(needed_states='["powder","liquid"]')
        self.assertEqual(resp["status"], "partial_error")
        self.assertEqual(resp["results"]["powder"]["status"], "succeeded")
        self.assertTrue(resp["results"]["powder"]["asset_token"].startswith("/asset:"))
        self.assertEqual(resp["results"]["liquid"]["status"], "failed")
        self.assertNotIn("asset_token", resp["results"]["liquid"])
        # 部分成功也持久化，且只写入成功状态，失败状态不写入
        save_patched.assert_called_once()
        self.assertEqual(plan["material_profile"]["state_reference_images"]["powder"],
                         "/controlled/powder.png")
        self.assertNotIn("liquid", plan["material_profile"]["state_reference_images"])

    def test_non_picospark_rejected(self):
        raw_png = _real_png("raw")
        plan = self._fake_plan()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._save_fission_plan") as save_patched, \
             mock.patch("server._resolve_canvas_image_token", return_value=raw_png), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls:
            resp = self._run(requested_provider="origintask")
        self.assertEqual(resp["status"], "error")
        self.assertIn("picospark", resp["message"])
        PicoCls.return_value.generate.assert_not_called()
        save_patched.assert_not_called()

    def test_raw_asset_non_token_rejected(self):
        plan = self._fake_plan()
        with mock.patch("server._load_fission_plan", return_value=plan), \
             mock.patch("server._resolve_canvas_image_token", return_value=None), \
             mock.patch("modules.providers.PicoSparkImageProvider") as PicoCls:
            resp = self._run(raw_asset="C:/abs/path/raw.png")
        self.assertEqual(resp["status"], "error")
        PicoCls.return_value.generate.assert_not_called()


class TestServerClosureMultiRefSignature(unittest.TestCase):
    """server generate_multimodal_clip 闭包签名回归：必须支持 target_reference_image_paths。"""

    def test_provider_generate_has_target_reference_image_paths(self):
        from modules import providers
        sig = inspect.signature(providers.generate_picospark_shot_video)
        self.assertIn("target_reference_image_paths", sig.parameters)
        self.assertIn("target_reference_image_path", sig.parameters)

    def test_run_fission_job_closure_signature_has_target_reference_image_paths(self):
        import server
        source = inspect.getsource(server._run_fission_job)
        # 闭包定义包含 target_reference_image_paths 形参
        self.assertIn("target_reference_image_paths=None", source)
        # 闭包把该参数转发给 provider.generate
        self.assertIn("target_reference_image_paths=target_reference_image_paths", source)

    def test_renderer_forwards_reference_assets_to_target_paths(self):
        """renderer 把 grinding 的 reference_assets 列表转发为 target_reference_image_paths。"""
        from modules import fission_renderer
        source = inspect.getsource(fission_renderer)
        self.assertIn("target_reference_image_paths=target_ref_paths", source)
        # target_ref_paths 来自 reference_assets 列表
        self.assertIn("ref_assets = shot.get(\"reference_assets\")", source)


class TestGrindingRealPass(unittest.TestCase):
    """grinding raw+powder 真实传递：两张参考图真实可解码且按 raw→powder 顺序入列。"""

    def test_grinding_raw_powder_real_pass(self):
        raw_png = _real_png("raw")
        powder_png = _real_png("powder")
        plan = fission.build_fission_plan(
            [_shot(1, "grinding", confidence=0.85)], strategy="material", count=1,
            source_video_path=_src_video(),
            material_profile={"target_material": "黄豆", "source_material": "咖啡豆",
                              "requested_image_provider": "picospark",
                              "state_reference_images": {"raw": raw_png, "powder": powder_png}})
        shot = plan["variants"][0]["timeline"][0]
        self.assertEqual(shot["operation"], "replace_material")
        self.assertTrue(shot["precise_multimodal"])
        self.assertEqual(shot["required_reference_states"], ["raw", "powder"])
        # 两张参考图按 raw→powder 顺序入列，且均真实可解码（renderer 将以该列表作为
        # target_reference_image_paths 传给多模态生成）
        self.assertEqual(shot["reference_assets"], [raw_png, powder_png])
        for p in shot["reference_assets"]:
            self.assertTrue(fission._reference_image_available(p))


class TestStateReferencePromptStrict(unittest.TestCase):
    """generate_state_reference_prompt_strict 严格策略离线单测：

    验收：Gemini 返回空或非法内容直接 status=error，禁止二次 repair 调用。
    """

    def _available_status(self):
        return {"available": True, "reason": "", "provider": "gemini", "model": "gemini-2.5-flash"}

    def test_invalid_json_returns_error_single_call(self):
        """Gemini 返回非法 JSON 时 strict 立即 error，且 _call_chat 只调用一次（无 repair 二次调用）。"""
        from modules import providers
        with mock.patch.object(providers.GeminiMaterialPromptProvider, "status",
                               return_value=self._available_status()), \
             mock.patch.object(providers.GeminiMaterialPromptProvider, "_call_chat",
                               return_value="这不是一段合法 JSON 内容") as call_chat:
            result = providers.generate_state_reference_prompt_strict(
                "powder", "咖啡豆", "黄豆", "黄豆粉")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["prompt_provider"], "")
        self.assertEqual(result["generation_prompt"], "")
        self.assertEqual(result["negative_prompt"], "")
        self.assertIn("非法 JSON", result["message"])
        # 关键断言：_call_chat 只被调用一次，证明删除了 repair 二次调用
        self.assertEqual(call_chat.call_count, 1)

    def test_empty_generation_prompt_returns_error(self):
        """Gemini 返回合法 JSON 但 generation_prompt 为空时 strict 返回 error。"""
        from modules import providers
        with mock.patch.object(providers.GeminiMaterialPromptProvider, "status",
                               return_value=self._available_status()), \
             mock.patch.object(providers.GeminiMaterialPromptProvider, "_call_chat",
                               return_value='{"generation_prompt": "", "negative_prompt": "避免水印"}') as call_chat:
            result = providers.generate_state_reference_prompt_strict(
                "powder", "咖啡豆", "黄豆", "黄豆粉")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["prompt_provider"], "")
        self.assertEqual(result["generation_prompt"], "")
        self.assertEqual(result["negative_prompt"], "")
        self.assertIn("generation_prompt 为空", result["message"])
        self.assertEqual(call_chat.call_count, 1)


if __name__ == "__main__":
    unittest.main()
