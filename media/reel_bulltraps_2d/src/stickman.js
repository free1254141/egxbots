// stickman.js — Style-2 2D comic ink stickman (canvas).
// Off-white head #F7F3EA with 6px ink outline + cheek hatch, oversized
// expressive eyes + animated brows/mouth, orange #D97724 capsule torso with
// center seam, 10-13px rounded #111 2-segment limbs, 14fps stepped poses with
// area-preserving squash & stretch.
import { C, kf, step14, clamp01, lerp, setInk } from './palette.js';

// pose factory: angles in radians, offsets in px (at scale 1)
const P = (o) => Object.assign({
  lean: 0, headTilt: 0, browAngle: 0.10, browLift: 0, pupil: [0, 0],
  mouth: 'frown', mouthOpen: 0,
  armL: [2.5, 2.2], armR: [-2.5, -2.2], // [shoulder, elbow] — measured from down
  legL: [0.12, 0.02], legR: [-0.12, -0.02],
  sqx: 1, sqy: 1, bob: 0,
}, o);

export const POSES = {
  frown: P({}),
  angry: P({ browAngle: 0.42, browLift: -4, pupil: [0, 2] }),
  shock: P({ browAngle: -0.05, browLift: 10, mouth: 'o', pupil: [0, 3], armL: [2.9, 2.5], armR: [-2.9, -2.5], sqx: 1.06, sqy: 0.94 }),
  point: P({ armR: [-2.2, -2.6], armL: [2.3, 2.5], browAngle: 0.2, mouth: 'smile' }),
  lean: P({ lean: 0.24, armR: [-1.9, -1.7], armL: [2.6, 2.9], pupil: [3, 2], mouth: 'frown', legL: [0.3, 0.05], legR: [-0.2, -0.1] }),
  relax: P({ mouth: 'smile', browAngle: 0.02, armR: [-2.35, -2.05], armL: [2.42, 2.2], pupil: [1, -1] }),
  cheer: P({ mouth: 'smile', browAngle: -0.04, browLift: 8, armL: [2.95, 2.7], armR: [-2.95, -2.7], sqx: 0.96, sqy: 1.05 }),
  lookUp: P({ headTilt: -0.16, pupil: [0, -4], browAngle: -0.02, browLift: 9, mouth: 'o', armL: [2.7, 2.4], armR: [-2.7, -2.4] }),
};

/**
 * Draw stickman anchored at feet center (x, y), scale s, at absolute time t.
 * pose: one of POSES (or an object). 14fps stepped internally.
 */
export function drawStickman(ctx, x, y, s, pose, t, opts = {}) {
  const step = Math.floor(t * 14);
  const boil = ((step * 2654435761) >>> 0) / 4294967296; // per-step hand-drawn boil seed
  const p = typeof pose === 'string' ? (POSES[pose] || POSES.frown) : pose;
  // gentle idle breathing (stepped)
  const breathe = Math.sin(step14(t) * 2.2) * 2.2;

  ctx.save();
  ctx.translate(x, y + p.bob);
  ctx.rotate(p.lean * 0.35);
  // area-preserving squash & stretch around the feet
  ctx.scale(s * p.sqx, s * p.sqy);

  const b = (i, a = 1.6) => (boil - 0.5) * a * (0.6 + 0.4 * ((i * 37) % 7) / 7);

  // ---- legs (behind torso)
  setInk(ctx, 13);
  for (const [leg, sx] of [[p.legL, -26], [p.legR, 26]]) {
    const [hip, knee] = leg;
    const kx = sx + Math.sin(hip) * 66, ky = -44 + Math.cos(hip) * 66;
    const fx = kx + Math.sin(hip + knee) * 62, fy = ky + Math.cos(hip + knee) * 62;
    ctx.beginPath();
    ctx.moveTo(sx, -44);
    ctx.quadraticCurveTo(kx + b(1), (ky - 44) / 2 + (-44), kx + b(2), ky);
    ctx.lineTo(fx + b(3), fy);
    ctx.stroke();
  }

  // ---- torso capsule (fill + 6px ink outline + center seam)
  const ty = -108 + breathe;
  ctx.save();
  ctx.translate(0, ty);
  ctx.rotate(p.lean * 0.2);
  ctx.fillStyle = C.orange;
  ctx.beginPath();
  const tw = 56, th = 74, r2 = 46;
  // capsule: rounded top/bottom
  ctx.moveTo(-tw, -th + r2);
  ctx.quadraticCurveTo(-tw, -th - r2 + r2 * 0.4, 0, -th - r2 * 0.55);
  ctx.quadraticCurveTo(tw, -th - r2 + r2 * 0.4, tw, -th + r2);
  ctx.lineTo(tw, th - r2);
  ctx.quadraticCurveTo(tw, th + r2 * 0.9, 0, th + r2 * 0.75);
  ctx.quadraticCurveTo(-tw, th + r2 * 0.9, -tw, th - r2);
  ctx.closePath();
  ctx.fill();
  setInk(ctx, 6);
  ctx.stroke();
  // center seam
  setInk(ctx, 4);
  ctx.beginPath();
  ctx.moveTo(0, -th - 6);
  ctx.lineTo(0, th + 2);
  ctx.stroke();
  ctx.restore();

  // ---- arms (2-segment, rounded)
  setInk(ctx, 12);
  const shoulder = (sx) => [sx, ty - 52];
  for (const [arm, sx, hold] of [[p.armL, -50, opts.holdL], [p.armR, 50, opts.holdR]]) {
    const [sh, el] = arm;
    const [ax, ay] = shoulder(sx);
    const mx = ax + Math.sin(sh) * 60, my = ay + Math.cos(sh) * 60;
    const hx = mx + Math.sin(sh + el) * 56, hy = my + Math.cos(sh + el) * 56;
    ctx.beginPath();
    ctx.moveTo(ax, ay);
    ctx.quadraticCurveTo((ax + mx) / 2 + b(4, 2), (ay + my) / 2, mx + b(5, 2), my);
    ctx.lineTo(hx + b(6, 2), hy);
    ctx.stroke();
    // hand blob
    ctx.fillStyle = C.ink;
    ctx.beginPath();
    ctx.arc(hx, hy, 8.5, 0, Math.PI * 2);
    ctx.fill();
    if (hold) hold(hx, hy);
  }

  // ---- head
  ctx.save();
  ctx.translate(0, ty - 74 - 62 + p.headTilt * 30);
  ctx.rotate(p.headTilt * 0.5 + (boil - 0.5) * 0.02);
  const hy2 = 0;
  // skull
  ctx.fillStyle = C.cream;
  ctx.beginPath();
  ctx.ellipse(0, hy2, 62, 60, 0, 0, Math.PI * 2);
  ctx.fill();
  setInk(ctx, 6);
  ctx.stroke();
  // cheek hatch marks (left cheek)
  setInk(ctx, 3);
  for (let i = 0; i < 2; i++) {
    ctx.beginPath();
    ctx.moveTo(-44 - i * 7, hy2 + 8 + i * 6);
    ctx.lineTo(-32 - i * 7, hy2 + 16 + i * 6);
    ctx.stroke();
  }
  // eyes (white sclera + ink outline + pupils)
  for (const ex of [-24, 24]) {
    ctx.fillStyle = '#FFFFFF';
    ctx.beginPath();
    ctx.ellipse(ex, hy2 - 8, 15, 19, 0, 0, Math.PI * 2);
    ctx.fill();
    setInk(ctx, 4.5);
    ctx.stroke();
    ctx.fillStyle = C.ink;
    ctx.beginPath();
    ctx.arc(ex + p.pupil[0], hy2 - 8 + p.pupil[1], 7, 0, Math.PI * 2);
    ctx.fill();
  }
  // brows (thick, animated)
  setInk(ctx, 9);
  for (const [ex, dir] of [[-24, -1], [24, 1]]) {
    const a = p.browAngle * dir;
    ctx.save();
    ctx.translate(ex, hy2 - 34 + p.browLift);
    ctx.rotate(a);
    ctx.beginPath();
    ctx.moveTo(-16, 2);
    ctx.lineTo(16, -2);
    ctx.stroke();
    ctx.restore();
  }
  // mouth
  setInk(ctx, 6);
  if (p.mouth === 'o') {
    ctx.fillStyle = C.ink;
    ctx.beginPath();
    ctx.ellipse(0, hy2 + 30, 9 + p.mouthOpen * 4, 12 + p.mouthOpen * 6, 0, 0, Math.PI * 2);
    ctx.fill();
  } else if (p.mouth === 'smile') {
    ctx.beginPath();
    ctx.arc(0, hy2 + 22, 18, 0.25 * Math.PI, 0.75 * Math.PI);
    ctx.stroke();
  } else { // frown
    ctx.beginPath();
    ctx.arc(0, hy2 + 46, 18, 1.25 * Math.PI, 1.75 * Math.PI);
    ctx.stroke();
  }
  ctx.restore(); // head

  ctx.restore(); // root
}

/** Hold helpers (coffee cup / pointing finger etc.) draw at hand position. */
export function coffeeCup(ctx, hx, hy) {
  ctx.save();
  ctx.translate(hx, hy);
  // cup
  ctx.fillStyle = C.cream;
  ctx.beginPath();
  ctx.moveTo(-14, -6);
  ctx.lineTo(14, -6);
  ctx.lineTo(10, 16);
  ctx.lineTo(-10, 16);
  ctx.closePath();
  ctx.fill();
  setInk(ctx, 4.5);
  ctx.stroke();
  // steam (wiggly, animated by wall time of pose step)
  setInk(ctx, 3);
  ctx.strokeStyle = 'rgba(247,243,234,0.75)';
  for (const dx of [-5, 5]) {
    ctx.beginPath();
    ctx.moveTo(dx, -12);
    ctx.quadraticCurveTo(dx + 6, -22, dx, -32);
    ctx.stroke();
  }
  ctx.restore();
}
