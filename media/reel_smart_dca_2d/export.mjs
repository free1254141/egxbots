// export.mjs — headless Chrome frame export: renders deterministic frames via
// window.renderAt(t) and pipes PNGs straight into FFmpeg (image2pipe -> libx264).
// Usage: node export.mjs [--till 42.1] [--fps 30]
import { createRequire } from 'node:module';
import path from 'node:path';
import http from 'node:http';
import fs from 'node:fs';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const require = createRequire('e:/stokscan_AI/media/reel_smart_dca/package.json');
const puppeteer = require('puppeteer-core');

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = __dirname;
const OUT = path.join(ROOT, 'out');
fs.mkdirSync(OUT, { recursive: true });

const FPS = 30;
// total render time = VO timeline + a short hold on the final scene
const DUR = JSON.parse(fs.readFileSync(path.join(ROOT, 'assets', 'vo_timing.json'), 'utf8')).total_dur + 1.2;
const W = 1080, H = 1920;
const CHROME_PATHS = [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
];
const chromeExe = CHROME_PATHS.find((p) => fs.existsSync(p));
if (!chromeExe) throw new Error('No Chrome/Edge executable found');

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json', '.ttf': 'font/ttf', '.png': 'image/png', '.mp3': 'audio/mpeg' };

// ---- ephemeral static server
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(req.url.split('?')[0]);
  if (p === '/') p = '/index.html';
  const fp = path.join(ROOT, p);
  if (!fp.startsWith(ROOT) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
    res.writeHead(404); res.end('nf'); return;
  }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(fp)] || 'application/octet-stream' });
  fs.createReadStream(fp).pipe(res);
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const url = `http://127.0.0.1:${port}/index.html`;
console.log(`[serve] ${url}`);

let ffmpegBin = process.env.FFMPEG_BIN;
if (!ffmpegBin) {
  const { spawnSync } = await import('node:child_process');
  const r = spawnSync('python', ['-c', 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'], { encoding: 'utf8' });
  if (r.status === 0 && r.stdout.trim()) ffmpegBin = r.stdout.trim();
}
if (!ffmpegBin) throw new Error('FFmpeg not found (set FFMPEG_BIN)');

async function launch(gpuFlags) {
  return puppeteer.launch({
    executablePath: chromeExe,
    headless: true,
    args: [
      ...gpuFlags,
      `--window-size=${W},${H}`,
      '--disable-infobars', '--no-first-run', '--no-default-browser-check',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
      '--font-render-hinting=none',
    ],
    defaultViewport: { width: W, height: H },
  });
}

let browser;
try {
  // 2D-canvas-only content: software compositing guarantees non-black
  // page.screenshot() output (GPU headless compositing returns black frames).
  browser = await launch(['--disable-gpu']);
  console.log('[gpu] software compositing (--disable-gpu)');
} catch (e) {
  console.log(`[gpu] launch failed (${e.message}); retry minimal`);
  browser = await launch([]);
}

const page = await browser.newPage();
const consoleErrors = [];
page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
page.on('pageerror', (e) => consoleErrors.push(String(e)));

await page.goto(url, { waitUntil: 'networkidle0' });
// wait for boot (fonts + backdrop + vo_timing)
for (let i = 0; i < 120; i++) {
  const st = await page.evaluate(() => window.__ready && window.__ready());
  if (st && st.ready) { console.log(`[boot] ready, duration=${st.duration.toFixed(2)}s`); break; }
  if (st && st.bootError) throw new Error('boot error: ' + st.bootError);
  await new Promise((r) => setTimeout(r, 250));
  if (i === 119) throw new Error('boot timeout');
}

// ---- black-frame sanity probe at a few times
for (const t of [0.5, 7, 14, 21, 28, 33, 40]) {
  await page.evaluate((tt) => window.renderAt(tt), t);
  const luma = await page.evaluate(() => window.__probe());
  console.log(`[probe] t=${t}s luma=${luma.toFixed(1)}`);
  if (luma < 8) throw new Error(`Black frame suspected at t=${t} (luma ${luma.toFixed(1)})`);
}

// ---- pipe frames to ffmpeg (unless --smoke: save sample PNGs and exit)
// NOTE: page.screenshot() returns BLACK frames in this headless setup (the
// compositor drops the canvas layer), so we encode PNGs straight from the
// canvas backing store via toDataURL — same pixels the __probe luma check reads.
const grabPNG = () => page.evaluate(() => document.getElementById('c').toDataURL('image/png').split(',')[1])
  .then((b64) => Buffer.from(b64, 'base64'));

const smoke = process.argv.includes('--smoke');
if (smoke) {
  for (const t of [2, 7, 14, 21, 28, 33, 36, 40]) {
    await page.evaluate((tt) => window.renderAt(tt), t);
    fs.writeFileSync(path.join(OUT, `smoke_${t}s.png`), await grabPNG());
    console.log(`[smoke] saved t=${t}s`);
  }
  if (consoleErrors.length) console.log('[console-errors] ' + JSON.stringify(consoleErrors.slice(0, 12), null, 1));
  else console.log('[console-errors] none');
  await browser.close(); server.close(); process.exit(0);
}
const outFile = path.join(OUT, 'video_noaudio.mp4');
const total = Math.round(DUR * FPS);
const ff = spawn(ffmpegBin, [
  '-y', '-f', 'image2pipe', '-framerate', String(FPS), '-i', '-',
  '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p',
  '-movflags', '+faststart', outFile,
], { stdio: ['pipe', 'inherit', 'inherit'] });

let frameErr = null;
ff.on('error', (e) => { frameErr = e; });
ff.stdin.on('error', (e) => { frameErr = e; });

const t0 = Date.now();
for (let f = 0; f < total; f++) {
  const t = f / FPS;
  await page.evaluate((tt) => window.renderAt(tt), t);
  const buf = await grabPNG();
  if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once('drain', r));
  if (f % 150 === 0 || f === total - 1) {
    const el = (Date.now() - t0) / 1000;
    console.log(`[render] ${f + 1}/${total} (${el.toFixed(0)}s, ${(f + 1) / el | 0} fps)`);
  }
  if (frameErr) throw frameErr;
}
ff.stdin.end();
await new Promise((r) => ff.on('close', r));
await browser.close();
server.close();

if (consoleErrors.length) {
  console.log('[console-errors] ' + JSON.stringify(consoleErrors.slice(0, 12), null, 1));
} else {
  console.log('[console-errors] none');
}
console.log(`[done] ${outFile} (${fs.statSync(outFile).size} bytes)`);
process.exit(0);
