// scenes.js — portfolio-ad reel: 6 scenes synced to the platform-downloaded
// ElevenLabs VO (word timings from whisper alignment in vo_timing.json).
import { C, W, H, kf, setInk, wLine, wEllipse, wRoundRect, mulberry32, clamp01, lerp,
  smoothstep, easeOutCubic, easeInCubic, easeInOutCubic, easeOutBack } from './palette.js';
import { drawStage } from './art.js';
import { drawStickman, POSES } from './stickman.js';
import { drawArtoro } from './artoro.js';
import { neoCard, pill, badge } from './cards.js';

function cam(ctx, { zoom = 1, dx = 0, dy = 0, rot = 0 } = {}) {
  ctx.translate(W / 2 + dx, H / 2 + dy);
  ctx.rotate(rot);
  ctx.scale(zoom, zoom);
  ctx.translate(-W / 2, -H / 2);
}

function goldenMotes(ctx, t, n = 14, seed = 5) {
  const rnd = mulberry32(seed);
  ctx.fillStyle = 'rgba(245,176,65,0.5)';
  for (let i = 0; i < n; i++) {
    const bx = 100 + rnd() * 880, sp = 22 + rnd() * 30, ph = rnd() * 42;
    const y = 1500 - ((t * sp + ph * 37) % 1250);
    const x = bx + Math.sin(t * 0.8 + i) * 22;
    ctx.beginPath();
    ctx.arc(x, y, 2.5 + rnd() * 3, 0, Math.PI * 2);
    ctx.fill();
  }
}

function speechBubble(ctx, x, y, w, h, text, t, seed = 11, fs = 30) {
  const step = Math.floor(t * 14);
  const sx = (((step * 31 + seed) % 9) - 4) * 1.1;
  const sy = (((step * 17 + seed * 3) % 9) - 4) * 0.9;
  ctx.save();
  ctx.translate(x + sx, y + sy);
  ctx.fillStyle = C.cream;
  wRoundRect(ctx, -w / 2, -h / 2, w, h, 20, seed, 2);
  ctx.fill();
  setInk(ctx, 5);
  wRoundRect(ctx, -w / 2, -h / 2, w, h, 20, seed, 2);
  ctx.stroke();
  ctx.fillStyle = C.cream;
  ctx.beginPath();
  ctx.moveTo(-w * 0.12, h / 2 - 4);
  ctx.lineTo(-w * 0.02, h / 2 + 26);
  ctx.lineTo(w * 0.14, h / 2 - 6);
  ctx.closePath();
  ctx.fill();
  setInk(ctx, 4);
  ctx.beginPath();
  ctx.moveTo(-w * 0.12, h / 2 - 2);
  ctx.lineTo(-w * 0.02, h / 2 + 26);
  ctx.lineTo(w * 0.14, h / 2 - 4);
  ctx.stroke();
  ctx.fillStyle = C.ink;
  ctx.font = kf(fs);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillText(text, 0, 2);
  ctx.restore();
}

// crooked multi-slice pie (messy = uneven crimson/orange/brown, clean = emerald/gold)
function drawPie(ctx, cx, cy, r, t, seed, clean, appear = 1) {
  if (appear <= 0) return;
  const rnd = mulberry32(seed);
  const fracs = clean ? [0.42, 0.33, 0.25] : [0.38, 0.07, 0.26, 0.05, 0.16, 0.08];
  const cols = clean ? [C.emerald, C.gold, C.brownHi] : [C.crimson, C.amber, C.brown, C.crimson, C.brownHi, C.amber];
  let a = -Math.PI / 2 + (clean ? 0 : Math.sin(t * 0.9) * 0.08);
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(appear, appear);
  for (let i = 0; i < fracs.length; i++) {
    const a2 = a + fracs[i] * Math.PI * 2;
    ctx.fillStyle = cols[i % cols.length];
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.arc(0, 0, r, a, a2);
    ctx.closePath();
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    a = a2;
  }
  ctx.restore();
}

// ------------------------------------------------------------- S1 messy portfolio
export function s1(ctx, t) {
  cam(ctx, { zoom: lerp(1.02, 1.1, easeInOutCubic(clamp01(t / 4.6))), dx: Math.sin(t * 0.7) * 10, dy: lerp(-14, 6, t / 4.6) });
  drawStage(ctx, 70, 980, 940, 130, 6);
  // crooked pies + scattered chips orbiting the stickman
  drawPie(ctx, 300, 480, 130, t, 41, false, smoothstep(0.2, 0.7, t));
  drawPie(ctx, 780, 420, 92, t, 42, false, smoothstep(0.6, 1.1, t));
  const rnd = mulberry32(43);
  for (let i = 0; i < 6; i++) {
    const ph = rnd() * 6, rr = 120 + rnd() * 160, cy = 660 + rnd() * 180;
    const x = 540 + Math.cos(t * (0.5 + rnd() * 0.4) + ph) * rr;
    const y = cy + Math.sin(t * 1.1 + ph) * 26;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(Math.sin(t + ph) * 0.2);
    ctx.fillStyle = C.cream;
    wRoundRect(ctx, -52, -30, 104, 60, 12, 44 + i, 2);
    ctx.fill();
    setInk(ctx, 4);
    ctx.stroke();
    ctx.fillStyle = i % 2 ? C.crimson : C.emerald;
    ctx.beginPath();
    ctx.arc(-26, 0, 8, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = C.ink;
    ctx.font = kf(26);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(['-4%', '+2%', '-7%', '+1%', '-9%', '-2%'][i], 12, 1);
    ctx.restore();
  }
  speechBubble(ctx, 250, 800, 240, 78, 'توزّع؟!', t, 12, 32);
  speechBubble(ctx, 830, 780, 250, 78, 'المخاطر؟!', t, 19, 32);
  drawStickman(ctx, 430, 980, 1.04, 'shock', t);
}

// ------------------------------------------------------------- S2 algorithm scan
export function s2(ctx, t) {
  cam(ctx, { zoom: lerp(1.08, 1.02, easeInOutCubic(clamp01(t / 9.7))), dx: Math.sin(t * 0.5) * 16 });
  drawArtoro(ctx, 540 + Math.sin(t * 0.9) * 8, 330, 1.45, t, { mouth: 'smile' });
  // messy portfolio card under the beam
  neoCard(ctx, 300, 560, 480, 430, { seed: 33 });
  drawPie(ctx, 540, 830, 108, t, 45, t > 8.7, Math.min(1, smoothstep(0.4, 1.0, t)));
  ctx.fillStyle = C.ink;
  ctx.font = kf(40);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillText('محفظتك', 540, 630);
  // scan beam
  const sw = clamp01((t - 0.5) / 3.2);
  if (t > 0.4 && t < 5.6) {
    const sweepX = lerp(340, 740, easeInOutCubic(sw));
    ctx.save();
    ctx.globalAlpha = 0.5;
    const g = ctx.createLinearGradient(0, 400, 0, 990);
    g.addColorStop(0, 'rgba(74,222,128,0.5)');
    g.addColorStop(1, 'rgba(74,222,128,0.05)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(540 - 44, 410);
    ctx.lineTo(540 + 44, 410);
    ctx.lineTo(sweepX + 58, 985);
    ctx.lineTo(sweepX - 58, 985);
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 0.9;
    ctx.fillStyle = C.emerald;
    ctx.fillRect(sweepX - 7, 585, 14, 380);
    ctx.restore();
  }
  // 3 pills: خوارزميات المخاطر / التركز / الأسهم الخاسرة
  const defs = [
    { y: 655, label: 'خوارزميات المخاطر', ig: 4.7 },
    { y: 800, label: 'التركز', ig: 6.7 },
    { y: 945, label: 'الأسهم الخاسرة', ig: 7.7 },
  ];
  for (const d of defs) {
    if (smoothstep(d.ig, d.ig + 0.35, t) <= 0) continue;
    const pop = easeOutBack(clamp01((t - d.ig) / 0.45));
    ctx.save();
    ctx.translate(790, d.y);
    ctx.scale(pop, pop);
    pill(ctx, -175, -50, 350, 100, C.cream, d.label, { fg: C.ink, fs: 32, r: 26 });
    ctx.fillStyle = C.emerald;
    ctx.beginPath();
    ctx.arc(126, 0, 30, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(113, 2);
    ctx.lineTo(122, 12);
    ctx.lineTo(140, -12);
    ctx.stroke();
    ctx.restore();
  }
}

// ------------------------------------------------------------- S3 backtest numbers
export function s3(ctx, t) {
  cam(ctx, { zoom: 1.04, dx: Math.sin(t * 0.4) * 14, dy: Math.sin(t * 0.3) * -10 });
  badge(ctx, 540, 280, t, 0.9); // "مثال توضيحي"
  // headline strip: تجربة حقيقية على 7 أسهم
  if (smoothstep(0.8, 1.2, t) > 0) {
    ctx.save();
    ctx.globalAlpha = smoothstep(0.8, 1.2, t);
    ctx.fillStyle = C.creamHi;
    ctx.font = kf(46);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.direction = 'rtl';
    ctx.fillText('تجربة حقيقية على 7 أسهم', 540, 380);
    ctx.restore();
  }
  // backtest card with two bars (38.4% crimson -> 34.4% emerald) + cash slice
  const cIn = easeOutBack(clamp01((t - 1.6) / 0.55));
  if (cIn > 0) {
    ctx.save();
    ctx.translate(540, 730);
    ctx.scale(cIn, cIn);
    neoCard(ctx, -330, -250, 660, 500, { seed: 51 });
    // baseline
    setInk(ctx, 5);
    wLine(ctx, -250, 150, 250, 150, 55, 1.6);
    // bar 1: 38.4% (pops ~4.9)
    const b1 = easeOutBack(clamp01((t - 4.9) / 0.5));
    if (b1 > 0) {
      ctx.save();
      ctx.translate(-140, 150);
      ctx.scale(b1, b1);
      ctx.fillStyle = C.crimson;
      wRoundRect(ctx, -62, -210, 124, 210, 14, 52, 2);
      ctx.fill();
      setInk(ctx, 5);
      ctx.stroke();
      ctx.fillStyle = C.ink;
      ctx.font = kf(44);
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('38.4%', 0, -240);
      ctx.restore();
    }
    // bar 2: 34.4% (pops ~7.3)
    const b2 = easeOutBack(clamp01((t - 7.3) / 0.5));
    if (b2 > 0) {
      ctx.save();
      ctx.translate(60, 150);
      ctx.scale(b2, b2);
      ctx.fillStyle = C.emerald;
      wRoundRect(ctx, -62, -186, 124, 186, 14, 53, 2);
      ctx.fill();
      setInk(ctx, 5);
      ctx.stroke();
      ctx.fillStyle = C.ink;
      ctx.font = kf(44);
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('34.4%', 0, -216);
      ctx.restore();
    }
    // cash slice pill: 9.8% كاش (pops ~9.3)
    const csh = easeOutBack(clamp01((t - 9.3) / 0.5));
    if (csh > 0) {
      ctx.save();
      ctx.translate(200, -60);
      ctx.scale(csh, csh);
      pill(ctx, -105, -44, 210, 88, C.gold, '9.8% كاش', { fg: C.ink, fs: 34, r: 20 });
      ctx.restore();
    }
    // FRA-safe note
    ctx.fillStyle = 'rgba(17,17,17,0.75)';
    ctx.font = kf(26);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.direction = 'rtl';
    ctx.fillText('نتائج تجربة سابقة — للأرقام لا وعود', 0, 205);
    ctx.restore();
  }
  // "آمن" check pop
  const ok = easeOutBack(clamp01((t - 12.3) / 0.4));
  if (ok > 0) {
    ctx.save();
    ctx.translate(540, 1060);
    ctx.scale(ok, ok);
    ctx.fillStyle = C.emerald;
    ctx.beginPath();
    ctx.arc(0, 0, 34, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.moveTo(-14, 2);
    ctx.lineTo(-3, 14);
    ctx.lineTo(16, -12);
    ctx.stroke();
    ctx.restore();
  }
  drawStickman(ctx, 880, 1100, 0.86, t > 11 ? 'cheer' : 'frown', t);
}

// ------------------------------------------------------------- S4 social proof crowd
export function s4(ctx, t) {
  cam(ctx, { zoom: lerp(1.1, 1.03, easeInOutCubic(clamp01(t / 3.4))) });
  const rnd = mulberry32(61);
  for (let i = 0; i < 8; i++) {
    const ig = easeOutBack(clamp01((t - 0.25 - i * 0.12) / 0.4));
    if (ig <= 0) continue;
    const x = 170 + rnd() * 740, y = 700 + rnd() * 260;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(ig * (0.8 + rnd() * 0.4), ig * (0.8 + rnd() * 0.4));
    ctx.fillStyle = C.cream;
    ctx.beginPath();
    ctx.arc(0, 0, 44, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.fillStyle = C.ink;
    for (const ex of [-16, 16]) {
      ctx.beginPath();
      ctx.arc(ex, -6, 5.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.arc(0, 10, 12, 0.15 * Math.PI, 0.85 * Math.PI);
    ctx.stroke();
    ctx.restore();
  }
  // counter card: 776+ متداول (count-up on "776" at local 1.42)
  const cIn = easeOutBack(clamp01((t - 1.3) / 0.5));
  if (cIn > 0) {
    ctx.save();
    ctx.translate(540, 480);
    ctx.scale(cIn, cIn);
    neoCard(ctx, -280, -140, 560, 280, { seed: 62 });
    const n = Math.round(776 * easeOutCubic(clamp01((t - 1.42) / 1.0)));
    ctx.fillStyle = C.ink;
    ctx.font = kf(104);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(`${n}+`, 0, -40);
    pill(ctx, -130, 40, 260, 70, C.emerald, 'متداول', { fg: C.ink, fs: 38, r: 24 });
    ctx.restore();
  }
  drawArtoro(ctx, 900, 250, 0.8, t, { mouth: 'smile' });
}

// ------------------------------------------------------------- S5 sessions + tools
export function s5(ctx, t) {
  cam(ctx, { zoom: 1.05, dx: lerp(40, -30, easeInOutCubic(clamp01(t / 5.9))) });
  // two terminal cards with mini charts
  for (const [x, y, seed, ig] of [[140, 560, 71, 0.4], [600, 700, 72, 0.8]]) {
    const pop = easeOutBack(clamp01((t - ig) / 0.5));
    if (pop <= 0) continue;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(pop, pop);
    neoCard(ctx, 0, 0, 340, 260, { seed });
    setInk(ctx, 4);
    wLine(ctx, 30, 215, 310, 215, seed + 5, 1.4);
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(35, 180);
    ctx.lineTo(105, 120);
    ctx.lineTo(165, 150);
    ctx.lineTo(235, 80);
    ctx.lineTo(305, 105);
    ctx.stroke();
    ctx.fillStyle = C.ink;
    ctx.font = kf(30);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('تحليل كمي', 170, 45);
    ctx.restore();
  }
  // counter card: 739+ جلسة ("739" at local 0.68)
  const cIn = easeOutBack(clamp01((t - 0.55) / 0.5));
  if (cIn > 0) {
    ctx.save();
    ctx.translate(540, 400);
    ctx.scale(cIn, cIn);
    neoCard(ctx, -280, -130, 560, 260, { seed: 73 });
    const n = Math.round(739 * easeOutCubic(clamp01((t - 0.68) / 1.0)));
    ctx.fillStyle = C.ink;
    ctx.font = kf(96);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(`${n}+`, 0, -35);
    pill(ctx, -190, 35, 380, 66, C.amber, 'جلسة تحليل كمي', { fg: C.ink, fs: 34, r: 24 });
    ctx.restore();
  }
  // pills: للبحث / والتعليم الشخصي
  const defs = [
    { x: 350, y: 1030, label: 'للبحث', ig: 4.38 },
    { x: 700, y: 1030, label: 'والتعليم الشخصي', ig: 4.75 },
  ];
  for (const d of defs) {
    const pop = easeOutBack(clamp01((t - d.ig) / 0.4));
    if (pop <= 0) continue;
    ctx.save();
    ctx.translate(d.x, d.y);
    ctx.scale(pop, pop);
    pill(ctx, -140, -46, 280, 92, C.cream, d.label, { fg: C.ink, fs: 34, r: 24 });
    ctx.restore();
  }
  drawStickman(ctx, 950, 1120, 0.85, t > 2.5 ? 'point' : 'frown', t);
}

// ------------------------------------------------------------- S6 CTA payoff
export function s6(ctx, t) {
  const p = easeInOutCubic(clamp01(t / 1.2));
  cam(ctx, { zoom: lerp(1.08, 1.02, p) });
  drawStage(ctx, 70, 980, 940, 130, 6);
  const cIn = easeOutBack(clamp01((t - 0.15) / 0.5));
  if (cIn > 0) {
    ctx.save();
    ctx.translate(540, 560);
    ctx.scale(cIn, cIn);
    neoCard(ctx, -280, -180, 560, 360, { seed: 81 });
    ctx.fillStyle = C.ink;
    ctx.font = kf(80);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('EGX', -85, -80);
    ctx.fillStyle = C.amber;
    ctx.fillText('BOTS', 105, -80);
    ctx.fillStyle = C.ink;
    ctx.font = kf(54);
    ctx.fillText('egxbots.com', 0, 20);
    const ul = easeOutCubic(clamp01((t - 0.9) / 0.4));
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.moveTo(-165, 85);
    ctx.lineTo(-165 + 330 * ul, 85);
    ctx.stroke();
    ctx.restore();
  }
  drawStickman(ctx, 430, 980, 1.02, 'cheer', t);
  drawArtoro(ctx, 700, 880, 1.0, t, { mouth: 'smile', groundY: 980 });
  goldenMotes(ctx, t, 16, 23);
}

export const SCENES = [s1, s2, s3, s4, s5, s6];
