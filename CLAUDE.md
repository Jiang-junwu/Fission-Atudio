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

## 开发流程
1. 改 Python 代码 → 重启后端生效
2. 改前端 JS 源码 → `cd frontend && node build.mjs` 重新构建 bundle
3. 改 index.html → 直接生效（后端从 static/ 目录读取）
4. 打包安装包 → `cd electron && npm run build`
5. 发布更新 → `cd electron && npm run publish`（需设置 GITHUB_TOKEN）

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
- 一键复刻（rebuild）不需要产品图，可选
- 视频生成用 `reference_image` 而非 `first_frame`（避免废帧）
- 更新检查从 GitHub Releases 的 `latest.yml` 远程读取，不依赖本地文件

## Git
- 私有源码仓库：`https://github.com/Jiang-junwu/Fission-Atudio-pravite-`
- 公有更新仓库：`https://github.com/Jiang-junwu/Fission-Atudio`（只放安装包）
