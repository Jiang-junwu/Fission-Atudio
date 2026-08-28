# -*- coding: utf-8 -*-
with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    html = f.read()

# Check H1: exec button
h1_new = "var execFn = isFreeCreate ? 'pmFreeGenerate' : 'pmExecuteStep';"
print("H1 (execFn):", "OK" if h1_new in html else "MISSING")

# Check H4: CSS
h4_new = ".pm-template-card{min-height:auto!important;height:250px"
print("H4 (CSS):", "OK" if h4_new in html else "MISSING")

# Check the free-generate endpoint reference in HTML
print("free-generate ref:", "OK" if "free-generate" in html else "MISSING")
