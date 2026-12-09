#!/usr/bin/env python3
"""SkillNova SmartCut — Windows checks (also runs on Linux).

Scenario under test (target: Windows portable package):
  1. A long synthetic video (speech-like tone + long static activity
     + silence) is built with ffmpeg.
  2. SmartCut shortens it: output must be shorter, playable, with
     audio, and the long static activity must be compressed.
  3. EDL, commentary script, captions, rights log and QC must exist.
  4. The local web UI must serve and accept a build request.

Exit code 0 = all PASS, 1 = any FAIL.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PATH"] = str(HERE) + os.pathsep + os.environ.get("PATH", "")

PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd}\n{r.stderr[-1500:]}")
    return r


def main():
    tmp = Path(tempfile.mkdtemp(prefix="smartcut-check-"))
    src = tmp / "long.mp4"
    # 40s: 8s active+sine, 20s static+silence (long activity), 12s active+sine
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=8",
         "-f", "lavfi", "-i", "color=c=blue:size=640x360:rate=25:duration=20",
         "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=12",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
         "-f", "lavfi", "-i", "sine=frequency=660:duration=12",
         "-filter_complex",
         "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v];"
         "[3:a]aresample=48000[a0];[4:a]atrim=0:20,aresample=48000[a1];"
         "[5:a]aresample=48000[a2];[a0][a1][a2]concat=n=3:v=0:a=1[a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", "-shortest", str(src)])
    import smartcut
    info = smartcut.probe(src)
    dur = float(info["format"]["duration"])
    check("synthetic long video built", dur > 35, f"{dur:.1f}s")

    out = tmp / "out.mp4"
    result = smartcut.build(str(src), str(out), target=25,
                            aggressiveness="medium", rights_basis="own")
    check("output shorter than input",
          result["output_duration"] < result["input_duration"] * 0.75,
          f"{result['input_duration']}s -> {result['output_duration']}s")
    check("output playable with audio+video",
          result["qc"]["has_audio"] and result["qc"]["has_video"],
          str(result["qc"]))
    check("long static activity compressed",
          any("compressed" in s["reason"] for s in
              json.loads(Path(result["edl"]).read_text())["kept"]),
          f"kept={result['kept_segments']} removed={result['removed_segments']}")
    for key in ("edl", "commentary_script", "captions", "rights_log"):
        check(f"{key} file exists", Path(result[key]).is_file(), result[key])
    edl = json.loads(Path(result["edl"]).read_text())
    check("value layers recorded in EDL",
          len(edl.get("value_layers", [])) >= 8 and edl.get("rights_basis") == "own",
          str(edl.get("value_layers")))
    check("loudness in sane range",
          result["qc"]["mean_volume_db"] is not None
          and -30 < result["qc"]["mean_volume_db"] < -5,
          str(result["qc"]["mean_volume_db"]))
    vout = tmp / "out-vertical.mp4"
    vresult = smartcut.build(str(src), str(vout), target=25,
                             aggressiveness="medium", rights_basis="own",
                             output_format="vertical")
    check("vertical Shorts output is 720x1280",
          vresult["output_size"] == [720, 1280]
          and vresult["output_duration"] < vresult["input_duration"],
          f"{vresult['output_size']} {vresult['output_duration']}s")
    tout = tmp / "out-toggles-off.mp4"
    tresult = smartcut.build(str(src), str(tout), target=25,
                             aggressiveness="medium", rights_basis="own",
                             captions=False, commentary=False)
    tedl = json.loads(Path(tresult["edl"]).read_text())
    check("captions/commentary toggles off respected",
          tresult["captions_on"] is False and tresult["commentary_on"] is False
          and tedl["commentary_points"] == []
          and Path(tresult["captions"]).read_text().strip() == "",
          f"captions={tresult['captions_on']} commentary={tresult['commentary_on']}")
    plan = smartcut.analyze(str(src), target=25, aggressiveness="medium",
                            frames_dir=tmp / "frames")
    check("transcript-first plan with high moments",
          plan["cuts_planned"] >= 3 and len(plan["high_moments"]) >= 1
          and "transcript_source" in plan,
          f"cuts={plan['cuts_planned']} high={len(plan['high_moments'])} "
          f"speech={plan['has_speech']} frames={len(plan['visual_frames'])}")
    hout = tmp / "out-highlights.mp4"
    hresult = smartcut.build(str(src), str(hout), target=25,
                             aggressiveness="medium", rights_basis="own",
                             commentary_mode="highlights", language="ur",
                             mute_original=True,
                             caption_style={"preset": "yellow",
                                            "color": "yellow", "size": 38,
                                            "position": "bottom",
                                            "box": False, "font": "bold"},
                             tts_engine="system")
    hedl = json.loads(Path(hresult["edl"]).read_text())
    check("highlights mode + Urdu + mute original + highlight reel",
          hresult["commentary_mode"] == "highlights"
          and hresult["language"] == "ur"
          and hresult["mute_original"] is True
          and all(c["high_moment"] for c in hedl["commentary_points"])
          and hresult["highlight"] and Path(hresult["highlight"]).is_file(),
          f"points={len(hedl['commentary_points'])} highlight={hresult['highlight']}")
    check("caption style + TTS status recorded",
          hedl["caption_style"]["preset"] == "yellow"
          and hedl["caption_style"]["size"] == 38
          and hresult["tts_status"] in ("ok", "unavailable")
          and hresult["suggested_duration"] > 0,
          f"style={hedl['caption_style']} tts={hresult['tts_status']}")
    track, cstatus = smartcut.synthesize_tts(
        [{"output_time": 0.0, "draft_line": "Test line."}],
        tmp / "clone-check", language="en",
        clone_sample=str(src), clone_consent=False)
    check("clone without consent is refused",
          track is None and cstatus == "consent-required", cstatus)
    pip_img = tmp / "pip.png"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=red:size=200x200",
         "-frames:v", "1", str(pip_img)])
    react_dir = tmp / "Reactions" / "funny"
    react_dir.mkdir(parents=True)
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         "-shortest", str(react_dir / "react1.mp4")])
    pout = tmp / "out-pip.mp4"
    presult = smartcut.build(str(src), str(pout), target=25,
                             aggressiveness="medium", rights_basis="own",
                             pip_on=True, pip_image=str(pip_img), pip_size=25,
                             pip_position="bottom-right",
                             reaction_on=True, reaction_category="funny",
                             reaction_library=str(tmp / "Reactions"),
                             highlight=False)
    pedl = json.loads(Path(presult["edl"]).read_text())
    check("picture overlay + reaction clip applied",
          pedl["pip_status"] == "ok" and pedl["reaction_status"] == "ok"
          and presult["qc"]["has_video"],
          f"pip={pedl['pip_status']} reaction={pedl['reaction_status']}")
    qout = tmp / "out-1080.mp4"
    qresult = smartcut.build(str(src), str(qout), target=15,
                             aggressiveness="medium", rights_basis="own",
                             quality="1080", highlight=False)
    check("1080p quality output is 1920x1080",
          [qresult["qc"]["width"], qresult["qc"]["height"]] == [1920, 1080],
          f"{qresult['qc']['width']}x{qresult['qc']['height']}")
    dpath, dstatus = smartcut.download_link("not-a-url", "720", tmp / "dl")
    check("link download rejects bad URL safely",
          dpath is None and dstatus == "invalid-url", dstatus)

    # UI smoke test
    os.environ["SMARTCUT_NO_BROWSER"] = "1"
    import launcher
    server = ThreadingHTTPServer(("127.0.0.1", 0), launcher.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            body = resp.read().decode("utf-8")
            check("UI serves", resp.status == 200 and "SmartCut" in body,
                  f"HTTP {resp.status}")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/build",
            data=json.dumps({"video_path": str(src), "rights_basis": "own"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            ok = json.loads(resp.read().decode())["ok"]
        check("UI accepts build request", ok is True)
    finally:
        server.shutdown()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED: " + ", ".join(FAILED), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
