with open(r"D:\projects\fission-studio\static\index.html", "r", encoding="utf-8") as f:
    content = f.read()

# Check key function integrity
for fn in ["pmRenderRunDetail", "pmLoadRuns", "pmExecuteStep", "pmFreeGenerate",
           "pmStartRun", "pmRetryStep", "pmSubmitText", "pmUploadInput",
           "pmShowRunDetail", "pmRemoveInput"]:
    count = content.count(fn)
    pos = content.find(fn)
    line = content[:pos].count("\n") + 1 if pos >= 0 else -1
    print(f"{fn}: count={count}, line={line}")

# Check for corrupted areas - look for the old exec button pattern
old_btn_marker = "pmExecuteStep(\\''+rid"
pos = content.find(old_btn_marker)
print(f"\nOld exec button marker: {'found at ' + str(pos) if pos >= 0 else 'NOT found'}")

# Check for the execFn line
execfn = "var execFn"
print(f"execFn: {'found' if execfn in content else 'NOT found'}")

# Show the pmRenderRunDetail function area
pos = content.find("async function pmRenderRunDetail")
if pos >= 0:
    # Find the next function
    next_fn = content.find("async function", pos + 100)
    if next_fn < 0:
        next_fn = pos + 5000
    func_text = content[pos:next_fn]
    print(f"\npmRenderRunDetail length: {len(func_text)} chars, {func_text.count(chr(10))} lines")
    # Check for balanced braces
    opens = func_text.count("{")
    closes = func_text.count("}")
    print(f"Braces: {{ = {opens}, }} = {closes}")
