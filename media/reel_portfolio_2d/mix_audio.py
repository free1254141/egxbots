# mix_audio.py — portfolio-ad reel: platform-downloaded ElevenLabs VO + pad + SFX.
import json, math, subprocess, sys, wave, os
import numpy as np
import imageio_ffmpeg

ROOT = os.path.dirname(os.path.abspath(__file__))
FF = imageio_ffmpeg.get_ffmpeg_exe()
SR = 44100
VIDEO = os.path.join(ROOT, "out", "video_noaudio.mp4")
TMP = os.path.join(ROOT, "out")
os.makedirs(TMP, exist_ok=True)

timing = json.load(open(os.path.join(ROOT, "assets", "vo_timing.json"), encoding="utf-8"))
beats = timing["beats"]
TOTAL = timing["total_dur"] + 1.2
OUT_MP4 = r"E:\stokscan_AI\media\egxbots_portfolio_reel.mp4"

def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-3000:])
        sys.exit(f"cmd failed: {' '.join(cmd[:8])}...")

def read_audio(path):
    raw = os.path.join(TMP, "_dec.raw")
    run([FF, "-y", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), raw])
    data = np.fromfile(raw, dtype=np.float32)
    os.remove(raw)
    return data

# 1) VO bus (beats already carry natural intra pauses; place at exact starts)
vo = np.zeros(int(TOTAL * SR), dtype=np.float32)
for b in beats:
    clip = read_audio(os.path.join(ROOT, "assets", os.path.basename(b["file"])))
    off = int(b["start"] * SR)
    end = min(off + len(clip), len(vo))
    vo[off:end] += clip[: end - off]
vo = np.tanh(vo * 1.2) * 0.9

# 2) SFX bus
rng = np.random.default_rng(7)
sfx = np.zeros(int(TOTAL * SR), dtype=np.float32)

def add(sig, at):
    i = int(at * SR)
    j = min(i + len(sig), len(sfx))
    if j > i:
        sfx[i:j] += sig[: j - i]

def env(n, a, r):
    e = np.ones(n, dtype=np.float32)
    na, nr = int(a * SR), int(r * SR)
    e[:na] = np.linspace(0, 1, na)
    e[-nr:] *= np.linspace(1, 0, nr)
    return e

# whooshes at scene transitions
for b in beats[1:]:
    dur = 0.42
    n = int(dur * SR)
    noise = rng.standard_normal(n).astype(np.float32)
    noise = np.convolve(noise, np.ones(24, dtype=np.float32) / 24, mode="same")
    sweep = np.sin(2 * np.pi * np.linspace(300, 90, n) * np.linspace(0, dur, n)).astype(np.float32)
    add(((0.55 * noise + 0.25 * sweep) * env(n, 0.16, 0.2) * 0.32).astype(np.float32), b["start"] - 0.30)

# soft UI pops for the 3 scan pills (local 4.7/6.7/7.7 of beat 2)
for k, f in enumerate([740, 880, 1046]):
    at = beats[1]["start"] + [4.7, 6.7, 7.7][k]
    n = int(0.22 * SR)
    t = np.arange(n) / SR
    add((np.sin(2 * np.pi * f * t) * np.exp(-t * 22) * 0.12).astype(np.float32), at)

# cash "ka-ching" hint at 9.8% كاش (beat 3 local 9.3)
at = beats[2]["start"] + 9.3
for k, f in enumerate([1568, 2093]):
    n = int(0.4 * SR)
    t = np.arange(n) / SR
    add((np.sin(2 * np.pi * f * t) * np.exp(-t * (9 + k * 4)) * 0.09).astype(np.float32), at + 0.06 * k)

# counter pops for 776 / 739
for at_, f in [(beats[3]["start"] + 1.42, 660), (beats[4]["start"] + 0.68, 660)]:
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    add((np.sin(2 * np.pi * f * t * (1 + t)) * np.exp(-t * 14) * 0.10).astype(np.float32), at_)

# sparkle at CTA card (beat 6)
for k, f in enumerate([1046.5, 1318.5, 1568, 2093]):
    n = int(0.4 * SR)
    t = np.arange(n) / SR
    add((np.sin(2 * np.pi * f * t) * np.exp(-t * 9) * 0.05).astype(np.float32), beats[5]["start"] + 0.2 + 0.07 * k)

sfx = np.tanh(sfx * 1.4) * 0.85

def save_wav(path, data):
    pcm = (np.clip(data, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())

vo_wav = os.path.join(TMP, "vo_bus.wav")
sfx_wav = os.path.join(TMP, "sfx_bus.wav")
save_wav(vo_wav, vo)
save_wav(sfx_wav, sfx)

pad_src = (
    "aevalsrc="
    f"'0.050*sin(2*PI*110.0*t)+0.038*sin(2*PI*164.8*t)+0.030*sin(2*PI*220.0*t)"
    f"+0.018*sin(2*PI*277.2*t)':s=44100:d={TOTAL:.2f},"
    "tremolo=f=0.23:d=0.35,lowpass=f=900,volume=-9dB,apad"
)
mix_wav = os.path.join(TMP, "mix_raw.wav")
run([
    FF, "-y", "-loglevel", "error",
    "-i", vo_wav, "-i", sfx_wav,
    "-f", "lavfi", "-i", pad_src,
    "-filter_complex",
    f"[2:a]atrim=0:{TOTAL:.2f},asetpts=PTS-STARTPTS[pad];"
    "[0:a]volume=1.0[vo];[1:a]volume=0.85[sfx];"
    "[vo][sfx][pad]amix=inputs=3:duration=first:normalize=0[m1];"
    f"[m1]loudnorm=I=-15:TP=-1.5:LRA=9:linear=true,alimiter=limit=0.94,atrim=0:{TOTAL:.2f}[out]",
    "-map", "[out]", "-ar", str(SR), "-ac", "2", mix_wav,
])

print("muxing…")
run([
    FF, "-y", "-loglevel", "error",
    "-i", VIDEO, "-i", mix_wav,
    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
    "-shortest", "-movflags", "+faststart",
    OUT_MP4,
])
print(f"OK -> {OUT_MP4} ({os.path.getsize(OUT_MP4)/1e6:.1f} MB)")
