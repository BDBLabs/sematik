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
 const base=process.env.CORPUS_DIR.replace(/\/$/,'')+'/';
 async function setFile(selector,path){const {root}=await send('DOM.getDocument');const {nodeId}=await send('DOM.querySelector',{nodeId:root.nodeId,selector});assert(nodeId);await send('DOM.setFileInputFiles',{nodeId,files:[path]});}
 await setFile('input[accept=".json"]',base+'config/sources.lock.json');
 await setFile('input[accept=".jsonl,.txt"]',base+'data/provisions/AH401.jsonl');
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Open corpus').click()");
 await wait("document.body.innerText.includes('150 results')");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Candidate gaps99').click()");
 await wait("document.body.innerText.includes('99 results')");
 await setFile('input[accept=".pdf"]',base+'source/ah401.pdf');
 await wait("document.body.innerText.includes('PDF bytes match lock')");
 await evalJS("(()=>{const e=document.querySelector('textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'Verify with reviewer');e.dispatchEvent(new Event('input',{bubbles:true}));})()");
 await wait("[...document.querySelectorAll('button')].some(b=>b.textContent==='Export review draft'&&!b.disabled)");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Data Upload').click()");
 await wait("document.body.innerText.includes('Source Data')");
 await evalJS("[...document.querySelectorAll('button')].find(b=>b.textContent==='Corpus').click()");
 await wait("document.body.innerText.includes('99 results')");
 console.log('BROWSER PASS: real file import, candidate gap filter, PDF hash, notes, conversion navigation, retained corpus state');
} finally {ws?.close();chrome.kill();await sleep(500);await rm(dir,{recursive:true,force:true}).catch(()=>{});}
