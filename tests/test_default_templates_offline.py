"""离线测试：默认模板系统约束

按用户要求覆盖 5 条不变式：
1. 三个系统模板只从 _DEFAULT_TEMPLATES 创建（不再使用函数内 templates={...} 重复定义）
2. tplrebuild001 包含产品图→rebuild 策略节点的 image→image 连线
3. rebuild 策略产品图为可选（accepts_image=true, requires_image=false）
4. tplfree001 版本和节点结构保持不变（version=2, 3 节点, image+text→free_generate）
5. _ensure_default_templates 启动时不会覆盖用户自建模板
"""
import os
import sys
import json
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server


class DefaultTemplatesDataSourceTests(unittest.TestCase):
    """覆盖不变式 1：_DEFAULT_TEMPLATES 是唯一权威数据源"""

    def test_three_system_templates_present(self):
        ids = set(server._DEFAULT_TEMPLATES.keys())
        self.assertEqual(ids, {"tplrebuild001", "tplreplace001", "tplfree001"})

    def test_tplrebuild001_has_product_image_to_rebuild_edge(self):
        """不变式 2：rebuild 模板含 image_ref → strategy(rebuild).image 连线"""
        tpl = server._DEFAULT_TEMPLATES["tplrebuild001"]
        # 找到 image_ref 节点和 strategy(rebuild) 节点的索引
        idx_img = next(i for i, n in enumerate(tpl["nodes"]) if n["type"] == "image_ref")
        idx_strat = next(
            i for i, n in enumerate(tpl["nodes"])
            if n["type"] == "strategy" and n.get("data", {}).get("strategy") == "rebuild"
        )
        # 必须存在 image→image 连线（产品图→策略端口）
        edge_present = any(
            e.get("source") == idx_img and e.get("sourceHandle") == "image"
            and e.get("target") == idx_strat and e.get("targetHandle") == "image"
            for e in tpl["edges"]
        )
        self.assertTrue(edge_present, "tplrebuild001 must include image_ref → strategy(rebuild).image edge")

    def test_rebuild_template_describes_product_image_as_optional(self):
        """不变式 3：rebuild 模板描述里包含'产品图可选'"""
        tpl = server._DEFAULT_TEMPLATES["tplrebuild001"]
        self.assertIn("产品图可选", tpl.get("description", ""))


class RebuildStrategyFieldSemanticsTests(unittest.TestCase):
    """覆盖不变式 3：rebuild 策略的产品图接受/必填字段语义

    rebuild 模板默认就把 product_image 节点放进来，但用户连线时 rebuild 应当
    允许连接产品图（accepts_image=true）且不强制必填（requires_image=false）。
    这里通过 server._canonical_strategy_list() 间接验证，因为前端从该接口
    拉取 accepts_image/requires_image 决定是否阻断连线。
    """

    def test_rebuild_accepts_image_not_required(self):
        items = {it["id"]: it for it in server._canonical_strategy_list()}
        rebuild = items.get("rebuild")
        self.assertIsNotNone(rebuild, "rebuild must be in canonical strategy list")
        self.assertTrue(rebuild["accepts_image"], "rebuild must accept product image")
        self.assertFalse(rebuild["requires_image"], "rebuild product image is optional")
        # 兼容字段 needs_image 必须仍 == requires_image
        self.assertEqual(rebuild["needs_image"], rebuild["requires_image"])


class TplFree001ContractTests(unittest.TestCase):
    """覆盖不变式 4：tplfree001 版本和节点结构保持不变"""

    def test_tplfree001_version_and_nodes(self):
        tpl = server._DEFAULT_TEMPLATES["tplfree001"]
        self.assertEqual(tpl["version"], 2, "tplfree001 version must remain 2")
        node_types = [n["type"] for n in tpl["nodes"]]
        self.assertEqual(
            node_types, ["image_ref", "text_input", "free_generate"],
            "tplfree001 node types must remain image_ref, text_input, free_generate"
        )
        # 边数：2 条（image→free_generate.image, text→free_generate.text）
        self.assertEqual(len(tpl["edges"]), 2)


class EnsureDefaultTemplatesPreservesUserTemplatesTests(unittest.TestCase):
    """覆盖不变式 5：_ensure_default_templates 不会覆盖用户自建模板"""

    def setUp(self):
        self._orig_dir = server.CANVAS_TEMPLATE_DIR
        self._tmp = tempfile.TemporaryDirectory()
        server.CANVAS_TEMPLATE_DIR = server.Path(self._tmp.name)

    def tearDown(self):
        server.CANVAS_TEMPLATE_DIR = self._orig_dir
        self._tmp.cleanup()

    def _write_user_template(self, tid, author):
        path = server.CANVAS_TEMPLATE_DIR / f"{tid}.json"
        doc = {
            "name": "用户自建模板",
            "description": "用户数据",
            "author": author,
            "workflow_mode": "manual",
            "template_version": 1,
            "updated_at": 0,
            "nodes": [{"id": "u1", "type": "free_generate", "x": 0, "y": 0, "data": {"title": "用户节点"}}],
            "edges": [],
            "source_template_hash": "user-hash",
        }
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    def test_user_template_with_author_user_is_not_overwritten(self):
        # 用户自建模板
        self._write_user_template("tplrebuild001", author="user")

        # 跑 _ensure_default_templates
        server._ensure_default_templates()

        existing = json.loads(
            (server.CANVAS_TEMPLATE_DIR / "tplrebuild001.json").read_text(encoding="utf-8")
        )
        # 用户自建模板的 author 必须保持为 user，且 source_template_hash 不被覆盖
        self.assertEqual(existing["author"], "user")
        self.assertEqual(existing["source_template_hash"], "user-hash")
        self.assertEqual(existing["nodes"][0]["type"], "free_generate")

    def test_system_template_with_higher_version_is_upgraded(self):
        """现有 system 模板版本 < 内置版本时被升级"""
        path = self._write_user_template("tplfree001", author="system")
        existing = json.loads(path.read_text(encoding="utf-8"))
        existing["template_version"] = 1  # 低于内置 version=2
        path.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")

        server._ensure_default_templates()

        upgraded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(upgraded["template_version"], 2,
                         "系统模板版本较低时应该被升级到内置版本")
        self.assertEqual(upgraded["author"], "system")

    def test_only_three_templates_created_on_empty_dir(self):
        """空目录时 _ensure_default_templates 只创建三个内置模板"""
        server._ensure_default_templates()
        written = sorted(p.name for p in server.CANVAS_TEMPLATE_DIR.glob("*.json"))
        self.assertEqual(written, ["tplfree001.json", "tplrebuild001.json", "tplreplace001.json"])


class NoDuplicateDataSourceInEnsureTests(unittest.TestCase):
    """防御性检查：_ensure_default_templates 函数体内不再有 templates={...} 重复定义

    即函数体内不应再出现整段 templates = { "tplrebuild001": ..., ... } 重复字典。
    """

    def test_no_inner_templates_dict(self):
        with open(os.path.join(ROOT, "server.py"), "r", encoding="utf-8") as f:
            src = f.read()
        # 在 _ensure_default_templates 函数体内不应再出现 "templates = {" 这种局部字典定义
        fn_start = src.find("def _ensure_default_templates():")
        self.assertGreaterEqual(fn_start, 0)
        # 取下一个 def 之前的部分作为函数体
        next_def = src.find("\ndef ", fn_start + 1)
        body = src[fn_start:next_def if next_def > 0 else len(src)]
        # 防御性：体内不应再有 "templates = {" 这种赋值（带缩进的局部定义）
        self.assertNotIn("    templates = {", body,
                         "_ensure_default_templates should not redefine templates dict locally")


if __name__ == "__main__":
    unittest.main(verbosity=2)
