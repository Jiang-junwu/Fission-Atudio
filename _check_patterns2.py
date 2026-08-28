import sys

with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    srv = f.read()
with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    html = f.read()

# Check srv_summary - find the function and show repr of surrounding lines
def show_context(content, search_str, label, lines_before=2, lines_after=15):
    pos = content.find(search_str)
    if pos == -1:
        # Try to find a unique substring
        short = search_str.split('\n')[0][:40]
        pos2 = content.find(short)
        if pos2 >= 0:
            start = max(0, pos2 - 50)
            end = min(len(content), pos2 + 200)
            print(f'=== {label}: substring found at {pos2}, showing repr ===')
            print(repr(content[pos2:pos2+300]))
        else:
            print(f'=== {label}: NOT FOUND even substring ===')
        return
    print(f'=== {label}: found at {pos} ===')

# Check each missing pattern
show_context(srv, 'def _workflow_run_summary(run_id, doc):', 'srv_summary')
show_context(srv, 'if st in ("completed", "skipped", "ready", "running", "waiting_input"):', 'srv_found_done')
show_context(srv, '请先点击开始执行', 'srv_exec_created')
show_context(srv, '幂等：检查同一 step_id', 'srv_idempotency')
show_context(srv, 'doc.setdefault("inputs", []).append(input_entry)', 'srv_append')
show_context(html, 'if(showExecBtn){', 'html_exec_btn')
show_context(html, 'async function pmLoadRuns()', 'html_loadruns')
