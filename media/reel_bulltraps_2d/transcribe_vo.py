# -*- coding: utf-8 -*-
"""Transcribe the user's bull-traps VO (Desktop download, copied to assets/vo_full.mp3)
with faster-whisper small + word timestamps. Writes:
  out/bulltraps_words.txt  (start end word, absolute seconds)
  out/bulltraps_segments.txt (segment bounds + text, UTF-8)
Prints nothing Arabic to stdout (cp1252-safe)."""
import os, sys, io

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "assets", "vo_full.mp3")

from faster_whisper import WhisperModel

model = WhisperModel("small", device="cpu", compute_type="int8")
segments, info = model.transcribe(SRC, language="ar", word_timestamps=True, vad_filter=True)

words = []
seg_lines = []
for seg in segments:
    seg_lines.append(f"[{seg.start:7.2f} - {seg.end:7.2f}] {seg.text.strip()}")
    for w in seg.words:
        words.append((w.start, w.end, w.word.strip()))

os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
with io.open(os.path.join(ROOT, "out", "bulltraps_words.txt"), "w", encoding="utf-8") as f:
    for a, b, w in words:
        f.write(f"{a:.3f} {b:.3f} {w}\n")
with io.open(os.path.join(ROOT, "out", "bulltraps_segments.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(seg_lines) + "\n")

print(f"lang={info.language} dur={info.duration:.2f}s words={len(words)} segments={len(seg_lines)}")
