# Fission Studio

## 项目路径
主开发路径：`D:\projects\fission-studio`

## 项目架构
- **后端**：`server.py` (FastAPI + uvicorn，端口 5500)
- **前端**：`frontend/src/` (原生 JS，零依赖，通过 `node build.mjs` 构建到 `static/canvas/canvas.bundle.js`)
- **静态页面**：`static/index.html` (含内联 JS + 引用 bundle)
- **Electron**：`electron/main.js` (主进程)、`electron/preload.js`
- **Python 模块**：`modules/` (engine, fission, fission_renderer, providers, rebuild, schema, provider_orchestrator, edl)
- **数据目录**：通过 `APP_DATA_DIR` 环境变量配置，开发时用项目目录的 `temp/` 和 `output/`，打包后用用户目录

## 发布节奏
- **一天一更新**：当天所有改动积累到一起，统一构建+上传一次 GitHub Release
- 发布命令：`cd electron && node publish.mjs --bump patch --upload`（需 GITHUB_TOKEN）
- 不改一步发一次，避免频繁打扰用户

## 开发流程
1. 改 Python 代码 → 重启后端生效
2. 改前端 JS 源码 → `cd frontend && node build.mjs` 重新构建 bundle
3. 改 index.html → 直接生效（后端从 static/ 目录读取）
4. 同步到安装目录（每次改完代码必须同步到 `C:\Users\EDY\AppData\Local\Programs\Fission Studio\resources\`）
5. 当天改动全部完成后统一发布 → `cd electron && node publish.mjs --bump patch --upload`

## 常用命令
```bash
# 启动开发后端
cd D:\projects\fission-studio
python server.py

# 重新构建前端
cd D:\projects\fission-studio\frontend
node build.mjs

# 测试 Electron
cd D:\projects\fission-studio\electron
npx electron . --dev

# 打包安装包
cd D:\projects\fission-studio\electron
npx electron-builder --win --x64

# 发布（需 GITHUB_TOKEN）
cd D:\projects\fission-studio\electron
npm run publish
```

## 关键约定
- 不要用 `window.prompt()` / `window.confirm()` / `window.alert()` — Electron 不支持，已重写为 `_inlinePrompt` / `_inlineConfirm` / `Canvas.prompt`
- PicoSpark API Key 从 OAuth 登录获取（`temp/auth_state.json`），不硬编码
- Gemini API Key 已内置在 `providers.py` 默认值中，客户无需配置环境变量
- 一键复刻（rebuild）不需要产品图和标题，可选
- 视频生成无产品图时走纯文生视频（不传 inputs）
- 安装包文件名不含空格（artifactName: `FissionStudio-Setup-${version}.exe`）
- 更新检查从 GitHub Releases 的 `latest.yml` 远程读取，不依赖本地文件
- 旧画布布局自动迁移（loadProject 时删除废弃 result 节点 + 补建 audio_workbench）
- 成片结果节点已删除，剪辑工作台直接生成成片并下载
- 配音工作台节点 `audio_workbench`：音轨/字幕/参数/批量执行，从剪辑工作台拆出

## Git
- 私有源码仓库：`https://github.com/Jiang-junwu/Fission-Atudio-pravite-`
- 公有更新仓库：`https://github.com/Jiang-junwu/Fission-Atudio`（只放安装包）
