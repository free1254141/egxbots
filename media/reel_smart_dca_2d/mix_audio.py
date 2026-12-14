# mix_audio.py — build the final reel audio + mux with the rendered video.
#   VO: vo_1..6.mp3 placed at exact beat starts from assets/vo_timing.json
#   Pad: soft warm ambient chord (~-26 dB) under everything
#   SFX: synthesized whooshes / coin clinks / scanner chimes / stamp thud
#   Master: loudnorm I=-15:TP=-1.5:LRA=9, AAC mux -> egxbots_smart_dca_2d_reel.mp4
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
TOTAL = timing["total_dur"] + 1.2  # short hold on the final scene
OUT_MP4 = r"E:\stokscan_AI\media\egxbots_smart_dca_2d_reel.mp4"

def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-3000:])
        sys.exit(f"cmd failed: {' '.join(cmd[:8])}...")

def read_audio(path):
    """Decode any audio file to float32 mono at SR via ffmpeg."""
    raw = os.path.join(TMP, "_dec.raw")
    run([FF, "-y", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), raw])
    data = np.fromfile(raw, dtype=np.float32)
    os.remove(raw)
    return data

# ---------------- 1) VO bus at exact beat offsets ----------------
vo = np.zeros(int(TOTAL * SR), dtype=np.float32)
for b in beats:
    clip = read_audio(os.path.join(ROOT, "assets", os.path.basename(b["file"])))
    off = int(b["start"] * SR)
    end = min(off + len(clip), len(vo))
    vo[off:end] += clip[: end - off]
np.save(os.path.join(TMP, "vo_bus.npy"), vo)

# soft clip guard
vo = np.tanh(vo * 1.2) * 0.9

# ---------------- 2) SFX bus (synthesized) ----------------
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

# whooshes at each scene transition (beats 1..5 starts + small pre-roll)
for b in beats[1:]:
    dur = 0.42
    n = int(dur * SR)
    noise = rng.standard_normal(n).astype(np.float32)
    # bandpass-ish: moving average diff = cheap highpass, then smooth = lowpass
    noise = np.convolve(noise, np.ones(24, dtype=np.float32) / 24, mode="same")
    sweep = np.sin(2 * np.pi * np.linspace(300, 90, n) * np.linspace(0, dur, n)).astype(np.float32)
    sig = (0.55 * noise + 0.25 * sweep) * env(n, 0.16, 0.2) * 0.32
    add(sig, b["start"] - 0.30)

# coin clinks into the well (S2 window)
for at, f0 in [(6.4, 2093), (7.3, 1568), (8.15, 2349), (9.0, 1760), (9.9, 2093)]:
    n = int(0.30 * SR)
    t = np.arange(n) / SR
    ding = (0.6 * np.sin(2 * np.pi * f0 * t) + 0.4 * np.sin(2 * np.pi * f0 * 2.01 * t)) * np.exp(-t * 18)
    ding = (ding * 0.16).astype(np.float32)
    add(ding, at)

# scanner chimes when check pills ignite (S3)
for at, f in [(16.06, 880), (17.46, 1108.7), (18.76, 1318.5)]:
    n = int(0.34 * SR)
    t = np.arange(n) / SR
    two = np.sin(2 * np.pi * f * t) * env(n, 0.01, 0.18) + np.sin(2 * np.pi * f * 1.5 * t) * env(n, 0.09, 0.12) * 0.5
    add((two * 0.14).astype(np.float32), at)

# heavy stamp thud (S4 slam at beat4.start + 0.9)
slam_at = beats[3]["start"] + 0.90
n = int(0.5 * SR)
t = np.arange(n) / SR
thump = np.sin(2 * np.pi * 68 * t * np.exp(-t * 2.2)) * np.exp(-t * 11)
crack = rng.standard_normal(n).astype(np.float32) * np.exp(-t * 38) * 0.5
add(((thump * 0.9 + crack * 0.35) * 0.55).astype(np.float32), slam_at)
# paper rustle right after
n = int(0.25 * SR)
rustle = rng.standard_normal(n).astype(np.float32)
rustle = np.convolve(rustle, np.ones(10, dtype=np.float32) / 10, mode="same") * env(n, 0.02, 0.15)
add((rustle * 0.10).astype(np.float32), slam_at + 0.12)

# soft sparkle at payoff card pop (S6)
card_at = beats[5]["start"] + 1.40
for k, f in enumerate([1046.5, 1318.5, 1568, 2093]):
    n = int(0.4 * SR)
    t = np.arange(n) / SR
    add((np.sin(2 * np.pi * f * t) * np.exp(-t * 9) * 0.05).astype(np.float32), card_at + 0.07 * k)

sfx = np.tanh(sfx * 1.4) * 0.85
np.save(os.path.join(TMP, "sfx_bus.npy"), sfx)

# ---------------- 3) write buses to wav ----------------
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

# ---------------- 4) final mix + loudnorm + mux ----------------
pad_src = (
    "aevalsrc="
    "'0.050*sin(2*PI*110.0*t)+0.038*sin(2*PI*164.8*t)+0.030*sin(2*PI*220.0*t)"
    "+0.018*sin(2*PI*277.2*t)':s=44100:d=42.1,"
    "tremolo=f=0.23:d=0.35,lowpass=f=900,volume=-9dB,apad"
)
mix_wav = os.path.join(TMP, "mix_raw.wav")
run([
    FF, "-y", "-loglevel", "error",
    "-i", vo_wav, "-i", sfx_wav,
    "-f", "lavfi", "-i", pad_src,
    "-filter_complex",
    "[2:a]atrim=0:42.1,asetpts=PTS-STARTPTS[pad];"
    "[0:a]volume=1.0[vo];[1:a]volume=0.85[sfx];"
    "[vo][sfx][pad]amix=inputs=3:duration=first:normalize=0[m1];"
    "[m1]loudnorm=I=-15:TP=-1.5:LRA=9:linear=true,alimiter=limit=0.94,atrim=0:42.1[out]",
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
sz = os.path.getsize(OUT_MP4)
print(f"OK -> {OUT_MP4} ({sz/1e6:.1f} MB)")
