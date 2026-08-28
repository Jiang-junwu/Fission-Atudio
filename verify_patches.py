# -*- coding: utf-8 -*-
import py_compile

py_compile.compile(r"D:\projects\fission-studio\server.py", doraise=True)
print("server.py: syntax OK")

with open(r"D:\projects\fission-studio\server.py", "r", encoding="utf-8") as f:
    srv = f.read()
with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    html = f.read()

checks = [
    ("S1", '@app.post("/api/workflows/runs/{run_id}/free-generate")' in srv),
    ("S2", '"step_states": doc.get("step_states") or [],' in srv),
    ("S3", '_save_workflow_run(run_id, doc)\n        input_node_types' in srv),
    ("S4", "# upsert:" in srv),
    ("S5", '_input_steps = [s for s in doc.get("step_states")' in srv),
    ("S6", 'if st in ("completed", "skipped"):' in srv),
    ("S7", 'if doc.get("owner_id") != owner_id:' in srv),
    ("S8", 'is_free_create and target_step' in srv),
    ("H1", "pmFreeGenerate(" in html),
    ("H2", "async function pmFreeGenerate" in html),
    ("H3", "\u53ef\u751f\u6210" in html),
    ("H4", ".pm-template-card{min-height:auto" in html),
]

for name, ok in checks:
    print(f"  {name}: {'OK' if ok else 'FAIL'}")
print(f"\nResult: {'ALL OK' if all(ok for _, ok in checks) else 'SOME FAILED'}")
