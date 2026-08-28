# -*- coding: utf-8 -*-
"""手动修复一键复刻 run 的 video_source 步骤状态"""
import json, os, sys

run_path = os.path.join(os.environ["APPDATA"], "fission-studio", "data", "temp", 
    "workflow_runs", "cde67eddacc043b886d1bf7b4c4e8747.json")

with open(run_path, "r", encoding="utf-8") as f:
    doc = json.load(f)

# 找 video_source 步骤
for s in doc.get("step_states", []):
    if s.get("node_type") == "video_source":
        # 从 inputs 找对应的视频
        for inp in doc.get("inputs", []):
            if inp.get("step_id") == s.get("step_id") and inp.get("kind") == "video":
                s["status"] = "completed"
                s["completed_at"] = inp.get("submitted_at", 0)
                s["result"] = {
                    "asset_id": inp.get("asset_id", ""),
                    "kind": "video",
                    "url": inp.get("url", ""),
                    "name": inp.get("filename", ""),
                }
                s["error"] = None
                print(f"Fixed video_source step: {s['step_id']} -> completed")
                break
        break

# 解锁下游
def _update_status(doc):
    step_states = doc.get("step_states") or []
    found_done = False
    for s in step_states:
        st = s.get("status", "pending")
        if st in ("completed", "skipped"):
            found_done = True
            continue
        if st == "pending" and found_done:
            s["status"] = "ready"
            break

_update_status(doc)
doc["updated_at"] = int(__import__("time").time())

with open(run_path, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=2)

# 打印最终状态
for s in doc.get("step_states", []):
    print(f"  {s.get('node_type','')} | {s.get('label','')} | {s.get('status','')}")
print("DONE")
