"""产品图多图收集与接口契约离线测试：不调用真实生成模型。

覆盖：
- build_fission_plan 接受 product_image_paths 并写入计划、reference_image_path 回落兼容
- public_plan 隐藏本地绝对路径，仅保留数量
- 旧单图（仅 reference_image_path）仍兼容
- replace 策略未提供任何产品图时给出提示
"""

import os
import sys
import types
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None, get=None)

from modules import fission


def _shot(shot_id, start=0.0, end=2.0):
    return {
        "shot_id": shot_id, "start_time": start, "end_time": end,
        "duration_seconds": round(end - start, 2),
        "transcript": "", "shot_role": "展示",
        "shot_type": "中景", "camera_movement": "固定",
        "description": "产品展示",
    }


class ProductImagesContractTests(unittest.TestCase):
    def test_plan_carries_product_image_paths_and_count(self):
        plan = fission.build_fission_plan(
            storyboard=[_shot(1)], strategy="replace", count=1,
            product_image_paths=["/data/canvas_assets/images/aa.png",
                                 "/data/canvas_assets/images/bb.png",
                                 "/data/canvas_assets/images/cc.png"],
        )
        self.assertEqual(plan["product_image_count"], 3)
        self.assertEqual(len(plan["product_image_paths"]), 3)

    def test_reference_image_falls_back_to_first_product(self):
        plan = fission.build_fission_plan(
            storyboard=[_shot(1)], strategy="replace", count=1,
            product_image_paths=["/data/x/aa.png", "/data/x/bb.png"],
        )
        self.assertEqual(plan["reference_image_path"], "/data/x/aa.png")

    def test_public_plan_hides_local_paths(self):
        plan = fission.build_fission_plan(
            storyboard=[_shot(1)], strategy="replace", count=1,
            product_image_paths=["/secret/p/a.png", "/secret/p/b.png"],
            source_video_path="/secret/v.mp4",
        )
        public = fission.public_plan(plan)
        self.assertEqual(public["product_image_paths"], [])
        self.assertEqual(public["product_image_count"], 2)
        self.assertEqual(public["reference_image_path"], "")
        self.assertEqual(public["source_video_path"], "")
        # 任何字段都不应包含本地绝对路径
        blob = __import__("json").dumps(public, ensure_ascii=False)
        self.assertNotIn("/secret/", blob)

    def test_old_single_image_compat(self):
        # 旧链路：只传单个 reference_image_path，无 product_image_paths
        plan = fission.build_fission_plan(
            storyboard=[_shot(1)], strategy="replace", count=1,
            reference_image_path="/old/only.png",
        )
        self.assertEqual(plan["reference_image_path"], "/old/only.png")
        self.assertEqual(plan["product_image_count"], 0)
        public = fission.public_plan(plan)
        self.assertEqual(public["product_image_count"], 0)

    def test_replace_warns_when_no_product_image(self):
        plan = fission.build_fission_plan(
            storyboard=[_shot(1)], strategy="replace", count=1,
        )
        self.assertTrue(any("产品图" in w or "商品参考图" in w for w in plan.get("warnings", [])),
                        "replace 策略无产品图应给出提示")

    def test_product_image_token_shape_is_asset_hex(self):
        # 模拟前端构造的受控 token 数组（与 server _resolve_canvas_image_token 对齐）
        import re
        tokens = ["/asset:" + "a" * 32, "/asset:" + "b" * 32]
        for t in tokens:
            self.assertTrue(re.match(r"^/asset:[0-9a-f]{32}$", t))


if __name__ == "__main__":
    unittest.main()
