#!/usr/bin/env node
/**
 * 一键发布脚本：打包后端 + 打包安装包 + 上传到 GitHub Releases（公有仓库）
 *
 * 用法：
 *   node publish.mjs              # 自动递增补丁版本号
 *   node publish.mjs --major       # 主版本号 +1
 *   node publish.mjs --minor       # 次版本号 +1
 *
 * 前提：
 *   1. 设置环境变量 GITHUB_TOKEN（需 repo 权限）
 *   2. PyInstaller 已安装
 *   3. electron-builder 已安装
 */

import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const pkgPath = join(__dirname, 'package.json');
const pkg = JSON.parse(readFileSync(pkgPath, 'utf-8'));

// 公有仓库（只放安装包，不放源码）
const RELEASE_REPO = 'Jiang-junwu/Fission-Atudio';
const RELEASE_REPO_URL = `https://github.com/${RELEASE_REPO}`;

// 递增版本号
function bumpVersion(version, type = 'patch') {
  const [major, minor, patch] = version.split('.').map(Number);
  if (type === 'major') return `${major + 1}.0.0`;
  if (type === 'minor') return `${major}.${minor + 1}.0`;
  return `${major}.${minor}.${patch + 1}`;
}

const versionType = process.argv.includes('--major') ? 'major'
  : process.argv.includes('--minor') ? 'minor'
  : 'patch';
const newVersion = bumpVersion(pkg.version, versionType);
pkg.version = newVersion;
writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + '\n', 'utf-8');

console.log(`\n=== 发布 Fission Studio v${newVersion} ===\n`);

// Step 1: PyInstaller 打包后端
console.log('[1/4] 打包 Python 后端 (PyInstaller)...');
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

// Step 2: electron-builder 打包安装包
console.log('[2/4] 打包 Electron 安装包...');
try {
  execSync('npx electron-builder --win --x64', {
    cwd: __dirname,
    stdio: 'inherit',
    env: { ...process.env, CSC_IDENTITY_AUTO_DISCOVERY: 'false' },
  });
  console.log('  ✓ 安装包打包完成');
} catch (e) {
  console.error('  ✗ 打包失败');
  process.exit(1);
}

// Step 3: 上传到 GitHub Releases（公有仓库）
console.log('[3/4] 上传到 GitHub Releases（公有仓库）...');
const token = process.env.GITHUB_TOKEN;
if (!token) {
  console.error('  ✗ 未设置 GITHUB_TOKEN 环境变量');
  console.error('  请运行: set GITHUB_TOKEN=你的token');
  process.exit(1);
}

const distDir = join(__dirname, 'dist');
const setupExe = join(distDir, `Fission Studio Setup ${newVersion}.exe`);
const blockmap = join(distDir, `Fission Studio Setup ${newVersion}.exe.blockmap`);
const latestYml = join(distDir, 'latest.yml');

if (!existsSync(setupExe)) {
  console.error(`  ✗ 安装包不存在: ${setupExe}`);
  process.exit(1);
}

// 用 GitHub API 创建 Release 并上传资源
async function uploadToGitHub() {
  const { default: got } = await import('got');
  // 创建 release
  const createRes = await got.post(`https://api.github.com/repos/${RELEASE_REPO}/releases`, {
    headers: {
      'Authorization': `token ${token}`,
      'Accept': 'application/vnd.github+json',
      'User-Agent': 'fission-studio-publisher',
    },
    json: {
      tag_name: `v${newVersion}`,
      name: `Fission Studio v${newVersion}`,
      body: `自动发布版本 v${newVersion}`,
      draft: false,
      prerelease: false,
    },
  }).json();

  const uploadUrl = createRes.upload_url.replace('{?name,label}', '');
  const releaseId = createRes.id;
  console.log(`  ✓ Release 创建成功: ${RELEASE_REPO_URL}/releases/tag/v${newVersion}`);

  // 上传文件
  const files = [
    { path: setupExe, name: `Fission Studio Setup ${newVersion}.exe` },
    { path: blockmap, name: `Fission Studio Setup ${newVersion}.exe.blockmap` },
  ];
  if (existsSync(latestYml)) {
    files.push({ path: latestYml, name: 'latest.yml' });
  }

  for (const file of files) {
    if (!existsSync(file.path)) {
      console.log(`  ⚠ 跳过不存在的文件: ${file.name}`);
      continue;
    }
    const fileData = readFileSync(file.path);
    const uploadRes = await got.post(`${uploadUrl}?name=${encodeURIComponent(file.name)}`, {
      headers: {
        'Authorization': `token ${token}`,
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'fission-studio-publisher',
        'Content-Type': 'application/octet-stream',
      },
      body: fileData,
    }).json();
    console.log(`  ✓ 上传: ${file.name}`);
  }
}

try {
  await uploadToGitHub();
  console.log('  ✓ 上传完成');
} catch (e) {
  console.error('  ✗ 上传失败:', e.message);
  console.error('  你可以手动上传 dist/ 下的文件到:', `${RELEASE_REPO_URL}/releases`);
  process.exit(1);
}

// Step 4: 完成（latest.yml 已在 Step 3 上传到 GitHub Releases，用户端自动读取）
console.log(`\n=== 发布完成！ ===`);
console.log(`  版本: v${newVersion}`);
console.log(`  下载: ${RELEASE_REPO_URL}/releases/latest`);
console.log(`  latest.yml 已上传，用户打开软件后自动检测并提示更新\n`);
