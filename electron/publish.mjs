#!/usr/bin/env node
/**
 * 发布脚本：打包后端 + 打包安装包 + 生成 latest.yml + 发布前检查
 *
 * 用法：
 *   node publish.mjs                  # 使用 package.json 当前版本号
 *   node publish.mjs --bump patch      # 递增补丁版本号
 *   node publish.mjs --bump minor       # 递增次版本号
 *   node publish.mjs --bump major       # 递增主版本号
 *   node publish.mjs --no-build         # 跳过构建，只做发布前检查
 *   node publish.mjs --upload          # 构建后上传到 GitHub Releases（需 GITHUB_TOKEN）
 *
 * 前提：
 *   1. 设置环境变量 GITHUB_TOKEN（需 repo 权限）——仅在 --upload 时需要
 *   2. PyInstaller 已安装
 *   3. electron-builder 已安装
 */

import { readFileSync, writeFileSync, existsSync, statSync, rmSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const __dirname = dirname(fileURLToPath(import.meta.url));
const pkgPath = join(__dirname, 'package.json');
const pkg = JSON.parse(readFileSync(pkgPath, 'utf-8'));

// 公有仓库（只放安装包，不放源码）
const RELEASE_REPO = 'Jiang-junwu/Fission-Atudio';
const RELEASE_REPO_URL = `https://github.com/${RELEASE_REPO}`;

// ── 版本号处理：只递增一次 ──
const bumpType = process.argv.includes('--bump') ? process.argv[process.argv.indexOf('--bump') + 1] : null;
let version = pkg.version;

if (bumpType) {
  const [major, minor, patch] = version.split('.').map(Number);
  if (bumpType === 'major') version = `${major + 1}.0.0`;
  else if (bumpType === 'minor') version = `${major}.${minor + 1}.0`;
  else version = `${major}.${minor}.${patch + 1}`;
  pkg.version = version;
  writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + '\n', 'utf-8');
  console.log(`版本号递增: ${pkg.version} → ${version}`);
} else {
  console.log(`使用当前版本号: ${version}`);
}

console.log(`\n=== Fission Studio v${version} 发布流程 ===\n`);

const skipBuild = process.argv.includes('--no-build');
const doUpload = process.argv.includes('--upload');

// ── Step 1: PyInstaller 打包后端 ──
if (!skipBuild) {
  console.log('[1/3] 打包 Python 后端 (PyInstaller)...');
  try {
    execSync('python -m PyInstaller ../fission-backend.spec --noconfirm', {
      cwd: __dirname,
      stdio: 'inherit',
    });
    console.log('  ✓ 后端打包完成');
  } catch (e) {
    console.error('  ✗ 后端打包失败');
    process.exit(1);
  }

  // ── Step 2: electron-builder 打包安装包 ──
  console.log('[2/3] 打包 Electron 安装包...');
  try {
    execSync('npx electron-builder --win --x64', {
      cwd: __dirname,
      stdio: 'inherit',
      env: { ...process.env, CSC_IDENTITY_AUTO_DISCOVERY: 'false' },
    });
    console.log('  ✓ 安装包打包完成');
  } catch (e) {
    console.error('  ✗ electron-builder 打包失败');
    process.exit(1);
  }
} else {
  console.log('[1-2/3] 跳过构建（--no-build）');
}

// ── Step 3: 发布前检查（三个文件都必须存在）──
console.log(`[3/3] 发布前检查...`);

const distDir = join(__dirname, 'dist');
const setupExeName = `FissionStudio-Setup-${version}.exe`;
const blockmapName = `FissionStudio-Setup-${version}.exe.blockmap`;
const latestYmlName = 'latest.yml';

const setupExePath = join(distDir, setupExeName);
const blockmapPath = join(distDir, blockmapName);
const latestYmlPath = join(distDir, latestYmlName);

const requiredFiles = [
  { name: setupExeName, path: setupExePath, label: '安装包' },
  { name: blockmapName, path: blockmapPath, label: 'blockmap' },
  { name: latestYmlName, path: latestYmlPath, label: 'latest.yml' },
];

let missing = false;
for (const file of requiredFiles) {
  if (!existsSync(file.path)) {
    console.error(`  ✗ ${file.label}缺失: ${file.name} (${file.path})`);
    missing = true;
  } else {
    const stat = statSync(file.path);
    const sizeMB = (stat.size / 1024 / 1024).toFixed(2);
    console.log(`  ✓ ${file.label}: ${file.name} (${sizeMB} MB)`);
  }
}

if (missing) {
  console.error('\n✗ 发布前检查失败：存在缺失文件，终止。');
  console.error('  禁止跳过缺失文件继续发布。');
  process.exit(1);
}

// ── latest.yml 内容校验 ──
console.log('\n--- latest.yml 内容校验 ---');
const ymlContent = readFileSync(latestYmlPath, 'utf-8');
console.log(ymlContent);

// 校验关键字段
const ymlVersion = ymlContent.match(/^version:\s*(.+)$/m);
const ymlFile = ymlContent.match(/^path:\s*(.+)$/m);
const ymlSha512 = ymlContent.match(/^sha512:\s*(.+)$/m);
// size 在 files 数组里（缩进行），不是顶层字段
const ymlSize = ymlContent.match(/^\s+size:\s*(.+)$/m);

const ymlErrors = [];
if (!ymlVersion) ymlErrors.push('缺少 version 字段');
else if (ymlVersion[1].trim() !== version) ymlErrors.push(`version 不匹配: ${ymlVersion[1].trim()} vs ${version}`);
if (!ymlFile) ymlErrors.push('缺少 path 字段');
else if (ymlFile[1].trim() !== setupExeName) ymlErrors.push(`path 不匹配: ${ymlFile[1].trim()} vs ${setupExeName}`);
if (!ymlSha512) ymlErrors.push('缺少 sha512 字段');
if (!ymlSize) ymlErrors.push('缺少 size 字段（files 数组内）');

if (ymlErrors.length) {
  console.error('\n✗ latest.yml 校验失败:');
  ymlErrors.forEach(e => console.error(`  - ${e}`));
  process.exit(1);
}
console.log('  ✓ latest.yml 所有关键字段校验通过');

// ── 独立计算 exe 的 sha512 并与 latest.yml 对比 ──
const exeBuf = readFileSync(setupExePath);
const exeHash = createHash('sha512').update(exeBuf).digest('base64');
const ymlHashValue = ymlSha512[1].trim();
if (exeHash !== ymlHashValue) {
  console.error(`✗ sha512 不匹配: 独立计算=${exeHash.slice(0,16)}... vs latest.yml=${ymlHashValue.slice(0,16)}...`);
  process.exit(1);
}
console.log('  ✓ sha512 与安装包一致');
const exeSize = statSync(setupExePath).size;
const ymlSizeValue = parseInt(ymlSize[1].trim(), 10);
if (exeSize !== ymlSizeValue) {
  console.error(`✗ size 不匹配: 安装包=${exeSize} vs latest.yml=${ymlSizeValue}`);
  process.exit(1);
}
console.log('  ✓ size 与安装包一致');

// ── 上传到 GitHub（仅在 --upload 时执行）──
if (doUpload) {
  console.log('\n--- 上传到 GitHub Releases ---');
  const token = process.env.GITHUB_TOKEN;
  if (!token) {
    console.error('  ✗ 未设置 GITHUB_TOKEN 环境变量');
    console.error('  请运行: set GITHUB_TOKEN=你的token');
    process.exit(1);
  }
  console.log('  已检测到 GITHUB_TOKEN');

  const GH_API = `https://api.github.com/repos/${RELEASE_REPO}`;
  const GH_HEADERS = {
    'Authorization': `token ${token}`,
    'Accept': 'application/vnd.github+json',
    'User-Agent': 'fission-studio-publisher',
  };
  const TAG = `v${version}`;

  let got;
  try {
    got = (await import('got')).default;
  } catch (e) {
    console.error('  ✗ 无法加载 got 模块:', e.message);
    process.exit(1);
  }

  // ── 1. 检查 Release 是否已存在 ──
  let releaseId = null;
  let releaseDraft = false;
  let existingAssets = [];
  try {
    const releaseRes = await got.get(`${GH_API}/releases/tags/${TAG}`, { headers: GH_HEADERS, throwHttpErrors: false }).json();
    if (releaseRes && releaseRes.id) {
      releaseId = releaseRes.id;
      releaseDraft = releaseRes.draft;
      existingAssets = (releaseRes.assets || []).map(a => ({ name: a.name, size: a.size, id: a.id }));
      if (releaseDraft) {
        console.log(`  ℹ 发现已有草稿 Release (id=${releaseId})，将补充缺失文件`);
      } else {
        console.error(`  ✗ Release ${TAG} 已正式发布，禁止重复创建。`);
        console.error(`    如需更新请先删除该 Release 或递增版本号。`);
        process.exit(1);
      }
    }
  } catch (e) {
    // 404 = 不存在，正常流程，继续创建
  }

  // ── 2. 创建草稿 Release（如不存在）──
  if (!releaseId) {
    try {
      const createRes = await got.post(`${GH_API}/releases`, {
        headers: GH_HEADERS,
        json: {
          tag_name: TAG,
          name: `Fission Studio v${version}`,
          body: `自动发布版本 v${version}`,
          draft: true,
          prerelease: false,
        },
      }).json();
      releaseId = createRes.id;
      releaseDraft = true;
      console.log(`  ✓ 草稿 Release 创建成功 (id=${releaseId})`);
    } catch (e) {
      console.error('  ✗ 创建草稿 Release 失败:', e.message);
      process.exit(1);
    }
  }

  // ── 3. 上传缺失文件 ──
  const uploadUrlBase = `https://uploads.github.com/repos/${RELEASE_REPO}/releases/${releaseId}/assets`;
  let uploadFailed = false;

  for (const file of requiredFiles) {
    // 跳过已存在且大小匹配的文件（归一化名称匹配）
    const normName = (s) => s.replace(/\s+/g, '.').replace(/\./g, '.').toLowerCase();
    const existing = existingAssets.find(a => normName(a.name) === normName(file.name));
    const localSize = statSync(file.path).size;
    if (existing && existing.size === localSize) {
      console.log(`  ✓ 已存在且大小一致，跳过: ${file.name}`);
      continue;
    }
    // 如果已存在但大小不一致，先删除旧资产
    if (existing) {
      try {
        await got.delete(`${GH_API}/releases/assets/${existing.id}`, { headers: GH_HEADERS });
        console.log(`  ℹ 已删除旧资产（大小不匹配）: ${file.name}`);
      } catch (e) {
        console.error(`  ✗ 删除旧资产失败: ${file.name} — ${e.message}`);
        uploadFailed = true;
        break;
      }
    }

    try {
      const fileData = readFileSync(file.path);
      const uploadRes = await got.post(`${uploadUrlBase}?name=${encodeURIComponent(file.name)}`, {
        headers: {
          ...GH_HEADERS,
          'Content-Type': 'application/octet-stream',
        },
        body: fileData,
      }).json();
      console.log(`  ✓ 上传: ${file.name} (${uploadRes.size} bytes)`);
    } catch (e) {
      console.error(`  ✗ 上传失败: ${file.name} — ${e.message}`);
      uploadFailed = true;
      break;
    }
  }

  if (uploadFailed) {
    console.error('\n  ✗ 上传过程中有失败，保留草稿 Release，不公开。');
    console.error('    请修复问题后重新运行，已上传的文件不会重复上传。');
    process.exit(1);
  }

  // ── 4. 通过 GitHub API 验证三个资产 ──
  console.log('\n  验证已上传资产...');
  let verifyFailed = false;
  let remoteAssets = [];
  try {
    const releaseInfo = await got.get(`${GH_API}/releases/${releaseId}`, { headers: GH_HEADERS }).json();
    remoteAssets = releaseInfo.assets || [];
  } catch (e) {
    console.error('  ✗ 无法获取 Release 资产列表:', e.message);
    process.exit(1);
  }

  // 归一化文件名匹配：GitHub 可能把空格替换成点号
  const normName = (s) => s.replace(/\s+/g, '.').replace(/\./g, '.').toLowerCase();

  for (const file of requiredFiles) {
    const remote = remoteAssets.find(a => normName(a.name) === normName(file.name));
    if (!remote) {
      console.error(`  ✗ 资产缺失: ${file.name}`);
      verifyFailed = true;
      continue;
    }
    const localSize = statSync(file.path).size;
    if (remote.size !== localSize) {
      console.error(`  ✗ 大小不匹配: ${file.name} (本地=${localSize} 远程=${remote.size})`);
      verifyFailed = true;
      continue;
    }
    console.log(`  ✓ ${file.name} (${remote.size} bytes)`);
  }

  if (verifyFailed) {
    console.error('\n  ✗ 资产验证失败，保留草稿 Release，不公开。');
    process.exit(1);
  }

  // ── 4b. 上传 dist 目录里所有历史 blockmap（让旧版本差分更新可获取）──
  try {
    const { readdirSync: _rd } = await import('node:fs');
    const oldBlockmaps = _rd(distDir).filter(f => f.endsWith('.exe.blockmap') && f !== blockmapName);
    for (const bm of oldBlockmaps) {
      try {
        const bmData = readFileSync(join(distDir, bm));
        await got.post(`${uploadUrlBase}?name=${encodeURIComponent(bm)}`, {
          headers: { ...GH_HEADERS, 'Content-Type': 'application/octet-stream' },
          body: bmData,
        }).json();
        console.log(`  ✓ 上传历史 blockmap: ${bm}`);
      } catch (e2) {
        console.log(`  ⚠ 跳过历史 blockmap: ${bm}`);
      }
    }
  } catch (e) {
    console.log('  ⚠ 历史 blockmap 上传跳过');
  }

  // ── 5. 全部验证通过，PATCH Release 设为正式发布 ──
  async function publishRelease() {
    return got.patch(`${GH_API}/releases/${releaseId}`, {
      headers: GH_HEADERS,
      json: { draft: false, make_latest: 'true' },
      throwHttpErrors: false,
    }).json();
  }

  let publishResult = await publishRelease();
  if (publishResult && publishResult.draft === false) {
    console.log(`  ✓ Release 已正式发布: ${RELEASE_REPO_URL}/releases/tag/${TAG}`);
  } else {
    // 422 "Repository is empty" — 仓库无 commit，无法公开 Release
    // 用 git 命令行初始化仓库 + 创建 tag，然后重试
    console.log('  ℹ 公开失败，尝试初始化仓库...');
    const { execSync } = await import('node:child_process');
    const tmpDir = join(process.env.TEMP || '/tmp', `fission_pub_${Date.now()}`);
    try {
      execSync(`git init`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git config user.name "Fission Studio Publisher"`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git config user.email "publisher@fission.studio"`, { cwd: tmpDir, stdio: 'pipe' });
      writeFileSync(join(tmpDir, 'README.md'), '# Fission Studio\n\n更新仓库：存放安装包和 latest.yml。\n');
      execSync(`git add README.md`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git commit -m "initial commit"`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git branch -M main`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git tag ${TAG}`, { cwd: tmpDir, stdio: 'pipe' });
      const remoteUrl = `https://${token}@github.com/${RELEASE_REPO}.git`;
      execSync(`git remote add origin ${remoteUrl}`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git push -u origin main`, { cwd: tmpDir, stdio: 'pipe' });
      execSync(`git push origin ${TAG}`, { cwd: tmpDir, stdio: 'pipe' });
      console.log('  ✓ 仓库已初始化，重新公开 Release...');
    } catch (initErr) {
      console.error('  ✗ 仓库初始化失败:', initErr.message);
      console.error('    Release 保持草稿状态，请手动初始化仓库后重新运行。');
      process.exit(1);
    } finally {
      try { rmSync(tmpDir, { recursive: true, force: true }); } catch {}
    }
    // 重试公开
    publishResult = await publishRelease();
    if (publishResult && publishResult.draft === false) {
      console.log(`  ✓ Release 已正式发布: ${RELEASE_REPO_URL}/releases/tag/${TAG}`);
    } else {
      console.error('  ✗ 公开 Release 失败（资产已上传，仍为草稿）:', JSON.stringify(publishResult));
      process.exit(1);
    }
  }
} else {
  console.log('\n--- 跳过 GitHub 上传（未指定 --upload）---');
}

// ── 完成 ──
console.log(`\n=== 发布流程完成 ===`);
console.log(`  版本: v${version}`);
console.log(`  安装包: ${setupExePath}`);
console.log(`  blockmap: ${blockmapPath}`);
console.log(`  latest.yml: ${latestYmlPath}`);
if (!doUpload) {
  console.log(`  ⚠ 尚未上传到 GitHub Release，用户暂时收不到更新。`);
  console.log(`  上传命令: node publish.mjs --upload（需 GITHUB_TOKEN）`);
}
