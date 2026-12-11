import re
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


def options(platform, extension, quality, playlists):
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
        return cmd + ["-f", "ba/b", "-x", "--audio-format", extension]
    cap = "" if quality == "best" else "[height<=" + quality + "]"
    cmd += ["-f", "bv*" + cap + "+ba/b" + cap + "/bv" + cap]
    if extension != "original":
        cmd += ["--recode-video", extension]
    return cmd
