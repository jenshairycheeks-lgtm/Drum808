#!/usr/bin/env python3
"""Synthesize an original 1960s-style acoustic drum kit ("Vintage") as 44.1 kHz 16-bit mono WAVs.

Every sound is built from scratch: tuned membranes with pitch sag, beater/stick transients,
snare-wire rattle, inharmonic cymbal partials, a small wooden room and gentle tape warmth.
"""
import os, sys
import numpy as np
from scipy.signal import butter, sosfilt, lfilter
from scipy.io import wavfile

SR = 44100
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(1963)

def t(sec): return np.arange(int(SR * sec)) / SR
def env(sec, decay, attack=0.0005):
    x = t(sec); e = np.exp(-x / decay)
    a = max(1, int(SR * attack)); e[:a] *= np.linspace(0, 1, a)
    return e
def bp(x, lo, hi, o=2): return sosfilt(butter(o, [lo, hi], "bandpass", fs=SR, output="sos"), x)
def hp(x, f, o=2): return sosfilt(butter(o, f, "highpass", fs=SR, output="sos"), x)
def lp(x, f, o=2): return sosfilt(butter(o, f, "lowpass", fs=SR, output="sos"), x)
def noise(sec): return rng.standard_normal(int(SR * sec))
def sweep(f0, f1, tau, sec, phase=0.0):
    x = t(sec); f = f1 + (f0 - f1) * np.exp(-x / tau)
    return np.sin(2 * np.pi * np.cumsum(f) / SR + phase)

def membrane(f, sec, decay, sag=0.06, modes=((1.0, 1.0), (1.59, 0.45), (2.14, 0.25), (2.30, 0.18), (2.65, 0.1))):
    """A drum head: circular-membrane overtones, each decaying faster, with a little pitch sag."""
    out = np.zeros(int(SR * sec))
    for k, (ratio, amp) in enumerate(modes):
        out += amp * sweep(f * ratio * (1 + sag), f * ratio, 0.035, sec, phase=k) * env(sec, decay / (1 + k * 0.9))
    return out

def room(x, mix=0.16, size=1.0):
    """A small wooden room: Schroeder reverb (4 combs + 2 allpasses)."""
    wet = np.zeros(len(x) + int(SR * 0.6))
    xx = np.concatenate([x, np.zeros(int(SR * 0.6))])
    for d_ms, g in ((29.7, 0.72), (37.1, 0.70), (41.1, 0.68), (43.7, 0.66)):
        d = int(SR * d_ms / 1000 * size)
        a = np.zeros(d + 1); a[0] = 1; a[d] = -g
        wet += lfilter([1], a, xx)
    for d_ms, g in ((5.0, 0.7), (1.7, 0.7)):
        d = int(SR * d_ms / 1000)
        b = np.zeros(d + 1); b[0] = -g; b[d] = 1
        a = np.zeros(d + 1); a[0] = 1; a[d] = -g
        wet = lfilter(b, a, wet)
    wet = lp(hp(wet, 250), 5500)
    return xx + mix * wet / (np.max(np.abs(wet)) + 1e-9) * np.max(np.abs(x))

def tape(x, drive=1.4, top=11000):
    """Gentle saturation, a soft top end and a whisper of hiss."""
    y = np.tanh(x * drive) / np.tanh(drive)
    y = lp(y, top, 1)
    return y + 0.0012 * lp(noise(len(y) / SR), 8000) * np.max(np.abs(y))

def save(name, x, gain_db=-1.0, tail=0.6):
    # trim the reverb tail once it's quiet
    a = np.abs(x); thr = np.max(a) * 10 ** (-60 / 20)
    idx = np.nonzero(a > thr)[0]
    end = min(len(x), (idx[-1] if len(idx) else len(x)) + int(SR * 0.02))
    x = x[:end].copy()
    fade = min(len(x), int(SR * 0.01)); x[-fade:] *= np.linspace(1, 0, fade)
    x = x / (np.max(np.abs(x)) + 1e-9) * 10 ** (gain_db / 20)
    wavfile.write(os.path.join(OUT, name), SR, (x * 32767).astype(np.int16))

# ---- Kick: 22" bass drum, felt beater, front head on
d = 0.9
k = membrane(58, d, 0.22, sag=0.18, modes=((1.0, 1.0), (1.59, 0.25), (2.14, 0.1)))
k += 0.35 * lp(noise(d), 1800) * env(d, 0.006)                 # felt beater thump
k += 0.08 * bp(noise(d), 1500, 4000) * env(d, 0.0025)          # a little click
save("36_kick.wav", tape(room(k, 0.10, 0.8), 1.8))

# ---- Snare: 14" wooden snare, loose-ish wires
d = 0.6
body = membrane(196, d, 0.07, sag=0.08)
wires = bp(noise(d), 1800, 9000) * (0.55 * env(d, 0.16, 0.002) + 0.45 * env(d, 0.05))
stick = bp(noise(d), 2500, 6000) * env(d, 0.003)
save("38_snare.wav", tape(room(body * 0.9 + wires * 0.85 + stick * 0.5, 0.20), 1.6))

# ---- Rim click (cross-stick): woody knock
d = 0.25
rim = (np.sin(2 * np.pi * 520 * t(d)) * 0.7 + np.sin(2 * np.pi * 1330 * t(d)) * 0.5) * env(d, 0.018)
rim += 0.4 * bp(noise(d), 2000, 7000) * env(d, 0.004)
save("37_rim.wav", tape(room(rim, 0.22)), -3)

# ---- Hand claps: a few people, slightly loose, in the room
d = 0.5
cl = np.zeros(int(SR * d))
for off, amp in ((0.0, 0.8), (0.009, 1.0), (0.017, 0.7), (0.026, 0.9)):
    s = int(SR * off)
    burst = bp(noise(d), 900, 3200) * env(d, 0.012, 0.001)
    cl[s:] += amp * burst[:len(cl) - s]
save("39_clap.wav", tape(room(cl, 0.30)), -2)

# ---- Hi-hats and cymbals: inharmonic bronze partials + filtered noise
def bronze(sec, base, n=14, seed=0):
    r = np.random.default_rng(seed)
    out = np.zeros(int(SR * sec))
    for i in range(n):
        f = base * (1 + i * 0.73) * r.uniform(0.96, 1.04)
        out += np.sin(2 * np.pi * f * t(sec) + r.uniform(0, 6.28)) * r.uniform(0.4, 1.0)
    return out / n

def hat(sec, decay, seed):
    m = bronze(sec, 3150, 16, seed) * 0.6 + bp(noise(sec), 6000, 15000) * 0.8
    return hp(m, 5000) * env(sec, decay, 0.0008)

save("42_closed_hat.wav", tape(room(hat(0.2, 0.035, 1), 0.08), 1.2, 12500), -5)
save("44_pedal_hat.wav", tape(room(hat(0.25, 0.05, 2) * 0.8 + 0.3 * lp(noise(0.25), 900) * env(0.25, 0.01), 0.08), 1.2, 11000), -7)
save("46_open_hat.wav", tape(room(hat(1.2, 0.33, 3), 0.10), 1.2, 12500), -5)

# Ride: a 20" ride with a ping and a long wash (on 49, where a crash would be)
d = 3.0
ping = bronze(d, 610, 10, 7) * env(d, 0.25)
wash = hp(bp(noise(d), 3000, 12000), 3000) * env(d, 0.9, 0.003)
bell = (np.sin(2 * np.pi * 2350 * t(d)) + 0.6 * np.sin(2 * np.pi * 3420 * t(d))) * env(d, 0.4)
save("49_cymbal.wav", tape(room(ping * 0.5 + wash * 0.45 + bell * 0.12, 0.08), 1.1, 12000), -4)

# ---- Toms: 16" floor, 13" and 12" rack, single-headed 60s sound
for note, f, name, dec in ((41, 82, "low_tom", 0.32), (45, 118, "mid_tom", 0.26), (48, 152, "high_tom", 0.22)):
    d = 1.0
    tm = membrane(f, d, dec, sag=0.12)
    tm += 0.18 * bp(noise(d), 1500, 5000) * env(d, 0.004)       # stick
    save("%d_%s.wav" % (note, name), tape(room(tm, 0.16), 1.5), -2)

# ---- Cowbell: a real bell, slightly dented
d = 0.7
cb = (np.sin(2 * np.pi * 562 * t(d)) + 0.8 * np.sin(2 * np.pi * 845 * t(d)) + 0.3 * np.sin(2 * np.pi * 1690 * t(d)))
cb = bp(cb, 450, 3000) * (0.6 * env(d, 0.02) + 0.4 * env(d, 0.17))
cb += 0.2 * bp(noise(d), 2000, 6000) * env(d, 0.004)
save("56_cowbell.wav", tape(room(cb, 0.14), 1.6), -4)

# ---- Claves: two hardwood sticks
d = 0.2
cv = np.sin(2 * np.pi * 2480 * t(d)) * env(d, 0.03) + 0.3 * np.sin(2 * np.pi * 5100 * t(d)) * env(d, 0.012)
save("75_claves.wav", tape(room(cv, 0.18)), -4)

# ---- Maracas: seeds in a gourd, a quick shake
d = 0.18
mr = hp(bp(noise(d), 4000, 11000), 4000) * env(d, 0.025, 0.012)
save("70_maracas.wav", tape(room(mr, 0.12)), -7)

print("done:", sorted(os.listdir(OUT)))
