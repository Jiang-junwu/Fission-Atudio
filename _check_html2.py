with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    lines = f.readlines()
print(f'Total lines: {len(lines)}')

# Find pmFreeGenerate function
for i, line in enumerate(lines):
    if 'pmFreeGenerate' in line:
        print(f'L{i+1}: {line.rstrip()}')

# Find the exec button in pmRenderRunDetail
for i, line in enumerate(lines):
    if 'showExecBtn' in line:
        print(f'L{i+1}: {line.rstrip()}')
    if 'execFn' in line or ('pmFreeGenerate' in line and 'onclick' in line):
        print(f'L{i+1}: {line.rstrip()}')

# Find pm-template-card CSS
for i, line in enumerate(lines):
    if 'pm-template-card' in line and ('.pm-template-card' in line or 'height' in line or 'min-height' in line):
        print(f'L{i+1}: {line.rstrip()}')

# Show CSS around line 315
print('\n=== CSS around min-height:360px ===')
for i in range(312, 325):
    if i < len(lines):
        print(f'L{i+1}: {repr(lines[i].rstrip())}')

# Show full pmLoadRuns
print('\n=== pmLoadRuns ===')
pos_start = None
for i, line in enumerate(lines):
    if 'async function pmLoadRuns()' in line:
        pos_start = i
        break
if pos_start:
    for i in range(pos_start, min(pos_start+40, len(lines))):
        print(f'L{i+1}: {lines[i].rstrip()}')
        if lines[i].strip() == '}' and i > pos_start + 3:
            break
