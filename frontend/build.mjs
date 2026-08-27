// 零依赖构建脚本：把 frontend/src/*.js 按依赖顺序拼接为 IIFE 包，输出到 static/canvas/canvas.bundle.js
// 同时把 canvas.css 复制到 static/canvas/canvas.css。可重复构建，不依赖任何 npm 包。
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const srcDir = join(__dirname, "src");
const outDir = join(__dirname, "..", "static", "canvas");
mkdirSync(outDir, { recursive: true });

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

const header = `/* fission studio 无限画布 — 自动构建产物（零运行时依赖，无外部 CDN）。
 * 由 frontend/build.mjs 拼接 frontend/src 生成，请勿手动编辑。
 * 重新构建：cd frontend && node build.mjs （或 npm run build）
 */`;

let bundle = header + "\n(function(){\n";
for (const name of order) {
  const path = join(srcDir, name);
  if (!existsSync(path)) throw new Error("缺少源文件：" + name);
  let src = readFileSync(path, "utf8");
  // 同一 IIFE 作用域内多次 const 会冲突，统一降级为可重复声明的 var
  src = src.replace(/const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g, "var Canvas = window.Canvas = window.Canvas || {};");
  bundle += "\n/* ====== " + name + " ====== */\n" + src + "\n";
}
bundle += "})();\n";

writeFileSync(join(outDir, "canvas.bundle.js"), bundle, "utf8");

// 复制 CSS
const cssPath = join(srcDir, "canvas.css");
if (existsSync(cssPath)) {
  const cssHeader = "/* fission studio 无限画布样式 — 自动构建产物 */\n";
  writeFileSync(join(outDir, "canvas.css"), cssHeader + readFileSync(cssPath, "utf8"), "utf8");
}

console.log("构建完成 -> static/canvas/canvas.bundle.js, static/canvas/canvas.css");
