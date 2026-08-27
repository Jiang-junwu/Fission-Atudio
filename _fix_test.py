import os

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_rebuild_offline.py")
data = open(path, "r", encoding="utf-8").read()

# Find the old test method and replace it
old_start = data.find("    def test_build_shot_plans_str_seg_maps_to_int_ref")
if old_start == -1:
    print("NOT FOUND")
    exit(1)

# Find the end: next line that starts with a newline + non-space or "# "
remaining = data[old_start:]
lines = remaining.split("\n")
end_idx = 0
for i in range(1, len(lines)):
    stripped = lines[i].lstrip()
    if stripped == "" or lines[i].startswith("        "):
        end_idx = i
    elif stripped.startswith("#") or stripped.startswith("class") or stripped.startswith("if "):
        end_idx = i
        break
    else:
        end_idx = i
        break

old_block = "\n".join(lines[:end_idx])

new_block = '''    def test_build_shot_plans_str_seg_maps_to_int_ref(self):
        """build_shot_plans str shot_id seg maps to int ref shot"""
        from modules.rebuild import build_shot_plans
        from modules.schema import ProductBrief, RewrittenScript, NarrationSegment
        ref_shots = [
            {"shot_id": 1, "start_time": 0, "end_time": 3, "duration": 3},
            {"shot_id": 2, "start_time": 3, "end_time": 8, "duration": 5},
        ]
        script = RewrittenScript(narration_segments=[
            NarrationSegment(shot_id="1", dialogue="D1", subtitle="S1", start=0, end=3,
                             new_scene_description="ns1", subject_action="sa1",
                             product_state="ps1", shot_size="ss1", composition="c1",
                             camera_movement="cm1", visual_change="vc1"),
            NarrationSegment(shot_id="2", dialogue="D2", subtitle="S2", start=3, end=8,
                             new_scene_description="ns2", subject_action="sa2",
                             product_state="ps2", shot_size="ss2", composition="c2",
                             camera_movement="cm2", visual_change="vc2"),
        ])
        plans = build_shot_plans(ref_shots, script, ProductBrief())
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[0]["shot_id"], 1)
        self.assertEqual(plans[1]["shot_id"], 2)
        self.assertEqual(plans[0]["new_scene_description"], "ns1")
        self.assertEqual(plans[0]["dialogue"], "D1")
        self.assertEqual(plans[1]["new_scene_description"], "ns2")
        self.assertEqual(plans[1]["dialogue"], "D2")'''

data = data.replace(old_block, new_block, 1)
open(path, "w", encoding="utf-8").write(data)
print("OK: replaced test method")
