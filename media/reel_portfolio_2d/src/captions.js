// captions.js — kinetic Arabic captions synced to vo_timing.json word boundaries.
// 1-4 words per chunk, white + 10px black outer stroke (paint-order: stroke fill),
// y ≈ 1170px, safe zones: bottom 18% and right 14% stay clear.
import { C, W, H, kf, lerp } from './palette.js';

const CAP_Y = 1170;
const SAFE_RIGHT = Math.round(W * 0.14); // keep clear of platform UI
const SAFE_BOTTOM = Math.round(H * 0.18);

// Group a beat's words into 1-4 word chunks that change at natural pauses.
function chunkify(words) {
  const chunks = [];
  let cur = null;
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    if (!cur) cur = { text: w.w, start: w.start, end: w.end };
    else {
      cur.text += ' ' + w.w;
      cur.end = w.end;
    }
    const gapAfter = i + 1 < words.length ? words[i + 1].start - w.end : Infinity;
    if (cur.text.split(/\s+/).length >= 4 || gapAfter >= 0.18) {
      chunks.push(cur);
      cur = null;
    }
  }
  if (cur) chunks.push(cur);
  return chunks;
}

// Active chunk with a small entrance pop; sticks until next chunk starts.
export function activeChunk(chunks, tLocal) {
  let best = null;
  for (let i = 0; i < chunks.length; i++) {
    const c = chunks[i];
    const showEnd = i + 1 < chunks.length ? Math.max(c.end, chunks[i + 1].start - 0.06) : c.end + 0.45;
    if (tLocal >= c.start - 0.04 && tLocal <= showEnd) best = { c, i, showEnd };
  }
  return best;
}

export function drawCaptions(ctx, beat, tLocal) {
  if (!beat || !Array.isArray(beat.words) || beat.words.length === 0) return;
  const chunks = chunkify(beat.words);
  const hit = activeChunk(chunks, tLocal);
  if (!hit) return;
  const { c } = hit;
  const age = tLocal - c.start;
  const pop = Math.min(1, age / 0.14);
  const scale = 0.9 + 0.1 * pop;
  const rise = lerp(14, 0, Math.min(1, age / 0.2));
  const fadeOut = Math.max(0, Math.min(1, (hit.showEnd - tLocal) / 0.1));
  const alpha = Math.min(pop, fadeOut);

  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.translate(W / 2, CAP_Y + rise);
  ctx.scale(scale, scale);
  ctx.font = kf(64);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'rtl';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;
  // stroke first (10px outer), then fill — via paint-order emulation
  ctx.strokeStyle = '#000000';
  ctx.lineWidth = 10;
  ctx.strokeText(c.text, 0, 0);
  ctx.fillStyle = '#FFFFFF';
  ctx.fillText(c.text, 0, 0);
  ctx.restore();
}

export const captionMeta = { CAP_Y, SAFE_RIGHT, SAFE_BOTTOM };
