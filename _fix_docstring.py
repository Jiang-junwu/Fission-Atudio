# -*- coding: utf-8 -*-
with open(r"D:\projects\fission-studio\server.py", "r", encoding="utf-8") as f:
    content = f.read()

# Find the broken docstring line
bad = '    ""\\"'
pos = content.find(bad)
if pos >= 0:
    # Find the full line
    line_start = content.rfind("\n", 0, pos) + 1
    line_end = content.find("\n", pos)
    bad_line = content[line_start:line_end]
    print("Found bad line:", repr(bad_line))
    # Replace the bad docstring opener
    good_line = bad_line.replace('""\\"', '"""', 1)
    print("Fixed line: ", repr(good_line))
    content = content[:line_start] + good_line + content[line_end:]
    with open(r"D:\projects\fission-studio\server.py", "w", encoding="utf-8", newline="\r\n") as f:
        f.write(content)
    print("Fixed!")
else:
    print("Bad pattern not found - checking alternatives")
    # Try to find it
    pos2 = content.find("free_generate_video")
    if pos2 >= 0:
        chunk = content[pos2:pos2+300]
        print("Context:", repr(chunk[:200]))
