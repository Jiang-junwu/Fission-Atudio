// 零依赖构建脚本：把 frontend/src/*.js 按依赖顺序拼接为 IIFE 包，输出到 static/canvas/canvas.bundle.js
// 同时把 canvas.css 复制到 static/canvas/canvas.css。可重复构建，不依赖任何 npm 包。
//
// 重要：static/canvas/canvas.bundle.js 和 static/canvas/canvas.css 是自动生成文件，
// 唯一可编辑源码位于 frontend/src/。请勿直接修改 static/canvas/ 下的任何文件。
// 同步方式：cd frontend && npm run build
//
// 两种运行模式：
//   - 默认（node build.mjs / npm run build）：生成并写入 static/canvas/
//   - --check（npm run check）：在内存里生成期望产物，与 static/canvas/ 当前内容比较；
//     一致 exit 0，不一致打印差异文件并 exit 1，**绝不写文件**。
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const srcDir = join(__dirname, "src");
const outDir = join(__dirname, "..", "static", "canvas");

const order = [
  "canvas.const.js",
  "canvas.api.js",
  "canvas.store.js",
  "canvas.actions.js",
  "canvas.automation.js",
  "canvas.view.js",
  "canvas.interact.js",
  "canvas.panel.js",
  "canvas.main.js",
];

const BANNER_BUNDLE =
  "/* ============================================================\n" +
  " * 自动生成文件，请勿直接修改；源文件位于 frontend/src\n" +
  " * 重新生成：cd frontend && npm run build （或 npm run check 验证一致性）\n" +
  " * fission studio 无限画布 — 零运行时依赖，无外部 CDN。\n" +
  " * ============================================================ */";

const BANNER_CSS =
  "/* ============================================================ */\n" +
  "/* 自动生成文件，请勿直接修改；源文件位于 frontend/src/canvas.css\n" +
  "/* 重新生成：cd frontend && npm run build */\n" +
  "/* ============================================================ */\n";

// 纯函数：在内存里生成 bundle 和 css 字符串。调用方决定写文件还是只比对。
function build() {
  const errors = [];
  let bundle = BANNER_BUNDLE + "\n(function(){\n";
  for (const name of order) {
    const path = join(srcDir, name);
    if (!existsSync(path)) {
      errors.push("缺少源文件：" + name);
      continue;
    }
    let src = readFileSync(path, "utf8");
    // 同一 IIFE 作用域内多次 const 会冲突，统一降级为可重复声明的 var
    src = src.replace(/const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g, "var Canvas = window.Canvas = window.Canvas || {};");
    bundle += "\n/* ====== " + name + " ====== */\n" + src + "\n";
  }
  bundle += "})();\n";
  if (errors.length) throw new Error(errors.join("\n"));

  const cssPath = join(srcDir, "canvas.css");
  const cssOut = existsSync(cssPath)
    ? BANNER_CSS + readFileSync(cssPath, "utf8")
    : null;

  return {
    bundlePath: join(outDir, "canvas.bundle.js"),
    cssPath: join(outDir, "canvas.css"),
    bundle,
    css: cssOut,
  };
}

function modeIsCheck() {
  return process.argv.includes("--check");
}

function runBuild() {
  const { bundlePath, cssPath, bundle, css } = build();
  mkdirSync(outDir, { recursive: true });
  writeFileSync(bundlePath, bundle, "utf8");
  if (css !== null) writeFileSync(cssPath, css, "utf8");
  console.log("构建完成 -> " + bundlePath + ", " + cssPath);
  console.log("提示：源文件位于 frontend/src/，请勿直接编辑 static/canvas/ 下文件。");
}

function runCheck() {
  const { bundlePath, cssPath, bundle, css } = build();
  const mismatches = [];

  function cmpOne(label, expectedPath, expected) {
    if (!existsSync(expectedPath)) {
      mismatches.push(label + ": 缺失（" + expectedPath + "），请运行 npm run build 生成");
      return;
    }
    const onDisk = readFileSync(expectedPath, "utf8");
    if (onDisk !== expected) {
      mismatches.push(label + ": 与源码不一致（" + expectedPath + "），请运行 npm run build 重新生成");
      return;
    }
    console.log("OK  " + label + "  " + expectedPath);
  }

  cmpOne("bundle", bundlePath, bundle);
  if (css !== null) cmpOne("css", cssPath, css);

  if (mismatches.length) {
    console.error("\n[check FAIL] 生成产物与源码不一致：");
    for (const m of mismatches) console.error("  - " + m);
    console.error("\n修复方式：cd frontend && npm run build");
    process.exit(1);
  }
  console.log("\n[check OK] 生成产物与源码一致");
}

// CLI 入口
try {
  if (modeIsCheck()) {
    runCheck();
  } else {
    runBuild();
  }
} catch (e) {
  console.error(e && e.stack || e);
  process.exit(2);
}
