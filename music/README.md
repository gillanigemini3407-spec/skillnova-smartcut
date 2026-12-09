# Built-in music beds + SFX

Every bed here is **synthesized by `generate_music.py`** (layered
pads, soft arpeggios, gentle pulse — Python + numpy). No samples,
no downloads, **zero copyright risk**: the beds are original
generated audio owned by this tool. Regenerate any time with:

    python3 music/generate_music.py   # writes WAV, encode to .ogg

Beds are 48 kHz stereo, ~64 s, loopable, voiced to sit under a
narration voice. The tool sidechain-ducks the bed under the voice
so the voice always stays prominent.

| File | Category / mood |
|---|---|
| cinematic-story.ogg | Film story arc (Dm–Bb–F–C), slow and wide |
| documentary.ogg | Neutral, trustworthy, light pulse |
| calm.ogg | Barely-there calm, sparse top notes |
| tense.ogg | Thriller pedal + low heartbeat pulse |
| happy-energetic.ogg | Bright, moving presenter bed |
| sad-emotional.ogg | Slow sparse piano over warm pad |

Transition SFX live in `../sfx/` (also synthesized, same script):
`whoosh.wav` (beat transitions), `rise.wav` (into high moments),
`chime.wav` (highlight accent, library only).

Windows package: bundle `music/` and `sfx/` beside the app.
