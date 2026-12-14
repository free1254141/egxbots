# gen_vo_edge.py — Native Arabic VO fallback (ElevenLabs free tier returns 402
# for Shared-Voice-Library voices, so we use Microsoft neural TTS instead:
# ar-EG-ShakirNeural = native Egyptian male). Generates assets/vo_1..6.mp3 +
# vo_timing.json with REAL word-level timings (WordBoundary events) — better
# caption sync than ElevenLabs char alignment. Runs once; cached afterwards.
import asyncio
import json
from pathlib import Path

import imageio_ffmpeg
import re
import subprocess

OUT_DIR = Path(__file__).parent / "assets"
OUT_DIR.mkdir(exist_ok=True)
GUARD = OUT_DIR / "vo_timing.json"
if GUARD.exists():
    raise SystemExit("vo_timing.json exists — already generated (quota guard).")

BEATS = [
    {"id": 1, "text": "سهمك نازل، وكل الناس بتقولك: عدّل المتوسط."},
    {"id": 2, "text": "بس التعديل على شركة خسرانة، زي ما ترمي فلوسك في بير."},
    {"id": 3, "text": "أداة Smart DCA في إي جي إكس بوتس بتفحص الأول: الشركة بتكسب؟ والسهم فوق متوسطاته ولا تحتها؟"},
    {"id": 4, "text": "لو الأرقام ضعيفة، الأداة بترفض الخطة، وتقولك ليه."},
    {"id": 5, "text": "ولو سليمة، بتقسّم السيولة على شرايح بأسعار محسوبة، وتوريك متوسطك الجديد قبل ما تدفع جنيه."},
    {"id": 6, "text": "القرار قرارك، بس خليه بالأرقام. إي جي إكس بوتس دوت كوم."},
]

VOICE = "ar-EG-ShakirNeural"  # native Egyptian Arabic, male
RATE = "+6%"                  # brisk explainer pacing (~40s total)


async def synth(beat):
    import edge_tts
    mp3 = OUT_DIR / f"vo_{beat['id']}.mp3"
    words = []
    com = edge_tts.Communicate(beat["text"], VOICE, rate=RATE, boundary="WordBoundary")
    with open(mp3, "wb") as f:
        async for chunk in com.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                t0 = chunk["offset"] / 1e7
                t1 = (chunk["offset"] + chunk["duration"]) / 1e7
                words.append({"w": chunk["text"], "start": round(t0, 3), "end": round(t1, 3)})
    return words


def get_duration(path: Path) -> float:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run([ff, "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        return 4.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


async def main():
    import edge_tts  # noqa: F401 — fail fast with a clear error if missing
    timeline = []
    cursor = 0.0
    for b in BEATS:
        words = await synth(b)
        dur = get_duration(OUT_DIR / f"vo_{b['id']}.mp3")
        pad = 0.30 if b["id"] < len(BEATS) else 0.75
        timeline.append({
            "id": b["id"], "text": b["text"],
            "file": str(OUT_DIR / f"vo_{b['id']}.mp3"),
            "audio_dur": round(dur, 3), "pad": pad,
            "start": round(cursor, 3), "end": round(cursor + dur + pad, 3),
            "words": words,
        })
        cursor += dur + pad
    (OUT_DIR / "vo_timing.json").write_text(
        json.dumps({"voice": VOICE, "engine": "edge-tts (native Egyptian Arabic)",
                    "total_dur": round(cursor, 3), "beats": timeline},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    summary = "\n".join(f"beat {b['id']}: {b['start']:.2f}->{b['end']:.2f} ({b['audio_dur']:.2f}s, {len(b['words'])} words)" for b in timeline)
    (OUT_DIR / "vo_summary.txt").write_text(f"voice={VOICE} (edge-tts)\ntotal={cursor:.2f}s\n{summary}", encoding="utf-8")
    print(f"DONE total={cursor:.2f}s")


asyncio.run(main())
