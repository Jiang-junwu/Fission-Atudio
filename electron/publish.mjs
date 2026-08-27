#!/usr/bin/env node
/**
 * 一键发布脚本：打包后端 + 打包安装包 + 上传到 GitHub Releases
 *
 * 用法：
 *   node publish.mjs              # 自动递增补丁版本号
 *   node publish.mjs --major       # 主版本号 +1
 *   node publish.mjs --minor       # 次版本号 +1
 *
 * 前提：
 *   1. 已安装 gh CLI 并登录（gh auth login）
 *   2. 或设置了 GITHUB_TOKEN 环境变量
 */

import { readFileSync, writeFileSync } from 'node:fs';
import { execSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const pkgPath = join(__dirname, 'package.json');
const pkg = JSON.parse(readFileSync(pkgPath, 'utf-8'));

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

// Step 2: electron-builder 打包 + 发布到 GitHub
console.log('[2/3] 打包 Electron 安装包并上传 GitHub...');
try {
  execSync('npx electron-builder --win --x64 --publish always', {
    cwd: __dirname,
    stdio: 'inherit',
    env: { ...process.env, CSC_IDENTITY_AUTO_DISCOVERY: 'false' },
  });
  console.log('  ✓ 安装包已上传到 GitHub Releases');
} catch (e) {
  console.error('  ✗ 打包或上传失败');
  console.error('  如果是 gh 未登录，请先运行: gh auth login');
  console.error('  或设置环境变量: set GITHUB_TOKEN=你的token');
  process.exit(1);
}

// Step 3: 完成
console.log(`\n[3/3] 发布完成！`);
console.log(`  版本: v${newVersion}`);
console.log(`  仓库: https://github.com/Jiang-junwu/Fission-Atudio/releases`);
console.log(`  用户打开软件后会自动检测并下载更新\n`);
