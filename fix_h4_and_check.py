# -*- coding: utf-8 -*-
"""Re-apply H4 CSS fix and create the final script file."""
import os

# --- Fix H4 CSS in index.html ---
HTML = r"D:\projects\fission-studio\static\index.html"
with open(HTML, "r", encoding="utf-8") as f:
    html = f.read()

old_css = ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}"
new_css = (
    ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}\n"
    ".pm-template-card{min-height:auto!important;height:250px!important;max-height:270px!important}\n"
    ".pm-template-card .wf-preview{height:60px!important;min-height:60px!important;flex:0 0 60px!important}"
)

if ".pm-template-card{min-height:auto" in html:
    print("H4 CSS: Already present")
elif old_css in html:
    html = html.replace(old_css, new_css, 1)
    with open(HTML, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(html)
    print("H4 CSS: Applied")
else:
    print("H4 CSS: FAILED - could not find .wf-card:hover")

# --- Verify ---
with open(HTML, "r", encoding="utf-8") as f:
    html2 = f.read()
print("H4 CSS verified:", ".pm-template-card{min-height:auto" in html2)

# --- Now read the current _fix_free_create_final.py if it exists ---
SCRIPT = r"D:\projects\fission-studio\_fix_free_create_final.py"
print("Script exists:", os.path.isfile(SCRIPT))
