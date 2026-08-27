/**
 * Offline test: banner removed, compact status label, page switching.
 * Verifies:
 * 1. No cv-degraded-banner in source or bundle
 * 2. Status label exists in toolbar
 * 3. renderStatusLabel replaces renderBanner
 * 4. One-time toast on status change
 * 5. No toast on subsequent renders (switching canvas)
 * 6. showStatusPopover creates popover element
 * 7. Label not shown on non-canvas pages (only in canvas toolbar)
 * 8. No hardcoded "上游欠费" or "Gemini未配置" text
 */
const fs = require('fs');
const path = require('path');
const SRC = path.join(__dirname, 'frontend', 'src');

let PASS=0, FAIL=0;
function check(name,cond,detail){
  if(cond){PASS++;console.log(`  [PASS] ${name}`);}
  else{FAIL++;console.log(`  [FAIL] ${name}`+(detail?` — ${detail}`:''));}
}

console.log('=== Banner Removal & Status Label Test ===\n');

// --- Source file checks ---
const viewSrc = fs.readFileSync(path.join(SRC,'canvas.view.js'),'utf8');
const panelSrc = fs.readFileSync(path.join(SRC,'canvas.panel.js'),'utf8');
const cssSrc = fs.readFileSync(path.join(SRC,'canvas.css'),'utf8');
const bundleSrc = fs.readFileSync(path.join(__dirname,'static','canvas','canvas.bundle.js'),'utf8');
const bundleCss = fs.readFileSync(path.join(__dirname,'static','canvas','canvas.css'),'utf8');

// 1. Banner removed from source
check('No cv-degraded-banner in view.js', !viewSrc.includes('cv-degraded-banner'));
check('No renderBanner in view.js', !viewSrc.includes('function renderBanner()'));
check('No cv-degraded-banner in css', !cssSrc.includes('.cv-degraded-banner'));
check('No cv-degraded-banner in bundle.js', !bundleSrc.includes('cv-degraded-banner'));
check('No cv-degraded-banner in bundle.css', !bundleCss.includes('.cv-degraded-banner'));

// 2. Status label added
check('renderStatusLabel in view.js', viewSrc.includes('function renderStatusLabel()'));
check('renderStatusLabel called in render()', viewSrc.includes('renderStatusLabel();'));
check('cv-gen-status-label in panel.js', panelSrc.includes('cv-gen-status-label'));
check('showStatusPopover in view.js', viewSrc.includes('function showStatusPopover'));
check('cv-gen-status-label in css', cssSrc.includes('.cv-gen-status-label'));
check('cv-gen-status-popover in css', cssSrc.includes('.cv-gen-status-popover'));

// 3. Status label in bundle
check('renderStatusLabel in bundle.js', bundleSrc.includes('renderStatusLabel'));
check('cv-gen-status-label in bundle.js', bundleSrc.includes('cv-gen-status-label'));
check('showStatusPopover in bundle.js', bundleSrc.includes('showStatusPopover'));

// 4. One-time toast logic
check('_prevGenStatus tracking', viewSrc.includes('_prevGenStatus'));
check('Toast only on available->unavailable', viewSrc.includes('_prevGenStatus === "available"'));
check('No toast on subsequent renders', viewSrc.includes('_prevGenStatus = newStatus') && !viewSrc.includes('Canvas.toast.*renderBanner'));

// 5. No hardcoded text
check('No "上游欠费" in view.js', !viewSrc.includes('上游欠费'));
check('No "Gemini未配置" in view.js', !viewSrc.includes('Gemini未配置'));
check('No "Gemini 不可用" in view.js (as hardcoded reason)', !viewSrc.includes('"Gemini 不可用"'));
check('Reason uses dynamic caps', viewSrc.includes('c.video_generation&&c.video_generation.reason'));

// 6. Popover has disabled + local lists
check('Popover shows disabled list', viewSrc.includes('_disabledList'));
check('Popover shows local capabilities', viewSrc.includes('本地剪辑') && viewSrc.includes('FFmpeg合成'));
check('Popover closes on outside click', viewSrc.includes('removeEventListener("mousedown", closePop)'));

// 7. Label doesn't block non-canvas pages
// The label is only in canvas.panel.js toolbar, which only renders in the canvas page
check('Label only in canvas toolbar (panel.js)', panelSrc.includes('cv-gen-status-label') && !fs.readFileSync(path.join(__dirname,'static','index.html'),'utf8').includes('cv-gen-status-label'));

// 8. No banner DOM creation
check('No Canvas.dom.banner in view.js', !viewSrc.includes('Canvas.dom.banner'));

// 9. CSS label height constraint
check('Label font-size <= 11px', cssSrc.includes('.cv-gen-status-label{font-size:11px'));
check('Label padding <= 2px 8px', cssSrc.includes('padding:2px 8px'));
check('Label white-space:nowrap', cssSrc.includes('white-space:nowrap'));

console.log(`\n=== Results: ${PASS} passed, ${FAIL} failed ===`);
if(FAIL>0){process.exit(1);}
console.log('ALL TESTS PASSED');
