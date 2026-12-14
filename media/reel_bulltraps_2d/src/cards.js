// cards.js — Style-2 hand-inked props: neo-brutalist cards, status pills,
// chart board, stone well + coins, STOP stamp, tranche stairs, badge.
import { C, kf, setInk, wLine, wEllipse, wRoundRect, lerp, clamp01, easeOutCubic, easeInCubic, easeOutBack, mulberry32 } from './palette.js';

/** Neo-brutalist cream card: hard 8px ink offset shadow + 5px ink border. */
export function neoCard(ctx, x, y, w, h, { r = 18, fill = C.cream, shadow = 9, stroke = 5, seed = 3 } = {}) {
  ctx.save();
  ctx.fillStyle = C.ink;
  wRoundRect(ctx, x + shadow, y + shadow, w, h, r, seed + 1, 1.8);
  ctx.fill();
  ctx.fillStyle = fill;
  wRoundRect(ctx, x, y, w, h, r, seed, 1.8);
  ctx.fill();
  setInk(ctx, stroke);
  wRoundRect(ctx, x, y, w, h, r, seed, 1.8);
  ctx.stroke();
  ctx.restore();
}

/** Status pill with bold text. */
export function pill(ctx, x, y, w, h, fill, text, { fg = C.creamHi, fs = 30, r = h / 2 - 2, stroke = 5 } = {}) {
  ctx.save();
  ctx.fillStyle = C.ink;
  wRoundRect(ctx, x + 6, y + 6, w, h, r, 9, 1.5);
  ctx.fill();
  ctx.fillStyle = fill;
  wRoundRect(ctx, x, y, w, h, r, 8, 1.5);
  ctx.fill();
  setInk(ctx, stroke);
  wRoundRect(ctx, x, y, w, h, r, 8, 1.5);
  ctx.stroke();
  ctx.fillStyle = fg;
  ctx.font = kf(fs);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillText(text, x + w / 2, y + h / 2 + 2);
  ctx.restore();
}

/** Cream chart board with animated falling crimson line (S1). */
export function chartBoard(ctx, x, y, w, h, t, seed = 21) {
  neoCard(ctx, x, y, w, h, { seed });
  // baseline
  setInk(ctx, 5);
  wLine(ctx, x + 30, y + h - 42, x + w - 30, y + h - 42, seed + 5, 1.6);
  // falling crimson polyline (progressively drawn)
  const pts = [
    [0.05, 0.22], [0.24, 0.42], [0.36, 0.30], [0.52, 0.62], [0.68, 0.52], [0.86, 0.88],
  ].map(([u, v]) => [x + 30 + (w - 60) * u, y + 40 + (h - 90) * v]);
  const prog = easeOutCubic(clamp01(t / 2.2));
  ctx.strokeStyle = C.crimson;
  ctx.lineWidth = 9;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.beginPath();
  const total = pts.length - 1;
  const upto = prog * total;
  pts.forEach(([px, py], i) => {
    if (i === 0) { ctx.moveTo(px, py); return; }
    if (i <= upto) ctx.lineTo(px, py);
    else if (i - 1 < upto) {
      const f = upto - (i - 1);
      ctx.lineTo(lerp(pts[i - 1][0], px, f), lerp(pts[i - 1][1], py, f));
    }
  });
  ctx.stroke();
}

/** Hand-inked stone well with dark gouache abyss (S2). */
export function drawWell(ctx, cx, cy, s, t) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(s, s);
  // outer wall (trapezoid below rim)
  ctx.fillStyle = '#5a5148';
  ctx.beginPath();
  ctx.moveTo(-268, -14);
  ctx.lineTo(268, -14);
  ctx.lineTo(236, 240);
  ctx.quadraticCurveTo(0, 268, -236, 240);
  ctx.closePath();
  ctx.fill();
  setInk(ctx, 6);
  ctx.stroke();
  // stone seams
  setInk(ctx, 4);
  const rnd = mulberry32(31);
  for (let rowI = 0; rowI < 3; rowI++) {
    const yy = 44 + rowI * 64;
    wLine(ctx, -252 + rowI * 10, yy, 252 - rowI * 10, yy, 40 + rowI, 2, 8);
    for (let k = 0; k < 5; k++) {
      const xx = -210 + k * 100 + rnd() * 30 - 15;
      ctx.beginPath();
      ctx.moveTo(xx, yy - 40);
      ctx.lineTo(xx + (rnd() - 0.5) * 16, yy + 12);
      ctx.stroke();
    }
  }
  // abyss mouth
  const g = ctx.createRadialGradient(0, 60, 20, 0, 40, 250);
  g.addColorStop(0, '#050403');
  g.addColorStop(0.75, '#0c0a08');
  g.addColorStop(1, '#1a1512');
  ctx.fillStyle = g;
  wEllipse(ctx, 0, 0, 262, 84, 44, 3, 30);
  ctx.fill();
  setInk(ctx, 7);
  ctx.stroke();
  // rim stones (front lip)
  ctx.fillStyle = '#6a6156';
  wEllipse(ctx, 0, 4, 272, 74, 47, 3, 34, 0.05 * Math.PI, 0.95 * Math.PI);
  ctx.fill();
  setInk(ctx, 6);
  ctx.stroke();
  // deep red menace glow
  const g2 = ctx.createRadialGradient(0, 130, 10, 0, 130, 200);
  g2.addColorStop(0, `rgba(150,30,30,${0.16 + 0.06 * Math.sin(t * 2.4)})`);
  g2.addColorStop(1, 'rgba(150,30,30,0)');
  ctx.fillStyle = g2;
  ctx.fillRect(-260, 40, 520, 220);
  ctx.restore();
}

/** Gold coin with ink outline + E£ glyph. */
export function drawCoin(ctx, x, y, r, rot, alpha = 1) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(rot);
  ctx.globalAlpha = alpha;
  ctx.fillStyle = C.gold;
  ctx.beginPath();
  ctx.ellipse(0, 0, r, r * (0.9 + 0.1 * Math.sin(rot * 2)), 0, 0, Math.PI * 2);
  ctx.fill();
  setInk(ctx, 4);
  ctx.stroke();
  ctx.strokeStyle = 'rgba(17,17,17,0.55)';
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.ellipse(0, 0, r * 0.62, r * 0.56, 0, 0, Math.PI * 2);
  ctx.stroke();
  ctx.fillStyle = '#3a2c10';
  ctx.font = `700 ${Math.round(r * 1.05)}px "Noto Kufi Arabic", sans-serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('£', 0, 1);
  ctx.restore();
}

/** Big red مرفوض/STOP stamp with double ink border. */
export function drawStamp(ctx, x, y, scale, rot, alpha) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(rot);
  ctx.scale(scale, scale);
  ctx.globalAlpha = alpha;
  // double border rounded rect
  ctx.fillStyle = C.crimson;
  wRoundRect(ctx, -215, -86, 430, 172, 26, 71, 2.4);
  ctx.fill();
  setInk(ctx, 10);
  wRoundRect(ctx, -215, -86, 430, 172, 26, 71, 2.4);
  ctx.stroke();
  setInk(ctx, 5);
  wRoundRect(ctx, -198, -70, 396, 140, 18, 73, 2);
  ctx.stroke();
  // text
  ctx.fillStyle = C.creamHi;
  ctx.font = kf(86);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.fillText('مرفوض', 0, -22);
  ctx.font = kf(40);
  ctx.fillText('STOP', 0, 44);
  ctx.restore();
}

/** Golden tranche stair block with price. */
export function trancheBlock(ctx, x, y, w, h, price, ignite, t, seed) {
  const ig = easeOutBack(clamp01((t - ignite) / 0.5));
  if (ig <= 0) return;
  ctx.save();
  ctx.translate(x + w / 2, y + h);
  ctx.scale(ig, ig);
  ctx.translate(-w / 2, -h);
  // gold top slab + cream body
  ctx.fillStyle = C.cream;
  wRoundRect(ctx, 0, 26, w, h - 26, 12, seed, 2);
  ctx.fill();
  setInk(ctx, 5);
  wRoundRect(ctx, 0, 26, w, h - 26, 12, seed, 2);
  ctx.stroke();
  ctx.fillStyle = C.gold;
  wRoundRect(ctx, 0, 0, w, 40, 12, seed + 2, 2);
  ctx.fill();
  setInk(ctx, 5);
  wRoundRect(ctx, 0, 0, w, 40, 12, seed + 2, 2);
  ctx.stroke();
  // price text
  ctx.fillStyle = C.ink;
  ctx.font = kf(46);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(price, w / 2, 26 + (h - 26) / 2);
  ctx.restore();
}

/** Cream "مثال توضيحي" badge. */
export function badge(ctx, x, y, t, appear = 1.0) {
  const ig = easeOutBack(clamp01((t - appear) / 0.45));
  if (ig <= 0) return;
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(ig, ig);
  pill(ctx, -150, -33, 300, 66, C.cream, 'مثال توضيحي', { fg: C.ink, fs: 34 });
  ctx.restore();
}
