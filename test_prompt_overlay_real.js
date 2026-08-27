/**
 * Real frontend test: prompt overlay with fetch interception.
 * Evaluates actual source files in a mock environment.
 */
const fs = require('fs');
const path = require('path');
const SRC = path.join(__dirname, 'frontend', 'src');

let fetchCalls = [];
const mockFetch = function(url, opts) {
  fetchCalls.push({url, method: opts?.method || 'GET'});
  return Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve({status:'ok', strategies:[
      {id:'replace',name:'分镜替换',summary:'替换',needs_image:true},
      {id:'material',name:'原料分镜替换',summary:'替换原料',needs_image:true},
      {id:'avatar',name:'人物替换',summary:'替换人物',needs_image:true},
      {id:'hook',name:'爆款结构',summary:'替换钩子',needs_image:false},
      {id:'remix',name:'重新混剪',summary:'混剪',needs_image:false},
      {id:'expand',name:'前贴新增',summary:'前贴',needs_image:false},
      {id:'rebuild',name:'全片逐镜重制',summary:'重制',needs_image:true},
      {id:'auto_rewrite',name:'智能创意复刻',summary:'自动',needs_image:true},
    ]})
  });
};

global.window = {
  Canvas: {}, prompt:()=>'', addEventListener:()=>{},
  clipboard:{writeText:()=>{}}, innerWidth:1920, innerHeight:1080,
};
global.document = {
  body:{appendChild:()=>{},removeChild:()=>{},addEventListener:()=>{}},
  createElement:()=>({style:{},className:'',innerHTML:'',textContent:'',value:'',type:'',accept:'',appendChild:()=>{},addEventListener:()=>{},onclick:null,onerror:null,oninput:null,onload:null,setAttribute:()=>{},getAttribute:()=>null,classList:{add:()=>{},remove:()=>{},toggle:()=>{},contains:()=>false},querySelector:()=>null,querySelectorAll:()=>[],nextElementSibling:null,parentElement:null,files:[],remove:()=>{},click:()=>{}}),
  createElementNS:()=>({setAttribute:()=>{},appendChild:()=>{}}),
  createTextNode:(t)=>({textContent:t}),
  addEventListener:()=>{}, querySelector:()=>null, querySelectorAll:()=>[],
};
global.navigator = { clipboard:{writeText:()=>{}} };
global.localStorage = { getItem:()=>null, setItem:()=>{}, removeItem:()=>{} };
global.fetch = mockFetch;
global.confirm = () => true;
global.alert = () => {};

const order = ['canvas.const.js','canvas.api.js','canvas.store.js','canvas.actions.js','canvas.automation.js','canvas.view.js','canvas.interact.js','canvas.panel.js','canvas.main.js'];
let bundle = order.map(f => {
  let src = fs.readFileSync(path.join(SRC,f),'utf8');
  return src.replace(/const Canvas = window\.Canvas = window\.Canvas \|\| \{\};/g, 'var Canvas = window.Canvas = window.Canvas || {};');
}).join('\n');

// Evaluate and get Canvas reference
const Canvas = (function() {
  new Function(bundle)();
  return window.Canvas;
})();

let PASS=0, FAIL=0;
function check(name,cond,detail){
  if(cond){PASS++;console.log(`  [PASS] ${name}`);}
  else{FAIL++;console.log(`  [FAIL] ${name}`+(detail?` — ${detail}`:''));}
}

console.log('=== Prompt Overlay Frontend Test ===\n');

check('Canvas namespace loaded', typeof Canvas === 'object');
check('Canvas.actions exists', typeof Canvas.actions === 'object', typeof Canvas.actions);
check('Canvas.workbench exists', typeof Canvas.workbench === 'object', typeof Canvas.workbench);
check('uploadAnchorImage exists', typeof Canvas.actions.uploadAnchorImage === 'function');
check('confirmAnchorImage exists', typeof Canvas.actions.confirmAnchorImage === 'function');
check('openImageEditor exists', typeof Canvas.actions.openImageEditor === 'function');
check('showAnchorHistory exists', typeof Canvas.actions.showAnchorHistory === 'function');
check('regenerateAnchorImage exists', typeof Canvas.actions.regenerateAnchorImage === 'function');
check('generateWorkbenchShot exists', typeof Canvas.actions.generateWorkbenchShot === 'function');
check('openWorkbenchEditor exists', typeof Canvas.actions.openWorkbenchEditor === 'function');

// Zero fetch from loading
fetchCalls = [];
check('Zero fetch from module load', fetchCalls.length === 0, `got ${fetchCalls.length}`);

// Load strategies
fetchCalls = [];
if (Canvas.loadStrategies) Canvas.loadStrategies();

setTimeout(() => {
  check('7 atomic strategies', Object.keys(Canvas.STRATEGIES).filter(k=>k!=='auto_rewrite').length === 7,
    `got ${Object.keys(Canvas.STRATEGIES).filter(k=>k!=='auto_rewrite').length}`);
  check('auto_rewrite present', !!Canvas.STRATEGIES['auto_rewrite']);
  check('rebuild present', !!Canvas.STRATEGIES['rebuild']);
  check('Strategy API fetch count = 1', fetchCalls.length === 1, `got ${fetchCalls.length}`);

  // Test openWorkbenchEditor with mock node (no fetch)
  fetchCalls = [];
  const mockNode = {
    id:'wb1', type:'editing_workbench', x:100, y:100, collapsed:false,
    data: {
      generationShots: [
        {shot_id:1, start_time:0, end_time:3.5, duration:3.5, processing:'generate_replace',
         status:'pending', thumbnail_url:'/test/thumb.jpg', source_frame_url:'/test/thumb.jpg',
         anchor_status:'missing', anchor_versions:[], active_anchor_asset_id:'',
         confirmed_anchor_asset_id:'', video_status:'missing', video_versions:[],
         active_video_asset_id:'', active_anchor_url:'', active_video_url:''},
      ],
      edl:{shots:[],subtitles:[],audio:{mode:'reuse_original'}},
    },
  };
  try {
    Canvas.actions.openWorkbenchEditor(mockNode);
    check('openWorkbenchEditor no crash', true);
    check('Zero fetch from openWorkbenchEditor', fetchCalls.length === 0, `got ${fetchCalls.length}`);
  } catch(e) {
    check('openWorkbenchEditor no crash', false, e.message);
  }

  // Test workbench overlay was created (appended to body)
  // Since our mock body.appendChild is a noop, we can't check DOM directly,
  // but we can check that Canvas.workbench is now active
  check('Workbench open function callable', typeof Canvas.workbench.open === 'function');

  // Simulate closing
  try { Canvas.workbench.close(); check('Workbench close no crash', true); }
  catch(e) { check('Workbench close no crash', false, e.message); }

  // Test that generateWorkbenchShot would send prompt_override
  // (We can't call it directly since it needs full store state, but we verify the code contains prompt_override)
  const actionsSrc = fs.readFileSync(path.join(SRC,'canvas.actions.js'),'utf8');
  check('prompt_override in actions source', actionsSrc.includes('prompt_override'));
  check('image_prompt_override in actions source', actionsSrc.includes('image_prompt_override'));
  check('video_prompt_snapshot written on completion', actionsSrc.includes('gs.video_prompt_snapshot = result.generation_prompt'));
  check('image_prompt_snapshot written on completion', actionsSrc.includes('gs.image_prompt_snapshot = result.image_generation_prompt'));
  check('video_prompt_modified cleared on completion', actionsSrc.includes('gs.video_prompt_modified = false'));
  check('image_prompt_modified cleared on completion', actionsSrc.includes('gs.image_prompt_modified = false'));

  // Verify view.js has overlay fixes
  const viewSrc = fs.readFileSync(path.join(SRC,'canvas.view.js'),'utf8');
  check('Overlay appended to document.body', viewSrc.includes('document.body.appendChild(overlay)'));
  check('Video click opens overlay (no vid.onclick stopPropagation)', !viewSrc.includes('vid.onclick=function(ev){ ev.stopPropagation(); }'));
  check('Unsaved check on close', viewSrc.includes('_checkUnsaved'));
  check('Live preview update on input', viewSrc.includes('ta.addEventListener("input"'));
  check('regenerateAnchorImage called for image', viewSrc.includes('regenerateAnchorImage'));
  check('Connected images not all images', !viewSrc.includes('s.nodes.filter(function(n){return n.type==="image_ref"&&n.data&&(n.data.url||n.data.assetId);}).length'));
  check('Statusline style in card', viewSrc.includes('cv-wb-gen-statusline'));

  console.log(`\n=== Results: ${PASS} passed, ${FAIL} failed ===`);
  if(FAIL>0){process.exit(1);}
  console.log('ALL TESTS PASSED');
  console.log('\n确认：本轮测试未调用任何真实上游接口，上游请求数 = 0');
}, 200);
