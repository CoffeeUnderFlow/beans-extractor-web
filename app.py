"""Beans Extractor, web version."""
import os, secrets, shutil, time
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory
from itsdangerous import BadSignature, URLSafeTimedSerializer

os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))

import guard
import limits
import media

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
signer = URLSafeTimedSerializer(os.environ["SECRET_KEY"], salt="beans-login")
ORIGINS = os.getenv("ALLOWED_ORIGINS", "https://coffeeunderflow.in https://www.coffeeunderflow.in").split()
TOKEN_AGE = 12 * 3600


def client_ip():
    # Render sits behind Cloudflare, which sets this header itself.
    # X-Forwarded-For is not used because visitors can fake it.
    if limits.ON_RENDER and request.headers.get("CF-Connecting-IP"):
        return request.headers["CF-Connecting-IP"]
    return request.remote_addr or "unknown"


def error(message, code=400):
    return jsonify(success=False, error=message), code


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def logged_in(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            signer.loads(request.headers.get("X-Beans-Token", ""), max_age=TOKEN_AGE)
        except BadSignature:
            return error("Please enter today's date again.", 401)
        return view(*args, **kwargs)
    return wrapped


@app.errorhandler(limits.StoreError)
def store_down(e):
    app.logger.error("limit database: %s", e)
    return error("The limit database is unreachable. Try again later.", 503)


@app.after_request
def headers(resp):
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https: data:; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'self' " + " ".join(ORIGINS))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/api/config")
def config():
    return jsonify(origins=ORIGINS, max_mb=media.MAX_FILE // 1048576, per_day=limits.FILES_PER_DAY)


@app.post("/api/login")
def login():
    ip = client_ip()
    if limits.count("bad", ip) >= 5:
        minutes = limits.seconds_left("bad", ip) // 60 + 1
        return error(f"Too many wrong tries. Wait {minutes} minutes.", 429)
    typed = str(body().get("date", "")).strip().replace("/", "-")
    if not typed:
        return error("No date entered. Type today's date.", 400)
    try:
        given = datetime.strptime(typed, "%d-%m-%Y").date()
    except ValueError:
        return error("Enter the full date as DD-MM-YYYY.", 400)
    if given != datetime.now(limits.IST).date():
        limits.hit("bad", ip, 900)
        return error("That isn't today's date. Use DD-MM-YYYY (India time).", 401)
    return jsonify(success=True, token=signer.dumps("ok"))


@app.get("/api/quota")
@logged_in
def quota():
    ip = client_ip()
    left = limits.files_left(ip)
    return jsonify(left=left, per_day=limits.FILES_PER_DAY,
                   wait=0 if left else limits.seconds_left("files", ip))


@app.post("/api/inspect")
@logged_in
def inspect():
    url = str(body().get("url", "")).strip()
    if len(url) > 2000 or not guard.check_url(url):
        return error("Paste a public http or https link.")
    if limits.hit("inspect", client_ip(), 3600) > 30:
        return error("Too many links this hour. Try again later.", 429)
    try:
        return jsonify(success=True, data=media.inspect(url))
    except media.MediaError as e:
        return error(str(e), 422)


@app.post("/api/download")
@logged_in
def download():
    data = body()
    url, mode = str(data.get("url", "")).strip(), data.get("mode")
    if mode not in ("video", "mp3", "image") or len(url) > 2000 or not guard.check_url(url):
        return error("Invalid request.")
    try:
        height = max(0, min(int(data.get("height") or 0), 4320))
        images = sorted({int(i) for i in data.get("images") or [] if 1 <= int(i) <= media.MAX_IMAGES})
    except (TypeError, ValueError):
        return error("Invalid request.")
    if limits.month_used() >= limits.MONTHLY_CAP:
        return error("The demo has used its bandwidth for this month. Get the app instead.", 429)
    try:
        task = media.submit(client_ip(), url, mode, height, images)
    except media.MediaError as e:
        return error(str(e), 429)
    return jsonify(success=True, task=media.public(task))


def own_task(task_id):
    task = media.TASKS.get(task_id)
    return task if task and task["ip"] == client_ip() else None


@app.get("/api/task/<task_id>")
@logged_in
def progress(task_id):
    task = own_task(task_id)
    if not task:
        return error("That download is gone. The server may have restarted.", 404)
    task["seen"] = time.time()
    return jsonify(success=True, task=media.public(task))


@app.post("/api/task/<task_id>/cancel")
@logged_in
def cancel(task_id):
    task = own_task(task_id)
    if task:
        task["cancel"] = True
    return jsonify(success=True)


@app.get("/api/file/<task_id>")
def file(task_id):
    # A plain browser download can't send headers, so the unguessable id is the key.
    with media.LOCK:
        task = media.TASKS.get(task_id)
        if not task or task["status"] != "ready" or not Path(task["path"]).exists():
            return error("This file has expired.", 404)
        if task["fetches"] >= media.MAX_FETCHES:
            return error("This file was already downloaded.", 410)
        if limits.month_used() + task["size"] > limits.MONTHLY_CAP:
            return error("The demo has used its bandwidth for this month.", 429)
        limits.add_bytes(task["size"])
        task["fetches"] += 1
        last = task["fetches"] >= media.MAX_FETCHES
        response = send_file(task["path"], as_attachment=True, download_name=task["name"],
                             conditional=False)
    if last:
        response.direct_passthrough = False  # so call_on_close runs under gunicorn
        response.call_on_close(lambda: shutil.rmtree(media.ROOT / task_id, ignore_errors=True))
    return response


if __name__ == "__main__":
    app.run(port=int(os.getenv("PORT", "5000")))
