#!/usr/bin/env python3
"""Synthesize an original 808-style drum kit as 44.1 kHz 16-bit mono WAVs."""
import os, sys
import numpy as np
from scipy.signal import butter, sosfilt
from scipy.io import wavfile

SR = 44100
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(808)

def t(sec): return np.arange(int(SR * sec)) / SR
def env(sec, decay, attack=0.001):
    x = t(sec)
    e = np.exp(-x / decay)
    a = int(SR * attack)
    if a: e[:a] *= np.linspace(0, 1, a)
    return e
def bp(x, lo, hi, order=2): return sosfilt(butter(order, [lo, hi], "bandpass", fs=SR, output="sos"), x)
def hp(x, f, order=2): return sosfilt(butter(order, f, "highpass", fs=SR, output="sos"), x)
def lp(x, f, order=2): return sosfilt(butter(order, f, "lowpass", fs=SR, output="sos"), x)
def noise(sec): return rng.uniform(-1, 1, int(SR * sec))
def sq(f, sec): return np.sign(np.sin(2 * np.pi * f * t(sec)))
def sine_sweep(f0, f1, sweep, sec):
    x = t(sec)
    f = f1 + (f0 - f1) * np.exp(-x / sweep)
    return np.sin(2 * np.pi * np.cumsum(f) / SR)

def save(name, x, gain_db=-1.0):
    x = x - np.mean(x[: min(len(x), 64)]) * 0  # keep start at zero
    fade = min(len(x), int(SR * 0.005))
    x[-fade:] *= np.linspace(1, 0, fade)
    x = x / (np.max(np.abs(x)) + 1e-9) * (10 ** (gain_db / 20))
    wavfile.write(os.path.join(OUT, name), SR, (x * 32767).astype(np.int16))

METAL = [205.3, 304.4, 369.6, 522.7, 540.0, 800.0]   # the six 808 square oscillators
def metal(sec): return sum(sq(f, sec) for f in METAL) / 6

# Kick: deep sine with a quick pitch drop and long boom
d = 1.2
k = sine_sweep(160, 49, 0.03, d) * env(d, 0.35, 0.0005)
k += lp(noise(d), 3000) * env(d, 0.004) * 0.25        # click
save("36_kick.wav", np.tanh(k * 1.6))

# Snare: two tuned tones plus bright noise
d = 0.35
tone = (np.sin(2*np.pi*185*t(d)) * 0.6 + np.sin(2*np.pi*330*t(d)) * 0.4) * env(d, 0.06)
sn = hp(noise(d), 1800) * env(d, 0.09)
save("38_snare.wav", tone * 0.9 + sn * 0.8)

# Rimshot: two high tones, very short
d = 0.08
r = (np.sin(2*np.pi*1700*t(d)) + 0.6*np.sin(2*np.pi*455*t(d))) * env(d, 0.012)
save("37_rim.wav", hp(r, 300), -3)

# Clap: three quick noise bursts then a tail
d = 0.45
n = bp(noise(d), 800, 2200)
e = np.zeros(len(n)); x = t(d)
for off in (0.0, 0.011, 0.022):
    m = x >= off
    e[m] = np.maximum(e[m], np.exp(-(x[m] - off) / 0.006))
m = x >= 0.033
e[m] = np.maximum(e[m], 0.8 * np.exp(-(x[m] - 0.033) / 0.11))
save("39_clap.wav", n * e)

# Hats from the six-oscillator metal source
def hat(sec, decay):
    m = bp(metal(sec), 6500, 12000, 2)
    return hp(m, 7000) * env(sec, decay, 0.0003)
save("42_closed_hat.wav", hat(0.12, 0.022), -4)
save("44_pedal_hat.wav", hat(0.10, 0.015), -6)
save("46_open_hat.wav", hat(0.9, 0.22), -4)

# Cymbal: metal through two bands, long decay
d = 2.0
m = metal(d)
cy = bp(m, 3500, 6000) * env(d, 0.25) * 0.5 + hp(bp(m, 7000, 13000), 7000) * env(d, 0.55)
save("49_cymbal.wav", cy, -4)

# Toms: sine with slight pitch drop
for note, f, name in ((41, 92, "low_tom"), (45, 132, "mid_tom"), (48, 190, "high_tom")):
    d = 0.7
    tm = sine_sweep(f * 1.25, f, 0.04, d) * env(d, 0.18)
    tm += lp(noise(d), 4000) * env(d, 0.01) * 0.08
    save("%d_%s.wav" % (note, name), tm, -2)

# Cowbell: two squares, bandpassed, sharp then ringing
d = 0.6
cb = bp(sq(540, d) + sq(800, d), 500, 2600)
cb *= 0.65 * env(d, 0.015) + 0.35 * env(d, 0.2)
save("56_cowbell.wav", cb, -4)

# Claves: short high sine
d = 0.1
save("75_claves.wav", np.sin(2*np.pi*2500*t(d)) * env(d, 0.02), -4)

# Maracas: short highpassed noise
d = 0.08
save("70_maracas.wav", hp(noise(d), 5000) * env(d, 0.012, 0.004), -6)

print("done:", sorted(os.listdir(OUT)))
