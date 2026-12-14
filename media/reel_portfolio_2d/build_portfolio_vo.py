# build_portfolio_vo.py — build vo_timing.json + per-beat audio cuts for the
# portfolio-ad reel from the user's ElevenLabs platform download (Desktop mp3),
# using the faster-whisper word timestamps already extracted to
# out/desktop_file_words.txt (absolute seconds).
import json, os, shutil, subprocess
import imageio_ffmpeg

ROOT = os.path.dirname(os.path.abspath(__file__))
FF = imageio_ffmpeg.get_ffmpeg_exe()
SRC = r"C:\Users\MR__CODER__\Desktop\ElevenLabs_2026-12-03T18_42_20_Roger - Laid-Back, Casual, Resonant_pre_s50_sim75_v4.mp3"
TOTAL_FILE = 39.31

words = []
for line in open(os.path.join(ROOT, "out", "desktop_file_words.txt"), encoding="utf-8"):
    parts = line.split()
    if len(parts) >= 3:
        words.append((float(parts[0]), float(parts[1]), parts[2]))

# 6 beats aligned to the spoken script (absolute second boundaries)
BEAT_BOUNDS = [(0.00, 4.60), (4.60, 14.28), (14.28, 26.88), (26.88, 30.26), (30.26, 36.20), (36.20, 39.00)]
BEAT_TEXT = [
    "محفظتك متلخبطة ومش عارف توزع أوزان أسهمك ولا تحسب المخاطر",
    "أداء تدوير المحفظة في EGX BOTS بتحل المحفظتك رياضياً بخوارزميات المخاطر وتكشفلك التركز والأسهم الخاسرة أو الهابطة بالأرقام",
    "في تجربة حقيقية على 7 أسهم النموذج خفضت التذبذب السنوي من 38.4% إلى 34.4% وحجز 9.8% كاش احتياطي آمن",
    "النهارده أكثر من 776 متداول",
    "وأكثر من 739 جلسة التحليل الكمي باستخدموا أدواتنا للبحث والتعليم الشخصي",
    "جربها دلوقتي على EGXBOTS.COM",
]

beats = []
for i, (b0, b1) in enumerate(BEAT_BOUNDS, 1):
    wsel = [(a, b, w) for (a, b, w) in words if a >= b0 - 0.01 and a < b1]
    assert wsel, f"beat {i} has no words"
    fpath = os.path.join(ROOT, "assets", f"vo_{i}.mp3")
    ss = max(0.0, b0 - 0.06)
    to = min(TOTAL_FILE, b1 + 0.22)
    subprocess.run([FF, "-y", "-loglevel", "error", "-ss", f"{ss:.3f}", "-to", f"{to:.3f}", "-i", SRC,
                    "-c:a", "libmp3lame", "-b:a", "128k", fpath], check=True)
    beats.append({
        "id": i - 1, "text": BEAT_TEXT[i - 1], "file": f"vo_{i}.mp3",
        "audio_dur": round(b1 - b0, 3), "pad": 0.0,
        "start": round(b0, 3), "end": round(b1, 3),
        "words": [{"w": w, "start": round(a - b0, 3), "end": round(b - b0, 3)} for (a, b, w) in wsel],
    })

out = {"voice": "ElevenLabs platform download (Roger, Arabic take)", "engine": "whisper-aligned", "total_dur": TOTAL_FILE, "beats": beats}
with open(os.path.join(ROOT, "assets", "vo_timing.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
for b in beats:
    print(f"beat {b['id']+1}: {b['start']:.2f}-{b['end']:.2f} ({len(b['words'])} words)")
print("total_dur", out["total_dur"])
