with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()
print(f'Total lines: {len(lines)}')

# Find key markers
for i, line in enumerate(lines):
    if 'def _workflow_run_summary' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'def _update_run_status_after_step' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'async def list_workflow_runs' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'async def get_workflow_run' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'async def execute_workflow_step' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'async def submit_workflow_input' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'async def delete_workflow_input' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'append(input_entry)' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if '请先点击开始执行' in line:
        print(f'L{i+1}: {repr(line.rstrip())}')
    if 'found_done' in line and ('completed' in line or 'skipped' in line):
        print(f'L{i+1}: {repr(line.rstrip())}')
