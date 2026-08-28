with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

# The old exec button pattern (with showExecBtn) shouldn't exist
# Check what the current pmRenderRunDetail button section looks like
pos = content.find("pmFreeGenerate")
if pos >= 0:
    # Find the line start
    line_start = content.rfind("\n", 0, pos) + 1
    # Show 10 lines before and 5 after
    context_start = max(0, pos - 500)
    context_end = min(len(content), pos + 300)
    chunk = content[context_start:context_end]
    print("=== Area around pmFreeGenerate (first occurrence) ===")
    for i, line in enumerate(chunk.split("\n")):
        print(f"  {line}")

# Also check if there are any orphaned/dangling code fragments
# Look for "var execFn" which should NOT be there
if "execFn" in content:
    print("\n!!! execFn found - unexpected !!!")
else:
    print("\nexecFn not present (OK)")

# Check H4 CSS
if ".pm-template-card{min-height:auto" in content:
    print("H4 CSS: OK")
else:
    print("H4 CSS: MISSING")
