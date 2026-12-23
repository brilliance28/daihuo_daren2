"""Deterministic original audio assets (no samples or external dependencies)."""
import math
import random
import wave
from array import array
from pathlib import Path
from sys import byteorder

RATE = 48_000
TAU = math.tau
ROOT = Path(__file__).resolve().parent
STYLES = {"upbeat": (128, 0), "premium": (100, -5), "conversion": (144, 2)}
SFX_LENGTHS = {"whoosh": .19, "pop": .13, "ding": .27, "highlight": .32}


def _write(path, samples, peak_db):
    peak = max(max(abs(l), abs(r)) for l, r in samples)
    gain = 32767 * 10 ** (peak_db / 20) / peak
    pcm = array("h", (round(gain * v) for frame in samples for v in frame))
    if byteorder != "little":
        pcm.byteswap()
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(pcm.tobytes())


def _bgm(style):
    bpm, transpose = STYLES[style]
    beat = round(RATE * 60 / bpm)
    rnd = random.Random(610 + bpm)
    chords = ((48, 60, 64, 67), (45, 57, 60, 64), (41, 57, 60, 65), (43, 55, 59, 62))
    hz = lambda m: 440 * 2 ** ((m + transpose - 69) / 12)
    tones = [tuple(map(hz, chord)) for chord in chords]
    prev_noise = 0.0
    for i in range(beat * 16):
        b, frame = divmod(i, beat)
        t = frame / RATE
        eighth, sub = divmod(frame, beat // 2)
        u = sub / RATE
        root, *triad = tones[b // 4]
        noise = rnd.uniform(-1, 1)
        bright = noise - prev_noise
        prev_noise = noise
        kick = .62 * min(1, t * 750) * math.exp(-t * 18) * math.sin(TAU * (47 * t + 3.2 * (1 - math.exp(-t * 34))))
        snare = (.22 * bright + .13 * math.sin(TAU * 174 * t)) * min(1, t * 800) * math.exp(-t * 26) if b % 2 else 0
        hat = .14 * bright * min(1, u * 800) * math.exp(-u * 69)
        bass = .25 * min(1, t * 180) * math.exp(-t * 5) * (math.sin(TAU * root * t) + .23 * math.sin(TAU * root * 2 * t))
        melody = .12 * min(1, u * 145) * math.exp(-u * 10) * math.sin(TAU * triad[(b + eighth) % 3] * 2 * u)
        chord = sum(math.sin(TAU * f * t) + .12 * math.sin(TAU * f * 2 * t) for f in triad)
        chord *= .069 * min(1, t * 120, max(0, (beat - frame) / 450)) * math.exp(-t * 3.3)
        mono = kick + snare + bass
        edge = min(1, i / 240, (beat * 16 - i - 1) / 480)
        yield (edge * (mono + hat + chord + .84 * melody), edge * (mono + .67 * hat + .81 * chord + melody))


def _sfx(kind):
    duration = SFX_LENGTHS[kind]
    rng = random.Random(93)
    low = 0.0
    for i in range(round(duration * RATE)):
        t = i / RATE
        p = t / duration
        noise = rng.uniform(-1, 1)
        low += (.02 + .37 * p) * (noise - low)
        if kind == "whoosh":
            sound = low * math.sin(math.pi * p) ** 1.4 + .09 * math.sin(TAU * (170 * t + 3200 * t * t)) * math.sin(math.pi * p)
        elif kind == "pop":
            sound = math.sin(TAU * (205 * t + 3.7 * (1 - math.exp(-t * 55)))) * math.exp(-35 * t) + .14 * noise * math.exp(-100 * t)
        elif kind == "ding":
            sound = (.75 * math.sin(TAU * 1047 * t) + .22 * math.sin(TAU * 2089 * t) + .1 * math.sin(TAU * 3136 * t)) * math.exp(-t * 13)
        else:
            sound = sum(math.sin(TAU * f * (t - d)) * math.exp(-(t - d) * 16) * min(1, (t - d) * 1300)
                        for f, d in ((659, 0), (880, .048), (1319, .096)) if t >= d)
        edge = min(1, i / 144, (duration - t) * 100)
        yield (sound * edge, sound * edge * .96)


if __name__ == "__main__":
    for item in STYLES:
        _write(ROOT / "bgm" / item / "original.wav", list(_bgm(item)), -3)
    for item in SFX_LENGTHS:
        _write(ROOT / "sfx" / item / "original.wav", list(_sfx(item)), -1)
