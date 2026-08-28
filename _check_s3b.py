with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Find all occurrences of doc["status"] = "created"
marker = 'doc["status"] = "created"'
idx = 0
positions = []
while True:
    pos = content.find(marker, idx)
    if pos == -1:
        break
    positions.append(pos)
    idx = pos + 1

print(f"Found {len(positions)} occurrences of doc[\"status\"] = \"created\"")
for p in positions:
    line_num = content[:p].count('\n') + 1
    # Show surrounding context
    line_start = content.rfind('\n', 0, p) + 1
    line_end = content.find('\n', p)
    line = content[line_start:line_end]
    # Show 3 lines after
    after = content[p:content.find('\n', content.find('\n', p) + 1) + 200]
    print(f"\n  Line {line_num}: {repr(line)}")
    # Show next 4 lines
    next_pos = content.find('\n', p) + 1
    for j in range(4):
        next_end = content.find('\n', next_pos)
        if next_end == -1:
            break
        print(f"  Line {line_num+j+1}: {repr(content[next_pos:next_end])}")
        next_pos = next_end + 1
