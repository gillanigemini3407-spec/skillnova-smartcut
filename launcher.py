#!/usr/bin/env python3
"""SkillNova SmartCut — local launcher.

Double-click entry point. Starts a small local web app and opens it
in the browser. Paste a video path (Windows: right-click file ->
Copy as path), choose options, press Build. Output files land in
the SmartCut-Output folder beside this tool.
"""
import json
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = app_dir()
sys.path.insert(0, str(APP_DIR))
# Bundled ffmpeg/ffprobe sit beside the exe in the Windows package.
os.environ["PATH"] = str(APP_DIR) + os.pathsep + os.environ.get("PATH", "")

import smartcut  # noqa: E402

STATE = {"busy": False, "result": None, "error": None}
TEMPLATES_DIR = APP_DIR / "Templates"


def build_one(data, video):
    out_dir = APP_DIR / "SmartCut-Output"
    out_dir.mkdir(exist_ok=True)
    stem = Path(video).stem
    target = data.get("target_seconds")
    return smartcut.build(
        video, str(out_dir / f"{stem}-smartcut.mp4"),
        target=float(target) if target else None,
        aggressiveness=str(data.get("aggressiveness") or "medium"),
        transcript=(str(data.get("transcript_path") or "").strip().strip('"') or None),
        commentary_audio=(str(data.get("commentary_audio_path") or "").strip().strip('"') or None),
        rights_basis=str(data.get("rights_basis") or "own"),
        source_credit=str(data.get("source_credit") or ""),
        output_format=str(data.get("output_format") or "landscape"),
        captions=bool(data.get("captions", True)),
        commentary=bool(data.get("commentary", True)),
        commentary_mode=str(data.get("commentary_mode") or "full"),
        language=str(data.get("language") or "en"),
        mute_original=bool(data.get("mute_original", False)),
        music_path=(str(data.get("music_path") or "").strip().strip('"') or None),
        music_on=bool(data.get("music_on", True)),
        category=(str(data.get("category") or "").strip() or None),
        voice_category=(str(data.get("voice_category") or "").strip() or None),
        music_category=(str(data.get("music_category") or "").strip() or None),
        sfx_on=bool(data.get("sfx_on", True)),
        highlight=bool(data.get("highlight", True)),
        caption_style=(data.get("caption_style") or {}),
        tts_engine=str(data.get("tts_engine") or "none"),
        voice_gender=str(data.get("voice_gender") or "female"),
        voice_style=str(data.get("voice_style") or "female-clear"),
        clone_sample=(str(data.get("clone_sample_path") or "").strip().strip('"') or None),
        clone_consent=bool(data.get("clone_consent", False)),
        pip_on=bool(data.get("pip_on", False)),
        pip_image=(str(data.get("pip_image_path") or "").strip().strip('"') or None),
        pip_size=int(data.get("pip_size") or 25),
        pip_position=str(data.get("pip_position") or "bottom-right"),
        reaction_on=bool(data.get("reaction_on", False)),
        reaction_category=str(data.get("reaction_category") or "funny"),
        reaction_library=(str(data.get("reaction_library_path") or "").strip().strip('"') or None),
        reaction_size=int(data.get("reaction_size") or 28),
        reaction_position=str(data.get("reaction_position") or "bottom-right"),
        quality=str(data.get("quality") or "720"),
        visual_variation=bool(data.get("visual_variation", False)))


def template_to_data(tpl):
    """Map saved UI field ids to build data keys.

    Every UI setting round-trips: save (index.html FIELDS) ->
    template JSON -> this mapping -> build_one. The cutting
    strength select id is "agg" ("level" is only accepted from
    old templates saved before the id fix).
    """
    d = {}
    if "format" in tpl: d["output_format"] = tpl["format"]
    if tpl.get("target"): d["target_seconds"] = tpl["target"]
    if "agg" in tpl: d["aggressiveness"] = tpl["agg"]
    elif "level" in tpl: d["aggressiveness"] = tpl["level"]
    if "rights" in tpl: d["rights_basis"] = tpl["rights"]
    if "captions" in tpl: d["captions"] = tpl["captions"]
    if "commentary" in tpl: d["commentary"] = tpl["commentary"]
    if "cmode" in tpl: d["commentary_mode"] = tpl["cmode"]
    if "lang" in tpl: d["language"] = tpl["lang"]
    if "quality" in tpl: d["quality"] = tpl["quality"]
    if "vstyle" in tpl:
        d["voice_style"] = tpl["vstyle"]
        d["voice_gender"] = "male" if str(tpl["vstyle"]).startswith("male") else "female"
    if "tts" in tpl: d["tts_engine"] = tpl["tts"] if tpl["tts"] in ("system", "clone") else "none"
    if "muteorig" in tpl: d["mute_original"] = tpl["muteorig"]
    if "pipon" in tpl: d["pip_on"] = tpl["pipon"]
    if "pipimage" in tpl: d["pip_image_path"] = tpl["pipimage"]
    if "pipsize" in tpl: d["pip_size"] = tpl["pipsize"]
    if "pippos" in tpl: d["pip_position"] = tpl["pippos"]
    if "reacton" in tpl: d["reaction_on"] = tpl["reacton"]
    if "reactcat" in tpl: d["reaction_category"] = tpl["reactcat"]
    if "reactlib" in tpl: d["reaction_library_path"] = tpl["reactlib"]
    if "reactsize" in tpl: d["reaction_size"] = tpl["reactsize"]
    if "reactpos" in tpl: d["reaction_position"] = tpl["reactpos"]
    if "musicon" in tpl: d["music_on"] = tpl["musicon"]
    if "cat" in tpl: d["category"] = tpl["cat"]
    if "sfxon" in tpl: d["sfx_on"] = tpl["sfxon"]
    if "highlight" in tpl: d["highlight"] = tpl["highlight"]
    if "cappreset" in tpl:
        size = tpl.get("capsize")
        d["caption_style"] = {"preset": tpl.get("cappreset"),
                              "color": tpl.get("capcolor"),
                              "size": int(size) if str(size).isdigit() else size,
                              "position": tpl.get("cappos"),
                              "font": tpl.get("capfont"),
                              "box": tpl.get("capbox")}
    if "music" in tpl: d["music_path"] = tpl["music"]
    if "voice" in tpl: d["commentary_audio_path"] = tpl["voice"]
    if "transcript" in tpl: d["transcript_path"] = tpl["transcript"]
    if "credit" in tpl: d["source_credit"] = tpl["credit"]
    if "clonesample" in tpl: d["clone_sample_path"] = tpl["clonesample"]
    if "cloneconsent" in tpl: d["clone_consent"] = tpl["cloneconsent"]
    if "visvar" in tpl: d["visual_variation"] = tpl["visvar"]
    if "linkquality" in tpl: d["link_quality"] = tpl["linkquality"]
    return d


def template_path(name):
    safe = "".join(c for c in str(name) if c.isalnum() or c in " -_").strip()
    return TEMPLATES_DIR / f"{safe}.json" if safe else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = (APP_DIR / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/status":
            self._json(STATE)
            return
        if self.path == "/api/system":
            self._json(smartcut.system_profile())
            return
        if self.path == "/api/templates":
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            self._json({"templates": sorted(p.stem for p in TEMPLATES_DIR.glob("*.json"))})
            return
        if self.path.startswith("/api/template?"):
            from urllib.parse import parse_qs, urlparse
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            path = template_path(name)
            if not path or not path.is_file():
                self._json({"error": "Template not found."}, 404)
                return
            self._json({"name": path.stem,
                        "settings": json.loads(path.read_text(encoding="utf-8"))})
            return
        self._json({"error": "Not found"}, 404)

    def do_POST(self):
        if self.path == "/api/download":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._json({"error": "Bad JSON."}, 400)
                return
            path, status = smartcut.download_link(
                data.get("url") or "", str(data.get("quality") or "720"),
                APP_DIR / "SmartCut-Output" / "downloads")
            if status == "ok":
                self._json({"path": path, "status": status})
            else:
                self._json({"error": f"Download {status}. Use a link to a video you own or have permission for.",
                            "status": status}, 400)
            return
        if self.path == "/api/template":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._json({"error": "Bad JSON."}, 400)
                return
            path = template_path(data.get("name") or "")
            if not path:
                self._json({"error": "Template name needed."}, 400)
                return
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data.get("settings") or {}, indent=2),
                            encoding="utf-8")
            self._json({"saved": path.stem})
            return
        if self.path == "/api/plan":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._json({"error": "Bad JSON."}, 400)
                return
            video = str(data.get("video_path") or "").strip().strip('"')
            if not video or not Path(video).is_file():
                self._json({"error": "Video file not found. Paste the full path (Copy as path)."}, 400)
                return
            try:
                target = data.get("target_seconds")
                plan = smartcut.analyze(
                    video,
                    target=float(target) if target else None,
                    aggressiveness=str(data.get("aggressiveness") or "medium"),
                    transcript=(str(data.get("transcript_path") or "").strip().strip('"') or None),
                    frames_dir=APP_DIR / "SmartCut-Output" / "preview-frames")
                plan.pop("cues", None)
                self._json(plan)
            except Exception as exc:  # noqa: BLE001 - report to UI
                self._json({"error": str(exc)}, 500)
            return
        if self.path == "/api/bulk":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._json({"error": "Bad JSON."}, 400)
                return
            if STATE["busy"]:
                self._json({"error": "A build is already running."}, 409)
                return
            items = [str(i).strip() for i in (data.get("items") or []) if str(i).strip()]
            if not items:
                self._json({"error": "No bulk items."}, 400)
                return

            def bulk_work():
                STATE.update({"busy": True, "result": None, "error": None})
                results = []
                try:
                    for raw_item in items:
                        # Continue on per-item error: one bad video
                        # must never stop the rest of the queue.
                        try:
                            item, _, tpl_name = raw_item.partition("|")
                            item, tpl_name = item.strip(), tpl_name.strip()
                            item_data = dict(data)
                            if tpl_name:
                                tpath = template_path(tpl_name)
                                if tpath and tpath.is_file():
                                    item_data.update(template_to_data(
                                        json.loads(tpath.read_text(encoding="utf-8"))))
                            if item.startswith(("http://", "https://")):
                                path, status = smartcut.download_link(
                                    item, str(item_data.get("link_quality") or "720"),
                                    APP_DIR / "SmartCut-Output" / "downloads")
                                if status != "ok":
                                    results.append({"item": item, "error": f"download {status}"})
                                    continue
                                video = path
                            else:
                                video = item.strip('"')
                            if not Path(video).is_file():
                                results.append({"item": item, "error": "file not found"})
                                continue
                            results.append({"item": item, "template": tpl_name or None,
                                            "result": build_one(item_data, video)})
                        except Exception as exc:  # noqa: BLE001 - per item
                            results.append({"item": raw_item.strip(),
                                            "error": str(exc)})
                    STATE["result"] = {"bulk": results}
                except Exception as exc:  # noqa: BLE001 - report to UI
                    STATE["error"] = str(exc)
                finally:
                    STATE["busy"] = False

            threading.Thread(target=bulk_work, daemon=True).start()
            self._json({"ok": True, "count": len(items)})
            return
        if self.path != "/api/build":
            self._json({"error": "Not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json({"error": "Bad JSON."}, 400)
            return
        if STATE["busy"]:
            self._json({"error": "A build is already running."}, 409)
            return
        video = str(data.get("video_path") or "").strip().strip('"')
        if not video or not Path(video).is_file():
            self._json({"error": "Video file not found. Paste the full path (Copy as path)."}, 400)
            return

        def work():
            STATE.update({"busy": True, "result": None, "error": None})
            try:
                STATE["result"] = build_one(data, video)
            except Exception as exc:  # noqa: BLE001 - report to UI
                STATE["error"] = str(exc)
            finally:
                STATE["busy"] = False

        threading.Thread(target=work, daemon=True).start()
        self._json({"ok": True})


def free_port(start=8100):
    import socket
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def main():
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"SkillNova SmartCut — open {url}", flush=True)
    print("Close this window to stop. Nothing keeps running.", flush=True)
    for _ in range(50):
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.2)
    if os.environ.get("SMARTCUT_NO_BROWSER") != "1":
        try:
            webbrowser.open(url)
        except Exception:
            print(f"Please open {url} yourself.", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
