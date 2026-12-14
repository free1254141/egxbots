// artoro.js — Style-2 2D ARTORO mascot: hand-inked golden rounded body
// (#D4A64A, 6px ink outline), dark #16161A visor, glowing #4ADE80 emerald
// eyes, antenna bulb. Floats with a halo bob; 14fps blink/boil.
import { C, setInk, step14 } from './palette.js';

export function drawArtoro(ctx, x, y, s, t, opts = {}) {
  const step = Math.floor(t * 14);
  const boilSeed = ((step * 97 + 13) % 100) / 100;
  const bob = Math.sin(t * 2.1) * 7;
  const tilt = Math.sin(t * 1.3 + 1) * 0.025;
  // blink pattern (stepped): closed ~2 steps every ~2.8s
  const blink = (step % 40) === 39 || (step % 40) === 0 ? 0.12 : 1;

  ctx.save();
  ctx.translate(x, y + bob);
  ctx.rotate(tilt);
  ctx.scale(s, s);

  // soft float shadow below (if near a stage)
  if (opts.groundY !== undefined) {
    const d = Math.max(0, opts.groundY - (y + bob));
    ctx.fillStyle = `rgba(0,0,0,${Math.max(0.05, 0.22 - d * 0.0004)})`;
    ctx.beginPath();
    ctx.ellipse(0, opts.groundY - y - bob, 64, 13, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  // antenna
  setInk(ctx, 5);
  ctx.beginPath();
  ctx.moveTo(0, -52);
  ctx.quadraticCurveTo(4 + (boilSeed - 0.5) * 4, -74, 0, -92);
  ctx.stroke();
  ctx.save();
  ctx.shadowColor = C.emerald;
  ctx.shadowBlur = 16;
  ctx.fillStyle = C.emerald;
  ctx.beginPath();
  ctx.arc(0, -100, 11, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
  setInk(ctx, 4);
  ctx.stroke();

  // side bolts
  ctx.fillStyle = C.ink;
  for (const bx of [-74, 74]) {
    ctx.beginPath();
    ctx.arc(bx, -6, 7, 0, Math.PI * 2);
    ctx.fill();
  }

  // body: golden rounded square
  ctx.fillStyle = C.gold;
  ctx.beginPath();
  const r = 42;
  ctx.moveTo(-70, -34);
  ctx.quadraticCurveTo(-70, -52, -46, -52);
  ctx.lineTo(46, -52);
  ctx.quadraticCurveTo(70, -52, 70, -34);
  ctx.lineTo(70, 22);
  ctx.quadraticCurveTo(70, 52, 40, 52);
  ctx.lineTo(-40, 52);
  ctx.quadraticCurveTo(-70, 52, -70, 22);
  ctx.closePath();
  ctx.fill();
  setInk(ctx, 6);
  ctx.stroke();

  // visor
  ctx.fillStyle = C.visor;
  ctx.beginPath();
  ctx.moveTo(-52, -28);
  ctx.quadraticCurveTo(-52, -40, -36, -40);
  ctx.lineTo(36, -40);
  ctx.quadraticCurveTo(52, -40, 52, -28);
  ctx.lineTo(52, 8);
  ctx.quadraticCurveTo(52, 22, 36, 22);
  ctx.lineTo(-36, 22);
  ctx.quadraticCurveTo(-52, 22, -52, 8);
  ctx.closePath();
  ctx.fill();

  // glowing emerald eyes
  ctx.save();
  ctx.shadowColor = C.emerald;
  ctx.shadowBlur = 18;
  ctx.fillStyle = C.emerald;
  for (const ex of [-22, 22]) {
    ctx.beginPath();
    ctx.roundRect(ex - 10, -18 + (1 - blink) * 12, 20, 26 * blink, 9);
    ctx.fill();
  }
  ctx.restore();

  // happy mouth arc on visor (optional per pose)
  if (opts.mouth === 'smile') {
    ctx.strokeStyle = C.emerald;
    ctx.lineWidth = 4;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(0, 4, 13, 0.2 * Math.PI, 0.8 * Math.PI);
    ctx.stroke();
  }

  // little stub arms
  setInk(ctx, 6);
  for (const sx of [-70, 70]) {
    ctx.beginPath();
    ctx.moveTo(sx, 0);
    ctx.lineTo(sx + (sx < 0 ? -22 : 22), 8 + Math.sin(t * 2.4 + sx) * 3);
    ctx.stroke();
  }

  ctx.restore();
}
