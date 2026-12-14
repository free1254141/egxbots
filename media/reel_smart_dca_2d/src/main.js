// main.js — boot + deterministic window.renderAt(tSeconds) for the frame exporter.
// Canvas is forced to 1080x1920, DPR disabled (renderer ready).
import { C, W, H } from './palette.js';
import { buildBackdrop, drawStage } from './art.js';
import { SCENES } from './scenes.js';
import { drawCaptions } from './captions.js';
import { setBeats, sceneIndexAt, totalDuration } from './timeline.js';

const canvas = document.getElementById('c');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: false });
ctx.imageSmoothingEnabled = true;
ctx.imageSmoothingQuality = 'high';

let ready = false;
let bootError = null;
let backdropCv = null;

function drawFRAFooter(ctx) {
  // persistent disclaimer pill pinned at the very bottom, clear of captions
  const y = H - 66;
  const text = 'أداة تحليل تقنية للبحث والتعليم فقط — ليست استشارة مالية (FRA)';
  ctx.save();
  ctx.font = '600 30px "Noto Kufi Arabic", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  const w = ctx.measureText(text).width + 56;
  const x = W / 2;
  // pill
  ctx.fillStyle = 'rgba(20,17,13,0.82)';
  ctx.strokeStyle = 'rgba(247,243,234,0.28)';
  ctx.lineWidth = 3;
  const pw = Math.min(w, 1000), ph = 58, r = 29;
  ctx.beginPath();
  ctx.moveTo(x - pw / 2 + r, y - ph / 2);
  ctx.arcTo(x + pw / 2, y - ph / 2, x + pw / 2, y + ph / 2, r);
  ctx.arcTo(x + pw / 2, y + ph / 2, x - pw / 2, y + ph / 2, r);
  ctx.arcTo(x - pw / 2, y + ph / 2, x - pw / 2, y - ph / 2, r);
  ctx.arcTo(x - pw / 2, y - ph / 2, x + pw / 2, y - ph / 2, r);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = 'rgba(247,243,234,0.92)';
  ctx.fillText(text, x, y + 1);
  ctx.restore();
}

function renderFrame(t) {
  // backdrop first (offscreen cached)
  ctx.fillStyle = C.bg2;
  ctx.fillRect(0, 0, W, H);
  ctx.drawImage(backdropCv, 0, 0);
  const { idx, tLocal, beat } = sceneIndexAt(t);
  ctx.save();
  SCENES[Math.min(idx, SCENES.length - 1)](ctx, tLocal);
  ctx.restore();
  drawCaptions(ctx, beat, tLocal);
  drawFRAFooter(ctx);
}

async function boot() {
  try {
    await document.fonts.ready;
    backdropCv = buildBackdrop();
    const res = await fetch('./assets/vo_timing.json');
    const data = await res.json();
    setBeats(data);
    // render one warm-up frame so exporter never catches a blank canvas
    renderFrame(0.0);
    ready = true;
    window.__bootError = null;
  } catch (e) {
    bootError = String(e && e.stack || e);
    window.__bootError = bootError;
  }
}

window.renderAt = (tSeconds) => {
  if (!ready) return { ready: false };
  renderFrame(Math.max(0, Math.min(tSeconds, totalDuration() - 0.001)));
  return { ready: true };
};

// luma probe for black-frame checks: downsamples center strip and returns mean luma
window.__probe = () => {
  const s = document.createElement('canvas');
  s.width = 54; s.height = 96;
  const sc = s.getContext('2d');
  sc.drawImage(canvas, 0, 0, W, H, 0, 0, 54, 96);
  const d = sc.getImageData(0, 0, 54, 96).data;
  let sum = 0;
  for (let i = 0; i < d.length; i += 4) sum += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
  return sum / (d.length / 4);
};

window.__ready = () => ({ ready, bootError, duration: totalDuration() });

boot();
