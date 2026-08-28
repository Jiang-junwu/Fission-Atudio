with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

for term in ["showExecBtn", "execFn", "pmExecuteStep", "pmFreeGenerate", "btnLabel", "生成视频"]:
    count = content.count(term)
    pos = content.find(term)
    line = content[:pos].count("\n") + 1 if pos >= 0 else -1
    print(f"{term}: count={count}, first_line={line}")

# Show around btnLabel
pos = content.find("btnLabel")
if pos >= 0:
    chunk = content[max(0,pos-100):pos+200]
    print("\n=== Around btnLabel ===")
    print(repr(chunk))
