// scenes.js — Bull Traps reel ("مصيدة الثيران"): 6 scenes in the Ink & Gouache
// comic style, timed to the user's ElevenLabs take via vo_timing.json word beats.
import { C, W, H, kf, setInk, wLine, wEllipse, wRoundRect, mulberry32, clamp01, lerp,
  smoothstep, easeOutCubic, easeInOutCubic, easeOutBack } from './palette.js';
import { drawStage } from './art.js';
import { drawStickman } from './stickman.js';
import { drawArtoro } from './artoro.js';
import { neoCard, pill, badge } from './cards.js';

function cam(ctx, { zoom = 1, dx = 0, dy = 0, rot = 0 } = {}) {
  ctx.translate(W / 2 + dx, H / 2 + dy);
  ctx.rotate(rot);
  ctx.scale(zoom, zoom);
  ctx.translate(-W / 2, -H / 2);
}

// 14fps stepped jitter impulse (impact shakes), decaying
function shake14(t, t0, mag) {
  if (t < t0) return 0;
  const decay = Math.exp(-(t - t0) * 6);
  const step = Math.floor((t - t0) * 14);
  return (((step * 37) % 11) - 5) / 5 * mag * decay;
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

// hand-inked candlestick: wobbly wick + filled body (up=emerald, down=crimson)
function candle(ctx, x, wickTop, bodyTop, bodyBot, wickBot, up, appear = 1, seed = 9, lw = 4.5) {
  if (appear <= 0) return;
  ctx.save();
  ctx.globalAlpha = Math.min(1, appear);
  const s = 0.6 + 0.4 * easeOutBack(clamp01(appear));
  ctx.translate(x, (bodyTop + bodyBot) / 2);
  ctx.scale(s, s);
  ctx.translate(0, -(bodyTop + bodyBot) / 2);
  setInk(ctx, lw);
  wLine(ctx, x, wickTop, x, wickBot, seed, 1.1, 4);
  ctx.stroke();
  ctx.fillStyle = up ? C.emerald : C.crimson;
  wRoundRect(ctx, x - 34, bodyTop, 68, Math.max(14, bodyBot - bodyTop), 8, seed + 1, 1.8);
  ctx.fill();
  setInk(ctx, lw);
  ctx.stroke();
  ctx.restore();
}

function miniHead(ctx, x, y, r, happy, t, seed = 3) {
  const step = Math.floor(t * 14);
  const jx = (((step * 13 + seed * 7) % 7) - 3) * 1.4;
  const jy = (((step * 29 + seed * 3) % 5) - 2) * 1.2;
  ctx.save();
  ctx.translate(x + jx, y + jy);
  ctx.fillStyle = C.cream;
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.fill();
  setInk(ctx, 4.5);
  ctx.stroke();
  ctx.fillStyle = C.ink;
  ctx.beginPath();
  ctx.arc(-r * 0.34, -r * 0.12, r * 0.13, 0, Math.PI * 2);
  ctx.arc(r * 0.34, -r * 0.12, r * 0.13, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = 4;
  ctx.beginPath();
  if (happy) ctx.arc(0, r * 0.18, r * 0.36, 0.25, Math.PI - 0.25);
  else ctx.arc(0, r * 0.55, r * 0.36, Math.PI + 0.35, -0.35);
  ctx.stroke();
  ctx.restore();
}

// ------------------------------------------------------------- S1 fake breakout hook
export function s1(ctx, t) {
  cam(ctx, { zoom: lerp(1.03, 1.1, easeInOutCubic(clamp01(t / 7.4))), dx: Math.sin(t * 0.6) * 10 + shake14(t, 5.2, 5), dy: lerp(-8, 6, t / 7.4) });
  drawStage(ctx, 70, 1020, 940, 120, 6);
  // chart board + dashed resistance
  neoCard(ctx, 130, 300, 820, 620, { seed: 31 });
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 7;
  ctx.setLineDash([26, 20]);
  const brk = easeOutCubic(clamp01((t - 0.9) / 0.8)); // line "breaks" apart after breakout
  ctx.beginPath();
  wLine(ctx, 190, 470 - 3, 540 - brk * 26, 470 - brk * 8, 71, 2, 8);
  ctx.stroke();
  ctx.beginPath();
  wLine(ctx, 540 + brk * 26, 470 + brk * 8, 890, 470 + 3, 72, 2, 8);
  ctx.stroke();
  ctx.setLineDash([]);
  // candles: 5 rising bodies, then breakout candle above the line (t~0.9), trap candle sinks back (t~5.2)
  const xs = [250, 340, 430, 520, 610];
  const bots = [830, 800, 815, 770, 740];
  const tops = [760, 730, 745, 700, 670];
  for (let i = 0; i < 5; i++) {
    candle(ctx, xs[i], tops[i] - 40, tops[i], bots[i], bots[i] + 26, true, smoothstep(i * 0.14, i * 0.14 + 0.4, t), 81 + i);
  }
  // breakout candle (crosses above resistance)
  const boT = lerp(640, 380, easeOutCubic(clamp01((t - 0.9) / 1.1)));
  candle(ctx, 720, boT - 46, boT, 660, 700, true, smoothstep(0.7, 1.1, t), 88, 5);
  // trap candle: flips crimson and sinks back below the line at t=5.2
  const sink = easeInOutCubic(clamp01((t - 5.2) / 1.4));
  const trT = lerp(380, 620, sink);
  const trB = lerp(660, 760, sink);
  candle(ctx, 720, 340, trT, trB, 800, sink < 0.5, smoothstep(1.0, 1.4, t), 89, 5.5);
  // crowd of buyers rushes in (t 2.0-3.7), freezes when trapped (t>5.2)
  const rush = easeOutCubic(clamp01((t - 2.0) / 1.7));
  const trapped = smoothstep(5.2, 5.9, t);
  if (rush > 0) {
    const heads = [[300, 250, 44], [820, 240, 38], [180, 350, 32], [900, 340, 30], [420, 200, 30]];
    for (let i = 0; i < heads.length; i++) {
      const [hx, hy, hr] = heads[i];
      const rise = lerp(1050, hy, rush);
      miniHead(ctx, hx, rise, hr, trapped < 0.5, t, 20 + i);
    }
  }
  if (trapped <= 0) {
    speechBubble(ctx, 300, 830, 230, 74, 'يشتري!', t, 12, 32);
    speechBubble(ctx, 810, 820, 250, 74, 'هيطلع أكتر!', t, 19, 30);
  } else {
    speechBubble(ctx, 540, 860, 300, 78, 'إحنا عالقين!', t, 25, 32);
  }
  drawStickman(ctx, 430, 1120, 0.98, t > 5.2 ? 'shock' : 'cheer', t);
}

// ------------------------------------------------------------- S2 title jaws
export function s2(ctx, t) {
  const snap = easeOutBack(clamp01((t - 1.1) / 0.35));
  const open = lerp(0.55 + Math.sin(t * 5) * 0.03, 0.05, snap);
  cam(ctx, { zoom: 1.06, dx: shake14(t, 1.35, 9), dy: shake14(t, 1.45, 6) });
  // title
  const tPop = easeOutBack(clamp01((t - 0.15) / 0.4));
  if (tPop > 0) {
    ctx.save();
    ctx.translate(540, 430);
    ctx.rotate(-0.03);
    ctx.scale(tPop, tPop);
    ctx.font = kf(112);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.direction = 'rtl';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#000000';
    ctx.lineWidth = 14;
    ctx.strokeText('مصيدة الثيران', 0, 0);
    ctx.fillStyle = C.creamHi;
    ctx.fillText('مصيدة الثيران', 0, 0);
    ctx.restore();
  }
  if (snap > 0.9) {
    // impact ring
    const ring = clamp01((t - 1.45) / 0.5);
    ctx.save();
    ctx.globalAlpha = 0.55 * (1 - ring);
    ctx.strokeStyle = C.amber;
    ctx.lineWidth = 10;
    wEllipse(ctx, 540, 850, 200 + ring * 260, 120 + ring * 150, 91, 3);
    ctx.stroke();
    ctx.restore();
  }
  // jaws around a caught candle
  ctx.save();
  ctx.translate(540, 850);
  candle(ctx, 0, -230, -60, 60, 230, true, smoothstep(0.1, 0.5, t), 92, 5);
  for (const side of [-1, 1]) {
    ctx.save();
    ctx.rotate(side * open);
    ctx.translate(0, side * 96);
    ctx.fillStyle = side < 0 ? C.crimson : C.crimson;
    wRoundRect(ctx, -330, -54, 660, 108, 34, 93, 3);
    ctx.fill();
    setInk(ctx, 9);
    ctx.stroke();
    // teeth
    ctx.fillStyle = C.creamHi;
    for (let i = 0; i < 5; i++) {
      const tx = -240 + i * 120;
      ctx.beginPath();
      ctx.moveTo(tx - 34, side * -54);
      ctx.lineTo(tx, side * -6);
      ctx.lineTo(tx + 34, side * -54);
      ctx.closePath();
      ctx.fill();
      setInk(ctx, 5);
      ctx.stroke();
    }
    ctx.restore();
  }
  ctx.restore();
  // sub pill
  const sp = easeOutBack(clamp01((t - 1.7) / 0.4));
  if (sp > 0) {
    ctx.save();
    ctx.translate(540, 1090);
    ctx.scale(sp, sp);
    pill(ctx, -190, -52, 380, 104, C.crimson, 'BULL TRAP', { fg: C.creamHi, fs: 44, r: 30 });
    ctx.restore();
  }
}

// ------------------------------------------------------------- S3 mechanism diagram
export function s3(ctx, t) {
  cam(ctx, { zoom: 1.05, dx: shake14(t, 4.7, 8), dy: lerp(0, 42, easeInOutCubic(clamp01((t - 4.6) / 2.2))) });
  neoCard(ctx, 120, 360, 840, 580, { seed: 34 });
  // dashed resistance
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 7;
  ctx.setLineDash([26, 20]);
  ctx.beginPath();
  wLine(ctx, 170, 560, 910, 560, 73, 2, 8);
  ctx.stroke();
  ctx.setLineDash([]);
  // price path: rise -> poke above -> dive below
  const pts = [
    [180, 880], [260, 790], [340, 830], [430, 700], [520, 745],
    [610, 600], [690, 520], [745, 468], [800, 640], [860, 760], [890, 890],
  ];
  const uRise = clamp01(t / 3.94) * 0.63;             // rise until "يجفل"
  const uDive = easeInOutCubic(clamp01((t - 3.94) / 1.6)) * 0.37;
  const u = Math.min(1, uRise + uDive);
  const nSeg = pts.length - 1;
  const upto = u * nSeg;
  ctx.strokeStyle = t > 4.4 ? C.crimson : C.emerald;
  ctx.lineWidth = 10;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i <= Math.floor(upto); i++) ctx.lineTo(pts[i][0], pts[i][1]);
  const fr = upto - Math.floor(upto);
  if (Math.floor(upto) < nSeg && fr > 0) {
    const [ax, ay] = pts[Math.floor(upto)];
    const [bx, by] = pts[Math.floor(upto) + 1];
    ctx.lineTo(ax + (bx - ax) * fr, ay + (by - ay) * fr);
  }
  ctx.stroke();
  // fake-out glow above resistance (t 2.2-3.9)
  const glow = smoothstep(2.2, 2.7, t) * (1 - smoothstep(3.9, 4.5, t));
  if (glow > 0) {
    ctx.save();
    ctx.globalAlpha = 0.4 * glow * (0.8 + 0.2 * Math.sin(t * 9));
    ctx.fillStyle = C.emerald;
    wEllipse(ctx, 730, 500, 110, 80, 95, 4);
    ctx.fill();
    ctx.restore();
  }
  // the long-wick candle left behind (t 6.6+)
  const wPop = clamp01((t - 6.6) / 0.5);
  if (wPop > 0) {
    candle(ctx, 860, 428, 700, 845, 890, false, wPop, 96, 5.5);
    // wick highlight + bracket + pill
    ctx.save();
    ctx.globalAlpha = wPop;
    ctx.strokeStyle = C.amber;
    ctx.lineWidth = 6;
    ctx.setLineDash([12, 10]);
    ctx.beginPath();
    wLine(ctx, 905, 445, 905, 690, 97, 1.5, 6);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();
    const pPop = easeOutBack(clamp01((t - 7.3) / 0.4));
    if (pPop > 0) {
      ctx.save();
      ctx.translate(660, 470);
      ctx.scale(pPop, pPop);
      pill(ctx, -130, -46, 260, 92, C.amber, 'ذيل طويل', { fg: C.ink, fs: 36, r: 24 });
      ctx.restore();
    }
  }
  // stickman acting it out below
  drawStickman(ctx, 240, 1180, 0.92, t > 4.6 ? 'shock' : 'point', t);
  if (t < 4.5) speechBubble(ctx, 470, 1020, 240, 74, 'اختراق!', t, 15, 32);
  else if (t > 5.0 && t < 6.5) speechBubble(ctx, 480, 1020, 260, 74, 'نزل تاني!', t, 16, 30);
}

// ------------------------------------------------------------- S4 tool scan
export function s4(ctx, t) {
  const drop = easeOutBack(clamp01(t / 0.6));
  cam(ctx, { zoom: lerp(1.07, 1.02, easeInOutCubic(clamp01(t / 12))), dx: shake14(t, 0.6, 7) });
  drawArtoro(ctx, 540 + Math.sin(t * 0.9) * 8, lerp(-220, 330, drop), 1.42, t, { mouth: 'smile' });
  // tool title pill
  const tp = easeOutBack(clamp01((t - 1.0) / 0.45));
  if (tp > 0) {
    ctx.save();
    ctx.translate(540, 520);
    ctx.scale(tp, tp);
    pill(ctx, -240, -56, 480, 112, C.cream, 'كاشف المصائد', { fg: C.ink, fs: 44, r: 30 });
    ctx.restore();
  }
  // scan card: mini trap chart + volume bars
  neoCard(ctx, 300, 620, 480, 430, { seed: 35 });
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 6;
  ctx.setLineDash([18, 14]);
  ctx.beginPath();
  wLine(ctx, 350, 760, 730, 760, 74, 1.6, 6);
  ctx.stroke();
  ctx.setLineDash([]);
  // mini path with long wick
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 7;
  ctx.beginPath();
  ctx.moveTo(350, 940);
  ctx.lineTo(420, 900);
  ctx.lineTo(480, 925);
  ctx.lineTo(545, 830);
  ctx.lineTo(600, 700);
  ctx.lineTo(640, 690);
  ctx.stroke();
  candle(ctx, 660, 660, 800, 900, 940, false, smoothstep(3.0, 3.6, t), 98, 4);
  // relative-volume mini bars
  const vb = [[370, 60, true], [420, 96, true], [470, 34, false]];
  for (let i = 0; i < vb.length; i++) {
    const [bx, bh, up] = vb[i];
    const ap = smoothstep(8.0 + i * 0.25, 8.3 + i * 0.25, t);
    if (ap <= 0) continue;
    ctx.save();
    ctx.globalAlpha = ap;
    ctx.fillStyle = up ? C.emerald : C.crimson;
    wRoundRect(ctx, bx, 960 - bh, 34, bh, 6, 99 + i, 1.5);
    ctx.fill();
    setInk(ctx, 3.5);
    ctx.stroke();
    ctx.restore();
  }
  // scan beam
  if (t > 0.8 && t < 5.4) {
    const sw = easeInOutCubic(clamp01((t - 0.8) / 3.6));
    const sweepX = lerp(330, 750, sw);
    ctx.save();
    ctx.globalAlpha = 0.5;
    const g = ctx.createLinearGradient(0, 400, 0, 1050);
    g.addColorStop(0, 'rgba(74,222,128,0.5)');
    g.addColorStop(1, 'rgba(74,222,128,0.05)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(540 - 44, 415);
    ctx.lineTo(540 + 44, 415);
    ctx.lineTo(sweepX + 58, 1045);
    ctx.lineTo(sweepX - 58, 1045);
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 0.9;
    ctx.fillStyle = C.emerald;
    ctx.fillRect(sweepX - 7, 620, 14, 420);
    ctx.restore();
  }
  // cadence pill: كل يوم بعد الإغلاق
  const cp = easeOutBack(clamp01((t - 4.6) / 0.45));
  if (cp > 0) {
    ctx.save();
    ctx.translate(205, 700);
    ctx.scale(cp, cp);
    pill(ctx, -135, -44, 300, 88, C.gold, 'بعد الإغلاق', { fg: C.ink, fs: 30, r: 24 });
    // clock icon
    ctx.fillStyle = C.cream;
    ctx.beginPath();
    ctx.arc(96, 0, 30, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.moveTo(96, 0);
    ctx.lineTo(96, -16);
    ctx.moveTo(96, 0);
    ctx.lineTo(108, 6);
    ctx.stroke();
    ctx.restore();
  }
  // 3 check pills synced to the words
  const defs = [
    { y: 690, label: 'طول الذيل العلوي', ig: 5.92 },
    { y: 830, label: 'الحجم النسبي', ig: 8.32 },
    { y: 970, label: 'مستوى المقاومة', ig: 9.92 },
  ];
  for (const d of defs) {
    if (smoothstep(d.ig, d.ig + 0.35, t) <= 0) continue;
    const pop = easeOutBack(clamp01((t - d.ig) / 0.45));
    ctx.save();
    ctx.translate(800, d.y);
    ctx.scale(pop, pop);
    pill(ctx, -185, -50, 370, 100, C.cream, d.label, { fg: C.ink, fs: 32, r: 26 });
    ctx.fillStyle = C.emerald;
    ctx.beginPath();
    ctx.arc(130, 0, 30, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(117, 2);
    ctx.lineTo(126, 12);
    ctx.lineTo(144, -12);
    ctx.stroke();
    ctx.restore();
  }
}

// ------------------------------------------------------------- S5 results list
export function s5(ctx, t) {
  cam(ctx, { zoom: lerp(1.06, 1.02, easeInOutCubic(clamp01(t / 11))), dx: Math.sin(t * 0.45) * 12 });
  badge(ctx, 540, 330, t, 0.9);
  neoCard(ctx, 140, 400, 800, 560, { seed: 36 });
  ctx.fillStyle = C.ink;
  ctx.font = kf(42);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillText('نتايج كاشف المصائد', 540, 465);
  const rows = [
    { name: 'سهم أ', score: 82, col: C.emerald },
    { name: 'سهم ب', score: 74, col: C.emerald },
    { name: 'سهم ج', score: 65, col: C.amber },
    { name: 'سهم د', score: 57, col: C.amber },
  ];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const pop = easeOutBack(clamp01((t - (0.7 + i * 0.45)) / 0.45));
    if (pop <= 0) continue;
    const y = 560 + i * 100;
    ctx.save();
    ctx.translate(0, (1 - pop) * 26);
    ctx.globalAlpha = Math.min(1, pop);
    // rank medal
    ctx.fillStyle = i === 0 ? C.gold : C.cream;
    ctx.beginPath();
    ctx.arc(220, y, 34, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 5);
    ctx.stroke();
    ctx.fillStyle = C.ink;
    ctx.font = kf(36);
    ctx.fillText(String(i + 1), 220, y + 2);
    // symbol chip
    pill(ctx, 270, y - 32, 150, 64, C.creamHi, r.name, { fg: C.ink, fs: 30, r: 18 });
    // conviction bar
    const fill = r.score / 100 * easeOutCubic(clamp01((t - 3.1 - i * 0.22) / 0.6));
    ctx.fillStyle = 'rgba(17,17,17,0.10)';
    wRoundRect(ctx, 450, y - 22, 380, 44, 22, 110 + i, 1.5);
    ctx.fill();
    ctx.fillStyle = r.col;
    wRoundRect(ctx, 450, y - 22, Math.max(14, 380 * fill), 44, 22, 114 + i, 1.5);
    ctx.fill();
    setInk(ctx, 4.5);
    wRoundRect(ctx, 450, y - 22, 380, 44, 22, 110 + i, 1.5);
    ctx.stroke();
    // score
    ctx.fillStyle = C.ink;
    ctx.font = kf(34);
    ctx.fillText(String(Math.round(r.score * easeOutCubic(clamp01((t - 3.1 - i * 0.22) / 0.6)))), 880, y + 1);
    ctx.restore();
  }
  // FRA note under the card
  ctx.fillStyle = 'rgba(247,243,234,0.75)';
  ctx.font = kf(27);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  if (t > 3.4) ctx.fillText('درجة القوة مؤشر تقني فقط — ليست توصية', 540, 1015);
  // decision beats: shield check (5.66) + stickman pointing at the list (7.7)
  const ok = easeOutBack(clamp01((t - 5.66) / 0.5));
  if (ok > 0) {
    ctx.save();
    ctx.translate(140 + 720, 1010);
    ctx.scale(ok, ok);
    pill(ctx, -240, -50, 480, 100, C.emerald, 'القرار بيدك وبالأرقام', { fg: C.ink, fs: 34, r: 28 });
    ctx.restore();
  }
  drawStickman(ctx, 935, 1180, 0.88, t > 7.7 ? 'point' : 'frown', t);
}

// ------------------------------------------------------------- S6 CTA payoff
export function s6(ctx, t) {
  cam(ctx, { zoom: lerp(1.07, 1.0, easeInOutCubic(clamp01(t / 4.9))) });
  drawStage(ctx, 70, 1020, 940, 130, 6);
  goldenMotes(ctx, t, 15, 7);
  const pop = easeOutBack(clamp01((t - 0.2) / 0.5));
  if (pop > 0) {
    ctx.save();
    ctx.translate(540, 560);
    ctx.scale(pop, pop);
    neoCard(ctx, -270, -230, 540, 400, { seed: 37 });
    ctx.fillStyle = C.ink;
    ctx.font = kf(84);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('EGX ', 380 - 540 - 60, -120);
    ctx.fillStyle = C.gold;
    ctx.fillText('BOTS', 470 - 540 + 60, -120);
    ctx.fillStyle = C.ink;
    ctx.font = kf(52);
    ctx.fillText('egxbots.com', 0, -10);
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 9;
    const sw = easeOutCubic(clamp01((t - 1.9) / 0.7));
    ctx.beginPath();
    ctx.moveTo(-190 * sw, 52);
    ctx.lineTo(190 * sw, 52);
    ctx.stroke();
    ctx.restore();
  }
  drawStickman(ctx, 330, 1015, 0.95, 'cheer', t);
  drawArtoro(ctx, 740 + Math.sin(t * 0.8) * 6, 890, 1.15, t, { mouth: 'smile', groundY: 1020 });
}
