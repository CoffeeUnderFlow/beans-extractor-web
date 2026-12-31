"""Inspect links and run downloads, one at a time."""
import json, logging, os, queue, re, secrets, shutil, signal, subprocess, sys, tempfile, threading, time, zipfile
from pathlib import Path
from urllib.parse import urlsplit

import guard
import limits

# Goes to the same log as gunicorn, so it shows in Render's Logs tab.
log = logging.getLogger("gunicorn.error")


def clip(text, n=400):
    """Short, safe text for the log: no link query strings (they can hold tokens), no line breaks."""
    text = re.sub(r"\?[^\s'\"]*", "?...", str(text))
    return " ".join(text.split())[-n:]


def host(url):
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


MAX_FILE = int(os.getenv("MAX_FILE_MB", "200")) * 1024 * 1024
MAX_IMAGES = 50
JOB_TIMEOUT = int(os.getenv("JOB_TIMEOUT", "1200"))
MAX_QUEUE = 5
MAX_FETCHES = 2
KEEP_SECONDS = 600
ROOT = Path(tempfile.gettempdir()) / "beans-web"
shutil.rmtree(ROOT, ignore_errors=True)
ROOT.mkdir(parents=True)

PROXY = guard.start()
ENV = dict(os.environ, http_proxy=PROXY, https_proxy=PROXY, HTTP_PROXY=PROXY,
           HTTPS_PROXY=PROXY, no_proxy="", NO_PROXY="", PYTHONUNBUFFERED="1")
ENV.pop("UPSTASH_REDIS_REST_TOKEN", None)
ENV.pop("SECRET_KEY", None)
YTDLP = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
         "--proxy", PROXY, "--socket-timeout", "15", "--no-cache-dir"]
GALLERY = [sys.executable, "-m", "gallery_dl", "--config-ignore", "--proxy", PROXY,
           "--http-timeout", "15"]

TASKS, LOCK = {}, threading.RLock()
JOBS = queue.Queue()
INSPECTS = threading.Semaphore(2)
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif"}
TOO_BIG = f"This file is over the {MAX_FILE // 1048576} MB limit here. The desktop app has no limit."


def friendly(raw):
    text = raw.lower()
    for words, message in (
        (("not a bot", "sign in to confirm"), "This site blocked our server. It usually works in the desktop app."),
        (("login", "log in", "sign in", "cookies", "authorization"), "This link needs a signed-in account. Use the desktop app."),
        (("429", "rate limit", "too many requests"), "The site is rate-limiting our server. Try later or use the app."),
        (("not available in your country", "geo"), "This media is blocked in the server's region."),
        (("unsupported url", "no suitable extractor"), "That site or link isn't supported."),
        (("private", "unavailable", "404", "not found"), "This media is private, removed or unavailable."),
        (("403", "forbidden"), "The site refused our server. Try the desktop app."),
    ):
        if any(w in text for w in words):
            return message
    return "Couldn't get this link. Check it, or try the desktop app."


class MediaError(Exception):
    pass


def kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL) if os.name == "posix" else proc.kill()
    except OSError:
        pass


def capture(cmd, timeout):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV,
                            text=True, errors="replace", start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(proc)
        proc.communicate()
        raise MediaError("The site took too long to answer.")
    return proc.returncode, out, err


def estimate(fmt, duration):
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if not size and duration and fmt.get("tbr"):
        size = fmt["tbr"] * 125 * duration
    return int(size or 0)


def video_info(data, url):
    duration = data.get("duration") or 0
    formats = data.get("formats") or [data]
    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]
    audio_size = max((estimate(f, duration) for f in audio), default=0)
    heights = {}
    for f in formats:
        h = f.get("height")
        if not h or f.get("vcodec") == "none":
            continue
        size = estimate(f, duration)
        if size and f.get("acodec") == "none":
            size += audio_size
        # keep the smallest known estimate for each height
        if h not in heights or (size and (not heights[h] or size < heights[h])):
            heights[h] = size
    options = [{"height": h, "size": s, "too_big": s > MAX_FILE}
               for h, s in sorted(heights.items(), reverse=True)]
    mp3_size = int(duration * 24000)  # 192 kbps
    return {"type": "video", "url": url, "title": data.get("title") or "video",
            "duration": int(duration), "thumbnail": data.get("thumbnail") or "",
            "formats": options or [{"height": 0, "size": 0, "too_big": False}],
            "mp3": {"size": mp3_size, "too_big": mp3_size > MAX_FILE},
            "live": bool(data.get("is_live"))}


def gallery_info(url):
    code, out, err = capture(GALLERY + ["-j", "--range", f"1-{MAX_IMAGES}", url], 90)
    try:
        rows = json.loads(out)
    except ValueError:
        raise MediaError(friendly(err or out))
    images, title = [], ""
    for row in rows:
        if row and row[0] == 3:
            meta = row[2] if len(row) > 2 else {}
            # a bare file link that isn't a picture belongs to yt-dlp, not here
            if meta.get("category") == "directlink" and str(meta.get("extension", "")).lower() not in IMAGE_EXTS:
                continue
            title = title or str(meta.get("title") or meta.get("category") or "")
            images.append({"index": len(images) + 1, "url": row[1]})
    if not images:
        raise MediaError(friendly(err or out))
    return {"type": "images", "url": url, "title": title or "Images", "images": images}


def inspect(url):
    if not INSPECTS.acquire(timeout=30):
        raise MediaError("The server is busy. Try again in a minute.")
    try:
        code, out, err = capture(YTDLP + ["-J", "--flat-playlist", url], 90)
        if code == 0:
            data = json.loads(out)
            is_picture = data.get("extractor_key") == "Generic" and str(data.get("ext", "")).lower() in IMAGE_EXTS
            if data.get("_type") != "playlist" and not is_picture:
                info = video_info(data, url)
                if info["live"]:
                    raise MediaError("Live streams are only in the desktop app.")
                return info
        try:
            return gallery_info(url)
        except MediaError:
            if code == 0:
                raise MediaError("Playlists are only in the desktop app.")
            log.warning("inspect failed for %s: %s", host(url), clip(err))
            raise MediaError(friendly(err))
    finally:
        INSPECTS.release()


def public(task):
    keys = ("id", "status", "percent", "error", "name", "size")
    out = {k: task.get(k) for k in keys}
    if task["status"] == "queued":
        with LOCK:
            out["position"] = sum(1 for t in TASKS.values()
                                  if t["status"] == "queued" and t["created"] < task["created"]) + 1
    return out


def submit(ip, url, mode, height, images):
    with LOCK:
        active = [t for t in TASKS.values() if t["status"] in ("queued", "downloading", "processing")]
        if any(t["ip"] == ip for t in active):
            raise MediaError("You already have a download running.")
        if len(active) >= MAX_QUEUE:
            raise MediaError("The queue is full. Try again in a few minutes.")
        if not limits.reserve_file(ip):
            raise MediaError("Daily limit reached. Try again in 24 hours or use the app.")
        task = {"id": secrets.token_urlsafe(18), "ip": ip, "url": url, "mode": mode,
                "height": height, "images": images, "status": "queued", "percent": 0,
                "created": time.time(), "seen": time.time(), "fetches": 0, "cancel": False}
        TASKS[task["id"]] = task
    JOBS.put(task["id"])
    return task


def command(task, folder):
    if task["mode"] == "image":
        cmd = GALLERY + ["-D", str(folder), "--filesize-max", str(MAX_FILE)]
        picked = ",".join(str(i) for i in task["images"]) or f"1-{MAX_IMAGES}"
        return cmd + ["--range", picked, task["url"]]
    cmd = YTDLP + ["--newline", "--max-filesize", str(MAX_FILE), "--trim-filenames", "120",
                   "-o", str(folder / "%(title).100B.%(ext)s")]
    if task["mode"] == "mp3":
        cmd += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "192K",
                "--embed-thumbnail", "--embed-metadata"]
    else:
        sort = f"res:{task['height']},vcodec:h264,acodec:aac" if task["height"] else "vcodec:h264,acodec:aac"
        cmd += ["-f", "bv*+ba/b", "-S", sort, "--merge-output-format", "mp4",
                "--remux-video", "mp4"]
    return cmd + [task["url"]]


def downloaded_bytes(folder, mode):
    total = 0
    for p in folder.rglob("*"):
        # ignore FFmpeg's output while it merges or converts
        if mode != "image" and not (p.name.endswith(".part") or re.search(r"\.f[\w-]+\.\w+$", p.name)):
            continue
        if ".temp." in p.name:
            continue
        try:
            total += p.stat().st_size if p.is_file() else 0
        except OSError:
            pass
    return total


def run(task):
    folder = ROOT / task["id"]
    folder.mkdir()
    task["status"] = "downloading"
    log = folder.with_suffix(".log")
    try:
        with open(log, "w") as out:
            proc = subprocess.Popen(command(task, folder), stdout=out, stderr=subprocess.STDOUT,
                                    env=ENV, start_new_session=True)
            started = time.time()
            while proc.poll() is None:
                time.sleep(0.5)
                if downloaded_bytes(folder, task["mode"]) > MAX_FILE:
                    kill(proc)
                    raise MediaError(TOO_BIG)
                if task["cancel"] or time.time() - task["seen"] > 180:
                    kill(proc)
                    raise MediaError("Cancelled.")
                if time.time() - started > JOB_TIMEOUT:
                    kill(proc)
                    raise MediaError("This took too long for the free server. Use the app.")
                tail = log.read_text(errors="replace")[-2000:]
                found = re.findall(r"\[download\]\s+([\d.]+)%", tail)
                if found:
                    task["percent"] = max(task["percent"], int(float(found[-1]) * 0.9))
                if re.search(r"\[(Merger|ExtractAudio|VideoRemuxer)\]", tail):
                    task["status"], task["percent"] = "processing", 92
        text = log.read_text(errors="replace")
        if "larger than max-filesize" in text:
            raise MediaError(TOO_BIG)
        if proc.returncode != 0:
            log.warning("%s download failed for %s (exit %s): %s", task["mode"], host(task["url"]), proc.returncode, clip(text))
            raise MediaError(friendly(text[-3000:]))
        finish(task, folder)
    finally:
        log.unlink(missing_ok=True)


def finish(task, folder):
    skip = (".part", ".ytdl", ".webp", ".json")
    files = sorted(p for p in folder.rglob("*") if p.is_file()
                   and (task["mode"] == "image" or not p.name.endswith(skip)))
    if task["mode"] != "image":
        wanted = ".mp3" if task["mode"] == "mp3" else ".mp4"
        files = [p for p in files if p.suffix.lower() == wanted]
    if not files:
        raise MediaError("Nothing was downloaded. The site may have refused the server.")
    if task["mode"] == "image" and len(files) > 1:
        result = folder / "beans-images.zip"
        with zipfile.ZipFile(result, "w", zipfile.ZIP_STORED) as z:
            for p in files:
                z.write(p, p.relative_to(folder))
                p.unlink()
    else:
        result = files[0]
    size = result.stat().st_size
    if size > MAX_FILE:
        raise MediaError(TOO_BIG)
    if limits.month_used() + size > limits.MONTHLY_CAP:
        raise MediaError("The demo has used its bandwidth for this month. Get the app instead.")
    task.update(path=str(result), name=result.name, size=size, percent=100,
                status="ready", done=time.time())


def worker():
    while True:
        task = TASKS.get(JOBS.get())
        if not task or task["status"] != "queued":
            continue
        try:
            if task["cancel"] or time.time() - task["seen"] > 180:
                raise MediaError("Cancelled.")
            run(task)
        except Exception as e:
            if not isinstance(e, MediaError):
                log.exception("unexpected error in download %s", task["id"][:6])
            fail(task, str(e) if isinstance(e, MediaError) else "Something went wrong on the server.")


def fail(task, message):
    task.update(status="failed", error=message, done=time.time())
    shutil.rmtree(ROOT / task["id"], ignore_errors=True)
    try:
        limits.release_file(task["ip"])
    except limits.StoreError:
        pass


def cleaner():
    while True:
        time.sleep(30)
        with LOCK:
            for tid, t in list(TASKS.items()):
                if t.get("done") and time.time() - t["done"] > KEEP_SECONDS:
                    shutil.rmtree(ROOT / tid, ignore_errors=True)
                    del TASKS[tid]


threading.Thread(target=worker, daemon=True).start()
threading.Thread(target=cleaner, daemon=True).start()
