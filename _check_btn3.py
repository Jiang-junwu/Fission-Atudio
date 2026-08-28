with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    content = f.read()

# Find the exec button line
marker = "if(showExecBtn){"
pos = content.find(marker)
# Find the next line
line_start = content.find('\n', pos) + 1
line_end = content.find('\n', line_start)
actual_line = content[line_start:line_end]
print("=== Actual line content (between newlines) ===")
print(actual_line)
print("=== Length ===")
print(len(actual_line))

# Now let's also write it to a file for comparison
with open(r'D:\projects\fission-studio\_exec_btn_line.txt', 'w', encoding='utf-8') as f:
    f.write(actual_line)
