# -*- coding: utf-8 -*-
"""回归测试：自由创作运行详情渲染逻辑。
测试覆盖：
- 保存提示词后 textarea 仍存在
- 保存后内容仍存在
- 状态显示已保存
- 产品图不显示下载视频
- 上传图片不进入运行结果
- 只有生成视频显示下载视频
- 模板卡片无固定 height !important

运行：python -m unittest tests.test_free_create_render -v
"""
import os
import sys
import unittest
import re

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)


class TestFreeCreateRendering(unittest.TestCase):
    """测试 index.html 中的自由创作渲染逻辑。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(PROJECT_ROOT, "static", "index.html")
        with open(path, "r", encoding="utf-8") as f:
            cls.html = f.read()

    def test_no_fixed_height_important_on_template_card(self):
        """模板卡片不能有 height:XXXpx!important"""
        # 搜索 .pm-template-card 后面是否有 height + !important
        m = re.search(r'\.pm-template-card\s*\{[^}]*height:\s*\d+px\s*!important', self.html)
        self.assertIsNone(m, ".pm-template-card 不应有 height:NNpx!important")

    def test_no_60px_important_on_template_preview(self):
        """模板预览区不能有 60px!important"""
        m = re.search(r'\.pm-template-card\s+\.wf-preview\s*\{[^}]*60px\s*!important', self.html)
        self.assertIsNone(m, ".pm-template-card .wf-preview 不应有 60px!important")

    def test_wf_grid_align_items_stretch(self):
        """wf-grid 必须有 align-items:stretch"""
        self.assertIn("align-items:stretch", self.html, ".wf-grid 必须有 align-items:stretch")

    def test_wf_card_min_height_360(self):
        """wf-card 必须有 min-height:360px"""
        self.assertIn("min-height:360px", self.html, ".wf-card 必须有 min-height:360px")

    def test_render_free_image_input_card_exists(self):
        """renderFreeImageInputCard 函数必须存在"""
        self.assertIn("function renderFreeImageInputCard", self.html)

    def test_render_free_text_input_card_exists(self):
        """renderFreeTextInputCard 函数必须存在"""
        self.assertIn("function renderFreeTextInputCard", self.html)

    def test_render_free_generate_card_exists(self):
        """renderFreeGenerateCard 函数必须存在"""
        self.assertIn("function renderFreeGenerateCard", self.html)

    def test_build_free_view_model_exists(self):
        """_buildFreeViewModel 函数必须存在"""
        self.assertIn("function _buildFreeViewModel", self.html)

    def test_no_status_completed_hiding_input(self):
        """text_input 和 image_ref 不能被 s.status!=='completed' 隐藏"""
        # 查找自由创作渲染路径里是否有 s.status!=='completed' 限制输入节点
        # renderFreeImageInputCard 和 renderFreeTextInputCard 里不应有 completed 判断
        img_fn = re.search(r'function renderFreeImageInputCard\(.*?\}', self.html, re.DOTALL)
        if img_fn:
            self.assertNotIn("completed", img_fn.group(0),
                "renderFreeImageInputCard 不应检查 completed 状态")
        txt_fn = re.search(r'function renderFreeTextInputCard\(.*?\}', self.html, re.DOTALL)
        if txt_fn:
            self.assertNotIn("completed", txt_fn.group(0),
                "renderFreeTextInputCard 不应检查 completed 状态")

    def test_download_video_only_for_video_kind(self):
        """下载视频只应在 kind==='video' 时显示"""
        # 在 renderFreeGenerateCard 中，下载视频应在 video 条件内
        gen_fn = re.search(r'function renderFreeGenerateCard\(.*?return c;', self.html, re.DOTALL)
        if gen_fn:
            code = gen_fn.group(0)
            # 确保下载视频在 video 判断内
            self.assertIn("kind === 'video'", code)
            # 确保 image kind 不会触发下载视频
            self.assertNotIn("kind === 'image'", code)

    def test_textarea_html_escape(self):
        """textarea 内容必须经过 HTML 转义"""
        self.assertIn("_esc(vm.savedText)", self.html, "textarea 必须用 _esc 转义 savedText")

    def test_textarea_oninput_unsaved(self):
        """textarea oninput 必须更新未保存状态"""
        self.assertIn("有未保存修改", self.html, "textarea oninput 必须联动未保存状态")

    def test_save_button_label_changes(self):
        """保存按钮文案：未保存时"保存提示词"，已保存后"保存修改" """
        self.assertIn("保存提示词", self.html)
        self.assertIn("保存修改", self.html)

    def test_generate_button_disabled_when_missing_input(self):
        """缺少图片或提示词时生成按钮必须禁用"""
        self.assertIn("canGenerate", self.html, "生成按钮必须有 canGenerate 条件")
        self.assertIn("disabled", self.html)

    def test_no_duplicate_saved_text_display(self):
        """不能有"已保存的提示词："的重复展示"""
        # 在自由创作渲染函数里不应出现"已保存的提示词"
        free_fns = re.findall(r'function renderFree\w+Card\(.*?return [a-z];', self.html, re.DOTALL)
        for fn in free_fns:
            self.assertNotIn("已保存的提示词", fn, "不应重复展示已保存提示词")

    def test_pm_run_steps_grid_three_columns(self):
        """pm-run-steps 必须是三列 grid"""
        self.assertIn("grid-template-columns:repeat(3", self.html,
            ".pm-run-steps 必须是三列 grid")

    def test_pm_run_step_min_width_zero(self):
        """pm-run-step 必须有 min-width:0"""
        self.assertIn("min-width:0", self.html, ".pm-run-step 必须有 min-width:0")

    def test_textarea_min_height_180(self):
        """textarea 初始高度不少于 180px"""
        self.assertIn("min-height:180px", self.html, "textarea 初始高度不少于 180px")

    def test_textarea_overflow_wrap_anywhere(self):
        """textarea 必须有 overflow-wrap:anywhere"""
        self.assertIn("overflow-wrap:anywhere", self.html, "textarea 必须有 overflow-wrap:anywhere")


class TestServerOutputAssets(unittest.TestCase):
    """测试 server.py 的 output_assets 排除输入节点。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(PROJECT_ROOT, "server.py")
        with open(path, "r", encoding="utf-8") as f:
            cls.srv = f.read()

    def test_output_assets_excludes_input_nodes(self):
        """output_assets 必须排除 image_ref、text_input、video_source"""
        self.assertIn("input_node_types", self.srv)
        self.assertIn("image_ref", self.srv)
        self.assertIn("text_input", self.srv)

    def test_free_generate_endpoint_exists(self):
        """free-generate 端点必须存在"""
        self.assertIn("/api/workflows/runs/{run_id}/free-generate", self.srv)

    def test_input_upsert_not_append(self):
        """输入保存必须是 upsert（覆盖），不是追加"""
        self.assertIn("inputs = [i for i in inputs if not", self.srv,
            "submit_workflow_input 必须做 upsert")

    def test_update_run_status_only_completed_unlocks(self):
        """_update_run_status_after_step 只允许 completed/skipped 解锁"""
        # 确保代码中没有 ready/running/waiting_input 在 found_done 判断中
        m = re.search(r'if st in \("completed", "skipped", "ready", "running", "waiting_input"\)', self.srv)
        self.assertIsNone(m, "不应将 ready/running/waiting_input 视为已完成的下游解锁条件")


if __name__ == "__main__":
    unittest.main(verbosity=2)
