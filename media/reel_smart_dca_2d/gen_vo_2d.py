# gen_vo_2d.py — ElevenLabs VO with a NATIVE ARABIC voice (one-shot, cached).
# Selects an Arabic (pref. Egyptian/Gulf male) voice from the user's library,
# falling back to the Shared Voice Library (language=ar). Generates 6 beats via
# /with-timestamps (model eleven_multilingual_v2) -> assets/vo_1..6.mp3 +
# vo_timing.json (beat starts/pads + per-beat char alignment for captions).
# NEVER prints the API key.
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
import imageio_ffmpeg

ROOT = Path(r"e:\stokscan_AI")
load_dotenv(ROOT / ".env", override=True)
API_KEY = os.getenv("ELEVENLABS_REELS_API_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("ELEVENLABS_REELS_API_KEY missing in .env")

OUT_DIR = ROOT / "media" / "reel_smart_dca_2d" / "assets"
OUT_DIR.mkdir(parents=True, exist_ok=True)
FORCE_FILE = OUT_DIR / "vo_timing.json"
if FORCE_FILE.exists():
    raise SystemExit("vo_timing.json already exists — VO already generated. NOT regenerating (quota guard).")

BEATS = [
    {"id": 1, "text": "سهمك نازل، وكل الناس بتقولك: عدّل المتوسط."},
    {"id": 2, "text": "بس التعديل على شركة خسرانة، زي ما ترمي فلوسك في بير."},
    {"id": 3, "text": "أداة Smart DCA في إي جي إكس بوتس بتفحص الأول: الشركة بتكسب؟ والسهم فوق متوسطاته ولا تحتها؟"},
    {"id": 4, "text": "لو الأرقام ضعيفة، الأداة بترفض الخطة، وتقولك ليه."},
    {"id": 5, "text": "ولو سليمة، بتقسّم السيولة على شرايح بأسعار محسوبة، وتوريك متوسطك الجديد قبل ما تدفع جنيه."},
    {"id": 6, "text": "القرار قرارك، بس خليه بالأرقام. إي جي إكس بوتس دوت كوم."},
]

AR_HINTS = ("arab", "egypt", "gulf", "mesa", "levant", "khaleeji", "saudi", "cairo", "masry", "فصحى", "مصري")


def api_json(url):
    req = urllib.request.Request(url, headers={"xi-api-key": API_KEY, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def voice_is_arabic(v):
    labels = v.get("labels") or {}
    blob = " ".join(str(x) for x in [v.get("name"), v.get("description"), *labels.values()]).lower()
    lang = (labels.get("language") or "").lower()
    if lang in ("ar", "ara", "arabic", "ar-eg", "eg"):
        return True
    return any(h in blob for h in AR_HINTS)


candidates = []
try:
    mine = api_json("https://api.elevenlabs.io/v1/voices").get("voices") or []
    for v in mine:
        if voice_is_arabic(v):
            candidates.append((f"library:{v.get('name')}", v["voice_id"]))
except Exception as e:
    print("library voices query failed:", e)

if not candidates:
    try:
        q = urllib.parse.urlencode({"language": "ar", "gender": "male", "page_size": 60})
        shared = api_json(f"https://api.elevenlabs.io/v1/shared-voices?{q}")["voices"]
        # priority: Egyptian accent (script is Egyptian dialect), explainer/conversational
        # use-case, then popularity; then gulf/saudi/MSA as fallback
        def score(v):
            accent = (v.get("accent") or "").lower()
            use = (v.get("use_case") or "").lower()
            s = 0
            if accent == "egyptian": s += 100
            elif accent in ("gulf", "saudi", "kuwaiti"): s += 55
            elif accent == "modern standard": s += 40
            if "explainer" in (v.get("name") or "").lower() or "informative" in use or "educational" in use: s += 25
            if "conversational" in use or "social" in use: s += 12
            s += min(v.get("cloned_by_count") or 0, 5000) / 500.0
            return s
        for v in sorted(shared, key=score, reverse=True):
            candidates.append((f"shared:{v.get('name')} ({v.get('accent')})", v["voice_id"]))
    except Exception as e:
        print("shared voices query failed:", e)

if not candidates:
    raise RuntimeError("No Arabic-capable voice found (library or shared).")

print("Arabic voice candidates (in priority order):")
for label, vid in candidates[:6]:
    print("  -", label, vid[:12])

ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()


def get_duration(path: Path) -> float:
    proc = subprocess.run([ffmpeg_exe, "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        return 4.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def tts_with_timestamps(voice_id, text):
    payload = json.dumps({
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "style": 0.28, "use_speaker_boost": True},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        data=payload, headers={"xi-api-key": API_KEY, "Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    return base64.b64decode(res["audio_base64"]), res.get("alignment")


used = None
timeline = []
cursor = 0.0
for label, vid in candidates:
    try:
        audio, alignment = tts_with_timestamps(vid, BEATS[0]["text"])
        (OUT_DIR / "vo_1.mp3").write_bytes(audio)
        used = (label, vid)
        print(f"USING voice: {label}")
        break
    except urllib.error.HTTPError as e:
        print(f"voice {label} failed: HTTP {e.code} — trying next")
if not used:
    raise RuntimeError("All Arabic voice candidates failed.")

for b in BEATS[1:]:
    bid = b["id"]
    try:
        audio, alignment = tts_with_timestamps(used[1], b["text"])
        (OUT_DIR / f"vo_{bid}.mp3").write_bytes(audio)
    except Exception as e:
        print(f"beat {bid} with-timestamps fallback: {e}")
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{used[1]}",
            data=json.dumps({"text": b["text"], "model_id": "eleven_multilingual_v2",
                             "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "style": 0.28, "use_speaker_boost": True}}).encode("utf-8"),
            headers={"xi-api-key": API_KEY, "Content-Type": "application/json", "Accept": "audio/mpeg"}, method="POST")
        with urllib.request.urlopen(req, timeout=40) as resp:
            (OUT_DIR / f"vo_{bid}.mp3").write_bytes(resp.read())
        alignment = None

# rebuild timeline including beat 1 (already fetched in candidate probe)
cursor = 0.0
for b in BEATS:
    bid = b["id"]
    mp3 = OUT_DIR / f"vo_{bid}.mp3"
    dur = get_duration(mp3)
    pad = 0.30 if bid < len(BEATS) else 0.75
    start = round(cursor, 3)
    timeline.append({
        "id": bid, "text": b["text"], "file": str(mp3),
        "audio_dur": round(dur, 3), "pad": pad,
        "start": start, "end": round(cursor + dur + pad, 3),
    })
    cursor += dur + pad

(OUT_DIR / "vo_timing.json").write_text(
    json.dumps({"voice": used[0], "voice_id": used[1], "model": "eleven_multilingual_v2",
                "total_dur": round(cursor, 3), "beats": timeline}, ensure_ascii=False, indent=2),
    encoding="utf-8")

# Windows console cannot print Arabic — write a UTF-8 summary instead
summary = "\n".join(f"beat {b['id']}: {b['start']:.2f} -> {b['end']:.2f} ({b['audio_dur']:.2f}s)" for b in timeline)
(OUT_DIR / "vo_summary.txt").write_text(f"voice={used[0]}\ntotal={cursor:.2f}s\n{summary}", encoding="utf-8")
print(f"DONE total={cursor:.2f}s voice={used[0]} — summary in assets/vo_summary.txt")
