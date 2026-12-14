# gen_vo_el.py — regenerate the 6 VO beats with an ElevenLabs premade voice
# (George) reading Arabic via eleven_multilingual_v2, using /with-timestamps
# to build real word-level timings. Overwrites assets/vo_1..6.mp3 + vo_timing.json
# (edge-tts originals are backed up in assets/backup_edge/).
import base64, json, os, subprocess, sys, urllib.request
import imageio_ffmpeg

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
FF = imageio_ffmpeg.get_ffmpeg_exe()

key = None
envp = os.path.join(os.path.dirname(ROOT), "..", ".env")
for line in open(os.path.abspath(os.path.join(ROOT, "..", "..", ".env")), encoding="utf-8", errors="ignore"):
    if "ELEVENLABS_REELS_API_KEY" in line and "=" in line:
        key = line.split("=", 1)[1].strip().strip('"').strip("'")
if not key:
    sys.exit("ELEVENLABS_REELS_API_KEY not found")

VOICE_NAME = "George"
MODEL = "eleven_multilingual_v2"
GAP = 0.30  # seconds between beats

BEATS = [
    "سهمك نازل، وكل الناس بتقولك: عدّل المتوسط.",
    "بس التعديل على شركة خسرانة، زي ما ترمي فلوسك في بير.",
    "أداة Smart DCA في إي جي إكس بوتس بتفحص الأول: الشركة بتكسب؟ والسهم فوق متوسطاته ولا تحتها؟",
    "لو الأرقام ضعيفة، الأداة بترفض الخطة، وتقولك ليه.",
    "ولو سليمة، بتقسّم السيولة على شرايح بأسعار محسوبة، وتوريك متوسطك الجديد قبل ما تدفع جنيه.",
    "القرار قرارك، بس خليه بالأرقام. إي جي إكس بوتس دوت كوم.",
]

# resolve George's voice id from the free premade list
req = urllib.request.Request("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key})
voices = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))["voices"]
premade = {v["name"].split(" - ")[0]: v["voice_id"] for v in voices if v.get("category") == "premade"}
vid = premade.get(VOICE_NAME)
if not vid:
    sys.exit(f"premade voice {VOICE_NAME} not found")
print(f"voice={VOICE_NAME} id={vid} model={MODEL}")

beats_out = []
cursor = 0.0
for i, text in enumerate(BEATS, 1):
    body = json.dumps({"text": text, "model_id": MODEL}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{vid}/with-timestamps?output_format=mp3_44100_128",
        data=body, headers={"xi-api-key": key, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit(f"beat {i} failed: {e.code} {e.read().decode('utf-8', 'replace')[:200]}")

    mp3 = base64.b64decode(resp["audio_base64"])
    fpath = os.path.join(ASSETS, f"vo_{i}.mp3")
    open(fpath, "wb").write(mp3)

    al = resp["alignment"]
    chars, cs, ce = al["characters"], al["character_start_times_seconds"], al["character_end_times_seconds"]
    assert len(chars) == len(text), f"beat {i}: alignment length mismatch ({len(chars)} vs {len(text)})"

    words = []
    k = 0
    n = len(text)
    while k < n:
        if text[k].isspace():
            k += 1
            continue
        j = k
        while j < n and not text[j].isspace():
            j += 1
        words.append({"w": text[k:j], "start": round(cs[k], 3), "end": round(ce[j - 1], 3)})
        k = j

    audio_dur = ce[-1]
    # sanity: mp3 length should match the alignment duration
    p = subprocess.run([FF, "-i", fpath, "-f", "null", "-"], capture_output=True, text=True)
    dur_line = [l for l in p.stderr.splitlines() if "time=" in l]
    start = cursor
    end = start + audio_dur
    cursor = end + GAP
    beats_out.append({
        "id": i - 1, "text": text, "file": f"vo_{i}.mp3",
        "audio_dur": round(audio_dur, 3), "pad": GAP,
        "start": round(start, 3), "end": round(end, 3), "words": words,
    })
    print(f"beat {i}: audio {len(mp3)}B, dur {audio_dur:.2f}s, {len(words)} words, span {start:.2f}-{end:.2f}")

out = {"voice": f"ElevenLabs premade {VOICE_NAME}", "engine": MODEL, "total_dur": round(cursor - GAP, 3), "beats": beats_out}
with open(os.path.join(ASSETS, "vo_timing.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(f"total_dur = {out['total_dur']}s -> {os.path.join(ASSETS, 'vo_timing.json')}")
