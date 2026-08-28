with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Show lines around 2062
for i in range(2059, 2067):
    print(f'L{i+1}: {repr(lines[i])}')
