#!/usr/bin/env python3
"""SkillNova SmartCut — long video to shorter edited video.

Input: one long video you own or have permission to edit.
Output: a shorter edited video + EDL + commentary script + captions
+ rights log + QC report.

Value layers (each one is original work added by the tool/user, so
the result is a new edit, not a plain re-upload):
  1. rights gate + rights log (basis recorded before editing)
  2. transcript-aware scoring when a transcript is supplied
  3. silence / pause tightening (cuts snapped to silence)
  4. activity compression: a long repeated activity keeps its
     start, one middle beat and its result (~2-3s), purpose intact
  5. reframing keyframes: slow push-in / crop-zoom per part
  6. transitions: crossfades on picture and sound
  7. analysis lower-thirds: what this part proves, in own words
  8. commentary layer: own commentary lines burned as cards and
     exported as a recordable script; optional voice file mixed in
  9. captions: burned from the transcript when supplied, plus SRT
 10. audio polish: cleanup + loudness normalised to -14 LUFS
 11. QC report: duration, loudness, black/silence scan

Rights note: editing, effects and commentary do NOT remove
copyright. They reduce reused-content risk; they are not permission.
Use only on videos you own or are licensed to use.
"""
import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

VERSION = "1.2"


def find_font(style="bold"):
    if style == "regular":
        candidates = [
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    else:
        candidates = [
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


CAPTION_PRESETS = {
    "strong": {"color": "white", "size": 30, "position": "bottom",
               "box": True, "font": "bold"},
    "yellow": {"color": "yellow", "size": 30, "position": "bottom",
               "box": False, "font": "bold"},
    "clean": {"color": "white", "size": 26, "position": "bottom",
              "box": False, "font": "regular"},
    "neon": {"color": "cyan", "size": 30, "position": "bottom",
             "box": True, "font": "bold"},
}

# USER-LOCKED narration caption style (approved 8 Dec 2026, locked
# 9 Dec 2026): ONE line, at most FOUR words, fontsize 23 at 720p
# (scaled proportionally to frame height), bottom of frame, white
# words + yellow spoken word on a black box. This is the default
# for every narration/voiceover caption the tool burns. The
# CAPTION_PRESETS above remain for transcript captions only; they
# must never override the locked narration style.
NARRATION_CAPTION_STYLE = {
    "locked": "2026-12-09",
    "lines": 1,
    "max_words": 4,
    "fontsize_at_720p": 23,
    "position": "bottom",
    "color": "white",
    "spoken_word_color": "yellow",
    "box": True,
    "font": "bold",
}


def resolve_caption_style(style):
    style = style or {}
    preset = CAPTION_PRESETS.get(style.get("preset", "strong"),
                                 CAPTION_PRESETS["strong"])
    resolved = dict(preset)
    for key in ("color", "size", "position", "box", "font"):
        if style.get(key) is not None:
            resolved[key] = style[key]
    resolved["preset"] = style.get("preset", "strong")
    return resolved


def ff_escape_path(p):
    # Quoted, colon-escaped path: Windows drive paths (C:/...) break
    # drawtext option parsing when left unquoted.
    return "'" + str(p).replace("\\", "/").replace(":", "\\:") + "'"


def run(cmd, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        err_lines = [ln for ln in r.stderr.splitlines()
                     if any(k in ln for k in ("Error", "error", "Invalid",
                                              "Parsed", "failed", "Unable"))]
        detail = "\n".join(err_lines[-12:])
        raise RuntimeError(
            f"command failed: {' '.join(map(str, cmd))}\n{detail}\n--- tail ---\n{r.stderr[-1500:]}")
    return r


def probe(path):
    r = run(["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(path)])
    return json.loads(r.stdout)


def detect_silence(path, noise_db, min_dur):
    r = run(["ffmpeg", "-i", str(path), "-af",
             f"silencedetect=noise={noise_db}dB:d={min_dur}",
             "-f", "null", "-"], check=False)
    intervals, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"silence_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and start is not None:
            intervals.append((start, float(m.group(1))))
            start = None
    return intervals


def detect_scenes(path, threshold):
    r = run(["ffmpeg", "-i", str(path), "-vf",
             f"select='gt(scene,{threshold})',showinfo",
             "-f", "null", "-"], check=False)
    return sorted({float(m.group(1)) for m in re.finditer(r"pts_time:([\d.]+)", r.stderr)})


def detect_freeze(path, min_dur):
    r = run(["ffmpeg", "-i", str(path), "-vf",
             f"freezedetect=n=-60dB:d={min_dur}", "-f", "null", "-"],
            check=False)
    intervals, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"freeze_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(r"freeze_end:\s*([\d.]+)", line)
        if m and start is not None:
            intervals.append((start, float(m.group(1))))
            start = None
    return intervals


def detect_black(path, min_dur=0.5):
    """Black spans [(start, end)] — a black opening or black
    credits must never be kept as picture."""
    r = run(["ffmpeg", "-i", str(path), "-vf",
             f"blackdetect=d={min_dur}:pix_th=0.10",
             "-f", "null", "-"], check=False)
    intervals, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"black_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(r"black_end:\s*([\d.]+)", line)
        if m and start is not None:
            intervals.append((start, float(m.group(1))))
            start = None
    return intervals


def parse_transcript(path):
    """Return cues [{start,end,text}] from an SRT file, else []."""
    if not path or not Path(path).is_file():
        return []
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    cues = []
    blocks = re.split(r"\n\s*\n", text)
    ts = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
    for b in blocks:
        m = ts.search(b)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        lines = [ln.strip() for ln in b.splitlines()
                 if ln.strip() and not ln.strip().isdigit() and "-->" not in ln]
        if lines:
            cues.append({"start": start, "end": end, "text": " ".join(lines)})
    return cues


def overlap(a, b, intervals):
    return sum(max(0.0, min(b, e) - max(a, s)) for s, e in intervals)


def words_in(a, b, cues):
    n = 0
    for c in cues:
        if c["end"] > a and c["start"] < b:
            n += len(c["text"].split())
    return n


def snap(t, silences, window=0.6):
    best, best_dist = t, window
    for s, e in silences:
        mid = (s + e) / 2
        if abs(mid - t) < best_dist:
            best, best_dist = mid, abs(mid - t)
    return best


def build_segments(duration, scenes, silences, freezes, cues, agg,
                   blacks=None, ratio=None):
    # STRUCTURE (the tool's role): a shortener must compress the
    # WHOLE story, not cherry-pick it. Every scene contributes at
    # least one beat, every long stretch is compressed the same
    # way (start / middle / result), and the target length is met
    # by compressing scenes tighter — never by deleting a whole
    # scene. Deleting scenes is what made the Sintel cut jump
    # from a fight to its aftermath, and keeping some speech
    # stretches whole (16s) while others got 2.4s beats is what
    # made the rhythm uneven.
    # LENGTH FLOOR (user-ordered 2026-12-08): never squeeze a video
    # to a fraction of itself — 14 min to 1.5 min kills the story.
    # ratio = target / duration. At ratio >= 0.4 (gentle mode) each
    # long stretch keeps ~ratio of itself: beats grow from 2.4s to
    # up to 10s (15% of the stretch each for start/middle/result),
    # so long scenes get element cuts inside, never deletion.
    blacks = blacks or []
    gentle = bool(ratio and ratio >= 0.4)

    def beat_len(d):
        if not gentle:
            return 2.4
        return min(10.0, max(2.4, ratio * d / 3.0))
    cuts = [0.0] + [s for s in scenes if 0 < s < duration] + [duration]
    raw = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a >= 1.5:
            raw.append([a, b])
        elif raw:
            raw[-1][1] = b
        else:
            raw.append([a, b])
    # Story blocks: consecutive shots belong to one story block
    # until a long pause (>= 2.5s of silence) or a black span
    # marks a real break between sequences. A "scene" here is a
    # single shot; the block is the story unit that must never be
    # deleted whole — a 15-minute film has ~90 shots but only a
    # handful of blocks, so one beat per block (not per shot) is
    # what makes a 90s cut possible without jumps.
    block_of = []
    blk = 1
    block_start = raw[0][0] if raw else 0.0
    for i, (a, b) in enumerate(raw):
        if i > 0:
            boundary = any(e - s >= 2.5 and s <= a <= e + 1.0
                           for s, e in silences)
            boundary = boundary or any(s <= a <= e + 1.0
                                       for s, e in blacks)
            # Time-box a block at ~75s of story: without a cap,
            # one block swallows minutes of film and the drop step
            # deletes whole sequences inside it.
            boundary = boundary or (a - block_start > 75)
            if boundary:
                blk += 1
                block_start = a
        block_of.append(blk)
    silence_keep = {"low": 1.6, "medium": 1.1, "high": 0.7}[agg]
    kept, removed = [], []
    for i, (a, b) in enumerate(raw):
        dur = b - a
        sil = overlap(a, b, silences)
        frz = overlap(a, b, freezes)
        speech_ratio = 1 - (sil / dur if dur else 0)
        freeze_ratio = frz / dur if dur else 0
        w = words_in(a, b, cues)
        first, last = i == 0, i == len(raw) - 1
        if last and not first:
            # The story ends where sustained black / credits begin:
            # a last scene that OPENS on a long black span is not
            # a scene at all, it is the credits roll (Sintel: the
            # 144s "last scene" is black gaps + credits cards from
            # 744s on; the story already ended on the previous
            # scene's result beat). Drop it whole.
            credits_at = None
            for s, e in blacks:
                if e - s >= 2.0 and a - 1.0 <= s < b:
                    credits_at = s
                    break
            if credits_at is not None and credits_at - a < 2.0:
                removed.append({"start": a, "end": b,
                                "reason": "closing credits/black trimmed: story already ended"})
                continue
            if credits_at is not None:
                b = credits_at
                dur = b - a
        if first or last:
            # Keep the opening/closing beat, but never hold a long
            # beat whole: a static/silent one is trimmed to its
            # purpose, and any beat over 10s is capped the same way
            # (a 42s opening + 144s closing swallowed a whole film).
            long_beat = dur > 10
            if dur > 8 and (((freeze_ratio > 0.4 or speech_ratio < 0.2)
                              and w < 12) or long_beat):
                head = 6.0 if long_beat else 3.0
                tail = 6.0 if long_beat else 3.0
                if first:
                    # Never open on black: shift the head beat past
                    # any black span covering the very start.
                    h_start = a
                    for s, e in blacks:
                        if s <= a + 0.5 and e > h_start:
                            h_start = e
                    kept.append({"start": h_start,
                                 "end": min(h_start + head, b),
                                 "reason": "opening beat trimmed",
                                 "score": 10, "kind": "beat", "scene": i + 1})
                    if gentle and long_beat:
                        # Gentle mode keeps the opening's middle too.
                        m = a + dur / 2 - beat_len(dur) / 2
                        kept.append({"start": m, "end": m + beat_len(dur),
                                     "reason": "opening beat middle kept",
                                     "score": 10, "kind": "beat", "scene": i + 1})
                    kept.append({"start": b - 2.0, "end": b,
                                 "reason": "opening beat result kept",
                                 "score": 10, "kind": "beat", "scene": i + 1})
                else:
                    # Trailing black / static end-card (e.g. a
                    # credits screen) is not a closing image:
                    # trim black off the end, and drop the tail
                    # beat entirely when it is mostly frozen.
                    b_end = b
                    for s, e in blacks:
                        if e >= b - 0.5 and s < b_end:
                            b_end = s
                    kept.append({"start": a, "end": a + 2.0,
                                 "reason": "closing beat start kept",
                                 "score": 10, "kind": "beat", "scene": i + 1})
                    if gentle and long_beat:
                        m = a + (b_end - a) / 2 - beat_len(dur) / 2
                        kept.append({"start": m, "end": m + beat_len(dur),
                                     "reason": "closing beat middle kept",
                                     "score": 10, "kind": "beat", "scene": i + 1})
                    tail_frozen = (overlap(b_end - tail, b_end, freezes) / tail
                                   if tail and b_end - tail >= a else 0)
                    if tail_frozen < 0.7 and b_end - tail > a + 2.0:
                        kept.append({"start": b_end - tail, "end": b_end,
                                     "reason": "closing beat trimmed",
                                     "score": 10, "kind": "beat", "scene": i + 1})
                removed.append({"start": a, "end": b,
                                "reason": "long static opening/closing beat trimmed"})
            else:
                kept.append({"start": a, "end": b,
                             "reason": "opening beat" if first else "closing beat",
                             "score": 10, "kind": "beat", "scene": i + 1})
            continue
        # Activity compression: purpose needs seconds, activity runs
        # long. Keep start + one middle beat + result.
        if dur > 5 and (freeze_ratio > 0.4 or speech_ratio < 0.2) and w < 12:
            # Fully-silent stretch: ONE short beat only. Growing
            # start/middle/result beats of pure silence (gentle
            # mode made each 8s on a 60s silent scene) leaves
            # seconds of dead silence in the output. The story
            # step is shown once; the length floor is met by
            # growing audible beats instead (grow_to_floor).
            if sil / dur > 0.9:
                qb = min(2.4, dur)
                kept.append({"start": a, "end": a + qb, "score": 2,
                             "kind": "beat", "scene": i + 1,
                             "reason": "silent scene compressed to one short beat: story flow, no dead silence"})
                removed.append({"start": a + qb, "end": b,
                                "reason": "silent scene trimmed to one short beat"})
                continue
            # Every beat is at least 2s: sub-second beats make the
            # video race past the viewer (the 14s cooking demo).
            # In gentle mode the beats grow with the stretch, so a
            # long activity keeps ~ratio of itself (element cuts).
            head = mid = tail = beat_len(dur)
            mid_start = a + dur / 2 - mid / 2
            kept.append({"start": a, "end": a + head, "score": 4, "kind": "compressed",
                         "reason": "long activity compressed: start kept", "scene": i + 1})
            kept.append({"start": mid_start, "end": mid_start + mid, "score": 4,
                         "kind": "compressed", "scene": i + 1,
                         "reason": "long activity compressed: middle beat kept"})
            kept.append({"start": b - tail, "end": b, "score": 4, "kind": "compressed",
                         "reason": "long activity compressed: result kept", "scene": i + 1})
            removed.append({"start": a + head, "end": b - tail,
                            "reason": "long activity compressed: repetitive stretch removed, purpose kept"})
            continue
        if speech_ratio < 0.08 and dur > 4 and w == 0:
            # A quiet scene is still a scene: keep one beat so the
            # story never loses a step, trim the rest.
            # Quiet beat never grows with gentle mode: a long
            # quiet beat is dead air, not story (defect: silent
            # stretches left seconds of silence in the output).
            qb = min(beat_len(dur), 2.4)
            kept.append({"start": a, "end": a + qb, "score": 2,
                         "kind": "beat", "scene": i + 1,
                         "reason": "quiet scene compressed to one beat: story flow"})
            removed.append({"start": a + qb, "end": b,
                            "reason": "quiet scene trimmed to one beat"})
            continue
        subs = [[a, b]]
        for s, e in silences:
            if e - s <= silence_keep:
                continue
            new_subs = []
            for x, y in subs:
                if s > x and e < y:
                    new_subs.append([x, s + 0.3])
                    new_subs.append([e - 0.3, y])
                else:
                    new_subs.append([x, y])
            subs = new_subs
        score = round(speech_ratio * 5 + (1 - freeze_ratio) * 3 + min(w, 40) / 10, 2)
        for x, y in subs:
            if y - x < 0.8:
                continue
            x = snap(x, silences) if x > a else x
            y = snap(y, silences) if y < b else y
            if y - x > 8:
                # Dialogue is NOT activity: a 16s conversation cut
                # into 3x2.4s fragments sounds rushed and chopped,
                # lines land out of order, and the story sequence
                # breaks (Sintel 93.8s cut: the user heard exactly
                # this — voice ajeeb, speed tez, sequence nahi).
                # Only a mostly non-speech stretch gets the
                # start/middle/result compression; a mostly-speech
                # stretch is kept whole — its lines are the story.
                # "Dialogue" must be PROVEN by transcript words
                # inside the stretch, never by "not silent" alone:
                # Sintel's continuous score makes a 117s music /
                # fight stretch look like speech to a silence
                # meter, and keeping it whole re-introduces the
                # "some scenes kept long" fault. Without any
                # transcript, "not silent" is trusted only up to
                # 25s — a longer unbroken stretch is almost
                # certainly music/action, not one speech.
                if cues:
                    sub_words = words_in(x, y, cues)
                    is_dialogue = (sub_words >= 4
                                   and sub_words / (y - x) > 0.15)
                else:
                    sub_speech = ((y - x) - overlap(x, y, silences)) / (y - x)
                    is_dialogue = sub_speech > 0.5 and (y - x) <= 25
                if is_dialogue:
                    kept.append({"start": x, "end": y,
                                 "reason": "dialogue kept whole: lines are the story",
                                 "score": score, "kind": "speech", "scene": i + 1})
                else:
                    bl = beat_len(y - x)
                    if overlap(x, y, silences) / (y - x) > 0.9:
                        bl = min(bl, 2.4)  # never grow pure silence
                    mid = x + (y - x) / 2 - bl / 2
                    for s0, e0, role in ((x, x + bl, "start"),
                                         (mid, mid + bl, "middle"),
                                         (y - bl, y, "result")):
                        kept.append({"start": s0, "end": e0,
                                     "reason": f"long activity compressed: {role} kept",
                                     "score": score, "kind": "compressed",
                                     "scene": i + 1})
                    removed.append({"start": x + bl, "end": y - bl,
                                    "reason": "long activity compressed: middle stretch removed"})
            else:
                kept.append({"start": x, "end": y,
                             "reason": "speech/activity kept, long pauses trimmed",
                             "score": score, "kind": "speech", "scene": i + 1})
    # No black beats: a kept beat that is mostly a fade-to-black
    # (Sintel: the 676.1-678.5 "result" beat is 71% the black gap
    # at 676.8-680.5, and it played as a 1.4s pure-black flash at
    # output 85.6-87.0s, right before the desert). Drop it, or
    # trim the black part off when enough picture remains.
    filtered = []
    for s in kept:
        bl = overlap(s["start"], s["end"], blacks)
        dur = s["end"] - s["start"]
        if dur > 0 and bl / dur > 0.5:
            removed.append({"start": s["start"], "end": s["end"],
                            "reason": "beat dropped: mostly black fade"})
            continue
        if bl > 0:
            for bs, be in blacks:
                if bs <= s["start"] < be and s["end"] - be >= 1.2:
                    s = dict(s, start=be)
                elif bs < s["end"] <= be and bs - s["start"] >= 1.2:
                    s = dict(s, end=bs)
        filtered.append(s)
    kept = filtered
    for s in kept:
        sc = s.get("scene")
        s["block"] = block_of[sc - 1] if sc and sc <= len(block_of) else 0
    kept.sort(key=lambda s: s["start"])
    return kept, removed


FADE = 0.4  # crossfade seconds between kept segments in render()


def effective_duration(kept):
    """Final output length: kept seconds minus crossfade overlap."""
    if not kept:
        return 0.0
    total = sum(s["end"] - s["start"] for s in kept)
    return total - max(0, len(kept) - 1) * FADE


def apply_target(kept, removed, target, blacks=None):
    blacks = blacks or []
    if not target:
        return kept, removed
    # Judge by the effective (post-crossfade) length, not the raw
    # sum: otherwise the target is missed by the fade overlap.
    if effective_duration(kept) <= target * 1.05:
        return kept, removed
    # Target length is met by compressing story blocks tighter,
    # NEVER by deleting a whole block: a segment may be dropped
    # only while its block keeps another beat. Dropping whole
    # blocks is what made the Sintel cut jump from a fight to its
    # aftermath. First + last beats are never dropped; middle
    # beats of a 3-beat scene go first, lowest score first.
    drop = set()
    while effective_duration([k for k in kept if id(k) not in drop]) > target * 1.05:
        from collections import Counter
        per_block = Counter(s.get("block", s.get("scene")) for s in kept
                            if id(s) not in drop)
        cands = [s for s in kept[1:-1]
                 if id(s) not in drop
                 and per_block.get(s.get("block", s.get("scene")), 0) > 1]
        if not cands:
            break
        cands.sort(key=lambda s: (1 if s.get("kind") == "compressed" else 0,
                                  s["score"]))
        # Never open a hole over 30s of story by dropping a beat:
        # a dropped beat that leaves a 40-50s gap is the same jump
        # the user caught at 0:49, only smaller. If no beat can be
        # dropped without opening such a hole, the output runs a
        # little long instead — continuity outranks exact length.
        live = [k for k in kept if id(k) not in drop]
        s = None
        for cand in cands:
            idx = live.index(cand)
            prev_e = live[idx - 1]["end"] if idx > 0 else cand["start"]
            next_s = live[idx + 1]["start"] if idx + 1 < len(live) else cand["end"]
            if next_s - prev_e <= 30:
                s = cand
                break
        if s is None:
            break
        drop.add(id(s))
        removed.append({"start": s["start"], "end": s["end"],
                        "reason": "extra beat dropped to hit target length; scene keeps a beat"})
    kept = [s for s in kept if id(s) not in drop]
    removed.sort(key=lambda s: s["start"])
    # Story-continuity rule: never leave a source gap over 60s
    # between two kept beats with nothing in between — the viewer
    # jumps from a fight to its aftermath with no outcome shown
    # (Sintel demo: 543s -> 684s, a 140s gap). Keep one short
    # bridge beat from the end of the gap (the outcome) even if
    # the output then runs a little over target: continuity
    # outranks an exact length.
    bridges = []
    for cur, nxt in zip(kept, kept[1:]):
        gap = nxt["start"] - cur["end"]
        if gap <= 60:
            continue
        cands = [r for r in removed
                 if r["start"] >= cur["end"] and r["end"] <= nxt["start"]]
        if not cands:
            continue
        # A bridge must show picture, never a black fade: skip
        # candidates that are mostly black (the dropped 676.1-678.5
        # beat was re-added here as a bridge until this guard).
        last = None
        for cand in reversed(cands):
            b_end = cand["end"]
            b_start = max(cand["start"], b_end - 2.4)
            if b_end - b_start >= 0.8 and (
                    not blacks or
                    overlap(b_start, b_end, blacks) / (b_end - b_start) <= 0.5):
                last = cand
                break
        if last is None:
            continue
        b_end = last["end"]
        b_start = max(last["start"], b_end - 2.4)
        if b_end - b_start < 0.8:
            continue
        bridges.append({"start": b_start, "end": b_end,
                        "reason": "bridge beat kept: story gap",
                        "score": 4, "kind": "bridge",
                        "scene": last.get("scene") or 0,
                        "block": nxt.get("block", nxt.get("scene"))})
    if bridges:
        kept = sorted(kept + bridges, key=lambda s: s["start"])
    return kept, removed



def grow_to_floor(kept, duration, floor, silences=None, blacks=None):
    """Grow kept beats until the output reaches the length floor.

    The 40% floor is a MINIMUM, always (user-locked rule): auto
    mode must not compress below it either. When the cut plan is
    shorter than the floor, beats are expanded into the source
    footage beside them (more of each scene kept — element cuts
    get gentler, no scene is invented or repeated). Expansion
    prefers audible footage and refuses mostly-black slices, so
    the floor is never met by growing dead silence or black
    fades. If the whole source is silent/black the floor may
    still be missed; that is reported by the plan duration, not
    faked.
    """
    silences = silences or []
    blacks = blacks or []
    kept = [dict(k) for k in sorted(kept, key=lambda k: k["start"])]
    if not kept or effective_duration(kept) >= floor:
        return kept
    step = 0.5
    # Per-segment expansion cap so one beat cannot swallow the film.
    caps = {id(k): (k["end"] - k["start"]) * 2 + 10 for k in kept}
    grown = {id(k): 0.0 for k in kept}
    blocked = set()  # (id, direction) that hit black / boundary
    guard = 0
    while effective_duration(kept) < floor and guard < 20000:
        guard += 1
        best = None  # (score, seg, direction, new_start, new_end)
        for idx, seg in enumerate(kept):
            if grown[id(seg)] >= caps[id(seg)]:
                continue
            prev_end = kept[idx - 1]["end"] if idx > 0 else 0.0
            next_start = (kept[idx + 1]["start"]
                          if idx + 1 < len(kept) else duration)
            for direction, room in (("start", seg["start"] - prev_end),
                                    ("end", next_start - seg["end"])):
                if room <= 0.01 or (id(seg), direction) in blocked:
                    continue
                grow_by = min(step, room, caps[id(seg)] - grown[id(seg)])
                if direction == "start":
                    a, b = seg["start"] - grow_by, seg["start"]
                else:
                    a, b = seg["end"], seg["end"] + grow_by
                if b - a <= 0.01:
                    continue
                black_frac = overlap(a, b, blacks) / (b - a)
                if black_frac > 0.5:
                    blocked.add((id(seg), direction))
                    continue
                silent_frac = overlap(a, b, silences) / (b - a)
                # Audible footage first; silent slices only when
                # nothing audible remains (score near zero).
                score = (1.0 - silent_frac) - black_frac
                if best is None or score > best[0]:
                    best = (score, seg, direction, a, b, grow_by)
        if best is None:
            break
        _score, seg, direction, a, b, grow_by = best
        if direction == "start":
            seg["start"] = a
        else:
            seg["end"] = b
        grown[id(seg)] += grow_by
        if "grown to length floor" not in seg.get("reason", ""):
            seg["reason"] = seg.get("reason", "") + " (grown to length floor)"
    kept.sort(key=lambda k: k["start"])
    return kept


COMMENTARY_TEMPLATES = {
    "en": {"opening": "My take: here is the main point, in short.",
           "compressed": "My take: this long step only needed its start, key beat and result.",
           "closing": "My take: this closing part carries the result.",
           "speech": "My take: this part matters because it moves the story forward."},
    "ur": {"opening": "Meri raaye: asal baat mukhtasir ye hai.",
           "compressed": "Meri raaye: is lambe step ka sirf aaghaz, khaas lamha aur nateeja zaroori tha.",
           "closing": "Meri raaye: ye aakhri hissa nateeja deta hai.",
           "speech": "Meri raaye: ye hissa ahem hai kyunki kahani aage badhti hai."},
    "hi": {"opening": "Meri raay: asal baat sankshipt mein ye hai.",
           "compressed": "Meri raay: is lambe step ka sirf shuruaat, khaas pal aur parinaam zaroori tha.",
           "closing": "Meri raay: ye aakhri hissa parinaam deta hai.",
           "speech": "Meri raay: ye hissa mahatvapurna hai kyunki kahaani aage badhti hai."},
    "es": {"opening": "Mi opinion: este es el punto principal, en breve.",
           "compressed": "Mi opinion: este paso largo solo necesitaba su inicio, momento clave y resultado.",
           "closing": "Mi opinion: esta parte final trae el resultado.",
           "speech": "Mi opinion: esta parte importa porque hace avanzar la historia."},
    "de": {"opening": "Meine Sicht: Hier ist der Hauptpunkt, kurz gesagt.",
           "compressed": "Meine Sicht: Dieser lange Schritt brauchte nur Anfang, Kernmoment und Ergebnis.",
           "closing": "Meine Sicht: Dieser Schlussteil bringt das Ergebnis.",
           "speech": "Meine Sicht: Dieser Teil zaehlt, weil er die Geschichte voranbringt."},
    "nl": {"opening": "Mijn kijk: dit is het hoofdpunt, in het kort.",
           "compressed": "Mijn kijk: deze lange stap had alleen begin, kernmoment en resultaat nodig.",
           "closing": "Mijn kijk: dit slotdeel brengt het resultaat.",
           "speech": "Mijn kijk: dit deel telt omdat het verhaal vooruitgaat."},
    "fr": {"opening": "Mon avis : voici le point principal, en bref.",
           "compressed": "Mon avis : cette longue etape ne demandait que son debut, son moment cle et son resultat.",
           "closing": "Mon avis : cette partie finale apporte le resultat.",
           "speech": "Mon avis : cette partie compte car elle fait avancer l'histoire."},
}
LANGUAGES = sorted(COMMENTARY_TEMPLATES)


COMMENTARY_BEAT_LINES = {
    # One distinct card per beat: scene number + beat role (start /
    # middle / result). Never repeat one generic line across beats —
    # on a no-speech video the viewer reads the cards, so each card
    # must say which step and which part of it is on screen.
    "en": {"opening": "Step 1: the story begins.",
           "start": "Step {n}: how this step starts.",
           "middle": "Step {n}: the key moment here.",
           "result": "Step {n}: the result of this step.",
           "closing": "Last step: the finished result."},
    "ur": {"opening": "Step 1: kahani shuru hoti hai.",
           "start": "Step {n}: is step ki shuruaat.",
           "middle": "Step {n}: is ka khaas lamha.",
           "result": "Step {n}: is step ka nateeja.",
           "closing": "Aakhri step: aakhri nateeja."},
    "hi": {"opening": "Step 1: kahaani shuru hoti hai.",
           "start": "Step {n}: is step ki shuruaat.",
           "middle": "Step {n}: is ka khaas pal.",
           "result": "Step {n}: is step ka parinaam.",
           "closing": "Aakhri step: antim parinaam."},
    "es": {"opening": "Paso 1: la historia empieza.",
           "start": "Paso {n}: asi empieza este paso.",
           "middle": "Paso {n}: el momento clave.",
           "result": "Paso {n}: el resultado del paso.",
           "closing": "Ultimo paso: el resultado final."},
    "de": {"opening": "Schritt 1: Die Geschichte beginnt.",
           "start": "Schritt {n}: So beginnt dieser Schritt.",
           "middle": "Schritt {n}: Der Kernmoment.",
           "result": "Schritt {n}: Das Ergebnis.",
           "closing": "Letzter Schritt: Das Endergebnis."},
    "nl": {"opening": "Stap 1: het verhaal begint.",
           "start": "Stap {n}: zo begint deze stap.",
           "middle": "Stap {n}: het kernmoment.",
           "result": "Stap {n}: het resultaat.",
           "closing": "Laatste stap: het eindresultaat."},
    "fr": {"opening": "Etape 1 : l'histoire commence.",
           "start": "Etape {n} : le debut de cette etape.",
           "middle": "Etape {n} : le moment cle.",
           "result": "Etape {n} : le resultat.",
           "closing": "Derniere etape : le resultat final."},
}


def _beat_role(seg):
    reason = seg.get("reason", "")
    # "middle kept" (speech compression) as well as "middle beat
    # kept" (activity compression): checking only "middle beat"
    # sent every speech middle beat to the closing card, so the
    # Sintel cut showed "Last step: the finished result." in the
    # middle of the film.
    if "middle" in reason:
        return "middle"
    if "result kept" in reason:
        return "result"
    if "start kept" in reason:
        return "start"
    if "opening" in reason:
        return "opening"
    if "closing" in reason:
        return "closing"
    return None


def commentary_line(i, seg, language="en"):
    # A story narration line written for this exact beat (scene-
    # matched voiceover) always wins over the generic template —
    # the viewer must hear/see what is actually on screen, never
    # a repeated "my take" line.
    if seg.get("narration"):
        return seg["narration"]
    kind = seg.get("kind", "speech")
    if kind == "speech":
        return COMMENTARY_TEMPLATES.get(language, COMMENTARY_TEMPLATES["en"])["speech"]
    role = _beat_role(seg)
    if role is None:
        role = "opening" if i == 0 else "closing"
    n = seg.get("scene", i + 1)
    tpl = COMMENTARY_BEAT_LINES.get(language, COMMENTARY_BEAT_LINES["en"])[role]
    return tpl.format(n=n)


def narration_word_captions(kept, commentary=True,
                            commentary_mode="full", language="en"):
    """Locked-style narration captions aligned with kept segments.

    Returns a list parallel to ``kept`` (``{"line", "dur"}`` or
    ``None``), or ``None`` when commentary is off / no beat has a
    line. Durations are estimated from the line until build() can
    replace them with measured TTS durations; the visual style is
    always NARRATION_CAPTION_STYLE via word_caption_filter().
    """
    if not commentary:
        return None
    captions = []
    for i, seg in enumerate(kept):
        if commentary_mode == "highlights" and not seg.get("high_moment"):
            captions.append(None)
            continue
        line = commentary_line(i, seg, language).strip()
        if not line:
            captions.append(None)
            continue
        seg_dur = max(0.1, seg["end"] - seg["start"])
        words = len(line.split())
        pauses = sum(line.count(mark) for mark in ".!?")
        estimated = 0.38 * words + 0.25 * pauses
        captions.append({"line": line,
                         "dur": round(min(seg_dur, max(0.7, estimated)), 3)})
    return captions if any(captions) else None


def _app_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def auto_transcribe(src):
    """Local transcription with the bundled Whisper tiny model.

    The portable package ships the model under models/whisper-tiny so
    transcription works offline with no install. Returns cues or [].
    Audio is decoded with ffmpeg to 16kHz mono PCM and passed to
    Whisper as an array: faster-whisper's built-in decoder calls
    av.open() with metadata_errors, which current PyAV (19.x)
    removed, so a file path must never be handed to it.
    """
    try:
        import numpy as np
        from faster_whisper import WhisperModel
        bundled = _app_base_dir() / "models" / "whisper-tiny"
        model_ref = str(bundled) if bundled.is_dir() else "tiny"
        model = WhisperModel(model_ref, device="cpu", compute_type="int8")
        p = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
                            "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                           capture_output=True, check=False)
        if p.returncode != 0 or not p.stdout:
            return []
        audio = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = model.transcribe(audio)
        return [{"start": float(s.start), "end": float(s.end),
                 "text": s.text.strip()} for s in segments if s.text.strip()]
    except Exception:
        return []


def extract_visual_frames(src, times, out_dir):
    """Extract one small frame per scene time (no-speech framing)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for idx, t in enumerate(times[:12]):
        frame = out_dir / f"frame-{idx+1:02d}-{t:.1f}s.jpg"
        r = run(["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", str(src),
                 "-frames:v", "1", "-vf", "scale=320:-2", str(frame)],
                check=False)
        if r.returncode == 0 and frame.is_file():
            frames.append({"time": round(t, 2), "file": str(frame)})
    return frames


def mark_high_moments(kept, cues, silences, freezes):
    """Score kept segments and flag the strongest as high moments.

    Score = base segment score + transcript word density + speech
    ratio - frozen ratio. Top segments (max 5, spaced by time order)
    become high moments for highlights-mode commentary.
    """
    scored = []
    for s in kept:
        dur = max(0.1, s["end"] - s["start"])
        w = words_in(s["start"], s["end"], cues)
        speech_ratio = 1 - overlap(s["start"], s["end"], silences) / dur
        freeze_ratio = overlap(s["start"], s["end"], freezes) / dur
        total = round(s.get("score", 0) + min(w, 50) / 5
                      + speech_ratio * 2 - freeze_ratio * 2, 2)
        s["high_score"] = total
        s["high_moment"] = False
        scored.append((total, s))
    ranked = sorted(scored, key=lambda x: x[0], reverse=True)
    chosen = []
    for total, s in ranked:
        if len(chosen) >= 5:
            break
        if s.get("kind") == "beat" and len(kept) > 3:
            continue
        chosen.append(s)
    if not chosen:
        # Every kept segment is a beat (e.g. silent-scene cuts):
        # high moments must still exist, or highlights mode has
        # no commentary points at all.
        chosen = [s for _t, s in ranked[:5]]
    for s in chosen:
        s["high_moment"] = True
    return sorted(chosen, key=lambda s: s["start"])


def merge_contiguous(kept, max_run=25.0, max_gap=0.5):
    """Join kept beats that are contiguous in the source (the next
    starts where the previous ends, same story block) into one
    beat, up to max_run seconds. Shot-by-shot pieces of one
    continuous sequence were kept as 20+ tiny beats, each with its
    own crossfade — a fake dissolve in the middle of continuous
    footage — and each extra beat costs a full re-encode in the
    merge chain. Merging loses no footage: the pieces already
    cover the run end to end, and the tiny source gaps (<=0.5s)
    are re-included as continuity, not as cuts.
    """
    out = []
    for s in kept:
        prev = out[-1] if out else None
        if (prev is not None
                and s.get("block", s.get("scene")) == prev.get("block", prev.get("scene"))
                and 0 <= s["start"] - prev["end"] <= max_gap
                and s["end"] - prev["start"] <= max_run):
            prev["end"] = s["end"]
            prev["score"] = max(prev.get("score", 0), s.get("score", 0))
            if s.get("kind") == "speech":
                prev["kind"] = "speech"
            if s.get("high_moment"):
                prev["high_moment"] = True
            prev["reason"] = "continuous sequence kept whole"
        else:
            out.append(dict(s))
    return out


def analyze(input_path, target=None, aggressiveness="medium",
            transcript=None, frames_dir=None):
    """Transcript-first analysis. Returns the edit plan (preview).

    Order: transcript first (supplied SRT, else local Whisper when
    available). If there is no speech, visual frames are extracted
    and scene/motion data decides the cuts instead.
    """
    src = Path(input_path)
    if not src.is_file():
        raise FileNotFoundError(f"input not found: {src}")
    info = probe(src)
    duration = float(info["format"]["duration"])
    has_audio = any(s["codec_type"] == "audio" for s in info["streams"])
    vstream = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
    source_size = None
    if vstream.get("width") and vstream.get("height"):
        source_size = (int(vstream["width"]) // 2 * 2,
                       int(vstream["height"]) // 2 * 2)
    cues = parse_transcript(transcript)
    transcript_source = "srt" if cues else "none"
    if not cues and has_audio:
        cues = auto_transcribe(src)
        transcript_source = "auto-whisper" if cues else "none"
    noise = {"low": -30, "medium": -35, "high": -40}[aggressiveness]
    silences = detect_silence(src, noise, 0.6) if has_audio else []
    scenes = detect_scenes(src, 0.35)
    freezes = detect_freeze(src, 2.0)
    blacks = detect_black(src)
    speech_ratio = 1 - (overlap(0, duration, silences) / duration if duration else 0)
    has_speech = bool(cues) or speech_ratio > 0.15
    # LENGTH FLOOR (director order, 8 Dec 2026): never compress a
    # video to ~10% again. The output must stay at least 40% of
    # the original — the drop loop stops at that floor even when
    # the user asked for a shorter target. A 14-minute story cut
    # to 90 seconds loses the story itself.
    floor = 0.40 * duration
    # The floor applies ALWAYS, auto mode included: with no user
    # target the plan is built gentle (~45% beats) and then grown
    # to at least the floor. Auto must never squeeze a story to a
    # fraction of itself either.
    eff_target = max(target, floor) if target else None
    ratio = (eff_target / duration) if eff_target else 0.45
    kept, removed = build_segments(duration, scenes, silences, freezes, cues,
                                   aggressiveness, blacks, ratio)
    kept, removed = apply_target(kept, removed, eff_target, blacks)
    kept = grow_to_floor(kept, duration, floor, silences, blacks)
    kept = merge_contiguous(kept)
    if not kept:
        kept = [{"start": 0.0, "end": duration, "reason": "fallback: kept all",
                 "score": 0, "kind": "beat", "scene": 1}]
    high = mark_high_moments(kept, cues, silences, freezes)
    visual_frames = []
    if not has_speech and frames_dir:
        visual_frames = extract_visual_frames(
            src, [0.0] + scenes, frames_dir)
    return {"input": str(src), "input_duration": round(duration, 2),
            "has_audio": has_audio, "has_speech": has_speech,
            "transcript_source": transcript_source,
            "transcript_cues": len(cues), "cues": cues,
            "source_size": source_size, "scenes": scenes,
            "kept": kept, "removed": removed,
            "high_moments": [{"start": round(s["start"], 2),
                              "end": round(s["end"], 2),
                              "score": s.get("high_score"),
                              "reason": s["reason"]} for s in high],
            "visual_frames": visual_frames,
            "cuts_planned": len(kept),
            "planned_duration": round(effective_duration(kept), 2),
            "suggested_duration": round(effective_duration(kept), 2),
            "length_mode": "user" if target else "auto"}


XTTS_LANGUAGES = {"en": "en", "hi": "hi", "es": "es", "de": "de",
                  "nl": "nl", "fr": "fr"}


def prepare_clone_sample(sample, out_dir):
    """Clean a voice sample: mono 24k, trimmed, levelled.

    Clone quality rules: clean speech only (no music), ideally
    10-30 seconds, one speaker, quiet room. Samples under 5s or
    near-silent are rejected so a bad clone is never faked.
    """
    prepared = Path(out_dir) / "clone-sample-clean.wav"
    r = run(["ffmpeg", "-y", "-i", str(sample),
             "-af", "aresample=24000,pan=mono|c0=c0,"
                    "silenceremove=start_periods=1:start_threshold=-45dB,"
                    "dynaudnorm",
             str(prepared)], check=False)
    if r.returncode != 0 or not prepared.is_file():
        return None
    info = probe(prepared)
    if float(info.get("format", {}).get("duration") or 0) < 5:
        return None
    stats = run(["ffmpeg", "-i", str(prepared), "-af", "volumedetect",
                 "-f", "null", "-"], check=False)
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", stats.stderr)
    if m and float(m.group(1)) < -50:
        return None
    return prepared


VOICE_STYLES = {
    "male-narrator": ("male", "m3", 150, 40),
    "male-energetic": ("male", "m5", 175, 55),
    "female-warm": ("female", "f3", 145, 45),
    "female-clear": ("female", "f4", 160, 50),
}

# Content categories (user order, 8 Dec 2026): the voice must sound
# human and fit the content, and a voiceover must carry background
# music + subtle transition SFX under it. Each category pairs a
# Piper neural voice (voices/ beside the app, from
# huggingface.co/rhasspy/piper-voices) with a built-in music bed
# (music/ beside the app, synthesized by music/generate_music.py —
# no samples, zero copyright risk). Gender labels are Praat-verified
# (parselmouth, pitch floor 50 / ceiling 500, median voiced F0;
# male 85-180 Hz, female 165-255 Hz), never taken from the model
# name. length/noise scales are tuned per voice for a human pace,
# not flat robotic delivery.
APP_DIR = Path(__file__).resolve().parent
CONTENT_CATEGORIES = {
    "cinematic-story": {
        "label": "Cinematic story — warm female storyteller",
        "voice": "en_US-amy-medium.onnx", "gender": "female",
        "f0_hz": 200.2, "length_scale": 1.08, "noise_scale": 0.667,
        "noise_w_scale": 0.8, "sentence_silence": 0.35},
    "documentary": {
        "label": "Documentary — deep male narrator",
        "voice": "en_GB-alan-medium.onnx", "gender": "male",
        "f0_hz": 86.4, "length_scale": 1.05, "noise_scale": 0.667,
        "noise_w_scale": 0.8, "sentence_silence": 0.35},
    "calm": {
        "label": "Calm — soft female narrator",
        "voice": "en_GB-jenny_dioco-medium.onnx", "gender": "female",
        "f0_hz": 197.2, "length_scale": 1.10, "noise_scale": 0.6,
        "noise_w_scale": 0.8, "sentence_silence": 0.45},
    "tense": {
        "label": "Tense / thriller — serious male voice",
        "voice": "en_US-bryce-medium.onnx", "gender": "male",
        "f0_hz": 125.7, "length_scale": 1.05, "noise_scale": 0.667,
        "noise_w_scale": 0.8, "sentence_silence": 0.3},
    "happy-energetic": {
        "label": "Happy / energetic — lively male presenter",
        "voice": "en_US-ryan-high.onnx", "gender": "male",
        "f0_hz": 162.9, "length_scale": 1.0, "noise_scale": 0.7,
        "noise_w_scale": 0.85, "sentence_silence": 0.25},
    "sad-emotional": {
        "label": "Sad / emotional — soft female voice",
        "voice": "en_US-lessac-medium.onnx", "gender": "female",
        "f0_hz": 197.6, "length_scale": 1.15, "noise_scale": 0.6,
        "noise_w_scale": 0.8, "sentence_silence": 0.45},
}
DEFAULT_CATEGORY = "cinematic-story"
# Old voice-style picks map onto categories so existing templates
# keep a voice of the kind the user chose.
VOICE_STYLE_CATEGORY = {"male-narrator": "documentary",
                        "male-energetic": "happy-energetic",
                        "female-warm": "cinematic-story",
                        "female-clear": "calm"}


def resolve_category(category, voice_style=None):
    if category in CONTENT_CATEGORIES:
        return category
    return VOICE_STYLE_CATEGORY.get(voice_style, DEFAULT_CATEGORY)


def find_piper():
    """Piper TTS executable: bundled beside the app first (the
    Windows package ships piper/ + voices/ + music/ + sfx/), then a
    local tts-venv (dev machines), then PATH."""
    import os
    env = os.environ.get("SMARTCUT_PIPER")
    candidates = [env] if env else []
    for sub in ("piper", "tts-venv/bin", "tts-venv/Scripts"):
        for exe in ("piper.exe", "piper"):
            candidates.append(str(APP_DIR / sub / exe))
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("piper")


def category_voice_model(category):
    model = APP_DIR / "voices" / CONTENT_CATEGORIES[category]["voice"]
    return model if model.is_file() else None


def music_bed_path(category):
    for ext in (".ogg", ".mp3", ".wav"):
        bed = APP_DIR / "music" / f"{category}{ext}"
        if bed.is_file():
            return bed
    return None


def sfx_path(name):
    p = APP_DIR / "sfx" / f"{name}.wav"
    return p if p.is_file() else None


def _piper_tts(points, out_dir, category, voice_style, wavs):
    """Synthesize every point with the category's Piper voice.

    Returns True when at least one line was spoken. Any failure
    (no piper binary, no model) returns False so the caller falls
    back to the system voice instead of failing the build.
    """
    cat = resolve_category(category, voice_style)
    spec = CONTENT_CATEGORIES[cat]
    piper = find_piper()
    model = category_voice_model(cat)
    if not piper or not model:
        return False
    for idx, p in enumerate(points):
        wav = out_dir / f"tts-{idx+1:02d}.wav"
        r = subprocess.run(
            [piper, "-m", str(model), "-f", str(wav),
             "--length-scale", str(spec["length_scale"]),
             "--noise-scale", str(spec["noise_scale"]),
             "--noise-w-scale", str(spec["noise_w_scale"]),
             "--sentence-silence", str(spec["sentence_silence"])],
            input=p["draft_line"], capture_output=True, text=True)
        if r.returncode == 0 and wav.is_file() and wav.stat().st_size > 1000:
            wavs.append((p["output_time"], wav))
    return bool(wavs)


def synthesize_tts(points, out_dir, language="en", voice_gender="female",
                   clone_sample=None, clone_consent=False,
                   voice_style="female-clear", category=None):
    """TTS for commentary points. Returns (path, status).

    Primary engine is Piper (neural, human-sounding) with the
    voice matched to the content category — one generic robotic
    voice for everything is exactly what the user rejected
    (8 Dec 2026). Clone mode uses a local XTTS backend when
    installed and only with the user's consent for their own/
    permissioned voice. espeak/espeak-ng and Windows SAPI remain
    fallbacks only, for languages Piper has no bundled voice for
    or machines without the Piper bundle. When no engine exists
    the build keeps cards + script and reports the status instead
    of failing.
    """
    import shutil
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wavs = []
    if clone_sample:
        if not clone_consent:
            return None, "consent-required"
        xtts_lang = XTTS_LANGUAGES.get(language)
        if not xtts_lang:
            return None, "clone-language-unsupported"
        prepared = prepare_clone_sample(clone_sample, out_dir)
        if not prepared:
            return None, "clone-sample-invalid"
        try:
            from TTS.api import TTS
            model = TTS("tts_models/multilingual/multi-dataset/xtts_v2")
            for idx, p in enumerate(points):
                wav = out_dir / f"tts-{idx+1:02d}.wav"
                model.tts_to_file(text=p["draft_line"], file_path=str(wav),
                                  speaker_wav=str(prepared),
                                  language=xtts_lang)
                if wav.is_file():
                    wavs.append((p["output_time"], wav))
            if not wavs:
                return None, "clone-unavailable"
        except Exception:
            return None, "clone-unavailable"
    elif language == "en" and _piper_tts(points, out_dir, category,
                                          voice_style, wavs):
        pass  # wavs filled by Piper, the human category voice
    else:
        engine = shutil.which("espeak-ng") or shutil.which("espeak")
        gender, variant, speed, pitch = VOICE_STYLES.get(
            voice_style, ("female" if voice_gender == "female" else "male",
                          "f3" if voice_gender == "female" else "m3", 160, 50))
        sapi_gender = "Female" if gender == "female" else "Male"
        sapi_rate = 1 if speed >= 170 else 0
        for idx, p in enumerate(points):
            wav = out_dir / f"tts-{idx+1:02d}.wav"
            ok = False
            if engine:
                r = run([engine, "-v", f"{language}+{variant}",
                         "-s", str(speed), "-p", str(pitch),
                         "-w", str(wav), p["draft_line"]], check=False)
                ok = r.returncode == 0 and wav.is_file()
            elif sys.platform.startswith("win"):
                ps = ("Add-Type -AssemblyName System.Speech; "
                      "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                      f"try {{ $s.SelectVoiceByHints('{sapi_gender}') }} catch {{}}; "
                      f"$s.Rate = {sapi_rate}; "
                      f"$s.SetOutputToWaveFile('{wav}'); "
                      f"$s.Speak('{p['draft_line'].replace(chr(39), chr(39)+chr(39))}'); "
                      "$s.Dispose()")
                r = run(["powershell", "-NoProfile", "-Command", ps], check=False)
                ok = r.returncode == 0 and wav.is_file()
            if ok:
                wavs.append((p["output_time"], wav))
        if not wavs:
            return None, "unavailable"
    track = out_dir / "tts-track.wav"
    inputs, filters, labels = [], [], []
    for i, (t, wav) in enumerate(wavs):
        inputs += ["-i", str(wav)]
        filters.append(f"[{i}:a]aresample=48000,adelay={int(t*1000)}|{int(t*1000)}[d{i}]")
        labels.append(f"d{i}")
    filters.append("".join(f"[{l}]" for l in labels)
                   + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0[aout]")
    r = run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filters),
             "-map", "[aout]", str(track)], check=False)
    if r.returncode != 0 or not track.is_file():
        return None, "unavailable"
    return track, "ok"


FORMAT_SIZES = {"landscape": (1280, 720), "vertical": (720, 1280),
                "square": (1080, 1080)}


def word_caption_filter(tmpdir, i, line, dur, font, width, height,
                        fontsize=None):
    """Word-synced narration caption (USER-LOCKED style, 9 Dec 2026).

    SMALL caption chunks in WHITE, at the BOTTOM of the screen
    (horizontally centred), bold, on a black box (so it reads on
    white snow and on dark scenes alike); the word being spoken
    right now in YELLOW, shown only in its word window. Word
    windows split the spoken duration proportional to word length.
    The line starts at the segment's start (local t=0): narration
    lines are placed at their beat's start in the plan. Returns the
    drawtext filter additions (leading commas included). Positions
    are measured with PIL on the SAME font file/size that drawtext
    uses, so each word sits exactly where it belongs.

    GHOST FIX (8 Dec 2026): the first version drew the full white
    line underneath and the yellow word on top of it — the white
    word showed through around the yellow glyphs' antialiased
    edges, so the spoken word looked doubled. Now NO white word is
    ever drawn under the yellow word: each white word is enabled
    for the whole spoken window EXCEPT its own word window, and the
    black box is a separate drawbox per chunk (not part of the
    white text), so the background stays one continuous box.

    PLACEMENT FIX (8 Dec 2026, user order): the first version put
    the block in the VERTICAL CENTRE of the frame, where it covered
    the speaker's face — the user rightly rejected it. Captions now
    sit at the bottom so no block ever covers the picture.

    SIZE FIX (8 Dec 2026, user decision — "style 2 slightly
    bigger", reference still demo-real/caption-var2-big.jpg): the
    width-filling two-line caption was still rejected as
    "badi-badi lines" (big/long lines). Captions are now ONE line
    of at most FOUR words at a time, fontsize 23 at 720p, scaled
    proportionally to frame height. A chunk that would be wider
    than width-160 is split further so it always fits.

    LOCK (9 Dec 2026): the user approved the rebuilt sample
    (demo-real/sample-music-voice-v2.mp4) and ordered this style
    locked as the tool default for narration captions. Do not
    enlarge it, add a second line, move it from the bottom, or let
    transcript-caption presets override it without a new explicit
    user decision.
    """
    from PIL import ImageFont
    words = line.split()
    if not words or dur <= 0:
        return ""
    if fontsize is None:
        fontsize = round(
            NARRATION_CAPTION_STYLE["fontsize_at_720p"] * height / 720)
    fontsize = max(1, int(fontsize))
    max_w = max(1, width - 160)  # 80 px margins each side
    ft = ImageFont.truetype(font, fontsize)
    # Safety for a single very long word: shrink only if that word
    # alone cannot fit inside the allowed caption width.
    while fontsize > 1 and max(ft.getlength(w) for w in words) > max_w:
        fontsize -= 1
        ft = ImageFont.truetype(font, fontsize)
    space_w = ft.getlength(" ")
    # Sequential chunks of at most four words, split earlier when
    # the measured chunk would exceed the allowed width.
    lines = []
    cur, cur_w = [], 0.0
    for w in words:
        ww = ft.getlength(w)
        add = ww if not cur else space_w + ww
        if cur and (len(cur) >= NARRATION_CAPTION_STYLE["max_words"]
                    or cur_w + add > max_w):
            lines.append(cur)
            cur, cur_w = [w], ww
        else:
            cur.append(w)
            cur_w += add
    if cur:
        lines.append(cur)
    ascent, descent = ft.getmetrics()
    text_h = ascent + descent
    line_h = text_h + 28  # text + box padding + small gap
    # Word windows: duration proportional to word length.
    total = sum(len(w) for w in words)
    windows = []
    t = 0.0
    for w in words:
        wd = dur * len(w) / total
        windows.append((w, t, t + wd))
        t += wd
    fpath = ff_escape_path(font)
    vf = ""
    wi = 0  # index into windows, in reading order
    # One-line chunks of at most four words, bottom-anchored
    # (see PLACEMENT FIX and SIZE FIX above).
    bottom_margin = round(48 * height / 720)
    for lwords in lines:
        nwords = len(lwords)
        cws = windows[wi][1]
        cwe = windows[wi + nwords - 1][2]
        chunk_h = line_h - 4
        cy0 = height - chunk_h - bottom_margin
        line_text = " ".join(lwords)
        lw = ft.getlength(line_text)
        x0 = (width - lw) / 2
        y = cy0
        # One continuous black box behind the whole chunk.
        vf += (f",drawbox=x={x0 - 12:.1f}:y={y - 12}:w={lw + 24:.1f}:"
               f"h={text_h + 24}:color=black@0.6:t=fill:"
               f"enable='between(t,{cws:.2f},{cwe:.2f})'")
        px = x0
        for k, w in enumerate(lwords):
            wtext, ws, we = windows[wi]
            wi += 1
            assert wtext == w
            # White word: visible in the chunk window EXCEPT
            # its own word window, when the yellow word replaces
            # it. It is never drawn underneath the yellow word.
            if ws <= cws + 0.01:
                wen = f"between(t,{we:.2f},{cwe:.2f})"
            elif we >= cwe - 0.01:
                wen = f"between(t,{cws:.2f},{ws:.2f})"
            else:
                wen = (f"between(t,{cws:.2f},{ws:.2f})"
                       f"+between(t,{we:.2f},{cwe:.2f})")
            wf = tmpdir / f"wwhite{i}_{wi}.txt"
            wf.write_text(w, encoding="utf-8")
            vf += (f",drawtext=fontfile={fpath}:textfile={ff_escape_path(wf)}:"
                   f"fontsize={fontsize}:fontcolor=white:borderw=2:bordercolor=black:"
                   f"x={px:.1f}:y={y}:enable='{wen}'")
            yf = tmpdir / f"wword{i}_{wi}.txt"
            yf.write_text(w, encoding="utf-8")
            vf += (f",drawtext=fontfile={fpath}:textfile={ff_escape_path(yf)}:"
                   f"fontsize={fontsize}:fontcolor=yellow:borderw=2:bordercolor=black:"
                   f"x={px:.1f}:y={y}:enable='between(t,{ws:.2f},{we:.2f})'")
            px += ft.getlength(w) + (space_w if k < len(lwords) - 1 else 0)
    return vf


def render(src, kept, cues, out, commentary_audio=None,
           output_format="landscape", source_size=None,
           captions=True, commentary=True, commentary_mode="full",
           language="en", mute_original=False,
           music_path=None, music_on=True, caption_style=None,
           music_category=None, sfx_on=True,
           pip_image=None, pip_size=25, pip_position="bottom-right",
           reaction_clip=None, reaction_clips=None, reaction_size=28,
           reaction_position="bottom-right", quality="720",
           visual_variation=False, encode_preset="medium",
           word_captions=None):
    quality_dims = {
        ("landscape", "720"): (1280, 720), ("landscape", "1080"): (1920, 1080),
        ("landscape", "1440"): (2560, 1440), ("landscape", "2160"): (3840, 2160),
        ("vertical", "720"): (720, 1280), ("vertical", "1080"): (1080, 1920),
        ("vertical", "1440"): (1440, 2560), ("vertical", "2160"): (2160, 3840),
        ("square", "720"): (720, 720), ("square", "1080"): (1080, 1080),
        ("square", "1440"): (1440, 1440), ("square", "2160"): (2160, 2160),
    }
    if output_format == "source" and source_size:
        width, height = source_size
    else:
        width, height = quality_dims.get((output_format, str(quality)),
                                         FORMAT_SIZES.get(output_format, (1280, 720)))
    # A source with NO audio stream must still render: segment
    # audio becomes generated silence instead of [0:a] (which
    # fails the whole encode). Voice/music mixing later then
    # always has a main audio track to sit on.
    try:
        _src_info = probe(src)
        src_has_audio = any(st["codec_type"] == "audio"
                            for st in _src_info["streams"])
    except Exception:
        src_has_audio = True
    cstyle = resolve_caption_style(caption_style)
    font = find_font(cstyle.get("font", "bold"))
    # Narration captions are user-locked (9 Dec 2026): always bold,
    # never resized/recoloured/moved by transcript-caption presets.
    narration_font = find_font(NARRATION_CAPTION_STYLE["font"]) or font
    # Work files live beside the output, NOT in /tmp: /tmp is a
    # 512 MB tmpfs here and a long video's segments + merges fill
    # it mid-render ("No space left on device" killed the Sintel
    # merge at 38/40). The output disk is the big one.
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="smartcut-",
                                   dir=str(out_path.parent)))
    parts, labels_v, labels_a = [], [], []
    fade = 0.4
    for i, s in enumerate(kept):
        seg_dur = s["end"] - s["start"]
        # Blur-fill reframing: works for landscape, vertical (Shorts)
        # and square output from any input shape, without stretching.
        # INPUT SEEK (speed, 8 Dec 2026): the segment ffmpeg call
        # gets "-ss <start>" BEFORE "-i", so it seeks to the nearest
        # keyframe and decodes forward to the exact start instead of
        # decoding the whole file from 0 and throwing the head away
        # (the old trim-only form decoded ~200s of source for a
        # late segment). The trim/atrim below are therefore 0-based.
        # Verified frame-identical on Sintel beat 19: video PSNR
        # inf, audio framemd5 identical, same duration — the seek
        # is accurate, nothing is lost or shifted.
        vf = (f"[0:v]trim=start=0:end={seg_dur:.3f},"
              f"setpts=PTS-STARTPTS,split=2[bg{i}][fg{i}];"
              f"[bg{i}]scale={width}:{height}:force_original_aspect_ratio=increase,"
              f"crop={width}:{height},gblur=sigma=24,"
              f"eq=brightness=-0.08:saturation=0.85[bgi{i}];"
              f"[fg{i}]scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"eq=contrast=1.05:saturation=1.08[fgi{i}];"
              f"[bgi{i}][fgi{i}]overlay=(W-w)/2:(H-h)/2")
        # Reframing keyframes: gentle push-in, stronger on alternate parts.
        zoom = "0.05" if i % 2 == 1 else "0.03"
        vf += (f",crop=w='iw*(1-{zoom}*min(t/3,1))':h='ih*(1-{zoom}*min(t/3,1))'"
               f":x='(iw-ow)/2':y='(ih-oh)/2',scale={width}:{height},"
               f"fps=30,settb=1/30,format=yuv420p")
        if visual_variation:
            # Subtle pixel variation: 2% crop + tiny hue shift. Keeps
            # content/quality; does not remove copyright.
            vf += (f",crop=iw*0.98:ih*0.98,scale={width}:{height},hue=h=1")
        if font:
            fpath = ff_escape_path(font)
            # No "Part N - reason" label is ever burned into a
            # deliverable: it is internal tool jargon ("opening
            # beat trimmed", "continuous sequence kept whole") and
            # it confused the viewer on the Sintel v3 cut (8 Dec
            # 2026). Segment numbers stay in the EDL/plan only.
            # And no card at all when the beat has no narration
            # line: without one the card fell back to the generic
            # "My take: this part matters..." template, which is
            # never spoken and matches nothing on screen (Sintel
            # v3 beats 11/30/37, 8 Dec 2026). The card previews
            # the spoken line, so no line means no card.
            wc = (word_captions[i]
                  if word_captions is not None and i < len(word_captions)
                  else None)
            if word_captions is not None:
                # Word-synced narration caption REPLACES the old
                # top-left yellow card (USER-LOCKED style, 9 Dec
                # 2026): small bottom chunks, one line, max four
                # words, white on a black box; spoken word yellow.
                # No card at all.
                if wc and wc.get("line") and wc.get("dur") and narration_font:
                    vf += word_caption_filter(tmpdir, i, wc["line"],
                                             float(wc["dur"]),
                                             narration_font,
                                             width, height)
            elif (commentary and s.get("narration")
                    and (commentary_mode == "full" or s.get("high_moment"))):
                card = tmpdir / f"card{i}.txt"
                # Story narration lines are long; wrap them so the
                # card fits the frame (max 3 lines — the full line
                # is in the voiceover, the card only previews it).
                card_lines = textwrap.wrap(
                    commentary_line(i, s, language), 60)[:3]
                card.write_text("\n".join(card_lines), encoding="utf-8")
                vf += (f",drawtext=fontfile={fpath}:textfile={ff_escape_path(card)}:"
                       f"fontsize=28:fontcolor=yellow:borderw=2:bordercolor=black:"
                       f"x=36:y=36:enable='between(t,0.2,2.4)'")
            # Captions from transcript cues inside this segment.
            # Never burn the original dialogue as subtitles when
            # the original audio is muted: the viewer reads words
            # for speech that is not playing (Sintel v3, 8 Dec
            # 2026 — the old man's muted lines appeared on screen
            # while the narration said something else).
            ci = 0
            # One caption layer per beat: a locked narration caption
            # replaces transcript cues on that beat instead of
            # stacking two bottom captions over each other.
            for c in (cues if captions and not mute_original and not wc
                      else []):
                if c["end"] <= s["start"] or c["start"] >= s["end"]:
                    continue
                ls = max(0.0, c["start"] - s["start"])
                le = min(seg_dur, c["end"] - s["start"])
                if le - ls < 0.3 or ci >= 6:
                    continue
                cap = tmpdir / f"cap{i}_{ci}.txt"
                cap.write_text(c["text"][:90], encoding="utf-8")
                cap_y = {"bottom": "h-120", "top": "90",
                         "center": "(h-text_h)/2"}.get(cstyle["position"], "h-120")
                box = (":box=1:boxcolor=black@0.55:boxborderw=8"
                       if cstyle["box"] else "")
                vf += (f",drawtext=fontfile={fpath}:textfile={ff_escape_path(cap)}:"
                       f"fontsize={int(cstyle['size'])}:fontcolor={cstyle['color']}:"
                       f"borderw=2:bordercolor=black{box}:"
                       f"x=(w-text_w)/2:y={cap_y}:enable='between(t,{ls:.2f},{le:.2f})'")
                ci += 1
        vf += f"[v{i}]"
        parts.append(vf)
        mute = ",volume=0" if mute_original else ""
        if src_has_audio:
            parts.append(f"[0:a]atrim=start=0:end={seg_dur:.3f},"
                         f"asetpts=PTS-STARTPTS,aresample=48000,highpass=f=70{mute}[a{i}]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,"
                         f"atrim=start=0:end={seg_dur:.3f},"
                         f"asetpts=PTS-STARTPTS[a{i}]")
        labels_v.append(f"v{i}")
        labels_a.append(f"a{i}")
    n = len(kept)
    # loudnorm on pure silence yields NaN samples; skip it when muted.
    # Final audio is ALWAYS stereo 48kHz: loudnorm upsamples to 96kHz
    # on its own (the Sintel cut came out 96kHz 5.1 and sounded
    # wrong/fast on a phone), and 5.1 dialogue does not fold down
    # cleanly on phone speakers. Downmix at the very end only.
    final_audio = ("aresample=48000,aformat=channel_layouts=stereo"
                   if mute_original else
                   "loudnorm=I=-14:TP=-1.5,aresample=48000,"
                   "aformat=channel_layouts=stereo")
    # Render each segment on its own, then merge pairwise with one
    # xfade at a time. A single chained-xfade graph fails on some
    # ffmpeg builds; two-input merges are widely compatible.
    seg_files = []
    for i in range(n):
        seg_filter = parts[2 * i] + ";" + parts[2 * i + 1]
        seg_out = tmpdir / f"seg{i}.mp4"
        if n == 1:
            seg_filter += f";[{labels_a[0]}]{final_audio}[aout]"
            amap = "[aout]"
        else:
            amap = f"[{labels_a[i]}]"
        # "-ss <start>" before "-i": input seek (see note at the
        # trim above). Accurate seek lands exactly on the segment
        # start; verified frame-identical, 8 Dec 2026.
        # "-pix_fmt yuv420p" on EVERY libx264 encode (segments,
        # merges, overlay): the filter chain's format=yuv420p is
        # not enough — drawtext/hue appended after it renegotiate
        # the format and x264 then writes High 4:4:4 Predictive,
        # which Android phones cannot decode ("can't load media"
        # on the Sintel v5 cut, 8 Dec 2026). The encoder-level
        # pix_fmt is the guarantee; do not remove it.
        run(["ffmpeg", "-y", "-ss", f"{kept[i]['start']:.3f}", "-i", str(src),
             "-filter_complex", seg_filter,
             "-map", f"[{labels_v[i]}]", "-map", amap,
             "-c:v", "libx264", "-preset", encode_preset, "-crf", "18", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(seg_out)])
        seg_files.append(seg_out)
    # Merge in a TREE, not a linear chain: the old chain re-encoded
    # the whole accumulated video at every join, so a 40-join build
    # took tens of minutes and a 400s build would take hours. Each
    # merge is still one two-input xfade (the compatible form), but
    # total encoded work is ~L*log2(n) instead of ~L*n/2. Only the
    # root (final) merge applies final_audio.
    level = seg_files
    merge_no = 0
    while len(level) > 1:
        nxt = []
        for j in range(0, len(level) - 1, 2):
            first, second = level[j], level[j + 1]
            first_dur = float(probe(first)["format"]["duration"])
            # Keep offset+duration strictly inside the first input:
            # exact-boundary offsets fail on some ffmpeg builds.
            xoff = max(0.0, first_dur - fade - 0.034)
            last = len(level) == 2 and j == 0
            audio_tail = (f"[ax]{final_audio}[aout]" if last
                          else "[ax]aresample=48000[aout]")
            merge_no += 1
            merged = tmpdir / f"merge{merge_no}.mp4"
            run(["ffmpeg", "-y", "-i", str(first), "-i", str(second),
                 "-filter_complex",
                 f"[0:v]settb=1/30[v0];[1:v]settb=1/30[v1];"
                 f"[v0][v1]xfade=transition=fade:duration={fade}:offset={xoff:.3f}[vout];"
                 f"[0:a][1:a]acrossfade=d={fade}[ax];{audio_tail}",
                 "-map", "[vout]", "-map", "[aout]",
                 "-c:v", "libx264", "-preset", encode_preset, "-crf", "18", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "160k",
                 "-movflags", "+faststart", str(merged)])
            nxt.append(merged)
        if len(level) % 2 == 1:
            nxt.append(level[-1])
        level = nxt
    shutil.move(str(level[0]), str(out))
    if commentary_audio:
        mixed = out.with_name(out.stem + "-mixed.mp4")
        run(["ffmpeg", "-y", "-i", str(out), "-i", str(commentary_audio),
             "-filter_complex",
             "[0:a]volume=0.35[bg];[1:a]aresample=48000,volume=1.0[vo];"
             "[bg][vo]amix=inputs=2:duration=first:dropout_transition=0,"
             "loudnorm=I=-14:TP=-1.5,aresample=48000,"
             "aformat=channel_layouts=stereo[aout]",
             "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
             "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
             str(mixed)])
        mixed.replace(out)
    # Background music + transition SFX (user order, 8 Dec 2026):
    # a voiceover never plays dry — the built-in bed for the
    # content category sits UNDER the voice, sidechain-ducked so
    # the voice stays prominent (standing rule), with a soft
    # whoosh at beat transitions and a soft rise into high
    # moments. A user-supplied music file still wins over the
    # built-in bed; with no voiceover and no user file, nothing
    # is added (plain edits stay exactly as before).
    bed = None
    if music_on:
        if music_path and Path(music_path).is_file():
            bed = Path(music_path)
        elif commentary_audio:
            # Any voiceover (generated TTS or the user's own
            # recorded voice) carries the built-in bed under it.
            bed = music_bed_path(resolve_category(music_category))
    sfx_events = []  # (time, file, volume) — subtle, voice on top
    if sfx_on and commentary_audio and len(kept) > 1:
        whoosh, rise, chime = (sfx_path("whoosh"), sfx_path("rise"),
                               sfx_path("chime"))
        t_acc = 0.0
        for i, s in enumerate(kept):
            if s.get("high_moment"):
                if i > 0 and rise:
                    sfx_events.append((max(0.0, t_acc - 1.2), rise, 0.30))
                if chime:
                    sfx_events.append((t_acc, chime, 0.22))
            elif i > 0 and whoosh:
                sfx_events.append((max(0.0, t_acc - 0.45), whoosh, 0.35))
            t_acc += (s["end"] - s["start"]) - (fade if i < len(kept) - 1 else 0)
    if bed or sfx_events:
        mixed = out.with_name(out.stem + "-music.mp4")
        cmd = ["ffmpeg", "-y", "-i", str(out)]
        filters, mix_labels, idx = [], [], 1
        if bed:
            cmd += ["-stream_loop", "-1", "-i", str(bed)]
            filters.append(
                "[0:a]asplit=2[main][sc];"
                f"[{idx}:a]aresample=48000,volume=0.30[mus];"
                "[mus][sc]sidechaincompress=threshold=0.02:ratio=8:"
                "attack=20:release=300[duck]")
            mix_labels.append("duck")
            idx += 1
        else:
            filters.append("[0:a]anull[main]")
        for t_sfx, sfx_file, sfx_vol in sfx_events:
            cmd += ["-i", str(sfx_file)]
            ms = int(t_sfx * 1000)
            filters.append(
                f"[{idx}:a]aresample=48000,volume={sfx_vol},"
                f"adelay={ms}|{ms}[sfx{idx}]")
            mix_labels.append(f"sfx{idx}")
            idx += 1
        filters.append(
            "[main]" + "".join(f"[{l}]" for l in mix_labels)
            + f"amix=inputs={1 + len(mix_labels)}:duration=first:"
              "dropout_transition=0,alimiter=limit=0.95,"
              "loudnorm=I=-14:TP=-1.5,aresample=48000,"
              "aformat=channel_layouts=stereo[aout]")
        cmd += ["-filter_complex", ";".join(filters),
                "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                str(mixed)]
        run(cmd)
        mixed.replace(out)
    # Picture-in-picture + reaction overlays (optional value layers).
    # Reaction clips ROTATE: each high moment gets the next clip
    # in the category list instead of the same first clip every
    # time, and reaction audio is mixed low under the main audio
    # during its window (it was previously dropped entirely).
    pip_ok = pip_image and Path(pip_image).is_file()
    clips = [c for c in (reaction_clips or
                         ([reaction_clip] if reaction_clip else []))
             if c and Path(c).is_file()]
    if pip_ok or clips:
        positions = {"bottom-right": "W-w-24:H-h-24",
                     "top-right": "W-w-24:24",
                     "bottom-left": "24:H-h-24",
                     "top-left": "24:24",
                     "center": "(W-w)/2:(H-h)/2"}
        cmd = ["ffmpeg", "-y", "-i", str(out)]
        filters, cur, idx = [], "0:v", 1
        if pip_ok:
            cmd += ["-loop", "1", "-i", str(pip_image)]
            pw = max(80, int(width * pip_size / 100))
            filters.append(f"[{idx}:v]scale={pw}:-2[pip]")
            filters.append(f"[{cur}][pip]overlay={positions.get(pip_position, positions['bottom-right'])}:shortest=1[v{idx}]")
            cur, idx = f"v{idx}", idx + 1
        react_audio_labels = []
        if clips:
            # High-moment windows in output time, clip assigned in
            # rotation order.
            windows, t_acc = [], 0.0
            for s in kept:
                seg_dur = s["end"] - s["start"]
                if s.get("high_moment"):
                    windows.append((t_acc, t_acc + min(seg_dur, 3)))
                t_acc += seg_dur - (fade if s is not kept[-1] else 0)
            if not windows:
                windows = [(0.0, 3.0)]
            rw = max(80, int(width * reaction_size / 100))
            # One looped input per distinct clip actually used.
            used = []
            for wi in range(len(windows)):
                c = clips[wi % len(clips)]
                if c not in used:
                    used.append(c)
            clip_input = {}
            for c in used:
                cmd += ["-stream_loop", "-1", "-i", str(c)]
                clip_input[c] = idx
                filters.append(f"[{idx}:v]scale={rw}:-2[react{idx}]")
                idx += 1
            for wi, (w0, w1) in enumerate(windows):
                c = clips[wi % len(clips)]
                ci = clip_input[c]
                filters.append(
                    f"[{cur}][react{ci}]overlay="
                    f"{positions.get(reaction_position, positions['bottom-right'])}"
                    f":shortest=1:enable='between(t,{w0:.2f},{w1:.2f})'[v{idx}]")
                cur, idx = f"v{idx}", idx + 1
            # Reaction audio, gated to its windows, low under main.
            for c in used:
                ci = clip_input[c]
                try:
                    cinfo = probe(c)
                    has_a = any(st["codec_type"] == "audio"
                                for st in cinfo["streams"])
                except Exception:
                    has_a = False
                if not has_a:
                    continue
                wins = [w for wi, w in enumerate(windows)
                        if clips[wi % len(clips)] == c]
                gate = "+".join(f"between(t,{a:.2f},{b:.2f})"
                                for a, b in wins)
                filters.append(
                    f"[{ci}:a]aresample=48000,"
                    f"volume='if({gate},0.15,0)':eval=frame[ra{ci}]")
                react_audio_labels.append(f"ra{ci}")
        overlaid = out.with_name(out.stem + "-overlay.mp4")
        if react_audio_labels:
            filters.append(
                "[0:a]aresample=48000[maina];[maina]"
                + "".join(f"[{l}]" for l in react_audio_labels)
                + f"amix=inputs={1 + len(react_audio_labels)}:"
                  "duration=first:dropout_transition=0,"
                  "alimiter=limit=0.95,aresample=48000,"
                  "aformat=channel_layouts=stereo[aout]")
            amap, acodec = "[aout]", ["-c:a", "aac", "-b:a", "160k"]
        else:
            amap, acodec = "0:a", ["-c:a", "copy"]
        cmd += ["-filter_complex", ";".join(filters),
                "-map", f"[{cur}]", "-map", amap,
                "-c:v", "libx264", "-preset", encode_preset, "-crf", "18", "-pix_fmt", "yuv420p",
                *acodec, "-movflags", "+faststart", str(overlaid)]
        run(cmd)
        overlaid.replace(out)
    # Return the work dir so a driver can probe the rendered
    # segments (e.g. to measure their true durations and correct
    # narration placement against AAC-priming drift). Callers that
    # ignore the return value are unaffected.
    return tmpdir


def qc_report(path):
    info = probe(path)
    dur = float(info["format"]["duration"])
    r = run(["ffmpeg", "-i", str(path), "-af", "volumedetect",
             "-f", "null", "-"], check=False)
    mean = re.search(r"mean_volume:\s*([-\d.]+)", r.stderr)
    mx = re.search(r"max_volume:\s*([-\d.]+)", r.stderr)
    r2 = run(["ffmpeg", "-i", str(path), "-vf", "blackdetect=d=0.5:pix_th=0.10",
              "-f", "null", "-"], check=False)
    blacks = len(re.findall(r"black_start", r2.stderr))
    vstream = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
    return {"duration": round(dur, 2),
            "width": vstream.get("width"), "height": vstream.get("height"),
            "mean_volume_db": float(mean.group(1)) if mean else None,
            "max_volume_db": float(mx.group(1)) if mx else None,
            "black_segments": blacks,
            "has_audio": any(s["codec_type"] == "audio" for s in info["streams"]),
            "has_video": any(s["codec_type"] == "video" for s in info["streams"])}


def srt_time(t):
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def system_profile():
    """Check this machine and pick a safe encode preset."""
    import os
    cores = os.cpu_count() or 2
    preset = "veryfast" if cores <= 4 else "medium"
    return {"cpu_cores": cores, "encode_preset": preset,
            "parallel_builds": 1}


def download_link(url, quality="720", out_dir=None):
    """Download a video from a link at the chosen quality via yt-dlp.

    Only for videos the user owns or has permission to use.
    Returns (path, status): ok / invalid-url / unavailable / failed.
    """
    import shutil
    url = str(url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None, "invalid-url"
    out_dir = Path(out_dir or "downloads")
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = f"bv*[height<={quality}]+ba/b[height<={quality}]/b"
    # Prefer the bundled yt_dlp library API: it works inside the frozen
    # portable exe, where "python -m yt_dlp" cannot run.
    try:
        import yt_dlp
        opts = {"format": fmt, "merge_output_format": "mp4",
                "outtmpl": str(out_dir / "%(title).60s.%(ext)s"),
                "quiet": True, "no_warnings": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        files = sorted(out_dir.glob("*.mp4"),
                       key=lambda p: p.stat().st_mtime)
        if files:
            return str(files[-1]), "ok"
        return None, "failed"
    except ImportError:
        pass
    except Exception:
        return None, "failed"
    exe = shutil.which("yt-dlp")
    if not exe:
        return None, "unavailable"
    cmd = [exe, "-f", fmt, "--merge-output-format", "mp4",
           "-o", str(out_dir / "%(title).60s.%(ext)s"), url]
    r = run(cmd, check=False)
    files = sorted(out_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime)
    if r.returncode == 0 and files:
        return str(files[-1]), "ok"
    return None, "failed"



def _apply_measured_caption_durations(word_caps, kept, commentary_points,
                                      tts_dir):
    """Replace estimated caption durations with measured TTS line
    durations when the per-line wavs exist (tts-01.wav ... in
    commentary-point order)."""
    if not word_caps or not tts_dir:
        return word_caps
    for pi, point in enumerate(commentary_points):
        idx = point["part"] - 1
        if idx >= len(word_caps) or not word_caps[idx]:
            continue
        wav = Path(tts_dir) / f"tts-{pi+1:02d}.wav"
        if not wav.is_file():
            continue
        try:
            dur = float(probe(wav)["format"]["duration"])
        except Exception:
            continue
        seg_dur = kept[idx]["end"] - kept[idx]["start"]
        if dur > 0:
            word_caps[idx]["dur"] = round(min(seg_dur, dur), 3)
    return word_caps


def _extract_voice_segments(voice_audio, windows, out_path):
    """Cut voiceover pieces for the highlight reel and re-time
    them onto the highlight timeline. windows: [(src_start, dur,
    dst_start)]. Returns path or None. The full-length voice
    track must never be laid over the highlight as-is: its lines
    would land on the wrong pictures."""
    if not voice_audio or not windows:
        return None
    inputs, filters, labels = [], [], []
    for i, (src_start, dur, dst_start) in enumerate(windows):
        inputs += ["-i", str(voice_audio)]
        ms = int(dst_start * 1000)
        filters.append(
            f"[{i}:a]atrim=start={src_start:.3f}:end={src_start + dur:.3f},"
            f"asetpts=PTS-STARTPTS,aresample=48000,"
            f"adelay={ms}|{ms}[hv{i}]")
        labels.append(f"hv{i}")
    filters.append("".join(f"[{l}]" for l in labels)
                   + f"amix=inputs={len(labels)}:duration=longest:"
                     "dropout_transition=0[aout]")
    r = run(["ffmpeg", "-y", *inputs, "-filter_complex",
             ";".join(filters), "-map", "[aout]", str(out_path)],
            check=False)
    if r.returncode != 0 or not Path(out_path).is_file():
        return None
    return str(out_path)


def build(input_path, out_path, target=None, aggressiveness="medium",
          transcript=None, commentary_audio=None, rights_basis="own",
          source_credit="", output_format="landscape",
          captions=True, commentary=True, commentary_mode="full",
          language="en", mute_original=False,
          music_path=None, music_on=True, highlight=True,
          caption_style=None, tts_engine="none",
          voice_gender="female", clone_sample=None, clone_consent=False,
          voice_style="female-clear",
          pip_on=False, pip_image=None, pip_size=25,
          pip_position="bottom-right", reaction_on=False,
          reaction_category="funny", reaction_library=None,
          reaction_size=28, reaction_position="bottom-right",
          quality="720", visual_variation=False, encode_preset=None,
          narration=None, category=None, voice_category=None,
          music_category=None, sfx_on=True):
    src = Path(input_path)
    if output_format not in ("landscape", "vertical", "square", "source"):
        raise ValueError(f"unknown output_format: {output_format}")
    if commentary_mode not in ("full", "highlights"):
        raise ValueError(f"unknown commentary_mode: {commentary_mode}")
    if language not in LANGUAGES:
        raise ValueError(f"unknown language: {language}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    plan = analyze(src, target=target, aggressiveness=aggressiveness,
                   transcript=transcript,
                   frames_dir=out.parent / (out.stem + "-frames"))
    duration = plan["input_duration"]
    cues = plan["cues"]
    kept, removed = plan["kept"], plan["removed"]
    # Scene-matched story narration (dict beat-index -> line, or
    # a list aligned with kept): stamped onto the beats so the
    # voiceover, the on-screen card and the captions all say
    # exactly what is on screen at that moment.
    if narration:
        for i, s in enumerate(kept):
            line = (narration.get(i) if isinstance(narration, dict)
                    else (narration[i] if i < len(narration) else None))
            if line:
                s["narration"] = line
    source_size = tuple(plan["source_size"]) if plan["source_size"] else None
    plan_path = out.with_name(out.stem + "-plan.json")
    plan_public = {k: v for k, v in plan.items() if k != "cues"}
    plan_path.write_text(json.dumps(plan_public, indent=2), encoding="utf-8")
    fade = 0.4
    t_out, commentary_points, srt_lines = 0.0, [], []
    for i, s in enumerate(kept):
        seg_dur = s["end"] - s["start"]
        line = commentary_line(i, s, language)
        if commentary and (commentary_mode == "full" or s.get("high_moment")):
            commentary_points.append({"part": i + 1, "output_time": round(t_out, 2),
                               "source_range": [round(s["start"], 2), round(s["end"], 2)],
                               "draft_line": line, "reason": s["reason"],
                               "high_moment": bool(s.get("high_moment"))})
        if captions:
            srt_lines.append(f"{i+1}\n{srt_time(t_out)} --> {srt_time(t_out + min(seg_dur, 3))}\n{line}\n")
        t_out += seg_dur - (fade if i < len(kept) - 1 else 0)
    tts_status = "off"
    voice_audio = commentary_audio
    if commentary and tts_engine in ("system", "clone") and not commentary_audio:
        track, tts_status = synthesize_tts(
            commentary_points, out.parent / (out.stem + "-tts"),
            language=language, voice_gender=voice_gender,
            clone_sample=clone_sample if tts_engine == "clone" else None,
            clone_consent=clone_consent, voice_style=voice_style,
            category=voice_category or category)
        if track:
            voice_audio = str(track)
    reaction_clip, reaction_status = None, "off"
    reaction_clips = []
    if reaction_on:
        lib = Path(reaction_library) if reaction_library else APP_DIR / "reactions"
        if not lib.is_dir():
            lib = out.parent / "Reactions"
        cat_dir = lib / reaction_category
        clips = sorted([p for p in cat_dir.glob("*")
                        if p.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv")]) \
            if cat_dir.is_dir() else []
        if clips:
            # Rotate by source name: different videos start on a
            # different clip, same video stays reproducible, and
            # render() cycles the list across high moments.
            import hashlib
            start = int(hashlib.md5(src.name.encode()).hexdigest(), 16) % len(clips)
            ordered = clips[start:] + clips[:start]
            reaction_clips = [str(c) for c in ordered]
            reaction_clip, reaction_status = reaction_clips[0], "ok"
        else:
            reaction_status = "no-clips-in-library"
    pip_status = "off"
    if pip_on:
        pip_status = "ok" if pip_image and Path(pip_image).is_file() else "no-image"
    # LOCKED narration captions (user-locked style, 9 Dec 2026)
    # in EVERY normal build with a voiceover — UI, CLI and bulk
    # all come through build(), so wiring it here wires it
    # everywhere. Previously build() never passed word_captions
    # and normal builds silently had no locked captions at all.
    word_caps = None
    if captions and commentary and voice_audio:
        word_caps = narration_word_captions(
            kept, commentary=True, commentary_mode=commentary_mode,
            language=language)
        word_caps = _apply_measured_caption_durations(
            word_caps, kept, commentary_points,
            out.parent / (out.stem + "-tts"))
    render(src, kept, cues, out, commentary_audio=voice_audio,
           word_captions=word_caps,
           output_format=output_format, source_size=source_size,
           captions=captions, commentary=commentary,
           commentary_mode=commentary_mode, language=language,
           mute_original=mute_original,
           music_path=music_path, music_on=music_on,
           music_category=music_category or category, sfx_on=sfx_on,
           caption_style=caption_style,
           pip_image=pip_image if pip_on else None,
           pip_size=pip_size, pip_position=pip_position,
           reaction_clip=reaction_clip, reaction_clips=reaction_clips,
           reaction_size=reaction_size,
           reaction_position=reaction_position, quality=quality,
           visual_variation=visual_variation,
           encode_preset=encode_preset or system_profile()["encode_preset"])
    highlight_path = None
    if highlight:
        high_idx = [i for i, s in enumerate(kept)
                    if s.get("high_moment")] or list(range(min(3, len(kept))))
        total, chosen_idx = 0.0, []
        for i in high_idx:
            if total >= 90:
                break
            chosen_idx.append(i)
            total += kept[i]["end"] - kept[i]["start"]
        chosen = [kept[i] for i in chosen_idx]
        if chosen:
            highlight_path = out.with_name(out.stem + "-highlight.mp4")
            # Highlight carries the SAME layers as the main build:
            # voice (re-timed to the chosen beats, never the raw
            # full-length track), locked word captions, music +
            # ducking + SFX, PiP and rotating reactions. It
            # previously dropped all of them.
            point_by_part = {pt["part"] - 1: pt
                             for pt in commentary_points}
            windows, t_hl = [], 0.0
            for pos, i in enumerate(chosen_idx):
                seg_dur = kept[i]["end"] - kept[i]["start"]
                pt = point_by_part.get(i)
                if pt is not None:
                    windows.append((pt["output_time"], seg_dur, t_hl))
                t_hl += seg_dur - (fade if pos < len(chosen) - 1 else 0)
            hl_voice = _extract_voice_segments(
                voice_audio, windows,
                out.parent / (out.stem + "-highlight-voice.wav"))
            hl_caps = None
            if captions and commentary and hl_voice:
                hl_caps = narration_word_captions(
                    chosen, commentary=True, commentary_mode="full",
                    language=language)
                # Measured durations from the main build's lines.
                if word_caps:
                    for pos, i in enumerate(chosen_idx):
                        if hl_caps and hl_caps[pos] and word_caps[i]:
                            hl_caps[pos]["dur"] = word_caps[i]["dur"]
            render(src, chosen, cues, highlight_path,
                   commentary_audio=hl_voice,
                   word_captions=hl_caps,
                   output_format=output_format, source_size=source_size,
                   captions=captions, commentary=commentary,
                   commentary_mode="highlights", language=language,
                   mute_original=mute_original,
                   music_path=music_path, music_on=music_on,
                   music_category=music_category or category,
                   sfx_on=sfx_on,
                   caption_style=caption_style, quality=quality,
                   pip_image=pip_image if pip_on else None,
                   pip_size=pip_size, pip_position=pip_position,
                   reaction_clip=reaction_clip,
                   reaction_clips=reaction_clips,
                   reaction_size=reaction_size,
                   reaction_position=reaction_position,
                   visual_variation=visual_variation,
                   encode_preset=encode_preset or system_profile()["encode_preset"])
    qc = qc_report(out)
    edl_path = out.with_name(out.stem + "-edl.json")
    edl = {"tool": "SkillNova SmartCut", "version": VERSION,
           "input": str(src), "input_duration": round(duration, 2),
           "output": str(out), "output_duration": qc["duration"],
           "output_format": output_format,
           "output_size": [qc.get("width"), qc.get("height")],
           "rights_basis": rights_basis, "source_credit": source_credit,
           "kept": kept, "removed": removed,
           "captions_on": captions, "commentary_on": commentary,
           "narration_word_captions": bool(word_caps),
           "commentary_mode": commentary_mode, "language": language,
           "mute_original": mute_original, "music_on": music_on,
           "category": resolve_category(category, voice_style),
           "voice_category": resolve_category(voice_category or category,
                                              voice_style),
           "voice_model": CONTENT_CATEGORIES[resolve_category(
               voice_category or category, voice_style)]["voice"],
           "music_category": resolve_category(music_category or category),
           "music_source": ("user-file" if music_on and music_path and
                            Path(music_path).is_file() else
                            "builtin-bed" if music_on and voice_audio
                            else "off"),
           "sfx_on": sfx_on,
           "caption_style": resolve_caption_style(caption_style),
           "tts_engine": tts_engine, "tts_status": tts_status,
           "voice_gender": voice_gender, "voice_style": voice_style,
           "clone_sample": str(clone_sample) if clone_sample else None,
           "pip_status": pip_status, "pip_size": pip_size,
           "pip_position": pip_position,
           "reaction_status": reaction_status,
           "reaction_category": reaction_category,
           "reaction_clip": reaction_clip,
           "reaction_size": reaction_size,
           "reaction_position": reaction_position,
           "quality": str(quality),
           "visual_variation": visual_variation,
           "system": system_profile(),
           "suggested_duration": plan["suggested_duration"],
           "length_mode": plan["length_mode"],
           "transcript_source": plan["transcript_source"],
           "has_speech": plan["has_speech"],
           "high_moments": plan["high_moments"],
           "visual_frames": plan["visual_frames"],
           "plan": str(plan_path),
           "highlight": str(highlight_path) if highlight_path else None,
           "commentary_points": commentary_points,
           "value_layers": ["rights log", "transcript-aware scoring",
                            "silence tightening", "activity compression",
                            "reframing keyframes", "crossfade transitions",
                            "analysis lower-thirds", "commentary cards + script",
                            "captions", "audio polish -14 LUFS", "QC report"],
           "rights_note": "Editing/commentary do not remove copyright. "
                          "Use only on videos you own or are licensed to use.",
           "qc": qc}
    edl_path.write_text(json.dumps(edl, indent=2), encoding="utf-8")
    csv_path = out.with_name(out.stem + "-edl.csv")
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["type", "start", "end", "reason"])
        for s in kept:
            w.writerow(["kept", round(s["start"], 2), round(s["end"], 2), s["reason"]])
        for s in removed:
            w.writerow(["removed", round(s["start"], 2), round(s["end"], 2), s["reason"]])
    script_path = out.with_name(out.stem + "-commentary-script.txt")
    lines = ["Commentary script - record your own voice over these points.",
             "Commentary does not remove copyright; use only on videos you may use.", ""]
    if not commentary:
        lines.append("Commentary is OFF for this build.")
    for c in commentary_points:
        lines.append(f"At {c['output_time']:.1f}s (source {c['source_range'][0]}-{c['source_range'][1]}s): {c['draft_line']}")
    script_path.write_text("\n".join(lines), encoding="utf-8")
    srt_path = out.with_name(out.stem + "-captions.srt")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    rights_path = out.with_name(out.stem + "-rights-log.txt")
    rights_path.write_text(
        f"Rights basis: {rights_basis}\nSource: {src}\nCredit: {source_credit}\n"
        "Editing, effects and commentary do not remove copyright.\n"
        "Keep permission/licence proof with this file.\n", encoding="utf-8")
    return {"input_duration": round(duration, 2),
            "output_duration": qc["duration"],
            "output_format": output_format,
            "output_size": [qc.get("width"), qc.get("height")],
            "captions_on": captions, "commentary_on": commentary,
            "commentary_mode": commentary_mode, "language": language,
            "mute_original": mute_original,
            "caption_style": resolve_caption_style(caption_style),
            "tts_status": tts_status,
            "suggested_duration": plan["suggested_duration"],
            "high_moments": plan["high_moments"],
            "transcript_source": plan["transcript_source"],
            "has_speech": plan["has_speech"],
            "plan": str(plan_path),
            "highlight": str(highlight_path) if highlight_path else None,
            "kept_segments": len(kept), "removed_segments": len(removed),
            "output": str(out), "edl": str(edl_path),
            "commentary_script": str(script_path),
            "captions": str(srt_path), "rights_log": str(rights_path),
            "qc": qc}


def main():
    ap = argparse.ArgumentParser(description="SkillNova SmartCut")
    ap.add_argument("input")
    ap.add_argument("--out", default="smartcut-output.mp4")
    ap.add_argument("--target-seconds", type=float, default=None)
    ap.add_argument("--aggressiveness", choices=["low", "medium", "high"],
                    default="medium")
    ap.add_argument("--transcript", default=None)
    ap.add_argument("--commentary-audio", default=None)
    ap.add_argument("--rights-basis",
                    choices=["own", "permission", "licence", "public-domain",
                             "commentary-review", "unknown"], default="own")
    ap.add_argument("--source-credit", default="")
    ap.add_argument("--format", dest="output_format",
                    choices=["landscape", "vertical", "square", "source"],
                    default="landscape")
    ap.add_argument("--captions", action=argparse.BooleanOptionalAction,
                    default=True)
    ap.add_argument("--commentary", action=argparse.BooleanOptionalAction,
                    default=True)
    ap.add_argument("--commentary-mode", choices=["full", "highlights"],
                    default="full")
    ap.add_argument("--language", choices=LANGUAGES, default="en")
    ap.add_argument("--mute-original", action=argparse.BooleanOptionalAction,
                    default=False)
    ap.add_argument("--music", default=None)
    ap.add_argument("--music-on", action=argparse.BooleanOptionalAction,
                    default=True)
    ap.add_argument("--category", choices=sorted(CONTENT_CATEGORIES),
                    default=None,
                    help="Content category: picks the human voice and "
                         "the built-in music bed (default "
                         "cinematic-story)")
    ap.add_argument("--voice-category", choices=sorted(CONTENT_CATEGORIES),
                    default=None, help="Override the voice category only")
    ap.add_argument("--music-category", choices=sorted(CONTENT_CATEGORIES),
                    default=None, help="Override the music category only")
    ap.add_argument("--sfx", dest="sfx_on",
                    action=argparse.BooleanOptionalAction, default=True,
                    help="Soft whoosh/rise at beat transitions")
    ap.add_argument("--highlight", action=argparse.BooleanOptionalAction,
                    default=True)
    ap.add_argument("--caption-preset", choices=sorted(CAPTION_PRESETS),
                    default="strong")
    ap.add_argument("--caption-color", default=None)
    ap.add_argument("--caption-size", type=int, default=None)
    ap.add_argument("--caption-position", choices=["bottom", "top", "center"],
                    default=None)
    ap.add_argument("--caption-box", action=argparse.BooleanOptionalAction,
                    default=None)
    ap.add_argument("--caption-font", choices=["bold", "regular"], default=None)
    ap.add_argument("--tts", choices=["none", "system", "clone"], default="none")
    ap.add_argument("--voice-gender", choices=["female", "male"], default="female")
    ap.add_argument("--voice-style", choices=sorted(VOICE_STYLES),
                    default="female-clear")
    ap.add_argument("--clone-sample", default=None)
    ap.add_argument("--clone-consent", action="store_true",
                    help="Confirm the sample is your own or permissioned voice")
    ap.add_argument("--pip", action=argparse.BooleanOptionalAction, default=False)
    ap.add_argument("--pip-image", default=None)
    ap.add_argument("--pip-size", type=int, default=25)
    ap.add_argument("--pip-position",
                    choices=["bottom-right", "top-right", "bottom-left",
                             "top-left", "center"], default="bottom-right")
    ap.add_argument("--reaction", action=argparse.BooleanOptionalAction,
                    default=False)
    ap.add_argument("--reaction-category", default="funny")
    ap.add_argument("--reaction-library", default=None)
    ap.add_argument("--reaction-size", type=int, default=28)
    ap.add_argument("--reaction-position",
                    choices=["bottom-right", "top-right", "bottom-left",
                             "top-left", "center"], default="bottom-right")
    ap.add_argument("--quality", choices=["720", "1080", "1440", "2160"],
                    default="720")
    ap.add_argument("--visual-variation", action="store_true")
    ap.add_argument("--plan-only", action="store_true",
                    help="Preview only: transcript/visual analysis + cut plan")
    args = ap.parse_args()
    if args.plan_only:
        plan = analyze(args.input, target=args.target_seconds,
                       aggressiveness=args.aggressiveness,
                       transcript=args.transcript)
        plan.pop("cues", None)
        print(json.dumps(plan, indent=2))
        return 0
    result = build(args.input, args.out, args.target_seconds,
                   args.aggressiveness, args.transcript,
                   args.commentary_audio, args.rights_basis,
                   args.source_credit, args.output_format,
                   args.captions, args.commentary,
                   args.commentary_mode, args.language,
                   args.mute_original, args.music,
                   args.music_on, args.highlight,
                   {"preset": args.caption_preset,
                    "color": args.caption_color,
                    "size": args.caption_size,
                    "position": args.caption_position,
                    "box": args.caption_box,
                    "font": args.caption_font},
                   args.tts, args.voice_gender,
                   args.clone_sample, args.clone_consent,
                   args.voice_style,
                   args.pip, args.pip_image, args.pip_size,
                   args.pip_position, args.reaction,
                   args.reaction_category, args.reaction_library,
                   args.reaction_size, args.reaction_position,
                   args.quality, args.visual_variation,
                   category=args.category,
                   voice_category=args.voice_category,
                   music_category=args.music_category,
                   sfx_on=args.sfx_on)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
