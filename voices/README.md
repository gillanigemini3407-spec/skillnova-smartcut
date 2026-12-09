# Built-in category voices (Piper)

Neural Piper voice models from https://huggingface.co/rhasspy/piper-voices
(downloaded 8 Dec 2026), one per content category so the voice
fits the content instead of one generic robotic voice for
everything. Gender labels are **Praat-verified** (parselmouth,
pitch floor 50 Hz / ceiling 500 Hz, median of voiced frames;
male 85–180 Hz, female 165–255 Hz) — never taken from the model
name.

| Category | Model | Voice | Median F0 (Praat) |
|---|---|---|---|
| cinematic-story | en_US-amy-medium | warm female storyteller | 200.2 Hz |
| documentary | en_GB-alan-medium | deep male narrator | 86.4 Hz |
| calm | en_GB-jenny_dioco-medium | soft female narrator | 197.2 Hz |
| tense | en_US-bryce-medium | serious male | 125.7 Hz |
| happy-energetic | en_US-ryan-high | lively male presenter | 162.9 Hz |
| sad-emotional | en_US-lessac-medium | soft female | 197.6 Hz |

Per-voice pace/expressiveness (length scale, noise scales,
sentence silence) is tuned in `smartcut.py` CONTENT_CATEGORIES.

Windows package: bundle `voices/`, `music/`, `sfx/` beside the
app **and** a Piper runtime (`piper/piper.exe` + its DLLs, from
the piper-tts release) — the tool looks for `piper/` first, then
`tts-venv/`, then PATH. Voices + music add ~430 MB to the package
(mostly the six .onnx models); that is the price of human voices
offline with no account and no per-use cost.
