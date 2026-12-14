// timeline.js — maps absolute time -> (scene index, local beat time) using vo_timing.json.
export let BEATS = [];

export function setBeats(data) {
  BEATS = data.beats.map((b, i) => ({
    i,
    text: b.text,
    start: b.start,
    end: b.end,
    words: b.words,
  }));
}

export function totalDuration() {
  return BEATS.length ? BEATS[BEATS.length - 1].end : 42.1;
}

export function beatAt(t) {
  for (const b of BEATS) {
    if (t >= b.start && t < b.end) return b;
  }
  return t < 0 ? BEATS[0] : BEATS[BEATS.length - 1];
}

export function sceneIndexAt(t) {
  const b = beatAt(t);
  return { idx: b.i, tLocal: t - b.start, beat: b };
}
