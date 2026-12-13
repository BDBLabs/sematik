import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import assert from 'node:assert/strict';
assert(process.env.CORPUS_DIR, 'Set CORPUS_DIR to a local AH Corpus checkout');
const dir = await mkdtemp(join(tmpdir(),'sematik-corpus-chrome-'));
const chrome = spawn(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--remote-debugging-port=0','--user-data-dir='+dir,'about:blank'],{stdio:'ignore'});
const sleep = ms => new Promise(r=>setTimeout(r,ms));
let ws;
try {
 let port;
 for(let i=0;i<100;i++){try {port=(await readFile(join(dir,'DevToolsActivePort'),'utf8')).split('\n')[0];break;}catch{await sleep(100);}}
 assert(port,'Chrome did not start');
 const pages=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 ws=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j;});
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&pending.has(m.id)){const [r,j]=pending.get(m.id);pending.delete(m.id);m.error?j(Error(JSON.stringify(m.error))):r(m.result);}};
 const send=(method,params={})=>new Promise((r,j)=>{const n=++id;pending.set(n,[r,j]);ws.send(JSON.stringify({id:n,method,params}));});
 const evalJS=async expression=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const wait=async expression=>{for(let i=0;i<100;i++){if(await evalJS(expression))return;await sleep(100);}throw Error('Timed out: '+expression);};
 await send('Page.enable');await send('Page.navigate',{url:'http://127.0.0.1:5188/'});
 await wait("document.body.innerText.includes('Open a corpus export')");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Document library').click()");
 await wait("document.body.innerText.includes('Add source documents')");
 const {root}=await send('DOM.getDocument');
 const {nodeId}=await send('DOM.querySelector',{nodeId:root.nodeId,selector:'input[aria-label="Add source documents"]'});
 await send('DOM.setFileInputFiles',{nodeId,files:[process.env.CORPUS_DIR.replace(/\/$/,'')+'/source/ah401.pdf']});
 for(let i=0;i<300;i++){if(await evalJS("document.body.innerText.includes('1 source documents')"))break;await sleep(100);}
 assert(await evalJS("document.body.innerText.includes('1 source documents')"),await evalJS('document.body.innerText'));
 assert(await evalJS("document.body.innerText.includes('PDF page 1')"));
 const setValue=async(selector,value)=>evalJS(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});Object.getOwnPropertyDescriptor(e instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
 await setValue('input[placeholder="Search for a phrase"]','change in ownership');
 await wait("document.body.innerText.includes('displayed matches')");
 assert(await evalJS("document.body.innerText.includes('30 displayed matches')"));
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Compare requirements').click()");
 await setValue('textarea[placeholder="Records must be retained for seven years."]','Transfer of a present interest in real property.\nZzznonexistentterm');
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Find supporting candidates').click()");
 await wait("document.body.innerText.includes('2 requirements examined · 1 without lexical candidates')");
 await send('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:dir});
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Export candidate report').click()");
 let report;
 for(let i=0;i<100;i++){try{report=JSON.parse(await readFile(join(dir,'sematik-requirement-candidates.json'),'utf8'));break;}catch{await sleep(100);}}
 assert(report);assert.equal(report.status,'unadjudicated');assert.equal(report.requirements.length,2);assert(report.requirements[0].candidates.length);assert.equal(report.requirements[1].candidates.length,0);
 await setValue('input[aria-label="Project name"]','AH401 review');
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Save project').click()");
 let snapshot;
 for(let i=0;i<100;i++){try{snapshot=JSON.parse(await readFile(join(dir,'sematik-project.json'),'utf8'));break;}catch{await sleep(100);}}
 assert(snapshot);assert.equal(snapshot.name,'AH401 review');assert.equal(snapshot.documents.length,1);assert.equal(snapshot.active,'compare');assert.match(snapshot.requirements,/present interest/);
 await send('Page.reload');
 await wait("document.body.innerText.includes('Open a corpus export')");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Document library').click()");
 const open=async path=>{const {root}=await send('DOM.getDocument');const {nodeId}=await send('DOM.querySelector',{nodeId:root.nodeId,selector:'input[aria-label="Open project"]'});await send('DOM.setFileInputFiles',{nodeId,files:[path]});};
 await open(join(dir,'sematik-project.json'));
 await wait("document.body.innerText.includes('Project opened.')");
 assert(await evalJS("document.body.innerText.includes('Restored snapshot')"));
 assert.equal(await evalJS("document.querySelector('input[aria-label=\"Project name\"]').value"),'AH401 review');
 assert.equal(await evalJS("document.querySelector('textarea[placeholder=\"Records must be retained for seven years.\"]').value"),snapshot.requirements);
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Find supporting candidates').click()");
 await wait("document.body.innerText.includes('2 requirements examined · 1 without lexical candidates')");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Export candidate report').click()");
 let restoredReport;
 for(let i=0;i<100;i++){try{restoredReport=JSON.parse(await readFile(join(dir,'sematik-requirement-candidates (1).json'),'utf8'));break;}catch{await sleep(100);}}
 // Chrome may overwrite rather than suffix in headless mode.
 if(!restoredReport)restoredReport=JSON.parse(await readFile(join(dir,'sematik-requirement-candidates.json'),'utf8'));
 assert.equal(restoredReport.sourceProvenance,'restored_snapshot_unverified');assert.deepEqual(restoredReport.requirements,report.requirements);
 console.log('BROWSER PASS: save project, reload, reopen, restore source and requirements, regenerate identical candidates, provenance marked unverified');

} finally {ws?.close();chrome.kill();await sleep(500);await rm(dir,{recursive:true,force:true}).catch(()=>{});}
