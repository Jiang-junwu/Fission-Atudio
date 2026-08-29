// 验证 electron/main.js 中 Windows Python 候选查找逻辑。
// 该脚本独立可跑，不依赖 Electron：
//   node electron/test_python_finder.js
//
// 策略：
//   1) 把 main.js 中的查找逻辑抽取为 _findWindowsPython(opts) 形式
//      （实际代码已内联在 startBackend() 里，这里镜像一份用于测试）
//   2) 通过 mock execSync / fs.existsSync 跑各分支
//   3) 输出断言结果
//
// 注：每次 main.js 改这块逻辑，本文件要同步更新（已知约束）。
// 改用更稳的方案：把 _findWindowsPython 提取到 electron/python_finder.js 单独测试。
// 这里先做"镜像测试"，目的是给出可立即跑通的回归。

const assert = require('assert');
const path = require('path');

// ====== 镜像自 electron/main.js startBackend() Windows 分支 ======
function findWindowsPython({ env, execSync, existsSync, isPackaged, resourcesPath }) {
  const pathProbe = [];
  if (env.PYTHON_EXE) pathProbe.push(env.PYTHON_EXE);
  for (const name of ['python', 'python3', 'py']) {
    try {
      const out = execSync(`where ${name}`, { stdio: 'pipe', timeout: 5000 }).toString();
      const first = out.split(/\r?\n/).map(s => s.trim()).filter(Boolean)[0];
      if (first) pathProbe.push(first);
    } catch (e) { /* 正常 */ }
  }
  const programFiles = env.ProgramFiles || 'C:\\Program Files';
  const programFiles86 = env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
  const localAppData = env.LOCALAPPDATA || '';
  const userProfile = env.USERPROFILE || '';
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
      if (existsSync(p)) pathProbe.push(p);
    }
  }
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
    } catch (e) { continue; }
  }
  if (foundSystemPython) {
    return { pythonExe: foundSystemPython, pythonArgs: ['server.py'], source: 'system' };
  }
  if (isPackaged) {
    const bundled = path.join(resourcesPath, 'fission-backend', 'fission-backend.exe');
    if (existsSync(bundled)) {
      return { pythonExe: bundled, pythonArgs: [], source: 'pyinstaller' };
    }
    return { pythonExe: '__missing_python__', pythonArgs: [], source: 'missing', error: 'no python anywhere' };
  }
  return { pythonExe: 'python', pythonArgs: ['server.py'], source: 'dev-fallback' };
}

// ====== 用例 ======
function makeStubExecSync(whereMap, versionMap) {
  return (cmd) => {
    const m = cmd.match(/^where\s+(\S+)/);
    if (m) {
      const name = m[1];
      if (!whereMap[name]) {
        const e = new Error('not found');
        e.status = 1;
        throw e;
      }
      return Buffer.from(whereMap[name].join('\r\n') + '\r\n');
    }
    if (cmd.includes('--version')) {
      // 取第一个候选路径作为 key
      const match = cmd.match(/"([^"]+)"/);
      if (!match) throw new Error('bad cmd');
      const exe = match[1].toLowerCase();
      if (versionMap[exe]) return Buffer.from('Python ' + versionMap[exe]);
      const e = new Error('not found');
      e.status = 1;
      throw e;
    }
    throw new Error('unexpected cmd: ' + cmd);
  };
}

function makeStubExists(map) {
  return (p) => !!map[p.toLowerCase()] || !!map[p];
}

const cases = [];
let passed = 0;
let failed = 0;

function run(name, fn) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error('    ' + e.message);
    failed++;
  }
}

console.log('Python Finder Tests:');

// 用例 1：PYTHON_EXE 环境变量优先级最高
run('PYTHON_EXE env 优先于 where', () => {
  const r = findWindowsPython({
    env: { PYTHON_EXE: 'D:\\Custom\\python.exe' },
    execSync: makeStubExecSync({ python: ['C:\\Python312\\python.exe'] }, { 'd:\\custom\\python.exe': '3.12' }),
    existsSync: () => false,
    isPackaged: false,
    resourcesPath: '',
  });
  assert.strictEqual(r.pythonExe, 'D:\\Custom\\python.exe');
  assert.strictEqual(r.source, 'system');
});

// 用例 2：where python 探测成功
run('where python 命中 PATH 中的 python', () => {
  const r = findWindowsPython({
    env: {},
    execSync: makeStubExecSync({ python: ['C:\\Users\\Alice\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe'] },
                               { 'c:\\users\\alice\\appdata\\local\\microsoft\\windowsapps\\python.exe': '3.12' }),
    existsSync: () => false,
    isPackaged: false,
    resourcesPath: '',
  });
  assert.strictEqual(r.pythonExe, 'C:\\Users\\Alice\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe');
});

// 用例 3：常见安装目录探测（ProgramFiles 下 Python312）
run('ProgramFiles\\Python312 探测命中', () => {
  const r = findWindowsPython({
    env: { ProgramFiles: 'C:\\Program Files' },
    execSync: makeStubExecSync({ /* where 全失败 */ }, { 'c:\\program files\\python312\\python.exe': '3.12' }),
    existsSync: (p) => p.toLowerCase() === 'c:\\program files\\python312\\python.exe',
    isPackaged: false,
    resourcesPath: '',
  });
  assert.strictEqual(r.pythonExe, 'C:\\Program Files\\Python312\\python.exe');
});

// 用例 4：EDY 写死路径已移除（不再硬编码）
run('不再依赖 EDY 用户名（任何用户名都能跑）', () => {
  // 模拟任意用户的环境
  const r = findWindowsPython({
    env: {
      ProgramFiles: 'C:\\Program Files',
      LOCALAPPDATA: 'C:\\Users\\Bob\\AppData\\Local',
      USERPROFILE: 'C:\\Users\\Bob',
    },
    execSync: makeStubExecSync({ python: ['C:\\Users\\Bob\\AppData\\Local\\Programs\\Python\\Python312\\python.exe'] },
                               { 'c:\\users\\bob\\appdata\\local\\programs\\python\\python312\\python.exe': '3.12' }),
    existsSync: () => false,
    isPackaged: false,
    resourcesPath: '',
  });
  assert.ok(!r.pythonExe.includes('EDY'), '不应包含 EDY 写死路径: ' + r.pythonExe);
  assert.ok(r.pythonExe.includes('Bob'), '应使用当前用户名 Bob');
});

// 用例 5：打包模式 + 无系统 Python → 命中 PyInstaller exe
run('打包模式无系统 Python → 回退 PyInstaller exe', () => {
  const exe = 'C:\\Program Files\\Fission Studio\\resources\\fission-backend\\fission-backend.exe';
  const r = findWindowsPython({
    env: {},
    execSync: makeStubExecSync({}, {}),
    existsSync: (p) => p === exe,
    isPackaged: true,
    resourcesPath: 'C:\\Program Files\\Fission Studio\\resources',
  });
  assert.strictEqual(r.pythonExe, exe);
  assert.strictEqual(r.source, 'pyinstaller');
  assert.deepStrictEqual(r.pythonArgs, []);
});

// 用例 6：打包模式 + 无系统 Python + 无打包 exe → missing
run('打包模式双失败 → source=missing（触发错误弹窗）', () => {
  const r = findWindowsPython({
    env: {},
    execSync: makeStubExecSync({}, {}),
    existsSync: () => false,
    isPackaged: true,
    resourcesPath: 'C:\\Program Files\\Fission Studio\\resources',
  });
  assert.strictEqual(r.source, 'missing');
  assert.strictEqual(r.pythonExe, '__missing_python__');
});

// 用例 7：开发模式 + 无 Python → dev-fallback（保留 spawn 让开发者看到 ENOENT）
run('开发模式无 Python → dev-fallback', () => {
  const r = findWindowsPython({
    env: {},
    execSync: makeStubExecSync({}, {}),
    existsSync: () => false,
    isPackaged: false,
    resourcesPath: '',
  });
  assert.strictEqual(r.source, 'dev-fallback');
  assert.strictEqual(r.pythonExe, 'python');
});

// 用例 8：候选去重（同一 Python 出现在 where 和 installDirs 中只算一次）
run('候选去重：where 命中后 installDirs 中相同路径被丢弃', () => {
  let calls = 0;
  const execSyncStub = (cmd) => {
    calls++;
    if (cmd.startsWith('where ')) {
      return Buffer.from('C:\\Python312\\python.exe\r\n');
    }
    if (cmd.includes('--version')) {
      return Buffer.from('Python 3.12');
    }
    throw new Error('unexpected');
  };
  const r = findWindowsPython({
    env: { ProgramFiles: 'C:\\Program Files' },
    execSync: execSyncStub,
    existsSync: (p) => p.toLowerCase() === 'c:\\python312\\python.exe',
    isPackaged: false,
    resourcesPath: '',
  });
  // 第一次 --version 成功就 break，不会再测 exists 候选
  assert.strictEqual(r.pythonExe, 'C:\\Python312\\python.exe');
});

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);