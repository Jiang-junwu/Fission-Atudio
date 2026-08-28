with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    lines = f.readlines()

for i in range(2066, 2072):
    print(f'L{i+1}: {repr(lines[i])}')
