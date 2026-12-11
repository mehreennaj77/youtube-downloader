import json
import re
import subprocess
import sys
from urllib.parse import urlsplit, parse_qs, urlencode

AUDIO = ("mp3", "m4a", "aac", "opus", "vorbis", "wav", "flac", "alac")
VIDEO = ("original", "mp4", "webm", "mkv", "mov", "avi", "flv", "gif")
HEIGHTS = ("best", "144", "240", "360", "480", "720", "1080", "1440", "2160", "4320")


def source(link):
    p = urlsplit(link)
    if p.scheme != "https" or p.username or p.password or p.port or len(link) > 2048:
        raise ValueError("Enter an HTTPS video or playlist link.")
    host = p.hostname or ""
    query = parse_qs(p.query)
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        video = query.get("v", [""])[0] if p.path == "/watch" else ""
        if host == "youtu.be" or p.path.startswith(("/shorts/", "/live/")):
            video = p.path.rsplit("/", 1)[-1]
        playlist = query.get("list", [""])[0]
        if re.fullmatch(r"[\w-]{11}", video, re.ASCII):
            params = {"v": video}
            if re.fullmatch(r"[\w-]{2,100}", playlist, re.ASCII):
                params["list"] = playlist
            return "YouTube", "https://www.youtube.com/watch?" + urlencode(params)
        if p.path == "/playlist" and re.fullmatch(r"[\w-]{2,100}", playlist, re.ASCII):
            return "YouTube", "https://www.youtube.com/playlist?" + urlencode({"list": playlist})
    if host in {"facebook.com", "m.facebook.com", "www.facebook.com", "fb.watch"}:
        if host == "fb.watch" and re.fullmatch(r"/[\w-]+/?", p.path):
            return "Facebook", "https://fb.watch" + p.path
        match = re.fullmatch(r"/(?:reel|[^/]+/videos)/(\d+)/?", p.path)
        ident = match[1] if match else query.get("v", [""])[0] if p.path.rstrip("/") in {"/watch", "/video.php"} else ""
        if re.fullmatch(r"[0-9]+", ident):
            return "Facebook", "https://www.facebook.com/watch/?v=" + ident
    if host == "commons.wikimedia.org" and re.fullmatch(r"/wiki/File:[^/?#]+", p.path):
        return "Wikimedia Commons", "https://commons.wikimedia.org" + p.path
    raise ValueError("Use a YouTube video or playlist, Facebook video or reel, or Wikimedia Commons file link.")


def options(platform, extension, quality, playlists, selector=None):
    cmd = ["--ignore-config", "--no-plugin-dirs", "--use-extractors",
           "youtube,youtube:tab,facebook,facebook:reel,FacebookRedirectURL,wikimedia.org",
           "--restrict-filenames", "--no-cache-dir", "--socket-timeout", "12",
           "--retries", "1", "--fragment-retries", "1", "--max-filesize", "160M",
           "--playlist-end", "10", "--yes-playlist" if playlists else "--no-playlist",
           "--no-progress", "--js-runtimes", "node", "--no-simulate",
           "--print-to-file", "after_move:%(filepath)j", "completed.jsonl",
           "-o", "%(title).68B-%(extractor_key)s-%(id).48B.%(ext)s"]
    # Facebook sometimes omits audience metadata. Fail closed in that case.
    public = "availability=public" if platform != "Wikimedia Commons" else "availability=?public"
    cmd += ["--match-filters", public + " & !is_live & !has_drm"]
    if extension in AUDIO:
        return cmd + ["-f", selector or "ba/b", "-x", "--audio-format", extension]
    cap = "" if quality == "best" else "[height<=" + quality + "]"
    cmd += ["-f", selector or ("bv*" + cap + "+ba/b" + cap + "/bv" + cap + "/ba" if quality == "best" else "bv*" + cap + "+ba/b" + cap + "/bv" + cap)]
    if extension != "original":
        encoder_args = "-threads 2"
        if extension in {"mp4", "mov"}:
            encoder_args += " -c:v libx264 -preset ultrafast -tune zerolatency"
        cmd += [
            "--recode-video", extension,
            "--postprocessor-args", "VideoConvertor+ffmpeg_i:-threads 2 -filter_threads 1",
            "--postprocessor-args", "VideoConvertor+ffmpeg_o:" + encoder_args,
        ]
    return cmd


def failure_kind(stderr):
    message = stderr.lower()
    if any(term in message for term in ("429", "too many requests", "rate limit")):
        return "rate_limit"
    if any(term in message for term in ("not a bot", "sign in", "log in", "login",
                                         "403 forbidden", "http error 403", "private video",
                                         "members-only", "password-protected", "drm protected")):
        return "restricted"
    if any(term in message for term in ("timed out", "timeout", "connection reset",
                                         "remote end closed", "temporary failure",
                                         "http error 500", "http error 502", "http error 503",
                                         "http error 504", "unable to download fragment")):
        return "temporary"
    return "unavailable"


def inspect_link(platform, url):
    # Keep inspection metadata-only and apply the same public visibility rules as downloads.
    args = options(platform, "original", "best", False)
    args = args[:args.index("--no-simulate")] + args[args.index("--match-filters"):args.index("-f")]
    fields = "%(.{title,webpage_url})j"
    formats = "%(formats.:.{format_id,ext,vcodec,acodec,height,fps,abr,has_drm,filesize})j"
    cmd = [sys.executable, "-m", "yt_dlp", *args, "--simulate", "--playlist-end", "1",
           "--print", fields, "--print", formats, "--", url]
    for attempt in range(2):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=28)
            lines = proc.stdout.splitlines()
            if len(lines) >= 2:
                break
            kind = failure_kind(proc.stderr)
        except subprocess.TimeoutExpired:
            kind = "temporary"
        if kind != "temporary" or attempt == 1:
            messages = {
                "restricted": f"{platform} requires sign-in or denied anonymous access from Render.",
                "rate_limit": f"{platform} is limiting requests from Render. Try again later.",
                "temporary": f"{platform} did not respond after two attempts.",
                "unavailable": "No public download variants were returned for this link.",
            }
            return {"state": "failed", "error": messages[kind], "reason": kind}
    item = json.loads(lines[0])
    choices = []
    streams = json.loads(lines[1])
    for f in reversed(streams):
        fid, ext = f.get("format_id", ""), f.get("ext", "")
        if f.get("has_drm") or ext in {"mhtml", "html"} or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", fid):
            continue
        height = f.get("height") or 0
        audio = f.get("vcodec") == "none" or (not height and ext in {"ogg","mp3","aac","m4a","opus","wav","flac","oga"})
        if audio and f.get("acodec") == "none":
            continue
        separate = not audio and f.get("acodec") == "none"
        has_audio = any(a.get("vcodec") == "none" and a.get("acodec") != "none" and not a.get("has_drm") for a in streams) if separate else False
        codec = (f.get("acodec") if audio else f.get("vcodec")) or ""
        details = [ext.upper(), codec.split(".")[0].upper() if codec != "none" else ""]
        if f.get("fps") and not audio:
            details.append(f"{f['fps']:g} fps")
        if separate:
            details.append("with audio" if has_audio else "silent")
        if f.get("filesize"):
            details.append(f"{f['filesize']/1048576:.1f} MB" + (" video" if has_audio else ""))
        title = (f"{round(f['abr'])} kbps" if f.get("abr") else "Source audio") if audio else (f"{height}p" if height else "Source video")
        choices.append({"group": "Audio" if audio else "Video", "title": title,
                        "detail": " · ".join(x for x in details if x), "variant": fid + ("+ba" if has_audio else "")})
    if not choices:
        return {"state":"failed", "error":"No downloadable streams found."}
    return {"state":"ready", "title":item.get("title") or platform, "variants":choices,
            "playlist": platform == "YouTube" and "list=" in url,
            "item":source(item.get("webpage_url") or url)[1]}
