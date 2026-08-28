# -*- coding: utf-8 -*-
"""Fix the CSS damage and apply S3, then create the final script."""

# --- Fix HTML CSS ---
with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    html = f.read()

# Fix the empty lines after .wf-card:hover
old_css = ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}\n\n\n.wf-header"
new_css = (
    ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}\n"
    ".pm-template-card{min-height:auto!important;height:250px!important;max-height:270px!important}\n"
    ".pm-template-card .wf-preview{height:60px!important;min-height:60px!important;flex:0 0 60px!important}\n"
    ".wf-header"
)
if old_css in html:
    html = html.replace(old_css, new_css, 1)
    print("HTML CSS: Fixed (replaced empty lines with pm-template-card rules)")
elif ".pm-template-card{min-height:auto!important;height:250px" in html:
    print("HTML CSS: Already fixed")
else:
    print("HTML CSS: WARNING - could not find pattern to fix")

# Also fix line 309 if it still has the minimal override
old_309 = ".pm-template-card{max-height:none}"
if old_309 in html:
    html = html.replace(old_309, ".pm-template-card{max-height:none;overflow:hidden}", 1)
    print("HTML CSS line 309: Updated")

with open(r"D:\projects\fission-studio\static\index.html", "w", encoding="utf-8", newline="\r\n") as f:
    f.write(html)

# --- Apply S3 to server.py ---
with open(r"D:\projects\fission-studio\server.py", "r", encoding="utf-8") as f:
    srv = f.read()

s3_old = '                doc["status"] = "created"\n        input_node_types = {"image_ref", "text_input", "video_ref", "video_source"}'
s3_new = '                doc["status"] = "created"\n                doc["updated_at"] = int(time.time())\n                _save_workflow_run(run_id, doc)\n        input_node_types = {"image_ref", "text_input", "video_ref", "video_source"}'

if s3_new in srv:
    print("S3: Already applied")
elif s3_old in srv:
    srv = srv.replace(s3_old, s3_new, 1)
    print("S3: Applied")
    with open(r"D:\projects\fission-studio\server.py", "w", encoding="utf-8", newline="\r\n") as f:
        f.write(srv)
else:
    print("S3: FAILED - pattern not found")

# --- Verify ---
import py_compile
py_compile.compile(r"D:\projects\fission-studio\server.py", doraise=True)
print("server.py: syntax OK")

# Verify CSS
with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    html2 = f.read()
assert ".pm-template-card{min-height:auto!important;height:250px" in html2, "CSS still missing!"
print("index.html: CSS verified OK")
