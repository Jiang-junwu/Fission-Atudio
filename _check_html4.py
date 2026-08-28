with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

# Find showExecBtn
pos = content.find("if(showExecBtn){")
if pos >= 0:
    chunk = content[pos:pos+500]
    print("=== Current exec button area ===")
    print(chunk[:400])
    print("\n=== Repr ===")
    print(repr(chunk[:400]))

# Also check for execFn
pos2 = content.find("execFn")
if pos2 >= 0:
    print("\nexecFn found at:", pos2)
    print(repr(content[pos2:pos2+100]))
else:
    print("\nexecFn NOT found")
