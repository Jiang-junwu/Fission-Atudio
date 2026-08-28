with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Check S3 old and new
old3 = '                doc["status"] = "created"\n        output_assets = []'
new3 = '                doc["status"] = "created"\n                doc["updated_at"] = int(time.time())\n                _save_workflow_run(run_id, doc)\n        output_assets = []'

print("old3 in content:", old3 in content)
print("new3 in content:", new3 in content)

# Find the recovery code in get_workflow_run
marker = "# 恢复卡住的 running"
pos = content.find(marker)
# Find the second occurrence (first is in _workflow_run_summary, second in get_workflow_run)
pos2 = content.find(marker, pos + 1)
if pos2 >= 0:
    chunk = content[pos2:pos2+400]
    print("\n=== get_workflow_run recovery ===")
    for i, line in enumerate(chunk.split('\n')):
        print(f"  {repr(line)}")
