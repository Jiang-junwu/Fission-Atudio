with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    srv = f.read()

checks = {
    'srv_run_summary_end': '''        "current_stage": current_stage,
    }''',
    'srv_get_run_recover': '''                doc["status"] = "created"
        output_assets = []''',
    'srv_submit_unlock': '''            # 解锁下游
            _update_run_status_after_step(doc)
            doc["updated_at"] = int(time.time())
            _save_workflow_run(run_id, doc)
        return {"status": "ok", "input": input_entry}''',
    'srv_delete_end': '''        return {"status": "ok"}
    except Exception as error:
        return {"status": "error", "message": str(error)}



# ============================================================
# 工作流详情与版本（{workflow_id} 路由放在 runs 之后避免路径冲突）''',
}

for name, pat in checks.items():
    count = srv.count(pat)
    print(f'{name}: {"OK" if count == 1 else "MISSING" if count == 0 else f"DUP({count})"}')

with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    html = f.read()

html_checks = {
    'html_exec_btn': """      if(showExecBtn){
        cardContent+='<div style="margin-top:8px"><button class="cv-tb-btn" style="font-size:12px;padding:6px 14px;border-color:#7ee3b8;color:#7ee3b8" onclick="pmExecuteStep(\\'\\'+rid+\\'\\',\\'\\'+s.step_id+\\'\\')">'+btnLabel+'</button></div>';
      }""",
}
for name, pat in html_checks.items():
    count = html.count(pat)
    print(f'{name}: {"OK" if count == 1 else "MISSING" if count == 0 else f"DUP({count})"}')
