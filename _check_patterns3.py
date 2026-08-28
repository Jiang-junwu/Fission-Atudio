with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Line 4875 (0-indexed: 4874)
for ln in [4874, 4875, 4876, 5366, 5367, 5368, 5369, 5370, 5371, 5401, 5402, 5403]:
    if ln < len(lines):
        print(f'L{ln+1}: {repr(lines[ln])}')

print('--- search for found_done ---')
for i, line in enumerate(lines):
    if 'found_done' in line and 'in (' in line:
        print(f'L{i+1}: {repr(line)}')
    if 'found_done' in line and 'continue' in line:
        print(f'L{i+1}: {repr(line)}')

print('--- search for append(input_entry) ---')
for i, line in enumerate(lines):
    if 'append(input_entry)' in line:
        print(f'L{i+1}: {repr(line)}')

print('--- search for idempotency ---')
for i, line in enumerate(lines):
    if '幂等' in line:
        print(f'L{i+1}: {repr(line)}')
