"""
Add prompt display to workbench shot cards.

1. canvas.actions.js: Extract prompt fields from plan timeline shots into generationShots
2. canvas.view.js: Add collapsible prompt panel at bottom of each shot card
3. canvas.css: Add styles for prompt panel
"""
import os

BASE = r"D:\AI\Claude\应用\爆款学习\新建文件夹\爆款复刻平台"

# ============================================================
# 1. canvas.actions.js: Add prompt fields to generationShots
# ============================================================
path = os.path.join(BASE, "frontend", "src", "canvas.actions.js")
with open(path, "r", encoding="utf-8-sig") as f:
    t = f.read()

# Add prompt fields to the gs object in the syncWorkbench function
old_gs = '''      var gs = {
        shot_id: shot.shot_id,
        start_time: shot.start_time || 0,
        end_time: shot.end_time || 0,
        duration: shot.duration_seconds || shot.duration || 0,
        time_range: _shotTimeRange(shot),
        processing: processing,
        operation: shot.operation || "keep",
        status: preserveResult ? (old.status || "generated")
             : (preserveRunning ? (old.status || "执行中…") : _shotStatusValue(processing)),
        visual_summary: (origShot.visual_summary || "").slice(0, 200),
        thumbnail_url: origShot.thumbnail_url || "",
        objective_observation: shot.objective_observation || {},
        target_material: shot.target_material || "",
        target_state_label: shot.target_state_label || "",
        _mat_is_material: ((shot.material_analysis || {}).is_material_shot) || false,
        needs_confirmation: !!shot.needs_confirmation,
        needs_analysis: processing === "needs_analysis",
        required_reference_states: shot.required_reference_states || [],
        reason: shot.reason || "",
        plan_id: planId,
        generation_signature: sig,
      };'''

new_gs = '''      var gs = {
        shot_id: shot.shot_id,
        start_time: shot.start_time || 0,
        end_time: shot.end_time || 0,
        duration: shot.duration_seconds || shot.duration || 0,
        time_range: _shotTimeRange(shot),
        processing: processing,
        operation: shot.operation || "keep",
        status: preserveResult ? (old.status || "generated")
             : (preserveRunning ? (old.status || "执行中…") : _shotStatusValue(processing)),
        visual_summary: (origShot.visual_summary || "").slice(0, 200),
        thumbnail_url: origShot.thumbnail_url || "",
        objective_observation: shot.objective_observation || {},
        target_material: shot.target_material || "",
        target_state_label: shot.target_state_label || "",
        _mat_is_material: ((shot.material_analysis || {}).is_material_shot) || false,
        needs_confirmation: !!shot.needs_confirmation,
        needs_analysis: processing === "needs_analysis",
        required_reference_states: shot.required_reference_states || [],
        reason: shot.reason || "",
        plan_id: planId,
        generation_signature: sig,
        // 提示词
        prompt_cn: shot.prompt_cn || (shot.replication||{}).prompt_cn || "",
        prompt_en: shot.prompt_en || (shot.replication||{}).prompt_en || "",
        negative_prompt: shot.negative_prompt || (shot.replication||{}).negative_prompt || "",
        shot_description: shot.description || (shot.objective_observation||{}).summary || "",
      };'''

t = t.replace(old_gs, new_gs)

# Also save prompt from result when shot generation completes
old_result = '''    gs.result_ref = result.result_ref || "";
    gs.result_url = result.result_url || "";
    gs.processing = proc;
    gs.actual_provider = provider;
    gs.actual_model = result.actual_model || job.actual_model || "";
    gs.task_id = result.task_id || job.task_id || "";
    gs.error = null;
    _updateGenShot(wbNode, gs);'''

new_result = '''    gs.result_ref = result.result_ref || "";
    gs.result_url = result.result_url || "";
    gs.processing = proc;
    gs.actual_provider = provider;
    gs.actual_model = result.actual_model || job.actual_model || "";
    gs.task_id = result.task_id || job.task_id || "";
    gs.error = null;
    // 保存生成时使用的提示词
    if(result.generation_prompt){ gs.video_generation_prompt = result.generation_prompt; }
    if(result.negative_prompt){ gs.video_negative_prompt = result.negative_prompt; }
    _updateGenShot(wbNode, gs);'''

t = t.replace(old_result, new_result)

with open(path, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("canvas.actions.js: prompt fields added to generationShots")

# ============================================================
# 2. canvas.view.js: Add collapsible prompt panel
# ============================================================
path2 = os.path.join(BASE, "frontend", "src", "canvas.view.js")
with open(path2, "r", encoding="utf-8-sig") as f:
    t2 = f.read()

# Add prompt panel before the return statement in renderGenShotCard
old_return = '''    card.appendChild(acts);
    return card;
  }

  // 向后兼容'''

new_return = '''    card.appendChild(acts);

    // === 提示词面板（可折叠） ===
    var hasPrompt = gs.prompt_cn || gs.prompt_en || gs.video_generation_prompt || gs.shot_description;
    if(hasPrompt){
      var promptToggle=Canvas.h("div",{class:"cv-wb-gen-prompt-toggle",onclick:function(ev){
        ev.stopPropagation();
        var panel=this.nextElementSibling;
        if(panel.style.display==="none"){ panel.style.display="block"; this.textContent="📋 提示词 ▼"; }
        else { panel.style.display="none"; this.textContent="📋 提示词 ▶"; }
      }},"📋 提示词 ▶");
      var promptPanel=Canvas.h("div",{class:"cv-wb-gen-prompt-panel",style:"display:none"});
      // 视频生成提示词（优先展示生成时实际使用的）
      var videoPrompt=gs.video_generation_prompt||gs.prompt_cn||"";
      if(videoPrompt){
        promptPanel.appendChild(Canvas.h("div",{class:"cv-wb-gen-prompt-label"},"视频生成提示词"));
        var vpArea=Canvas.h("textarea",{class:"cv-wb-gen-prompt-text",readonly:true,rows:3});
        vpArea.value=String(videoPrompt).slice(0,500);
        vpArea.title="点击复制";
        vpArea.style.cursor="pointer";
        vpArea.onclick=function(ev){ev.stopPropagation();try{navigator.clipboard&&navigator.clipboard.writeText(vpArea.value);Canvas.toast("提示词已复制","ok",1500);}catch(_){}};
        promptPanel.appendChild(vpArea);
      }
      // 负面提示词
      var negPrompt=gs.video_negative_prompt||gs.negative_prompt||"";
      if(negPrompt){
        promptPanel.appendChild(Canvas.h("div",{class:"cv-wb-gen-prompt-label",style:"margin-top:6px"},"负面提示词"));
        var npArea=Canvas.h("textarea",{class:"cv-wb-gen-prompt-text",readonly:true,rows:2});
        npArea.value=String(negPrompt).slice(0,300);
        npArea.onclick=function(ev){ev.stopPropagation();try{navigator.clipboard&&navigator.clipboard.writeText(npArea.value);Canvas.toast("已复制","ok",1500);}catch(_){}};
        promptPanel.appendChild(npArea);
      }
      // 画面描述（AI拆解）
      if(gs.shot_description && gs.shot_description!==videoPrompt){
        promptPanel.appendChild(Canvas.h("div",{class:"cv-wb-gen-prompt-label",style:"margin-top:6px"},"画面描述（拆解）"));
        var descArea=Canvas.h("div",{class:"cv-wb-gen-prompt-desc"},String(gs.shot_description).slice(0,200));
        promptPanel.appendChild(descArea);
      }
      card.appendChild(promptToggle);
      card.appendChild(promptPanel);
    }

    return card;
  }

  // 向后兼容'''

t2 = t2.replace(old_return, new_return)

with open(path2, "w", encoding="utf-8", newline="") as f:
    f.write(t2)
print("canvas.view.js: collapsible prompt panel added")

# ============================================================
# 3. canvas.css: Add prompt panel styles
# ============================================================
path3 = os.path.join(BASE, "frontend", "src", "canvas.css")
with open(path3, "r", encoding="utf-8-sig") as f:
    t3 = f.read()

t3 += """
/* ====== 提示词面板 ====== */
.cv-wb-gen-prompt-toggle{font-size:11px;color:#9b90ff;cursor:pointer;padding:4px 0;user-select:none;transition:color .15s}
.cv-wb-gen-prompt-toggle:hover{color:#b3a8ff}
.cv-wb-gen-prompt-panel{margin-top:4px;padding:8px;background:#0d0e1a;border:1px solid #252848;border-radius:6px}
.cv-wb-gen-prompt-label{font-size:10px;font-weight:600;color:#787ca0;margin-bottom:3px;text-transform:uppercase;letter-spacing:.3px}
.cv-wb-gen-prompt-text{width:100%;box-sizing:border-box;background:#0a0b15;border:1px solid #1f2140;border-radius:4px;color:#cfd2ee;font-size:11px;font-family:monospace;padding:6px 8px;resize:vertical;line-height:1.5;word-break:break-word}
.cv-wb-gen-prompt-text:focus{border-color:#6955f5;outline:none}
.cv-wb-gen-prompt-desc{font-size:11px;color:#b9bcdc;line-height:1.5;word-break:break-word;background:#0a0b15;border:1px solid #1f2140;border-radius:4px;padding:6px 8px}"""

with open(path3, "w", encoding="utf-8", newline="") as f:
    f.write(t3)
print("canvas.css: prompt panel styles added")

print("\nAll changes applied.")
