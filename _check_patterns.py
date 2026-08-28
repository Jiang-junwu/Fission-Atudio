import sys
sys.path.insert(0, r'D:\projects\fission-studio')
with open(r'D:\projects\fission-studio\server.py', 'r', encoding='utf-8') as f:
    srv = f.read()
with open(r'D:\projects\fission-studio\static\index.html', 'r', encoding='utf-8') as f:
    html = f.read()

patterns = {
    'srv_summary': '''def _workflow_run_summary(run_id, doc):
    return {
        "run_id": run_id,
        "workflow_id": doc.get("workflow_id", ""),
        "workflow_name": doc.get("workflow_name", ""),
        "workflow_version": doc.get("workflow_version", 1),
        "owner_id": doc.get("owner_id", ""),
        "workflow_mode": doc.get("workflow_mode", "manual"),
        "status": doc.get("status", "created"),
        "created_at": doc.get("created_at", 0),
        "updated_at": doc.get("updated_at", 0),
    }''',
    'srv_found_done': '''            if st in ("completed", "skipped", "ready", "running", "waiting_input"):
                found_done = True
                continue''',
    'srv_list_runs': '''        with WORKFLOW_RUN_LOCK:
            for path in WORKFLOW_RUN_DIR.glob("*.json"):
                try:
                    with path.open("r", encoding="utf-8") as handle:
                        doc = json.load(handle)
                    if doc.get("owner_id") == owner_id:
                        runs.append(_workflow_run_summary(path.stem, doc))
                except Exception:
                    continue
        runs.sort(key=lambda item: item.get("created_at", 0), reverse=True)''',
    'srv_get_run_recover': '''                doc["status"] = "created"
        output_assets = []
        for s in doc.get("step_states") or []:''',
    'srv_exec_created': '''        if doc.get("status") == "created":
            return {"status": "error", "message": "请先点击开始执行"}''',
    'srv_idempotency': '''                # 幂等：检查同一 step_id 是否已有同类型输入
                existing_inputs = doc.get("inputs") or []
                for ei in existing_inputs:
                    if ei.get("step_id") == step_id and ei.get("kind") == kind:
                        return {"status": "ok", "input": ei}
                input_entry["kind"] = kind''',
    'srv_append': '''            doc.setdefault("inputs", []).append(input_entry)
            doc["updated_at"] = int(time.time())
            _save_workflow_run(run_id, doc)
        return {"status": "ok", "input": input_entry}''',
    'srv_delete_end': '''        return {"status": "ok"}
    except Exception as error:
        return {"status": "error", "message": str(error)}



# ============================================================
# 工作流详情与版本（{workflow_id} 路由放在 runs 之后避免路径冲突）''',
    'html_exec_btn': '''      if(showExecBtn){
        cardContent+='<div style="margin-top:8px"><button class="cv-tb-btn" style="font-size:12px;padding:6px 14px;border-color:#7ee3b8;color:#7ee3b8" onclick="pmExecuteStep(\\'\\'+rid+\\'\\',\\'\\'+s.step_id+\\'\\')">'+btnLabel+'</button></div>';
      }''',
    'html_pmexec': '''async function pmExecuteStep(rid,stepId){
  try{
    var r=await fetch('/api/workflows/runs/'+rid+'/steps/'+stepId+'/execute',{method:'POST'}).then(r=>r.json());
    if(r&&r.status==='ok'){ pmRenderRunDetail(rid); }
    else { toast((r&&r.message)||'执行失败'); }
  }catch(e){ toast('执行失败：'+e.message); }
}''',
    'html_loadruns': '''async function pmLoadRuns(){
  var el=document.getElementById('pmTabContent'); if(!el) return;
  el.innerHTML='<div style="text-align:center;color:var(--muted);padding:60px 0;font-size:14px">正在加载…</div>';
  try{
    var r=await fetch('/api/workflows/runs').then(r=>r.json());
    var runs=(r&&r.runs)||[];
    if(!runs.length){ el.innerHTML='<div style="text-align:center;color:var(--muted);padding:60px 0;font-size:14px">暂无运行记录</div>'; return; }
    var statusColors={created:'#9ea2c4',running:'#7ee3b8',completed:'#7ee3b8',failed:'#ff6b6b'};
    var statusLabels={created:'待启动',running:'执行中',completed:'已完成',failed:'失败'};
    el.innerHTML='<div class="grid-2">'+runs.map(run=>{
      var ts=run.created_at?new Date(run.created_at*1000).toLocaleString('zh-CN'):'';
      return '<div class="task-item" style="cursor:pointer" onclick="pmShowRunDetail(\\'\\'+run.run_id+\\'\\')">'+
        '<div style="display:flex;justify-content:space-between;align-items:center">'+
        '<strong>运行 #'+run.run_id.slice(0,8)+'</strong>'+
        '<span class="tag" style="color:'+(statusColors[run.status]||'#9ea2c4')+';background:var(--soft)">'+(statusLabels[run.status]||run.status)+'</span>'+
        '</div>'+
        '<small>'+ts+' · v'+(run.workflow_version||1)+'</small>'+
        '</div>';
    }).join('')+'</div>';
  }catch(e){ el.innerHTML='<div style="color:#e74c3c;padding:20px;font-size:13px">加载失败：'+e.message+'</div>'; }
}''',
    'html_css': '''.wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}''',
}

for name, pat in patterns.items():
    target = srv if name.startswith('srv') else html
    count = target.count(pat)
    status = 'OK' if count == 1 else ('MISSING' if count == 0 else f'DUPLICATE({count})')
    print(f'{name}: {status}')
