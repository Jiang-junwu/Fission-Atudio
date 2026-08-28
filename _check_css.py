with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    lines = f.readlines()

# Show lines 305-325 (CSS area)
print("=== CSS lines 305-325 ===")
for i in range(304, min(325, len(lines))):
    print(f"L{i+1}: {repr(lines[i].rstrip())}")
