import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from zipfile import ZipFile

from flask import Flask, abort, jsonify, render_template, request, send_file
from media import AUDIO, VIDEO, HEIGHTS, source, options, inspect_link, failure_kind, is_direct, save_direct

app = Flask(__name__, template_folder=".")
app.config["MAX_CONTENT_LENGTH"] = 24000
root = Path(tempfile.mkdtemp(prefix="public-media-"))
jobs = {}
lock = threading.Lock()
busy = threading.BoundedSemaphore(1)
cooldowns = {}
RATE_LIMIT_PAUSE = 300


def pause_provider(platform, reason):
    if reason == "rate_limit":
        with lock:
            cooldowns[platform] = time.monotonic() + RATE_LIMIT_PAUSE


def remaining_pause(platform):
    return max(0, int(cooldowns.get(platform, 0) - time.monotonic() + 0.999))


def rate_limit_message(platform, seconds):
    return f"{platform} rate-limited this server. Try again in about {(seconds + 59) // 60} minute(s)."


def reap():
    while True:
        time.sleep(30)
        with lock:
            stale = [key for key, job in jobs.items() if job.get("expires", float("inf")) < time.monotonic()]
            for key in stale:
                del jobs[key]
                shutil.rmtree(root / key, ignore_errors=True)


threading.Thread(target=reap, daemon=True).start()


def update(key, **fields):
    with lock:
        jobs[key].update(fields)


def folder_bytes(folder):
    size = 0
    for path in folder.iterdir():
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            continue  # FFmpeg and yt-dlp rename temporary files as they finish.
    return size


def run_link(args, folder, deadline):
    with (folder / "extractor.log").open("wb") as log, subprocess.Popen([sys.executable, "-m", "yt_dlp", *args], cwd=folder,
                          start_new_session=True, stdout=subprocess.DEVNULL, stderr=log) as proc:
        try:
            while proc.poll() is None:
                if time.monotonic() > deadline or folder_bytes(folder) > 240 * 1024**2:
                    raise ValueError("Time or storage limit reached.")
                time.sleep(0.4)
            return proc.returncode
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)


def work(key, links, ext, quality, playlists, selector=None):
    folder = root / key
    files = []
    notices = []
    deadline = time.monotonic() + 600
    failure_reason = None
    try:
        for index, (platform, url) in enumerate(links, 1):
            update(key, message=f"{platform} · link {index} of {len(links)}")
            with lock:
                pause = remaining_pause(platform)
            if pause and not is_direct(url):
                failure_reason = "rate_limit"
                notices.append(f"Link {index} · {rate_limit_message(platform, pause)}")
                continue
            part = folder / str(index)
            part.mkdir()
            if is_direct(url):
                try:
                    produced = [save_direct(url, part, deadline)]
                except (OSError, ValueError) as err:
                    message = str(err) if isinstance(err, ValueError) else "The public video file could not be fetched."
                    notices.append(f"Link {index} · {message}")
                    produced = []
                code = 0
                kind = "unavailable"
            else:
                args = options(platform, ext, quality, playlists, selector)
                code = run_link(args + ["--", url], part, deadline)
                manifest = part / "completed.jsonl"
                kind = failure_kind((part / "extractor.log").read_text(errors="replace"))
                if code and not manifest.exists() and kind == "temporary":
                    update(key, message=f"{platform} · retrying interrupted transfer")
                    code = run_link(args + ["--downloader", "m3u8:ffmpeg", "--", url], part, deadline)
                    kind = failure_kind((part / "extractor.log").read_text(errors="replace"))
                produced = []
                if manifest.exists():
                    for line in manifest.read_text().splitlines():
                        path = (part / json.loads(line)).resolve()
                        if path.parent == part and path.is_file() and path not in produced:
                            produced.append(path)
            files.extend(produced)
            if (code or not produced) and not is_direct(url):
                pause_provider(platform, kind)
                if kind in {"restricted", "rate_limit"}:
                    failure_reason = kind
                message = {
                    "restricted": f"{platform} denied anonymous access for some or all items.",
                    "rate_limit": f"{platform} is limiting requests. Try again later.",
                    "temporary": "The transfer was interrupted. Try again shortly.",
                }.get(kind, "Some or all items were unavailable or had no matching format.")
                notices.append(f"Link {index} · {message}")
            if sum(p.stat().st_size for p in files) > 200 * 1024**2:
                raise ValueError("Batch exceeds 200 MB. Try fewer links or a lower quality.")
            for p in part.iterdir():
                if p.is_file() and p not in produced:
                    p.unlink()
        if not files:
            raise ValueError("No eligible public media matched the request.")
        if len(files) == 1:
            result = files[0]
        else:
            result = folder / "media.zip"
            with ZipFile(result, "w") as archive:
                for path in files:
                    archive.write(path, path.relative_to(folder))
            for path in files:
                path.unlink()
        update(key, state="ready", message=f"{len(files)} file(s) ready.", file=result, notices=notices)
    except Exception as err:
        shutil.rmtree(folder, ignore_errors=True)
        update(key, state="failed", message=str(err) if isinstance(err, ValueError) else "Processing failed.", notices=notices, reason=failure_reason)
    finally:
        update(key, expires=time.monotonic() + 600)
        busy.release()


@app.get("/")
def home():
    return render_template("index.html", audio=AUDIO, video=VIDEO, heights=HEIGHTS)


@app.get("/healthz")
def health():
    return {"ok": True}


scan_slot = threading.BoundedSemaphore(2)
scans = {}


@app.post("/inspect")
def inspect_media():
    try:
        platform, url = source(request.form.get("link", "").strip())
    except ValueError as err:
        return jsonify(error=str(err)), 400
    with lock:
        now = time.monotonic()
        for old in [u for u, entry in scans.items() if entry["expires"] < now]:
            del scans[old]
        if url in scans:
            return jsonify(scans[url]["result"])
        pause = remaining_pause(platform)
        if pause and not is_direct(url):
            return jsonify(state="failed", provider=platform, reason="rate_limit",
                           error=rate_limit_message(platform, pause), retry_after=pause)
        if not scan_slot.acquire(blocking=False):
            return jsonify(error="Two links are being checked. Try again shortly."), 429
        if len(scans) >= 120:
            del scans[next(iter(scans))]
        scans[url] = {"expires": now + 180, "result": {"state": "checking", "provider": platform}}

    def scan():
        try:
            result = inspect_link(platform, url)
        except Exception:
            result = {"state": "failed", "error": "The provider did not return public formats. Try another public link."}
        finally:
            scan_slot.release()
        if result.get("reason") == "rate_limit":
            pause_provider(platform, "rate_limit")
            app.logger.warning("%s extractor reported HTTP 429; pausing provider requests", platform)
            result.update(error=rate_limit_message(platform, RATE_LIMIT_PAUSE), retry_after=RATE_LIMIT_PAUSE)
        with lock:
            scans[url] = {"expires": time.monotonic() + (120 if result["state"] == "ready" else 15),
                          "result": dict(result, provider=platform)}

    threading.Thread(target=scan, daemon=True).start()
    return jsonify(state="checking", provider=platform), 202


@app.post("/jobs")
def create():
    data = request.form
    try:
        links = list(dict.fromkeys(source(s.strip()) for s in data.get("links", "").splitlines() if s.strip()))
        if not 1 <= len(links) <= 5:
            raise ValueError("Enter 1–5 links, one per line.")
        selector = data.get("variant") or None
        if selector and (len(links) != 1 or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}(?:\+ba)?", selector)):
            raise ValueError("Choose a valid source variant.")
        ext, quality = data.get("format"), data.get("quality")
        if ext != "original" and any(is_direct(url) for _, url in links):
            raise ValueError("Direct public video files are available in their original format.")
        if ext not in AUDIO + VIDEO or quality not in HEIGHTS:
            raise ValueError("Choose a listed format and quality.")
    except ValueError as err:
        return jsonify(error=str(err)), 400
    if not busy.acquire(blocking=False):
        return jsonify(error="Another batch is running. Try again shortly."), 429
    with lock:
        if sum(j["state"] == "ready" for j in jobs.values()) >= 2:
            busy.release()
            return jsonify(error="Storage is full. Try again in ten minutes."), 429
        key = secrets.token_urlsafe(24)
        (root / key).mkdir()
        jobs[key] = {"state": "running", "message": "Starting…"}
    threading.Thread(target=work, args=(key, links, ext, quality, data.get("playlist") == "on", selector), daemon=True).start()
    return jsonify(id=key), 202


@app.get("/jobs/<key>")
def status(key):
    with lock:
        job = jobs.get(key)
        if job is None:
            abort(404)
        return {k: v for k, v in job.items() if k in {"state", "message", "notices", "reason"}}


@app.get("/jobs/<key>/file")
def download(key):
    with lock:
        job = jobs.get(key)
        if not job or job["state"] != "ready":
            abort(404)
        return send_file(job["file"], as_attachment=True, max_age=0)
