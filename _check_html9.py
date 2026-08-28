with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

# Check critical CSS and HTML elements
checks = [
    ".wf-card:hover",
    ".wf-card{",
    ".pm-template-card",
    "min-height:360px",
    "min-height:auto",
    "pm-template-badge",
    "wf-preview",
    "grid-2",
    "task-item",
]
for c in checks:
    count = content.count(c)
    pos = content.find(c)
    line = content[:pos].count("\n") + 1 if pos >= 0 else -1
    print(f"{c}: count={count}, line={line}")

# Show the CSS area
pos = content.find(".wf-card{")
if pos >= 0:
    chunk = content[pos:pos+500]
    print("\n=== CSS area ===")
    for i, line in enumerate(chunk.split("\n")):
        print(f"  {line}")
