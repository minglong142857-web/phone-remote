// 用法: node shot.mjs <url> <outfile> [width] [height] [waitMs] [evalJs]
import { spawn } from 'node:child_process';
import fs from 'node:fs';

const [url, out, width = 390, height = 844, waitMs = 3500, evalJs = ''] = process.argv.slice(2);
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const port = 9233 + Math.floor(Math.random() * 200);
const proc = spawn(chrome, ['--headless', `--remote-debugging-port=${port}`, '--no-first-run', '--user-data-dir=/tmp/rcshot-profile', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));

try {
  let tabs = null;
  for (let i = 0; i < 30; i++) {
    await sleep(300);
    try { tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); if (tabs.length) break; } catch {}
  }
  const ws = new WebSocket(tabs[0].webSocketDebuggerUrl);
  await new Promise(r => ws.onopen = r);
  let idc = 0; const pend = new Map();
  ws.onmessage = ev => { const m = JSON.parse(ev.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result || {}); pend.delete(m.id); } };
  const cmd = (method, params = {}) => new Promise(r => { const id = ++idc; pend.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
  await cmd('Emulation.setDeviceMetricsOverride', { width: +width, height: +height, deviceScaleFactor: 2, mobile: true });
  await cmd('Page.enable');
  await cmd('Runtime.enable');
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.method === 'Runtime.exceptionThrown') console.log('JS异常:', JSON.stringify(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text).slice(0, 200));
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') console.log('console.error:', JSON.stringify(m.params.args?.[0]?.value || '').slice(0, 200));
  });
  await cmd('Page.navigate', { url });
  await sleep(+waitMs);
  if (evalJs) { await cmd('Runtime.evaluate', { expression: evalJs }); await sleep(800); }
  const shot = await cmd('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
  console.log('shot-ok', out);
  ws.close();
} finally { proc.kill(); }
