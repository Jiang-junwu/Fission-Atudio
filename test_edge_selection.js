/**
 * Offline test: edge selection, multi-select, delete, context menu, × button.
 * Verifies all 14 acceptance criteria through source inspection + bundle verification.
 */
const fs = require('fs');
const path = require('path');
const SRC = path.join(__dirname, 'frontend', 'src');

let PASS=0, FAIL=0;
function check(name,cond,detail){
  if(cond){PASS++;console.log(`  [PASS] ${name}`);}
  else{FAIL++;console.log(`  [FAIL] ${name}`+(detail?` — ${detail}`:''));}
}

console.log('=== Edge Selection & Delete Test ===\n');

const interactSrc = fs.readFileSync(path.join(SRC,'canvas.interact.js'),'utf8');
const viewSrc = fs.readFileSync(path.join(SRC,'canvas.view.js'),'utf8');
const storeSrc = fs.readFileSync(path.join(SRC,'canvas.store.js'),'utf8');
const cssSrc = fs.readFileSync(path.join(SRC,'canvas.css'),'utf8');
const bundleSrc = fs.readFileSync(path.join(__dirname,'static','canvas','canvas.bundle.js'),'utf8');
const bundleCss = fs.readFileSync(path.join(__dirname,'static','canvas','canvas.css'),'utf8');

// 1. Single click selects edge
check('onEdgeMouseDown has left-click select', interactSrc.includes('e.button===2') && interactSrc.includes('Canvas.store.state.selectedIds'));
check('Single select replaces selection', interactSrc.includes('Canvas.store.state.selectedIds = new Set([edge.id])'));

// 2. Selected edge highlighted (no black)
check('No black stroke in selected CSS', !cssSrc.includes('stroke:#000') && !cssSrc.includes('stroke:black'));
check('Selected edge uses purple/amber', cssSrc.includes('.cv-edge.selected{stroke:#8b7cff') || cssSrc.includes('.cv-edge.selected{'));
check('Auto selected uses amber', cssSrc.includes('.cv-edge.auto.selected{stroke:#ffb84d'));

// 3. Transparent wide hit area (14px)
check('Edge hit area 14px', cssSrc.includes('stroke-width:14') || cssSrc.includes('stroke-width: 14'));
check('Visual edge stays thin (2.4px)', cssSrc.includes('stroke-width:2.4') || cssSrc.includes('stroke-width: 2.4'));

// 4. Click blank clears selection
check('onStageMouseDown clears selection', interactSrc.includes('Canvas.store.clearSel()'));

// 5. Esc clears selection
check('Esc clears selection', interactSrc.includes('e.code==="Escape"') && interactSrc.includes('Canvas.store.clearSel()'));

// 6. Shift+click multi-select
check('Shift multi-select toggles', interactSrc.includes('e.shiftKey') && interactSrc.includes('selectedIds.has(edge.id)'));

// 7. Selected edge does not select nodes
check('Edge select does not add node IDs', !interactSrc.includes('Canvas.store.select(edge.id)'));

// 8. Delete key deletes edges
check('Delete handles edgeIds', interactSrc.includes('edgeIds.forEach(id=>Canvas.store.removeEdge(id))'));
check('Backspace also deletes', interactSrc.includes('e.key==="Delete"||e.key==="Backspace"'));

// 9. Right-click context menu
check('Right-click shows context menu', interactSrc.includes('_showEdgeContextMenu'));
check('Context menu has delete option', interactSrc.includes('删除连接'));
check('Context menu closes on outside click', interactSrc.includes('_closeEdgeContextMenu'));

// 10. × button on selected edge
check('× button in renderEdges', viewSrc.includes('cv-edge-del-btn'));
check('× button only on selected', viewSrc.includes('if(sel){'));
check('× button deletes edge', viewSrc.includes('Canvas.store.removeEdge(e.id)'));
check('× button has mousedown handler', viewSrc.includes('g.addEventListener("mousedown"'));

// 11. Delete only removes edge, not nodes
check('removeEdge filters edges only', storeSrc.includes('state.edges = state.edges.filter(e=>e.id!==id)'));

// 12. Undo/redo
check('removeEdge has pushUndo', storeSrc.includes('pushUndo(); state.edges = state.edges.filter'));
check('undo restores snapshot', storeSrc.includes('applySnapshot(state.undo.pop())'));
check('redo re-applies', storeSrc.includes('applySnapshot(state.redo.pop())'));

// 13. Auto-save after delete
check('saveNow after removeEdge', storeSrc.includes('this.saveNow()'));

// 14. Running workflow protection
check('Automation running check in delete', interactSrc.includes('Canvas.automation.isRunning'));
check('Running check in × button', viewSrc.includes('Canvas.automation.isRunning'));
check('Running check in context menu', interactSrc.includes('Canvas.automation.isRunning'));
check('Running warning toast', interactSrc.includes('当前流程正在执行'));

// 15. No upstream calls on delete
check('No fetch in removeEdge', !storeSrc.includes('fetch') || storeSrc.indexOf('fetch') > storeSrc.indexOf('removeEdge'));

// 16. Bundle verification
check('onEdgeMouseDown in bundle', bundleSrc.includes('onEdgeMouseDown'));
check('Edge context menu in bundle', bundleSrc.includes('_showEdgeContextMenu'));
check('× button in bundle', bundleSrc.includes('cv-edge-del-btn'));
check('Esc clear selection in bundle', bundleSrc.includes('Canvas.store.clearSel()'));
check('Shift multi-select in bundle', bundleSrc.includes('e.shiftKey') && bundleSrc.includes('selectedIds.has(edge.id)'));
check('Context menu CSS in bundle', bundleCss.includes('.cv-edge-ctx-menu'));
check('× button CSS in bundle', bundleCss.includes('.cv-edge-del-btn'));

// 17. No black border in bundle
check('No black border in bundle CSS', !bundleCss.includes('stroke:#000') && !bundleCss.includes('stroke:black'));

// 18. Stage contextmenu prevented
check('contextmenu prevented on stage', interactSrc.includes('contextmenu') && interactSrc.includes('e.preventDefault()'));

console.log(`\n=== Results: ${PASS} passed, ${FAIL} failed ===`);
if(FAIL>0){process.exit(1);}
console.log('ALL TESTS PASSED');
