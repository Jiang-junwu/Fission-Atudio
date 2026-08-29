/* 画布引导：挂载到 #canvasRoot，连接 store/render，构建视图与面板，按项目恢复 */
"use strict";
const Canvas = window.Canvas = window.Canvas || {};

Canvas.main = {
  async mount(rootEl){
    Canvas.dom.root = rootEl;
    Canvas.store.setRender(()=>Canvas.view.render());
    // v1.0.14: 在 body 第一个位置注入 Electron 标题栏覆盖层 (Windows titleBarOverlay 32px)
    // 仅画布页激活时通过 body:has(.page.active[data-page="overview"]) 选择器显示
    if(!document.getElementById("electronCanvasTitlebar")){
      const bar=document.createElement("div");
      bar.id="electronCanvasTitlebar";
      bar.className="electron-canvas-titlebar";
      bar.setAttribute("aria-hidden","true");
      document.body.insertBefore(bar, document.body.firstChild);
      // v1.0.14.4: 仅 dev 模式显示 DEV 徽标（正式版不渲染）
      if(window.electronAPI && window.electronAPI.isDev){
        const devBadge=document.createElement("span");
        devBadge.className="electron-canvas-titlebar__dev";
        devBadge.textContent="Fission Studio · DEV";
        devBadge.setAttribute("aria-hidden","true");
        bar.appendChild(devBadge);
      }
    }
    Canvas.view.build();
    Canvas.panel.build();
    await Canvas.store.init();
    // 等待策略加载完成后才允许第一次拖线/渲染策略相关面板，消除首次拖线空菜单竞态
    try { await Canvas.loadStrategies(); } catch(e){ /* 接口失败安全提示 */ }
    Canvas.store.refreshProjectList().then(list=>{ Canvas.panel.rebuildProjectSelect&&Canvas.panel.rebuildProjectSelect(); });
    Canvas.store.fitView();
    // 加载上游生成能力状态并定期轮询（自动恢复）
    if(Canvas.actions&&Canvas.actions.loadCapabilities){ Canvas.actions.loadCapabilities(); setInterval(function(){ Canvas.actions.loadCapabilities(); }, 30000); }
    // 服务重启后恢复工作台渲染任务（只查询轮询，不重新 POST render）
    if(Canvas.actions&&Canvas.actions.resumeWorkbenchJobs){ Canvas.actions.resumeWorkbenchJobs(); }
    // 服务重启后恢复镜头任务（只查询轮询，不重新 POST executeShot）
    if(Canvas.actions&&Canvas.actions.resumeShotJobs){ Canvas.actions.resumeShotJobs(); }
    // 服务重启后恢复工作台分镜生成任务（只查询轮询，不重新 POST executeShot）
    if(Canvas.actions&&Canvas.actions.resumeWorkbenchShotJobs){ Canvas.actions.resumeWorkbenchShotJobs(); }
    // 离开页面前保存
    window.addEventListener("beforeunload",()=>{ Canvas.store.saveNow(); });
  },
};

window.addEventListener("DOMContentLoaded",()=>{
  const root=document.getElementById("canvasRoot");
  if(root){ Canvas.main.mount(root).catch(e=>{ console.error("画布初始化失败",e); root.innerHTML='<div style="padding:24px;color:#fff">画布初始化失败：'+(e&&e.message||e)+'</div>'; }); }
});
