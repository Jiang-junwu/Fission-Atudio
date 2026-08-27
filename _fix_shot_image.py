"""Add editable shot image to workbench shot cards.

1. canvas.view.js: Add editable image area in renderGenShotCard
2. canvas.actions.js: Add uploadWorkbenchShotImage function
3. canvas.css: Add styles for editable image area
"""
import os

BASE = r"D:\AI\Claude\应用\爆款学习\新建文件夹\爆款复刻平台"

# ============================================================
# 1. canvas.view.js: Add editable image in renderGenShotCard
# ============================================================
path = os.path.join(BASE, "frontend", "src", "canvas.view.js")
with open(path, "r", encoding="utf-8-sig") as f:
    t = f.read()

# Replace the media section in renderGenShotCard to add editable image
old_media = '''    // 缩略图 / 视频预览
    var mediaDiv=Canvas.h("div",{class:"cv-wb-gen-media"});
    if(gs.result_url){
      // 生成成功：展示真实 result_url 的 video 预览（可用缩略图作 poster）
      mediaDiv.appendChild(Canvas.h("video",{src:gs.result_url,controls:true,preload:"metadata",poster:gs.thumbnail_url||"",style:"width:100%;max-height:160px;border-radius:6px;background:#000"}));
    } else if(gs.thumbnail_url){
      // 初始缩略图
      mediaDiv.appendChild(Canvas.h("div",{class:"cv-wb-gen-thumb",style:"background-image:url('"+gs.thumbnail_url+"')"}));
    } else {
      // 无 URL 时显示明确占位原因
      var placeholder="无缩略图";
      if(gs.processing==="needs_analysis") placeholder="需重新分析后生成";
      else if(gs.processing==="needs_confirmation") placeholder="需补齐参考图后生成";
      else if(gs.processing==="reuse_original") placeholder="复用原片（无需生成）";
      else placeholder="待生成";
      if(gs.processing==="generate_replace" && !gs.result_ref && Canvas.actions && Canvas.actions.isAnyGenerationDisabled && Canvas.actions.isAnyGenerationDisabled()){
        placeholder="等待生成服务恢复";
      }
      mediaDiv.appendChild(Canvas.h("div",{class:"cv-wb-gen-placeholder"},placeholder));
    }
    card.appendChild(mediaDiv);'''

new_media = '''    // 分镜图片（可手动修改）+ 视频预览
    var mediaDiv=Canvas.h("div",{class:"cv-wb-gen-media"});
    // 分镜图片区域：可点击上传替换
    var imgArea=Canvas.h("div",{class:"cv-wb-gen-shotimg"});
    var imgHint=Canvas.h("div",{class:"cv-wb-gen-shotimg-label"},"分镜图片");
    if(gs.shot_image_url){
      imgArea.appendChild(Canvas.h("img",{src:gs.shot_image_url,alt:"分镜"+gs.shot_id,style:"width:100%;height:100%;object-fit:cover;border-radius:6px"}));
    } else if(gs.thumbnail_url){
      imgArea.appendChild(Canvas.h("img",{src:gs.thumbnail_url,alt:"分镜"+gs.shot_id,style:"width:100%;height:100%;object-fit:cover;border-radius:6px"}));
    } else {
      imgArea.appendChild(Canvas.h("div",{class:"cv-wb-gen-shotimg-empty"},"无图片"));
    }
    imgArea.appendChild(imgHint);
    // 点击上传替换图片
    var imgInput=Canvas.h("input",{type:"file",accept:"image/*",style:"display:none"});
    imgInput.addEventListener("change",function(ev){
      var f=ev.target.files[0];
      if(f && Canvas.actions && Canvas.actions.uploadWorkbenchShotImage){
        Canvas.actions.uploadWorkbenchShotImage(currentNode,gs.shot_id,f);
      }
      ev.target.value="";
    });
    imgArea.appendChild(imgInput);
    imgArea.style.cursor="pointer";
    imgArea.title="点击替换分镜图片";
    imgArea.addEventListener("click",function(ev){ ev.stopPropagation(); imgInput.click(); });
    mediaDiv.appendChild(imgArea);
    // 视频预览（生成成功时）
    if(gs.result_url){
      mediaDiv.appendChild(Canvas.h("video",{src:gs.result_url,controls:true,preload:"metadata",poster:gs.shot_image_url||gs.thumbnail_url||"",style:"width:100%;max-height:160px;border-radius:6px;background:#000;margin-top:8px"}));
    } else {
      // 无视频时显示占位
      var placeholder="待生成";
      if(gs.processing==="needs_analysis") placeholder="需重新分析后生成";
      else if(gs.processing==="needs_confirmation") placeholder="需补齐参考图后生成";
      else if(gs.processing==="reuse_original") placeholder="复用原片（无需生成）";
      if(gs.processing==="generate_replace" && !gs.result_ref && Canvas.actions && Canvas.actions.isAnyGenerationDisabled && Canvas.actions.isAnyGenerationDisabled()){
        placeholder="等待生成服务恢复";
      }
      mediaDiv.appendChild(Canvas.h("div",{class:"cv-wb-gen-placeholder",style:"margin-top:8px"},placeholder));
    }
    card.appendChild(mediaDiv);'''

t = t.replace(old_media, new_media)

with open(path, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("canvas.view.js: editable shot image added to renderGenShotCard")

# ============================================================
# 2. canvas.actions.js: Add uploadWorkbenchShotImage function
# ============================================================
path2 = os.path.join(BASE, "frontend", "src", "canvas.actions.js")
with open(path2, "r", encoding="utf-8-sig") as f:
    t2 = f.read()

# Add uploadWorkbenchShotImage function before the export return
upload_fn = '''
  async function uploadWorkbenchShotImage(wbNode, shotId, file){
    if(!wbNode||!file){ return; }
    var pid=Canvas.store.getProjectId();
    if(!pid){ Canvas.toast("无项目 ID","error"); return; }
    try{
      var r=await Canvas.api.uploadAsset(file,pid);
      if(r&&r.status==="ok"){
        var url=r.url||"";
        var assetId=r.asset_id||"";
        // 更新 generationShots 中对应 shot 的 shot_image_url
        var d=wbNode.data||{};
        var genShots=(d.generationShots||[]).map(function(gs){
          if(gs.shot_id===shotId){
            return Object.assign({},gs,{shot_image_url:url,shot_image_asset_id:assetId});
          }
          return gs;
        });
        Canvas.store.updateNode(wbNode.id,{generationShots:genShots});
        Canvas.toast("分镜图片已更新","ok");
        // 刷新工作台编辑器
        if(Canvas.view&&Canvas.view._workbenchEditor&&Canvas.view._workbenchEditor.rerender){
          Canvas.view._workbenchEditor.rerender();
        }
      } else {
        Canvas.toast((r&&r.message)||"上传失败","error");
      }
    }catch(e){
      Canvas.toast("上传异常："+e.message,"error");
    }
  }

'''

# Insert before the export return statement
export_marker = "  return { runAnalyze, retryVisualAnalysis, runPlan, applyConfirm, runTask, runTaskAuto, dryRun, offerUpload, findConnected,"
t2 = t2.replace(export_marker, upload_fn + export_marker)

# Add to exports
t2 = t2.replace(
    "return { runAnalyze, retryVisualAnalysis, runPlan, applyConfirm, runTask, runTaskAuto, dryRun, offerUpload, findConnected,",
    "return { runAnalyze, retryVisualAnalysis, runPlan, applyConfirm, runTask, runTaskAuto, dryRun, offerUpload, findConnected, uploadWorkbenchShotImage,"
)

with open(path2, "w", encoding="utf-8", newline="") as f:
    f.write(t2)
print("canvas.actions.js: uploadWorkbenchShotImage added")

# ============================================================
# 3. canvas.css: Add styles for editable shot image
# ============================================================
path3 = os.path.join(BASE, "frontend", "src", "canvas.css")
with open(path3, "r", encoding="utf-8-sig") as f:
    t3 = f.read()

# Add CSS after .cv-wb-gen-media
t3 = t3.replace(
    ".cv-wb-gen-media{margin-bottom:8px}",
    ".cv-wb-gen-media{margin-bottom:8px}\n"
    ".cv-wb-gen-shotimg{position:relative;width:100%;height:100px;border-radius:6px;overflow:hidden;border:1px solid #282a48;background:#0c0d18;transition:border-color .15s}\n"
    ".cv-wb-gen-shotimg:hover{border-color:#6955f5}\n"
    ".cv-wb-gen-shotimg-label{position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,.6);color:#cfd2ee;font-size:10px;padding:3px 8px;display:flex;align-items:center;justify-content:space-between}\n"
    ".cv-wb-gen-shotimg-empty{display:flex;align-items:center;justify-content:center;height:100%;color:#5b5f86;font-size:11px}"
)

with open(path3, "w", encoding="utf-8", newline="") as f:
    f.write(t3)
print("canvas.css: shot image styles added")

print("\nAll changes applied.")
