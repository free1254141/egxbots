// art.js — prerendered gouache backdrop (radial umber + concentric organic
// washes + paper grain + vignette). Rendered once at boot; drawn each frame.
import { C, W, H, mulberry32, wEllipse, setInk, wRoundRect } from './palette.js';

export function buildBackdrop() {
  const cv = document.createElement('canvas');
  cv.width = W; cv.height = H;
  const ctx = cv.getContext('2d');

  // radial gouache base
  const g = ctx.createRadialGradient(W / 2, 780, 120, W / 2, 780, 1250);
  g.addColorStop(0, C.bg0);
  g.addColorStop(0.55, C.bg1);
  g.addColorStop(1, C.bg2);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);

  // organic layered washes (big soft blobs, slightly lighter umber)
  const rnd = mulberry32(77);
  for (let i = 0; i < 10; i++) {
    const x = rnd() * W, y = 200 + rnd() * 1400, r = 180 + rnd() * 420;
    const bg = ctx.createRadialGradient(x, y, 10, x, y, r);
    bg.addColorStop(0, `rgba(66,52,38,${0.05 + rnd() * 0.05})`);
    bg.addColorStop(1, 'rgba(66,52,38,0)');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);
  }

  // concentric hand-drawn wash rings (like the reference's radiating halo)
  const radii = [190, 320, 460, 610, 760];
  radii.forEach((r, i) => {
    ctx.strokeStyle = `rgba(80,63,46,${0.17 - i * 0.026})`;
    ctx.lineWidth = 30 + i * 10;
    wEllipse(ctx, W / 2, 800, r, r * 0.92, 40 + i * 7, 7 + i * 2, 30);
    ctx.stroke();
  });

  // paper texture: grain speckles + faint fibers
  const gr = mulberry32(913);
  for (let i = 0; i < 5200; i++) {
    const x = gr() * W, y = gr() * H;
    ctx.fillStyle = gr() < 0.5 ? 'rgba(255,240,210,0.045)' : 'rgba(0,0,0,0.05)';
    ctx.fillRect(x, y, 1.6, 1.6);
  }
  for (let i = 0; i < 130; i++) {
    const x = gr() * W, y = gr() * H, a = gr() * Math.PI;
    ctx.strokeStyle = 'rgba(255,240,210,0.03)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + Math.cos(a) * (6 + gr() * 16), y + Math.sin(a) * (6 + gr() * 16));
    ctx.stroke();
  }

  // vignette baked into backdrop edges
  const v = ctx.createRadialGradient(W / 2, 900, 420, W / 2, 900, 1250);
  v.addColorStop(0, 'rgba(0,0,0,0)');
  v.addColorStop(1, 'rgba(0,0,0,0.34)');
  ctx.fillStyle = v;
  ctx.fillRect(0, 0, W, H);
  return cv;
}

/** Stage platform slab with dashed cream line (the reference "stage"). */
export function drawStage(ctx, x, y, w, h, seed = 5) {
  ctx.save();
  // slab
  ctx.fillStyle = C.brown;
  wRoundRect(ctx, x, y, w, h, 40, seed, 2.6);
  ctx.fill();
  setInk(ctx, 6);
  wRoundRect(ctx, x, y, w, h, 40, seed, 2.6);
  ctx.stroke();
  // top face highlight
  ctx.fillStyle = C.brownHi;
  wRoundRect(ctx, x + 14, y + 10, w - 28, 26, 14, seed + 3, 2);
  ctx.fill();
  // dashed cream line across the top face
  ctx.setLineDash([20, 16]);
  ctx.strokeStyle = C.dash;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(x + 60, y + 24);
  ctx.lineTo(x + w - 60, y + 24);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.restore();
}
