with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Print exact content of key sections
print('=== _workflow_run_summary (4233-4245) ===')
for i in range(4232, 4245):
    print(repr(lines[i]))

print('\n=== _update_run_status_after_step found_done (4886-4896) ===')
for i in range(4885, 4896):
    print(repr(lines[i]))

print('\n=== execute_workflow_step created check (5300-5310) ===')
for i in range(5299, 5312):
    print(repr(lines[i]))

print('\n=== submit_workflow_input full (5351-5440) ===')
for i in range(5350, 5440):
    print(repr(lines[i]))
