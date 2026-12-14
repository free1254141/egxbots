# -*- coding: utf-8 -*-
"""Build vo_timing.json for the bull-traps reel from the whisper word dump
(out/bulltraps_words.txt, absolute seconds) of the user's Desktop recording.
One continuous VO take -> audio used whole (assets/vo_full.mp3); beats only
drive scene/caption timing. Fixes whisper misspellings + merges fragments."""
import json, os, io

ROOT = os.path.dirname(os.path.abspath(__file__))
TOTAL = 46.11

words = []
for line in io.open(os.path.join(ROOT, "out", "bulltraps_words.txt"), encoding="utf-8"):
    parts = line.split()
    if len(parts) >= 3:
        words.append({"w": parts[2], "start": float(parts[0]), "end": float(parts[1])})

# --- whisper fixes -----------------------------------------------------------
REPLACE = {
    "السه": "السهم",
    "مصيضة": "مصيدة",
    "بتجيص": "بتقيس",
    "طون": "طول",
    "الزيل": "الذيل",
    "جايمة": "قايمة",
    "ورأي": "ورا",
}
MERGE = {  # consecutive token texts -> single token (keeps outer span)
    ("لا", "جا"): "لقى",
    ("A", ".G", ".Exports"): "EGX BOTS",
    ("A", ".G", ".Exports", ".com"): "EGXBOTS.COM",
}
DROP = {"وكل"}  # stutter in "كل وكل يوم" -> "كل يوم"

out_words = []
i = 0
while i < len(words):
    w = words[i]
    matched = False
    for olds, new in MERGE.items():
        n = len(olds)
        if tuple(x["w"] for x in words[i:i + n]) == olds:
            out_words.append({"w": new, "start": words[i]["start"], "end": words[i + n - 1]["end"]})
            i += n
            matched = True
            break
    if matched:
        continue
    if w["w"] in DROP:
        i += 1
        continue
    w = dict(w)
    w["w"] = REPLACE.get(w["w"], w["w"])
    out_words.append(w)
    i += 1
words = out_words

# --- 6 beats (absolute bounds aligned to the spoken take) ---------------------
BOUNDS = [(0.00, 7.44), (7.44, 10.02), (10.02, 18.24), (18.24, 31.20), (31.20, 42.38), (42.38, 46.11)]
TEXTS = [
    "السهم مخترق المقاومة والكل جري يشتري وآخر اليوم لقى نفسه عالق فوق القمة",
    "ده اسمه مصيدة الثيران",
    "السعر بيطلع فوق المقاومة يوهمك بالاختراق وبعدين يجفل تحتها ويسيب شمعة بذيل طويل",
    "أداة كاشف المصائد في EGX BOTS بتفحص السوق كل يوم بعد الإغلاق: بتقيس طول الذيل العلوي للشمعة وحجم التداول النسبي ومستوى المقاومة اللي فشل الاختراق عنده",
    "وتطلع لك قايمة بالأسهم اللي ظهر فيها النمط مرتبة بدرجة قوة الإشارة. القرار دايماً قرارك بس شوف الأرقام قبل ما تجري ورا اختراق",
    "جرب كاشف المصائد على EGXBOTS.COM",
]

beats = []
for bi, (b0, b1) in enumerate(BOUNDS):
    wsel = [w for w in words if w["start"] >= b0 - 0.01 and w["start"] < b1]
    assert wsel, f"beat {bi} has no words"
    beats.append({
        "id": bi, "text": TEXTS[bi], "file": "vo_full.mp3",
        "audio_dur": round(b1 - b0, 3), "pad": 0.0,
        "start": round(b0, 3), "end": round(b1, 3),
        "words": [{"w": w["w"], "start": round(w["start"] - b0, 3), "end": round(w["end"] - b0, 3)} for w in wsel],
    })

data = {"voice": "User ElevenLabs download (Bull Traps take)", "engine": "whisper-aligned",
        "total_dur": TOTAL, "beats": beats}
with io.open(os.path.join(ROOT, "assets", "vo_timing.json"), "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=1)

for b in beats:
    print(f"beat {b['id'] + 1}: {b['start']:6.2f}-{b['end']:6.2f} ({len(b['words'])} words)")
print("total_dur", TOTAL)
