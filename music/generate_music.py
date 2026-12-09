#!/usr/bin/env python3
"""Generate SkillNova SmartCut's built-in music beds + SFX.

Every bed is synthesized here (layered pads, soft arpeggios, gentle
pulse) — no samples, no downloads, zero copyright risk. Beds are
48 kHz stereo WAV, ~64 s, loopable (tail crossfaded into the head),
and voiced to sit UNDER a narration voice: no lead melody fighting
the speaker, energy kept low and wide.

Run:  python3 music/generate_music.py
Writes music/<category>.wav and sfx/<name>.wav beside this file.
"""
import math
import wave
from pathlib import Path

import numpy as np

SR = 48000
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def pad(freq, dur, amp=1.0, detune=0.0):
    """Warm pad voice: fundamental + soft harmonics, slow swell."""
    t = np.arange(int(dur * SR)) / SR
    f = freq * 2 ** (detune / 1200)
    vib = 1 + 0.0015 * np.sin(2 * np.pi * 0.13 * t)
    ph = 2 * np.pi * f * np.cumsum(vib) / SR
    sig = (np.sin(ph) + 0.45 * np.sin(2 * ph) + 0.18 * np.sin(3 * ph)
           + 0.07 * np.sin(4 * ph))
    # Slow attack/release so chord changes breathe instead of clicking.
    env = np.minimum(1, t / 1.2) * np.minimum(1, (dur - t) / 1.2)
    env = np.clip(env, 0, 1) ** 1.5
    return amp * sig * env


def pluck(freq, dur, amp=1.0, bright=0.35):
    """Soft piano-ish pluck: harmonic stack, exponential decay."""
    t = np.arange(int(dur * SR)) / SR
    sig = (np.sin(2 * np.pi * freq * t)
           + bright * np.sin(2 * np.pi * 2 * freq * t)
           + bright * 0.4 * np.sin(2 * np.pi * 3 * freq * t))
    env = np.exp(-t * 2.2) * np.minimum(1, t / 0.008)
    return amp * sig * env


def bass(freq, dur, amp=1.0):
    t = np.arange(int(dur * SR)) / SR
    sig = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * 2 * freq * t)
    env = np.minimum(1, t / 0.05) * np.minimum(1, (dur - t) / 0.3)
    return amp * sig * np.clip(env, 0, 1)


def add(buf, sig, at, pan=0.0):
    """Add mono sig into stereo buf at time `at`, pan -1..1."""
    i = int(at * SR)
    n = min(len(sig), len(buf) - i)
    if n <= 0:
        return
    lg = math.cos((pan + 1) * math.pi / 4)
    rg = math.sin((pan + 1) * math.pi / 4)
    buf[i:i + n, 0] += sig[:n] * lg
    buf[i:i + n, 1] += sig[:n] * rg


def make_bed(chords, chord_dur, cycles=4, arp_pattern=(0, 1, 2, 3),
             arp_every=1.0, arp_amp=0.16, pad_amp=0.20, bass_amp=0.30,
             pulse_every=None, pulse_amp=0.10, arp_octave=12,
             seed=7):
    """chords: list of (root_midi, [chord tone midis])."""
    rng = np.random.default_rng(seed)
    total = chord_dur * len(chords) * cycles
    buf = np.zeros((int((total + 2) * SR), 2))
    t = 0.0
    for _ in range(cycles):
        for root, tones in chords:
            for tone in tones:
                for det, pan in ((-4, -0.35), (4, 0.35)):
                    add(buf, pad(midi_hz(tone), chord_dur + 1.0,
                                 pad_amp / len(tones), det), t, pan)
            add(buf, bass(midi_hz(root - 12), chord_dur, bass_amp), t, 0)
            # Sparse arpeggio over the chord tones, alternating pan.
            steps = int(chord_dur / arp_every)
            for s in range(steps):
                if rng.random() < 0.18:  # leave breathing gaps
                    continue
                tone = tones[arp_pattern[s % len(arp_pattern)] % len(tones)]
                pan = -0.45 if s % 2 == 0 else 0.45
                add(buf, pluck(midi_hz(tone + arp_octave), 2.2,
                               arp_amp * (0.85 + 0.3 * rng.random())),
                    t + s * arp_every, pan)
            if pulse_every:
                p = 0.0
                while p < chord_dur:
                    add(buf, bass(midi_hz(root), 0.35, pulse_amp), t + p, 0)
                    p += pulse_every
            t += chord_dur
    # Loop crossfade: fold the 2 s tail into the head.
    n = int(total * SR)
    xf = int(2 * SR)
    fade = np.linspace(0, 1, xf)[:, None]
    buf[:xf] = buf[:xf] * fade + buf[n:n + xf] * (1 - fade)
    return buf[:n]


def write_wav(path, buf, peak_db=-13.0):
    peak = np.max(np.abs(buf)) or 1.0
    buf = buf / peak * 10 ** (peak_db / 20)
    pcm = np.clip(buf * 32767, -32768, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    rms = float(np.sqrt(np.mean(buf ** 2)))
    print(f"{path.name}: {len(buf)/SR:.0f}s peak {peak_db} dBFS "
          f"rms {20*math.log10(rms):.1f} dBFS")


# Chord voicings (midi). Roots are the bass note before the -12 drop.
BEDS = {
    # Dm - Bb - F - C : film-story arc, slow and wide.
    "cinematic-story": dict(
        chords=[(50, [62, 65, 69, 72]), (46, [62, 65, 70, 74]),
                (53, [65, 69, 72, 76]), (48, [64, 67, 72, 76])],
        chord_dur=4.0, arp_every=1.0, arp_amp=0.15, pad_amp=0.24,
        bass_amp=0.34, seed=11),
    # Cmaj7 - Am7 - Fmaj7 - G6 : neutral, trustworthy, light pulse.
    "documentary": dict(
        chords=[(48, [60, 64, 67, 71]), (45, [60, 64, 69, 72]),
                (53, [60, 65, 69, 72]), (43, [59, 62, 67, 71])],
        chord_dur=4.0, arp_every=0.5, arp_amp=0.09, pad_amp=0.18,
        bass_amp=0.26, pulse_every=1.0, pulse_amp=0.07, seed=22),
    # Fmaj7 - Cmaj7 : barely-there calm, very sparse top notes.
    "calm": dict(
        chords=[(53, [65, 69, 72, 76]), (48, [64, 67, 71, 74])],
        chord_dur=8.0, arp_every=2.0, arp_amp=0.10, pad_amp=0.20,
        bass_amp=0.22, seed=33),
    # Dm pedal with Eb tension tone, low heartbeat pulse.
    "tense": dict(
        chords=[(50, [62, 65, 69, 75]), (50, [62, 65, 68, 74]),
                (46, [62, 65, 70, 75]), (45, [61, 64, 69, 73])],
        chord_dur=4.0, arp_every=2.0, arp_amp=0.07, pad_amp=0.20,
        bass_amp=0.38, pulse_every=0.857, pulse_amp=0.16,
        arp_octave=12, seed=44),
    # C - G - Am - F, brighter and moving (presenter / happy).
    "happy-energetic": dict(
        chords=[(48, [60, 64, 67, 72]), (43, [59, 62, 67, 71]),
                (45, [60, 64, 69, 72]), (53, [60, 65, 69, 72])],
        chord_dur=2.14, arp_every=0.268, arp_amp=0.11, pad_amp=0.13,
        bass_amp=0.26, pulse_every=0.536, pulse_amp=0.10, seed=55),
    # Am - F - C - G slow, sparse piano over warm pad (emotional).
    "sad-emotional": dict(
        chords=[(45, [57, 60, 64, 69]), (41, [57, 60, 65, 69]),
                (48, [60, 64, 67, 72]), (43, [59, 62, 67, 71])],
        chord_dur=4.0, arp_every=1.0, arp_amp=0.17, pad_amp=0.20,
        bass_amp=0.26, seed=66),
}


def whoosh(dur=0.9):
    """Soft transition whoosh: band-swept noise, gentle envelope."""
    rng = np.random.default_rng(3)
    n = int(dur * SR)
    noise = rng.standard_normal(n + SR)
    # One-pole lowpass with a rising cutoff (cheap sweep).
    out = np.zeros(n)
    state = 0.0
    for i in range(n):
        a = 0.02 + 0.30 * (i / n) ** 2
        state += a * (noise[i] - state)
        out[i] = state
    t = np.arange(n) / SR
    env = np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 1.5
    sig = out * env
    return np.column_stack([sig * 0.9, np.roll(sig, 240) * 0.9])


def rise(dur=1.4):
    """Soft riser into a beat: sine gliding up + breath of noise."""
    rng = np.random.default_rng(4)
    n = int(dur * SR)
    t = np.arange(n) / SR
    freq = 220 * 2 ** (t / dur)  # one octave rise
    ph = 2 * np.pi * np.cumsum(freq) / SR
    sig = np.sin(ph) * 0.6 + 0.3 * np.sin(2 * ph)
    noise = np.convolve(rng.standard_normal(n), np.ones(400) / 400,
                        mode="same")
    env = (t / dur) ** 1.6 * np.minimum(1, (dur - t) / 0.08)
    sig = (sig + noise * 1.2) * env
    return np.column_stack([sig, sig])


def chime(dur=1.6):
    """Gentle two-note chime for a highlight moment."""
    buf = np.zeros((int(dur * SR), 2))
    add(buf, pluck(midi_hz(88), dur, 0.5, bright=0.15), 0.0, -0.2)
    add(buf, pluck(midi_hz(91), dur, 0.4, bright=0.15), 0.18, 0.2)
    return buf


if __name__ == "__main__":
    for name, kw in BEDS.items():
        write_wav(HERE / f"{name}.wav", make_bed(**kw))
    write_wav(ROOT / "sfx" / "whoosh.wav", whoosh(), peak_db=-16.0)
    write_wav(ROOT / "sfx" / "rise.wav", rise(), peak_db=-16.0)
    write_wav(ROOT / "sfx" / "chime.wav", chime(), peak_db=-16.0)
    print("done")
