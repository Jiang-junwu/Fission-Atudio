with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

# Find "再次生成" which was near the exec button
pos = content.find("再次生成")
if pos >= 0:
    chunk = content[max(0,pos-500):pos+200]
    print("=== Around 再次生成 ===")
    print(repr(chunk))

# Find pmFreeGenerate occurrences
idx = 0
while True:
    pos = content.find("pmFreeGenerate", idx)
    if pos == -1:
        break
    line = content[:pos].count("\n") + 1
    context = content[max(0,pos-30):pos+80]
    print(f"\npmFreeGenerate at line {line}: {repr(context)}")
    idx = pos + 1
