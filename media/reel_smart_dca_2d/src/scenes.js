// scenes.js — the 6 animated 2D scenes (pure canvas, deterministic in t).
// Camera pans/zooms smoothly at 30fps; character/ink boil steps at 14fps.
// Beat boundaries come from assets/vo_timing.json (native Egyptian VO).
import { C, W, H, kf, setInk, wLine, wEllipse, wRoundRect, mulberry32, step14,
  clamp01, lerp, smoothstep, easeOutCubic, easeInCubic, easeInOutCubic, easeOutBack } from './palette.js';
import { drawStage } from './art.js';
import { drawStickman, POSES, coffeeCup } from './stickman.js';
import { drawArtoro } from './artoro.js';
import { neoCard, pill, chartBoard, drawWell, drawCoin, drawStamp, trancheBlock, badge } from './cards.js';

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
  // tail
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

// ---------------------------------------------------------------- S1 Hook
export function s1(ctx, t) {
  // camera: slow push + drift
  cam(ctx, { zoom: lerp(1.0, 1.07, easeInOutCubic(clamp01(t / 5.4))), dx: lerp(-10, 12, easeInOutCubic(clamp01(t / 5.4))) });
  drawStage(ctx, 70, 980, 940, 130, 6);
  // chart board with falling crimson line
  chartBoard(ctx, 128, 300, 470, 330, t, 21);
  // speech bubbles shaking ("boiling") — kept clear of the stickman head
  speechBubble(ctx, 235, 780, 295, 84, 'عدّل المتوسط!', t, 12, 34);
  speechBubble(ctx, 810, 540, 220, 76, 'نازل!', t, 19, 30);
  // stickman frowning, holding ARTORO up in raised right hand
  // (holdR runs in STICKMAN-LOCAL space — position ARTORO relative to the hand)
  const artIn = easeOutCubic(clamp01(t / 1.2));
  drawStickman(ctx, 430, 980, 1.02, t < 4.2 ? 'angry' : 'point', t, {
    holdR: (hx, hy) => drawArtoro(ctx, hx + 40, hy - 60 - 95 * artIn, 0.5 + 0.14 * artIn, t, { mouth: 'smile' }),
  });
}

// ---------------------------------------------------------------- S2 Well
export function s2(ctx, t) {
  // camera: pan/tilt downward into the well
  const p = easeInOutCubic(clamp01((t - 0.9) / 4.2));
  cam(ctx, { zoom: lerp(1.04, 1.14, p), dy: lerp(-40, 60, p), rot: lerp(0.006, -0.012, p) });
  // no slab here — the well IS the ground (keeps the caption band clean)
  drawWell(ctx, 560, 880, 1.0, t);
  // coins cycling down from the tilted pouch into the abyss
  const rnd = mulberry32(88);
  for (let i = 0; i < 15; i++) {
    const d = rnd() * 3.2, T = 1.55;
    const cyc = (((t - 0.5 - d) / T) % 1 + 1) % 1;
    if (cyc > 1.0) continue;
    const x0 = 452 + rnd() * 36, y0 = 760;
    const x = lerp(x0, 560 + (rnd() - 0.5) * 90, easeOutCubic(clamp01(cyc / 0.4)));
    const y = lerp(y0, 920, easeInCubic(cyc));
    const r = lerp(24, 13, cyc);
    const fade = cyc > 0.75 ? 1 - (cyc - 0.75) / 0.25 : 1;
    drawCoin(ctx, x, y, r, cyc * 9 + i, fade);
  }
  // stickman leaning over the rim + pouch in hand
  drawStickman(ctx, 250, 1090, 1.0, 'lean', t, {
    holdR: (hx, hy) => {
      // pouch
      ctx.save();
      ctx.translate(hx + 14, hy + 8);
      ctx.rotate(0.7 + Math.sin(t * 2.2) * 0.08);
      ctx.fillStyle = '#7a5a30';
      ctx.beginPath();
      ctx.arc(0, 0, 30, 0, Math.PI * 2);
      ctx.fill();
      setInk(ctx, 5);
      ctx.stroke();
      setInk(ctx, 4);
      ctx.beginPath();
      ctx.moveTo(-8, -28);
      ctx.lineTo(8, -28);
      ctx.stroke();
      ctx.restore();
    },
  });
  // dust motes
  goldenMotes(ctx, t, 8, 17);
}

// ---------------------------------------------------------------- S3 Scan
export function s3(ctx, t) {
  cam(ctx, { zoom: lerp(1.02, 1.1, easeInOutCubic(clamp01(t / 9.0))), dx: Math.sin(t * 0.5) * 24, dy: Math.sin(t * 0.34) * -14 });
  // ARTORO big at top center
  drawArtoro(ctx, 540 + Math.sin(t * 0.9) * 10, 350, 1.5, t, { mouth: 'smile' });
  // scan beam sweeping across the company card
  const sw = clamp01((t - 0.8) / 3.6);
  const sweepX = lerp(330, 750, easeInOutCubic(sw < 1 ? sw : 1));
  const active = t > 0.7 && t < 4.8;
  // company card
  neoCard(ctx, 300, 560, 480, 430, { seed: 33 });
  // title plate
  ctx.fillStyle = C.ink;
  ctx.font = kf(44);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillStyle = C.ink;
  ctx.fillText('شركة في البورصة؟', 540, 625);
  // mini chart (mixed up/down) + baseline
  setInk(ctx, 5);
  wLine(ctx, 340, 930, 740, 930, 36, 1.6);
  ctx.strokeStyle = C.emerald;
  ctx.lineWidth = 8;
  ctx.beginPath();
  ctx.moveTo(340, 890);
  ctx.lineTo(420, 800);
  ctx.lineTo(500, 850);
  ctx.lineTo(590, 730);
  ctx.lineTo(660, 780);
  ctx.lineTo(740, 690);
  ctx.stroke();
  if (active) {
    // emerald beam (trapezoid from ARTORO to sweep point) + scan line
    ctx.save();
    ctx.globalAlpha = 0.5;
    const g = ctx.createLinearGradient(0, 430, 0, 990);
    g.addColorStop(0, 'rgba(74,222,128,0.5)');
    g.addColorStop(1, 'rgba(74,222,128,0.05)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(540 - 46, 440);
    ctx.lineTo(540 + 46, 440);
    ctx.lineTo(sweepX + 60, 985);
    ctx.lineTo(sweepX - 60, 985);
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 0.9;
    ctx.fillStyle = C.emerald;
    ctx.fillRect(sweepX - 7, 585, 14, 380);
    ctx.restore();
  }
  // 3 check pills ignite sequentially (kept inside the right 14% safe margin)
  const defs = [
    { y: 660, label: 'الشركة بتكسب؟', ig: 4.9 },
    { y: 810, label: 'فوق المتوسطات؟', ig: 6.3 },
    { y: 960, label: 'السيولة سليمة؟', ig: 7.6 },
  ];
  for (const d of defs) {
    const on = smoothstep(d.ig, d.ig + 0.35, t);
    if (on <= 0) continue;
    const pop = easeOutBack(clamp01((t - d.ig) / 0.45));
    ctx.save();
    ctx.translate(770, d.y);
    ctx.scale(pop, pop);
    pill(ctx, -165, -52, 330, 104, C.cream, d.label, { fg: C.ink, fs: 34, r: 26 });
    // emerald check circle
    ctx.fillStyle = C.emerald;
    ctx.beginPath();
    ctx.arc(120, 0, 32, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(107, 2);
    ctx.lineTo(116, 13);
    ctx.lineTo(135, -13);
    ctx.stroke();
    ctx.restore();
  }
}

// ---------------------------------------------------------------- S4 Reject
export function s4(ctx, t) {
  // whip-slide in with ghosting
  const whip = clamp01(t / 0.22);
  const slide = lerp(360, 0, 1 - Math.pow(1 - whip, 3));
  ctx.save();
  if (whip < 1) {
    ctx.globalAlpha = 0.25;
    ctx.translate(-slide * 0.4, 0);
  }
  ctx.restore();
  ctx.save();
  // slam micro-shake (decaying noise)
  const slamT = 0.9;
  const shakeT = Math.max(0, t - (slamT + 0.1));
  const shake = Math.exp(-shakeT * 7) * 14 * (t > slamT ? 1 : 0);
  cam(ctx, {
    dx: slide + shake * Math.sin(t * 91) + Math.sin(t * 0.6) * 6,
    dy: shake * Math.cos(t * 83),
    zoom: lerp(1.1, 1.04, easeInOutCubic(clamp01(t / 5.6))),
  });
  // cracked card
  neoCard(ctx, 300, 480, 480, 470, { seed: 51 });
  // red cracks
  setInk(ctx, 5);
  ctx.strokeStyle = C.crimson;
  const crk = mulberry32(63);
  for (let i = 0; i < 4; i++) {
    let x = 360 + i * 100 + crk() * 30, y = 500 + crk() * 60;
    ctx.beginPath();
    ctx.moveTo(x, y);
    for (let k = 0; k < 4; k++) {
      x += (crk() - 0.5) * 60; y += 50 + crk() * 40;
      ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  // sad mini chart inside
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 9;
  ctx.beginPath();
  ctx.moveTo(360, 600);
  ctx.lineTo(450, 700);
  ctx.lineTo(530, 650);
  ctx.lineTo(610, 780);
  ctx.lineTo(690, 730);
  ctx.stroke();
  // stickman shocked bottom-left (feet above the caption band)
  drawStickman(ctx, 250, 1110, 0.94, t < slamT ? 'shock' : 'lookUp', t);
  // STAMP slam
  if (t >= slamT) {
    const sp = clamp01((t - slamT) / 0.22);
    const sc = lerp(3, 1, easeInCubic(sp));
    drawStamp(ctx, 540, 790, sc, -0.2, sp);
    // dust puffs at impact
    const dp = clamp01((t - slamT - 0.12) / 0.5);
    if (dp < 1) {
      const rnd = mulberry32(71);
      ctx.fillStyle = `rgba(200,200,190,${(1 - dp) * 0.5})`;
      for (let i = 0; i < 7; i++) {
        const a = (i / 7) * Math.PI * 2 + rnd();
        const d = easeOutCubic(dp) * (90 + rnd() * 70);
        ctx.beginPath();
        ctx.arc(540 + Math.cos(a) * d, 800 + Math.sin(a) * d * 0.5, 18 + rnd() * 22 * (1 - dp), 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }
  ctx.restore();
  // red flash at slam
  const fl = t > slamT ? clamp01(1 - (t - slamT) / 0.35) : 0;
  if (fl > 0) {
    ctx.fillStyle = `rgba(192,57,43,${fl * 0.18})`;
    ctx.fillRect(0, 0, W, H);
  }
}

// ---------------------------------------------------------------- S5 Tranches
export function s5(ctx, t) {
  cam(ctx, { zoom: 1.06, dx: lerp(50, -50, easeInOutCubic(clamp01(t / 8.0))), dy: lerp(-24, 10, easeInOutCubic(clamp01(t / 8.0))) });
  badge(ctx, 540, 280, t, 1.0);
  // 3 descending stair blocks (right -> left), bottoms clear of the caption band
  trancheBlock(ctx, 560, 640, 300, 150, '10.0', 1.3, t, 61);
  trancheBlock(ctx, 380, 790, 300, 150, '9.4', 2.8, t, 62);
  trancheBlock(ctx, 200, 940, 300, 150, '8.8', 4.3, t, 63);
  // dashed ink average line sliding down 11.20 -> 9.90
  const slide = easeInOutCubic(clamp01((t - 3.4) / 3.6));
  if (slide > 0) {
    const y0 = 600, y1 = 940;
    const curY = lerp(y0, y1, slide);
    const val = lerp(11.20, 9.90, slide);
    ctx.save();
    ctx.setLineDash([16, 13]);
    ctx.strokeStyle = C.amber;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(640, y0);
    ctx.lineTo(640, curY);
    ctx.stroke();
    ctx.setLineDash([]);
    // marker dot rides the line; value pill pinned above the stairs (always clear)
    ctx.fillStyle = C.amber;
    ctx.beginPath();
    ctx.arc(640, curY, 13, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 4);
    ctx.stroke();
    pill(ctx, 520, 489, 240, 62, C.ink, `المتوسط ${val.toFixed(2)}`, { fg: C.creamHi, fs: 30, stroke: 4 });
    ctx.restore();
  }
  // stickman bottom-right pointing at the stairs; ARTORO floating above
  drawStickman(ctx, 930, 1030, 0.9, t > 2.0 ? 'point' : 'frown', t);
  drawArtoro(ctx, 920, 430, 0.85, t, { mouth: 'smile' });
}

// ---------------------------------------------------------------- S6 Payoff
export function s6(ctx, t) {
  const p = easeInOutCubic(clamp01(t / 6.6));
  cam(ctx, { zoom: lerp(1.1, 1.0, p), dy: lerp(-16, 6, p) });
  // headline
  const hIn = smoothstep(0.7, 1.2, t);
  if (hIn > 0) {
    ctx.save();
    ctx.globalAlpha = hIn;
    ctx.font = kf(64);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.direction = 'rtl';
    ctx.fillStyle = C.creamHi;
    ctx.fillText('القرار قرارك…', 540, 205);
    ctx.fillStyle = C.amber;
    ctx.fillText('بالأرقام', 540, 285);
    ctx.restore();
  }
  drawStage(ctx, 70, 980, 940, 130, 6);
  // EGX BOTS payoff card
  const cIn = easeOutBack(clamp01((t - 1.4) / 0.55));
  if (cIn > 0) {
    ctx.save();
    ctx.translate(540, 620);
    ctx.scale(cIn, cIn);
    neoCard(ctx, -270, -170, 540, 340, { seed: 81 });
    ctx.fillStyle = C.ink;
    ctx.font = kf(78);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.direction = 'rtl';
    ctx.fillText('EGX', -80, -78);
    ctx.fillStyle = C.amber;
    ctx.fillText('BOTS', 110, -78);
    ctx.fillStyle = C.ink;
    ctx.font = kf(52);
    ctx.fillText('egxbots.com', 0, 22);
    // emerald underline pop
    const ul = easeOutCubic(clamp01((t - 2.1) / 0.5));
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.moveTo(-160, 82);
    ctx.lineTo(-160 + 320 * ul, 82);
    ctx.stroke();
    ctx.restore();
  }
  // relaxed stickman with coffee + ARTORO beside
  drawStickman(ctx, 430, 980, 1.02, 'relax', t, { holdR: (hx, hy) => coffeeCup(ctx, hx + 6, hy) });
  drawArtoro(ctx, 700, 880, 1.0, t, { mouth: 'smile', groundY: 980 });
  goldenMotes(ctx, t, 16, 23);
}

export const SCENES = [s1, s2, s3, s4, s5, s6];
