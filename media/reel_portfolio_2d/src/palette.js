// palette.js — Style 2 "Ink & Gouache Comic" constants + hand-drawn helpers.
// Everything is deterministic: wobble is seeded by the 14fps step index so ink
// lines "boil" at cartoon cadence while the camera moves smoothly at 30fps.
export const C = {
  bg0: '#2d261e', bg1: '#191511', bg2: '#0e0c0a',
  ink: '#111111', cream: '#F7F3EA', creamHi: '#FFF7E6',
  orange: '#D97724', gold: '#D4A64A', emerald: '#4ADE80',
  crimson: '#C0392B', red: '#E74C3C', amber: '#F5B041',
  brown: '#3a2c20', brownHi: '#4a3a2a', dash: '#E8D9B0',
  visor: '#16161A', shadowInk: 'rgba(0,0,0,0.35)',
};
export const W = 1080, H = 1920;
export const kf = (px) => `700 ${px}px "Noto Kufi Arabic", sans-serif`;

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// deterministic hash noise (stable per (seed,i))
function h2(seed, i) {
  const x = Math.sin(seed * 127.1 + i * 311.7) * 43758.5453;
  return x - Math.floor(x);
}
function smoothNoise(seed, u, freq) {
  const x = u * freq;
  const i = Math.floor(x), f = x - i;
  const a = h2(seed, i) * 2 - 1, b = h2(seed, i + 1) * 2 - 1;
  const u2 = f * f * (3 - 2 * f);
  return a + (b - a) * u2;
}

/** Hand-drawn wobbly line (seeded). */
export function wLine(ctx, x1, y1, x2, y2, seed = 1, amp = 2.2, segs = 7) {
  ctx.beginPath();
  ctx.moveTo(x1 + smoothNoise(seed, 0, segs) * amp, y1 + smoothNoise(seed + 9, 0, segs) * amp);
  for (let i = 1; i <= segs; i++) {
    const u = i / segs;
    const x = x1 + (x2 - x1) * u + smoothNoise(seed, u, segs) * amp;
    const y = y1 + (y2 - y1) * u + smoothNoise(seed + 9, u, segs) * amp;
    ctx.lineTo(x, y);
  }
  ctx.stroke();
}

/** Hand-drawn wobbly ellipse. */
export function wEllipse(ctx, cx, cy, rx, ry, seed = 1, amp = 2.6, segs = 26, a0 = 0, a1 = Math.PI * 2) {
  ctx.beginPath();
  for (let i = 0; i <= segs; i++) {
    const a = a0 + (a1 - a0) * (i / segs);
    const w = 1 + smoothNoise(seed, i / segs, 6) * amp / Math.max(rx, ry);
    const x = cx + Math.cos(a) * rx * w;
    const y = cy + Math.sin(a) * ry * w;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.closePath();
}

/** Hand-drawn wobbly rounded rect path (call fill/stroke after). */
export function wRoundRect(ctx, x, y, w, h, r, seed = 1, amp = 2.2) {
  const pts = [];
  const N = 30;
  for (let i = 0; i < N; i++) {
    const u = i / N;
    // walk the rectangle perimeter clockwise from top-left
    const per = 2 * (w + h);
    let d = u * per, px, py;
    if (d < w) { px = x + d; py = y; }
    else if ((d -= w) < h) { px = x + w; py = y + d; }
    else if ((d -= h) < w) { px = x + w - d; py = y + h; }
    else { d -= w; px = x; py = y + h - d; }
    px += smoothNoise(seed, u, 9) * amp;
    py += smoothNoise(seed + 17, u, 9) * amp;
    pts.push([px, py]);
  }
  ctx.beginPath();
  ctx.moveTo((pts[0][0] + pts[N - 1][0]) / 2, (pts[0][1] + pts[N - 1][1]) / 2);
  for (let i = 0; i < N; i++) {
    const p = pts[i], q = pts[(i + 1) % N];
    ctx.quadraticCurveTo(p[0], p[1], (p[0] + q[0]) / 2, (p[1] + q[1]) / 2);
  }
  ctx.closePath();
}

export const step14 = (t) => Math.floor(t * 14) / 14;
export const clamp01 = (x) => Math.min(1, Math.max(0, x));
export const lerp = (a, b, t) => a + (b - a) * t;
export const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);
export const easeInCubic = (t) => t * t * t;
export const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
export const easeOutBack = (t) => { const c = 1.70158; return 1 + (c + 1) * Math.pow(t - 1, 3) + c * Math.pow(t - 1, 2); };
export const smoothstep = (a, b, x) => { const t = clamp01((x - a) / (b - a)); return t * t * (3 - 2 * t); };

export function setInk(ctx, lw = 6) {
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = lw;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
}

export function drawContactShadow(ctx, x, y, rx, alpha = 0.35) {
  ctx.save();
  ctx.fillStyle = `rgba(0,0,0,${alpha})`;
  ctx.beginPath();
  ctx.ellipse(x, y, rx, rx * 0.22, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}
