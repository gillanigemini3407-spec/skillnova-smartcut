# SkillNova SmartCut v1.2

Long video in. Shorter edited video out — the whole story kept in
sequence, dead parts cut, value layers added. Any input length
works (30 seconds to 2 hours; longer videos simply take longer),
and the output can be landscape 16:9, vertical 9:16 for
Shorts/Reels/TikTok, square 1:1, or the source size. Reframing
uses blur-fill, never stretching. Output is always H.264
yuv420p, so it plays on phones.

## How it works

1. **Rights check first.** You pick the rights basis (own footage,
   permission, licence, public domain, commentary/review). It is
   written into a rights log. Editing never removes copyright.
2. **Transcript first.** The tool reads the transcript first (your
   SRT, or the bundled local Whisper model). If the video has no
   speech, it extracts visual frames and uses scene/motion data to
   decide the cuts. Use **Preview plan first** to see cuts and
   high moments before exporting.
3. **Story-safe cutting.** The whole story is compressed, never
   cherry-picked: every story block contributes, no scene is cut
   out from the middle, long scenes get element cuts inside them,
   and output is never squeezed below 40% of the original length —
   in auto mode too (beats grow instead of the story shrinking).
   Fully silent scenes keep one short beat, never seconds of
   dead silence, and sources with no audio track still render.
   Long pauses are tightened; a long repeated activity keeps its
   start, one middle beat and its result.
4. **Voiceover, music, captions.** Mute the original voice and
   put your own story voiceover on top — your recording, a human
   category voice (below), or a cloned voice from your own /
   permissioned clean 10–30s sample when a local clone backend is
   installed. Commentary can cover the full video or only
   high-moment parts, in English, Urdu, Hindi, Spanish, German,
   Dutch or French. Captions and commentary each have their own
   ON/OFF button.
   **Locked caption style:** small, one line, at most 4 words at
   a time, at the bottom of the frame (never over faces), white
   words with the spoken word in yellow on a black box, synced to
   the voice. These captions are burned in every normal build
   that has a voiceover (UI, CLI and bulk), including the
   highlight reel.
5. **Value layers.** Reframing keyframes, crossfade transitions,
   commentary cards, loudness polish (−14 LUFS), optional picture
   overlay / PiP, and reaction clips from the bundled Reactions
   library (funny/surprise/horror/animal/human). Save your
   settings as named templates and reload them on any video.
   Bulk queue processes many videos with per-video templates.
6. **Outputs.** Edited MP4, edit decision list (JSON + CSV),
   commentary script, captions SRT, rights log, plan and QC
   report. Optional highlight reel, carrying the same voice
   (re-timed to its beats), locked captions, music/ducking,
   PiP and rotating reaction clips with their audio mixed low.

## Human category voices + built-in music/SFX

Pick a **content category** — cinematic-story, documentary, calm,
tense, happy-energetic, sad-emotional — and the tool uses a human
Piper neural voice matched to that category (6 voices in
`voices/`), a built-in background music bed in the same mood
(synthesized in-tool, zero copyright risk, in `music/`), ducked
under the voice so speech stays clear, plus soft whoosh transitions, a rise into
high moments and a soft chime on them (`sfx/`). Music and SFX
play under any voiceover, generated or your own recording. Your own music file still wins over the
built-in bed. CLI: `--category`, `--voice-category`,
`--music-category`, `--sfx/--no-sfx`. See `voices/README.md` and
`music/README.md`.

## Use

- Windows: unzip the portable package, double-click
  `SkillNova-SmartCut.exe`, paste the video path (right-click
  file → Copy as path), press Build. Nothing to install.
- Command line: `python smartcut.py long.mp4 --target-seconds 120`

Outputs land in the `SmartCut-Output` folder beside the tool.

## Honest limits

- Effects, captions and commentary reduce reused-content risk.
  They do not end copyright and do not stop a claim. Safe use =
  your own footage, permission, a licence, or public-domain
  material.
- Voice cloning needs a separate local backend; it does not run
  inside the portable package. The built-in category voices and
  your own recorded voice work in-package. Cloning aims close to
  the sample; exact-copy quality depends on sample and language.
- The first launch on your own Windows PC is your test — the
  package is built and smoke-tested on a Windows CI machine, not
  on your hardware.

Powered by Hussain Gillani
