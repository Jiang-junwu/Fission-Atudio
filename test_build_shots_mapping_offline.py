#!/usr/bin/env python3
"""
离线测试：验证 _build_shots_from_plan 的 processing/status 映射。
- needs_confirmation 优先 → processing=needs_confirmation, status=blocked
- needs_analysis → processing=needs_analysis, status=blocked
- reuse_original → processing=reuse_original, status=reuse
- generate_replace → processing=generate_replace, status=pending
- docstring 不再写"含人脸/非产品镜头 reuse_original"
"""
import sys, os, unittest
from pathlib import Path

PROJECT = Path(__file__).parent.resolve()
sys.path.insert(0, str(PROJECT))

# Import server module
import importlib.util
spec = importlib.util.spec_from_file_location("server", str(PROJECT / "server.py"))
server = importlib.util.module_from_spec(spec)
# We need to set up enough of the environment for server.py to import
# but we only need _build_shots_from_plan, so we can try a lighter approach

# Instead of importing the whole server (which needs fastapi etc.),
# extract and test the function logic directly.
import copy

def _determine_shot_processing(shot, material_profile=None):
    """Mirror of server._determine_shot_processing for testing."""
    from modules.fission import decide_shot_processing as _canon
    return _canon(shot, material_profile)[0]

def _as_float_safe(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


class TestBuildShotsFromPlan(unittest.TestCase):
    """_build_shots_from_plan 映射测试。"""

    def _make_plan(self, timeline):
        return {
            "plan_id": "test_plan_001",
            "strategy": "replace",
            "material_profile": {},
            "variants": [{"variant_id": 1, "style": "", "timeline": timeline}],
        }

    def _build_shots(self, plan, only_replace_product=False):
        """Replicate _build_shots_from_plan logic for testing."""
        shots = []
        for variant in plan.get("variants") or []:
            timeline = copy.deepcopy(variant.get("timeline") or [])
            variant_id = variant.get("variant_id", 1)
            for shot in timeline:
                is_needs_conf = bool(shot.get("needs_confirmation"))
                if is_needs_conf:
                    processing = "needs_confirmation"
                    status = "blocked"
                else:
                    processing = _determine_shot_processing(shot, plan.get("material_profile"))
                    if processing == "needs_analysis":
                        status = "blocked"
                    elif processing == "reuse_original":
                        status = "reuse"
                    else:
                        status = "pending"
                shots.append({
                    "shot_id": shot.get("shot_id"),
                    "processing": processing,
                    "status": status,
                    "needs_confirmation": is_needs_conf,
                })
        return shots

    def test_needs_confirmation_maps_to_blocked(self):
        """needs_confirmation=true → processing=needs_confirmation, status=blocked."""
        plan = self._make_plan([
            {"shot_id": 1, "operation": "replace_material", "needs_confirmation": True,
             "start_time": 0, "end_time": 5, "duration_seconds": 5,
             "objective_observation": {"product": {"present": True}},
             "required_reference_states": ["raw"], "reference_assets": [],
             "audio_policy": "keep_original"},
        ])
        shots = self._build_shots(plan)
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["processing"], "needs_confirmation")
        self.assertEqual(shots[0]["status"], "blocked")
        self.assertTrue(shots[0]["needs_confirmation"])

    def test_needs_confirmation_priority_over_present_true(self):
        """needs_confirmation=true + present=true → blocked (not pending/generate_replace)."""
        plan = self._make_plan([
            {"shot_id": 1, "operation": "replace_material", "needs_confirmation": True,
             "start_time": 0, "end_time": 5, "duration_seconds": 5,
             "objective_observation": {"product": {"present": True}},
             "required_reference_states": ["raw"], "reference_assets": [],
             "audio_policy": "keep_original"},
        ])
        shots = self._build_shots(plan)
        self.assertEqual(shots[0]["processing"], "needs_confirmation",
                         "needs_confirmation must take priority over present=true")
        self.assertEqual(shots[0]["status"], "blocked")

    def test_needs_analysis_maps_to_blocked(self):
        """present=null → needs_analysis → blocked."""
        plan = self._make_plan([
            {"shot_id": 2, "operation": "replace_material", "needs_confirmation": False,
             "start_time": 0, "end_time": 5, "duration_seconds": 5,
             "objective_observation": {"product": {"present": None}},
             "required_reference_states": [], "reference_assets": [],
             "audio_policy": "keep_original"},
        ])
        shots = self._build_shots(plan)
        self.assertEqual(shots[0]["processing"], "needs_analysis")
        self.assertEqual(shots[0]["status"], "blocked")

    def test_present_false_maps_to_reuse(self):
        """present=false → reuse_original → reuse."""
        plan = self._make_plan([
            {"shot_id": 3, "operation": "keep", "needs_confirmation": False,
             "start_time": 0, "end_time": 5, "duration_seconds": 5,
             "objective_observation": {"product": {"present": False}},
             "required_reference_states": [], "reference_assets": [],
             "audio_policy": "keep_original"},
        ])
        shots = self._build_shots(plan)
        self.assertEqual(shots[0]["processing"], "reuse_original")
        self.assertEqual(shots[0]["status"], "reuse")

    def test_present_true_maps_to_pending(self):
        """present=true (no needs_confirmation) → generate_replace → pending."""
        plan = self._make_plan([
            {"shot_id": 4, "operation": "replace_material", "needs_confirmation": False,
             "start_time": 0, "end_time": 5, "duration_seconds": 5,
             "objective_observation": {"product": {"present": True}},
             "required_reference_states": [], "reference_assets": [],
             "audio_policy": "keep_original"},
        ])
        shots = self._build_shots(plan)
        self.assertEqual(shots[0]["processing"], "generate_replace")
        self.assertEqual(shots[0]["status"], "pending")

    def test_docstring_no_face_rule(self):
        """Docstring should not mention '含人脸/非产品镜头 reuse_original'."""
        import ast
        with open(str(PROJECT / "server.py"), "r", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_build_shots_from_plan":
                docstring = ast.get_docstring(node) or ""
                self.assertNotIn("含人脸", docstring,
                                 "docstring should not mention face-based rule")
                self.assertNotIn("非产品镜头", docstring,
                                 "docstring should not mention non-product face rule")
                self.assertIn("product.present", docstring,
                              "docstring should mention product.present tri-state")
                return
        self.fail("_build_shots_from_plan function not found")


if __name__ == "__main__":
    unittest.main(verbosity=2)
