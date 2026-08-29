const { app, BrowserWindow, ipcMain, screen } = require('electron');
const path = require('path');
const fs = require('fs');
const { spawn, execSync } = require('child_process');
const http = require('http');
const { autoUpdater } = require('electron-updater');

let mainWindow = null;
let backendProcess = null;
let backendLaunchError = null;  // spawn 失败时使用的预缓存错误消息
const BACKEND_PORT = 5500;
const BACKEND_HOST = '127.0.0.1';

// ====== 自动更新（generic provider，不内置任何 token） ======
// 更新源地址由后端 /api/update/check 返回，Electron 本身不持有任何仓库凭证。
// 后端鉴权后才下发短时下载地址；Electron 仅负责下载和安装。

// v1.0.14.4: 开发模式额外禁用自动下载/安装
if (!app.isPackaged) {
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = false;
}
autoUpdater.autoDownload = false;   // 不自动下载，由前端控制
autoUpdater.autoInstallOnAppQuit = true;

// 配置 updater 日志：electron-updater 内部日志（含差分/回退信息）写入文件
const updateLogPath = path.join(app.getPath('userData'), 'update.log');
const _fsStream = fs.createWriteStream(updateLogPath, { flags: 'a' });
autoUpdater.logger = {
  info: (msg) => { _fsStream.write(`[INFO] ${msg}\n`); console.log('[updater]', msg); },
  warn: (msg) => { _fsStream.write(`[WARN] ${msg}\n`); console.warn('[updater]', msg); },
  debug: (msg) => { _fsStream.write(`[DEBUG] ${msg}\n`); },
  error: (msg) => { _fsStream.write(`[ERROR] ${msg}\n`); console.error('[updater]', msg); },
};

let _updateInfo = null;

autoUpdater.on('update-available', (info) => {
  _updateInfo = info;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('update-available', {
      version: info.version,
      releaseNotes: info.releaseNotes,
    });
  }
});
autoUpdater.on('update-not-available', () => {
  console.log('[updater] 当前是最新版本');
});
// 旧 _logUpdate 已被 autoUpdater.logger 替代

autoUpdater.on('download-progress', (progress) => {
  // 旧 _logUpdate 已被 autoUpdater.logger 替代（避免 ReferenceError: _logUpdate is not defined）
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('update-progress', {
      percent: Math.round(progress.percent || 0),
      transferred: progress.transferred || 0,
      total: progress.total || 0,
      bytesPerSecond: progress.bytesPerSecond || 0,
    });
  }
});
autoUpdater.on('update-downloaded', () => {
  // v1.0.14.3: 下载完成时清掉 pending/ 临时解压（installer.exe 在 install 时清）
  _cleanupUpdaterCache();
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('update-downloaded');
  }
});
autoUpdater.on('error', (err) => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('update-error', {
      message: err && err.message ? err.message : String(err),
    });
  }
});

// IPC：前端请求检查更新
ipcMain.handle('check-for-updates', async () => {
  // v1.0.14.4: 开发模式不检查更新
  if (!app.isPackaged) {
    return { hasUpdate: false, dev: true };
  }
  try {
    // 从后端获取更新信息（后端鉴权后返回）
    const info = await _fetchUpdateInfo();
    if (!info) return { hasUpdate: false };
    // 设置 generic provider
    autoUpdater.setFeedURL({
      provider: 'generic',
      url: info.update_url,
    });
    autoUpdater.checkForUpdates();
    return {
      hasUpdate: true,
      version: info.version,
      force: info.force || false,
      message: info.message || '',
    };
  } catch (e) {
    console.error('[updater] 检查更新失败:', e);
    return { hasUpdate: false, error: e.message };
  }
});

// IPC：前端请求开始下载更新
ipcMain.handle('download-update', async () => {
  try {
    autoUpdater.downloadUpdate();
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// v1.0.14.3: 清理 electron-updater 缓存 (pending/ + installer.exe)
// 否则每天更新会累加 ~960 MB 旧安装包
function _cleanupUpdaterCache() {
  try {
    const candidates = [
      // win32 默认 cache 目录（基于 app name）
      path.join(app.getPath('temp'), 'fission-studio-updater'),
      path.join(app.getPath('temp'), 'fusion-studio-updater'),
      // 兜底: 老 NSIS 残留
      path.join(app.getPath('temp'), 'FissionStudio-Setup-*.exe'),
    ];
    for (const target of candidates) {
      try {
        if (target.includes('*')) {
          // glob via shell
          continue;
        }
        if (!fs.existsSync(target)) continue;
        // 只删 pending/ 和 installer.exe，保留 current.blockmap 元数据
        const pending = path.join(target, 'pending');
        if (fs.existsSync(pending)) {
          fs.rmSync(pending, { recursive: true, force: true });
          console.log('[updater] cleaned pending cache:', pending);
        }
        const installer = path.join(target, 'installer.exe');
        if (fs.existsSync(installer)) {
          fs.rmSync(installer, { force: true });
          console.log('[updater] cleaned installer cache:', installer);
        }
      } catch (e) {
        console.warn('[updater] cache cleanup warn:', e.message);
      }
    }
  } catch (e) {
    console.error('[updater] cache cleanup failed:', e);
  }
}

// IPC：前端请求安装更新（会退出应用）
ipcMain.handle('install-update', async () => {
  // v1.0.14.4: 开发模式拒绝安装
  if (!app.isPackaged) {
    return { ok: false, error: '开发模式不支持自动更新' };
  }
  // 通知前端：正在准备安装
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('update-progress', { percent: 100, stage: 'preparing' });
  }
  // 先通知后端持久化任务状态
  try {
    await _notifyBackendPrepareExit();
  } catch (e) {
    console.error('[updater] 通知后端持久化失败:', e);
  }
  // 等待短暂时间让后端完成持久化
  await new Promise(r => setTimeout(r, 2000));
  // v1.0.14.3: quitAndInstall 之前清理 updater 缓存（pending/ + installer.exe）
  // NSIS 装完会自删 installer，但 v1.0.10 之前有 bug 不删
  _cleanupUpdaterCache();
  autoUpdater.quitAndInstall();
  return { ok: true };
});

// 从后端 /api/update/check 获取更新信息
function _fetchUpdateInfo() {
  // v1.0.14.4: 开发模式禁用 autoUpdater
  if (!app.isPackaged) {
    return Promise.resolve(null);
  }
  return new Promise((resolve, reject) => {
    const appVersion = app.getVersion();
    const req = http.get({
      hostname: BACKEND_HOST,
      port: BACKEND_PORT,
      path: '/api/update/check',
      headers: { 'X-App-Version': appVersion },
    }, (res) => {
      let data = '';
      res.on('data', (chunk) => data += chunk);
      res.on('end', () => {
        try {
          const json = JSON.parse(data);
          if (json.status === 'ok' && json.update) {
            resolve(json.update);
          } else {
            resolve(null);
          }
        } catch (e) {
          resolve(null);
        }
      });
    });
    req.on('error', reject);
    req.setTimeout(5000, () => { req.destroy(); resolve(null); });
  });
}

// 通知后端准备退出（持久化 taskId 和状态）
function _notifyBackendPrepareExit() {
  return new Promise((resolve, reject) => {
    const req = http.request({
      hostname: BACKEND_HOST,
      port: BACKEND_PORT,
      path: '/api/update/prepare-exit',
      method: 'POST',
    }, (res) => {
      res.on('data', () => {});
      res.on('end', resolve);
    });
    req.on('error', reject);
    req.setTimeout(5000, () => { req.destroy(); resolve(); });
    req.end();
  });
}

// 数据目录：用户目录下的 fission-studio
function getDataDir() {
  return path.join(app.getPath('userData'), 'data');
}

// 启动失败时弹错误对话框（mainWindow 已创建时用 showMessageBoxSync，否则 showErrorBox）
function _showFatalDialog(title, body) {
  try {
    const { dialog } = require('electron');
    if (mainWindow && !mainWindow.isDestroyed()) {
      dialog.showMessageBoxSync(mainWindow, {
        type: 'error',
        title: title,
        message: body,
        buttons: ['确定'],
        defaultId: 0,
        noLink: true,
      });
    } else {
      dialog.showErrorBox(title, body);
    }
  } catch (e) {
    console.error('[fatal-dialog] 显示失败:', e);
  }
}

// 等待后端就绪
function waitForBackend(maxRetries = 30) {
  return new Promise((resolve, reject) => {
    let retries = 0;
    const check = () => {
      const req = http.get(`http://${BACKEND_HOST}:${BACKEND_PORT}/`, (res) => {
        if (res.statusCode === 200) {
          resolve();
        } else {
          retry();
        }
      });
      req.on('error', () => retry());
      req.setTimeout(2000, () => { req.destroy(); retry(); });
    };
    const retry = () => {
      retries++;
      if (retries >= maxRetries) {
        reject(new Error('后端启动超时'));
        return;
      }
      setTimeout(check, 1000);
    };
    check();
  });
}

// 启动 Python 后端
function startBackend() {
  const dataDir = getDataDir();
  // 项目目录：打包后从 extraResources 旁边的 static/server.py 所在目录推断
  // 开发模式: __dirname = electron/, projectDir = parent
  // 打包模式: __dirname = app.asar/, 实际文件在 resources/ 下
  let projectDir;
  if (app.isPackaged) {
    // 打包后 static/ 和 server.py 通过 extraResources 放在 resources/ 下
    projectDir = process.env.FISSION_PROJECT_DIR || process.resourcesPath;
  } else {
    projectDir = path.resolve(__dirname, '..');
  }

  // 环境变量
  // ffmpeg 路径处理：
  //   - Windows：随附在 resources/ffmpeg/ 下（ffmpeg.exe / ffprobe.exe），设置 FFMPEG_PATH/FFPROBE_PATH
  //   - macOS：不随附（homebrew 版动态库依赖 /opt/homebrew，换机不可用），依赖系统 PATH 中的 ffmpeg
  //           用户需自行 `brew install ffmpeg`（安装说明会提示）
  const isMac = process.platform === 'darwin';
  const isWin = process.platform === 'win32';
  const ffmpegDir = app.isPackaged
    ? path.join(process.resourcesPath, 'ffmpeg')
    : path.join(__dirname, 'resources', 'ffmpeg');
  const ffmpegExe = isWin
    ? path.join(ffmpegDir, 'ffmpeg.exe')
    : path.join(ffmpegDir, 'ffmpeg');
  const ffprobeExe = isWin
    ? path.join(ffmpegDir, 'ffprobe.exe')
    : path.join(ffmpegDir, 'ffprobe');

  const env = {
    ...process.env,
    APP_DATA_DIR: dataDir,
    GEMINI_API_URL: 'https://api.openlux.ai/v1',
    GEMINI_MODEL: 'gemini-2.5-flash',
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONPATH: path.join(projectDir),
  };

  // 设置 ffmpeg 路径（仅当随附的 ffmpeg 存在时；Mac 下通常不随附，依赖系统 PATH）
  if (fs.existsSync(ffmpegExe)) {
    env.FFMPEG_PATH = ffmpegExe;
    env.FFPROBE_PATH = ffprobeExe;
    env.PATH = ffmpegDir + path.delimiter + (env.PATH || '');
  }

  // Python 可执行文件路径
  // Mac：优先用 PyInstaller 打包的 fission-backend（resources/fission-backend/fission-backend）
  // Windows：优先用系统 Python + 项目源码（开发模式），回退到 PyInstaller exe
  let pythonExe;
  let pythonArgs;

  if (isMac) {
    if (app.isPackaged) {
      // 打包模式：用 PyInstaller 产物
      pythonExe = path.join(process.resourcesPath, 'fission-backend', 'fission-backend');
      pythonArgs = [];
      console.log('[backend] macOS 打包模式：使用 PyInstaller 产物');
    } else {
      // 开发模式：用系统 python3 + 项目源码
      pythonExe = 'python3';
      pythonArgs = ['server.py'];
      console.log('[backend] macOS 开发模式：使用系统 python3');
    }
  } else {
    // Windows 逻辑（v1.0.7 hotfix：消除写死的用户路径，覆盖任意 Windows 用户）：
    //   1) 环境变量 PYTHON_EXE（用户/安装包可指定）
    //   2) 探测 PATH 中的 python / python3 / py（用 where 命令）
    //   3) 探测常见安装路径（ProgramFiles / LocalAppData\Programs\Python，不依赖特定用户名）
    //   4) 打包模式且以上都失败 → 回退 PyInstaller 产物 fission-backend.exe
    //   5) 打包模式且 exe 也不存在 → spawn 必失败，由 on('error') 弹中文对话框
    const pathProbe = [];
    if (process.env.PYTHON_EXE) pathProbe.push(process.env.PYTHON_EXE);
    for (const name of ['python', 'python3', 'py']) {
      try {
        const out = execSync(`where ${name}`, { stdio: 'pipe', timeout: 5000 }).toString();
        const first = out.split(/\r?\n/).map(s => s.trim()).filter(Boolean)[0];
        if (first) pathProbe.push(first);
      } catch (e) { /* where 未找到时 exit code 非 0，正常 */ }
    }
    // 常见安装根目录（不依赖特定用户名）
    const programFiles = process.env.ProgramFiles || 'C:\\Program Files';
    const programFiles86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
    const localAppData = process.env.LOCALAPPDATA || '';
    const userProfile = process.env.USERPROFILE || '';
    const installDirs = [
      path.join(programFiles, 'Python312'),
      path.join(programFiles, 'Python311'),
      path.join(programFiles, 'Python310'),
      path.join(programFiles86, 'Python312'),
      path.join(programFiles86, 'Python311'),
      path.join(programFiles86, 'Python310'),
      localAppData ? path.join(localAppData, 'Programs', 'Python', 'Python312') : null,
      localAppData ? path.join(localAppData, 'Programs', 'Python', 'Python311') : null,
      localAppData ? path.join(localAppData, 'Programs', 'Python', 'Python310') : null,
      userProfile ? path.join(userProfile, 'AppData', 'Local', 'Programs', 'Python', 'Python312') : null,
      userProfile ? path.join(userProfile, 'AppData', 'Local', 'Programs', 'Python', 'Python311') : null,
      userProfile ? path.join(userProfile, 'AppData', 'Local', 'Programs', 'Python', 'Python310') : null,
    ].filter(Boolean);
    for (const dir of installDirs) {
      for (const name of ['python.exe', 'python3.exe']) {
        const p = path.join(dir, name);
        if (fs.existsSync(p)) pathProbe.push(p);
      }
    }
    // 去重 + 保留顺序
    const seen = new Set();
    const candidates = pathProbe.filter((p) => {
      const k = p.toLowerCase();
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });

    let foundSystemPython = null;
    for (const candidate of candidates) {
      try {
        execSync(`"${candidate}" --version`, { stdio: 'pipe', timeout: 5000 });
        foundSystemPython = candidate;
        break;
      } catch (e) {
        continue;
      }
    }

    if (foundSystemPython) {
      pythonExe = foundSystemPython;
      pythonArgs = ['server.py'];
      console.log('[backend] Windows 使用系统 Python:', pythonExe);
    } else if (app.isPackaged) {
      const bundled = path.join(process.resourcesPath, 'fission-backend', 'fission-backend.exe');
      if (fs.existsSync(bundled)) {
        pythonExe = bundled;
        pythonArgs = [];
        console.log('[backend] Windows 使用 PyInstaller exe:', bundled);
      } else {
        // 既无系统 Python，也无打包 exe：spawn 必失败，预先缓存错误消息
        backendLaunchError = '未检测到 Python 3.10+，且安装包内置 Python 运行时（fission-backend.exe）缺失。\n\n'
          + '请按以下任一方式处理：\n'
          + '1. 安装 Python 3.10/3.11/3.12（https://www.python.org/downloads/），安装时勾选 "Add Python to PATH"\n'
          + '2. 重新下载完整安装包（v1.0.7 已内置 Python 运行时，可能被杀毒软件误删或下载不完整）';
        pythonExe = '__missing_python__';
        pythonArgs = [];
        console.error('[backend] ' + backendLaunchError);
      }
    } else {
      pythonExe = 'python';
      pythonArgs = ['server.py'];
    }
  }

  backendProcess = spawn(pythonExe, pythonArgs, {
    cwd: projectDir,
    env: env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  // spawn 失败（如 ENOENT）→ 弹中文友好提示
  backendProcess.on('error', (err) => {
    console.error('[backend] spawn 失败:', err);
    const body = backendLaunchError
      || `无法启动 Python 后端：${err.message}\n\n`
        + '请确认系统已安装 Python 3.10+ 且加入 PATH，或重新下载完整安装包。';
    _showFatalDialog('Fission Studio 启动失败', body);
    backendLaunchError = null;
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('backend-fatal', { message: err.message });
    }
  });

  backendProcess.stdout.on('data', (data) => {
    console.log(`[backend] ${data.toString().trim()}`);
  });

  backendProcess.stderr.on('data', (data) => {
    console.error(`[backend] ${data.toString().trim()}`);
  });

  backendProcess.on('exit', (code) => {
    console.log(`[backend] exited with code ${code}`);
    backendProcess = null;
  });
}

// 创建窗口
function createWindow() {
  // v1.0.14.2: 用 Electron screen.getPrimaryDisplay().workArea 动态算窗口尺寸
  // 不写死 minWidth/minHeight，确保高 DPI 缩放下窗口不超出工作区
  const wa = screen.getPrimaryDisplay().workArea;
  const minWidth = Math.min(960, wa.width);
  const minHeight = Math.min(600, wa.height);
  const width = Math.max(
    minWidth,
    Math.min(1600, Math.floor(wa.width * 0.96))
  );
  const height = Math.max(
    minHeight,
    Math.min(1000, Math.floor(wa.height * 0.94))
  );
  const x = wa.x + Math.max(0, Math.floor((wa.width - width) / 2));
  const y = wa.y + Math.max(0, Math.floor((wa.height - height) / 2));

  // v1.0.14: 用 titleBarOverlay 隐藏菜单栏 + 标题栏文字，保留 Windows 原生 caption 按钮
  // （最小化 / 最大化 / 关闭）。非 Windows 平台不做特殊处理。
  // v1.0.14.4: 开发版窗口标题加 [DEV] 标识，避免与正式版混淆
  // dev 模式检测：env FISSION_DEV=1（dev.ps1 注入）或 --dev 在 argv
  const _isDevTitle = process.env.FISSION_DEV === '1' || process.argv.includes('--dev');
  const windowOptions = {
    x, y, width, height,
    minWidth, minHeight,
    title: _isDevTitle ? 'Fission Studio [DEV]' : 'Fission Studio',
    backgroundColor: '#0f1120',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      // v1.0.14.4: 向 renderer 传 dev mode flag（preload 用 process.argv.includes 判断）
      additionalArguments: ['--fission-dev=' + (_isDevTitle ? '1' : '0')],
    },
  };
  if (process.platform === 'win32') {
    // 隐藏 Windows 原生菜单栏 + 标题栏文字，保留右上角三个原生按钮
    windowOptions.titleBarStyle = 'hidden';
    windowOptions.titleBarOverlay = {
      color: '#0f1120',
      symbolColor: '#e7e9f5',
      height: 32,
    };
  }
  mainWindow = new BrowserWindow(windowOptions);

  // 加载后端页面
  mainWindow.loadURL(`http://${BACKEND_HOST}:${BACKEND_PORT}/`);

  // 开发模式打开 DevTools
  if (process.argv.includes('--dev')) {
    mainWindow.webContents.openDevTools();
  }

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  // v1.0.14: 隐藏 Electron 默认应用菜单（File/Edit/View/Window/Help），
  // 避免 macOS 等平台的默认菜单栏占位。画布顶部深色标题栏层由前端 .electron-canvas-titlebar 实现。
  const { Menu } = require('electron');
  Menu.setApplicationMenu(null);
}

// 应用就绪
app.whenReady().then(async () => {
  // 创建数据目录
  const dataDir = getDataDir();
  fs.mkdirSync(path.join(dataDir, 'temp'), { recursive: true });
  fs.mkdirSync(path.join(dataDir, 'output'), { recursive: true });

  // 启动后端
  try {
    startBackend();
    await waitForBackend();
    createWindow();
    // 更新检查由前端登录后通过 IPC 触发，此处不自动检查
  } catch (error) {
    const { dialog } = require('electron');
    dialog.showErrorBox('启动失败', `后端服务启动失败：${error.message}`);
    app.quit();
  }
});

// 所有窗口关闭时退出
app.on('window-all-closed', () => {
  if (backendProcess) {
    backendProcess.kill();
  }
  app.quit();
});

// 应用退出前清理后端
app.on('before-quit', () => {
  if (backendProcess) {
    backendProcess.kill();
  }
});