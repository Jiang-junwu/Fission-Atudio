/**
 * Offline test: workflow card grid design verification.
 * Checks source HTML for CSS classes, responsive breakpoints, data fields, and no AI marketing.
 */
const fs = require('fs');
const path = require('path');

let PASS=0, FAIL=0;
function check(name,cond,detail){
  if(cond){PASS++;console.log(`  [PASS] ${name}`);}
  else{FAIL++;console.log(`  [FAIL] ${name}`+(detail?` — ${detail}`:''));}
}

console.log('=== Workflow Card Design Test ===\n');

const html = fs.readFileSync(path.join(__dirname,'static','index.html'),'utf8');

// 1. Responsive grid
check('3-column grid (repeat(3,1fr))', html.includes('grid-template-columns:repeat(3,1fr)'));
check('2-column breakpoint (1280px)', html.includes('@media(max-width:1280px){.wf-grid{grid-template-columns:repeat(2,1fr)}'));
check('1-column breakpoint (768px)', html.includes('@media(max-width:768px){.wf-grid{grid-template-columns:1fr}'));
check('Gap 20px', html.includes('gap:20px'));

// 2. Card structure
check('wf-card class exists', html.includes('.wf-card{'));
check('wf-preview 16:9', html.includes('aspect-ratio:16/9') || html.includes('aspect-ratio: 16/9'));
check('wf-title with line-clamp', html.includes('-webkit-line-clamp:2'));
check('wf-io (input/output) section', html.includes('.wf-io{'));
check('wf-meta section', html.includes('.wf-meta{'));
check('wf-foot with buttons', html.includes('.wf-foot{'));

// 3. Button styles
check('wf-btn-detail (outline)', html.includes('.wf-btn-detail{') && html.includes('border:1px solid'));
check('wf-btn-start (brand purple)', html.includes('.wf-btn-start{') && html.includes('background:var(--purple)'));
check('No gradient buttons', !html.includes('gradient') || html.indexOf('gradient') < html.indexOf('.wf-btn-start'));

// 4. No AI marketing
check('No "AI驱动"', !html.includes('AI驱动'));
check('No "智能大脑"', !html.includes('智能大脑'));
check('No robot emoji in cards', !html.includes('🤖'));
check('No magic wand emoji in cards', !html.includes('🪄'));
check('No neon glow', !html.includes('box-shadow:0 0 20px') && !html.includes('box-shadow:0 0 15px'));

// 5. Data source verification
check('_renderWfCard reads w.name', html.includes("w.name||'未命名工作流'"));
check('_renderWfCard reads w.description', html.includes('w.description'));
check('_renderWfCard reads w.author', html.includes('w.author'));
check('_renderWfCard reads w.published_at', html.includes('w.published_at'));
check('_renderWfCard reads w.version', html.includes('w.version'));
check('_renderWfCard reads w.node_count', html.includes('w.node_count'));
check('_wfInputs derives from node_types', html.includes('w.node_types'));
check('_wfOutputs derives from node_types', html.includes('_wfOutputs'));
check('Empty state for missing description', html.includes('暂无工作流说明'));

// 6. Preview logic
check('Video preview priority', html.includes('preview_video_url') && html.includes('<video'));
check('Image preview fallback', html.includes('preview_image_url') && html.includes('<img'));
check('Flow thumbnail fallback', html.includes('wf-preview-flow') && html.includes('wf-flow-block'));
check('Play icon on video', html.includes('wf-play-icon'));
check('No fake AI images', !html.includes('fake') || html.indexOf('fake') < 0);

// 7. Status badges
check('Published status', html.includes("status='已发布'") || html.includes("'已发布'"));
check('Draft status', html.includes("status='草稿'") || html.includes("'草稿'"));
check('Disabled status', html.includes("status='已停用'") || html.includes("'已停用'"));
check('Status badge low saturation', html.includes('.wf-status-badge') && !html.includes('neon'));

// 8. Interaction
check('Card click → pmShowWorkflowDetail', html.includes("onclick=\"pmShowWorkflowDetail("));
check('Start button → pmCreateRun', html.includes("pmCreateRun("));
check('Detail button stops propagation', html.includes('event.stopPropagation()'));
check('_renderWfCard does not call fetch', !html.includes('_renderWfCard') || html.split('_renderWfCard')[1].split('function')[0].indexOf('fetch') < 0);

// 9. Skeleton screen
check('Skeleton during load', html.includes('wf-skeleton'));

// 10. No gradient text
check('No gradient text on title', !html.includes('background-clip:text') || html.indexOf('background-clip:text') < html.indexOf('.wf-title'));

// 11. White card, light border
check('White background', html.includes('background:#fff') && html.includes('.wf-card'));
check('1px border', html.includes('border:1px solid var(--line)') && html.includes('.wf-card'));
check('Border radius 12px', html.includes('border-radius:12px') && html.includes('.wf-card'));
check('Hover translateY(1px)', html.includes('translateY(-1px)') || html.includes('translateY(1px)'));

// 12. Mode display
check('Auto mode shows 自动执行', html.includes("'自动执行'"));
check('Manual mode shows 包含人工步骤', html.includes("'包含人工步骤'"));

console.log(`\n=== Results: ${PASS} passed, ${FAIL} failed ===`);
if(FAIL>0){process.exit(1);}
console.log('ALL TESTS PASSED');
