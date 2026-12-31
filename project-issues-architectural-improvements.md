# Beans Extractor Web — Issues, Fixes & Architectural Improvements

This document outlines the technical issues identified in `app.py`, `media.py`, `limits.py`, `guard.py`, `render.yaml`, and `requirements.txt`, along with concrete solutions and architectural improvements for speed and reliability—especially on Render's free Docker tier.

---

## 1. Critical Reliability & 502 Issues

### 1.1 Free-Tier Memory Exhaustion (OOM / `SIGKILL` → 502)

* **Where:** `media.py`, `requirements.txt`, `Dockerfile` (Gunicorn config)
* **Issue:** Running Gunicorn alongside `yt-dlp[default,curl-cffi]`, `gallery-dl`, `FFmpeg` subprocesses, and an in-process proxy can spike past Render's free-tier RAM (512 MB), especially during video remuxing, audio conversion, or cold starts. When the OS sends `SIGKILL`, Render/Cloudflare surfaces a `502 Bad Gateway` with no Python traceback.
* **Fix:**
  * Run Gunicorn with **1 worker** (`--workers 1 --threads 4 --worker-class gthread`) to avoid duplicating Python, `guard.py`, `media.py` background threads, and in-memory `TASKS` across workers.
  * Lower `MAX_FILE_MB` conservatively (e.g., `50`–`100` MB on the free tier) so downloads + FFmpeg muxing stay safely under disk and memory limits.
  * Set `PYTHONUNBUFFERED=1` in the container/environment so logs flush immediately before any crash or kill.

### 1.2 Import-Time Side Effects in `media.py`

* **Where:** `media.py` (lines 14–18, 250–251)
* **Issue:** Importing `media.py` immediately deletes/recreates `ROOT`, starts the `guard.start()` local proxy, and spawns the `worker` and `cleaner` daemon threads. If Gunicorn forks multiple workers, preloads the app, or imports `media` in a CLI/health context, you get duplicate proxies, competing threads wiping `ROOT`, or stalled startup.
* **Fix:**
  * Move `ROOT` setup, `guard.start()`, and thread startup into an idempotent `init()` function guarded by a lock/flag, and call it once at server boot.
  * Ensure Gunicorn runs a single worker process so `TASKS`, `JOBS`, and `ROOT` remain consistent.

### 1.3 In-Memory Task State & Ephemeral Disk Loss

* **Where:** `app.py`, `media.py`
* **Issue:** `TASKS`, `JOBS`, and downloaded files live only in process memory and `/tmp/beans-web`. Any restart, deploy, or idle spin-down wipes all active/ready jobs.
* **Fix:**
  * Keep the UI messaging clear when a task returns `404` (already handled nicely).
  * For reliability beyond single-node free tier, store task metadata and status in Redis (Upstash) and stream files directly or store temporary artifacts in object storage (e.g., Cloudflare R2 / S3-compatible bucket with a short TTL).

### 1.4 Unsynchronized Reads on `media.TASKS`

* **Where:** `app.py` (`own_task`)
* **Issue:** `own_task()` reads `media.TASKS.get(task_id)` without acquiring `media.LOCK`, creating a minor race condition with `cleaner()` deleting expired tasks in another thread.
* **Fix:**
  * Wrap reads/updates in `own_task()` and `progress()`/`cancel()` inside `with media.LOCK:` (or expose thread-safe helper functions in `media.py`).

---

## 2. Correctness, Billing & Security Issues

### 2.1 Bandwidth Charged Before Transfer Completes

* **Where:** `app.py` (`/api/file/<task_id>`)
* **Issue:** `limits.add_bytes(task["size"])` and `task["fetches"] += 1` execute before `send_file()` finishes streaming. If the visitor cancels the download or drops the connection, the monthly bandwidth cap and fetch limit are still deducted.
* **Fix:**
  * Only increment `fetches` / `add_bytes` when the transfer actually completes (or accept the approximation and document it if strict accuracy isn't needed).
  * Note that setting `response.direct_passthrough = False` forces Flask/Gunicorn to buffer the file in Python instead of using `sendfile`, which increases memory usage on large files. Clean up expired files in `cleaner()` instead when possible.

### 2.2 Broad `429` Status Codes on `media.submit()`

* **Where:** `app.py` (`/api/download`), `media.py` (`submit`)
* **Issue:** `download()` catches all `MediaError` exceptions from `submit()` and returns HTTP `429`—even for cases like "You already have a download running" or "The queue is full", where `409 Conflict` or `503 Service Unavailable` may be more accurate for clients.
* **Fix:** Attach an optional `status_code` attribute to `MediaError` (defaulting to `422` or `400`) and return it cleanly in `app.py`.

### 2.3 Upstash Environment Verification on Render

* **Where:** `render.yaml`, `limits.py`
* **Issue:** `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` are marked `sync: false` in `render.yaml`. If either is missing or rotated in the Render dashboard, `ON_RENDER` switches `limits.store` to `Missing()`, causing `503` errors on login, quota, inspect, and download endpoints.
* **Fix:**
  * Verify both variables are populated in the Render Environment tab.
  * Add a lightweight readiness check (separate from `/healthz` so Render doesn't flap the instance) or log a clear startup warning if Upstash is unreachable.

### 2.4 `guard.py` Proxy Edge Cases

* **Where:** `guard.py` (`public_address`, `Handler`)
* **Issue:**
  * `public_address()` iterates through all `getaddrinfo` results and validates each IP, then returns the last `info[4][0]`—leaving no guarantee the first reachable family (IPv4 vs IPv6) is used, and returning a potentially slow/unroutable IPv6 address inside containers without IPv6 egress.
  * `ThreadingTCPServer` uses the default `request_queue_size` (5) and spawns a new thread per connection with no cap.
* **Fix:**
  * Prefer returning the first validated IPv4 address when available (falling back to IPv6 only if needed).
  * Set `allow_reuse_address = True` and consider a bounded thread pool or concurrency limit on `Server`.

---

## 3. System & Architectural Improvements

### 3.1 Separate Fast API from Heavy Media Processing

* **Current:** One free web container runs Flask, Gunicorn, the SSRF proxy, `yt-dlp`, `gallery-dl`, and `FFmpeg` simultaneously.
* **Improvement:** If traffic grows, split into:
  * **Web Service (lightweight):** Auth, quota, `/api/inspect`, task submission, and status polling.
  * **Worker Service:** Pulls jobs from a Redis queue (Upstash/RQ/Celery), runs `yt-dlp`/`gallery-dl`/`FFmpeg`, uploads results to temporary object storage (R2/S3), and updates job status in Redis.

### 3.2 Faster & Lighter Cold Starts

* **Avoid unnecessary dependencies at boot:** Lazy-import heavy modules inside request/worker paths if they aren't needed to serve `/` and `/healthz`.
* **Keep `render.yaml` & `Dockerfile` slim:**
  * Exclude `.git/`, `__pycache__/`, and local artifacts via `.dockerignore`.
  * Use multi-stage Docker builds or `--no-cache-dir` for `pip install` so images deploy and wake faster on Render.
* **Gunicorn tuning:** For a single free-tier container, start with:

  ```bash
  gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --worker-class gthread --timeout 120 --graceful-timeout 30
  ```

### 3.3 Better Observability & Debugging

* **Structured logging:** Log request ID, route, duration, and subprocess exit codes (without logging user URLs with sensitive tokens) so intermittent `502`s are immediately traceable in Render Logs.
* **Log subprocess errors safely:** When `friendly()` hides a failure from the user, log a truncated, sanitized snippet of `err` server-side so you can diagnose extractor breakages without exposing internals to visitors.
* **Disk & memory guards:** Log or expose `/tmp/beans-web` usage and current queue length in an internal debug log during `cleaner()` sweeps.

### 3.4 Smarter Media Processing

* **Avoid unnecessary remuxing/re-encoding:** Where the selected format is already compatible (`.mp4` h264/aac), prefer `--remux-video` (stream copy) over re-encoding to keep CPU and RAM low.
* **Fail fast on unsupported sizes:** Use `yt-dlp`'s metadata estimate in `inspect()` to clearly disable formats over `MAX_FILE_MB` before queueing a job.
* **Clean up partial files aggressively:** On `cancel` or `timeout`, ensure `kill(proc)` terminates the whole process group (already done with `start_new_session=True` + `os.killpg`) and immediately remove the task folder in `finally` to prevent `/tmp` from filling up.

---

## 4. Pre-Deploy Checklist

1. **Docker & Gunicorn:** Confirm `--workers 1`, `--threads 4`, `--timeout 120`, and `PYTHONUNBUFFERED=1`.
2. **Environment Variables:** Confirm `SECRET_KEY`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, and `ALLOWED_ORIGINS` are set in Render.
3. **Health Check:** Keep `/healthz` fast and dependency-free (already returns `"ok"`).
4. **Repository Hygiene:** Keep `.git/` and `__pycache__/` out of build archives and Docker context via `.dockerignore`.
5. **Post-Deploy Verification:**
   * Hit `/healthz` → expect `200 OK`.
   * Hit `/` after an idle period → confirm clean wake-up.
   * Run one small `/api/inspect` + `/api/download` while watching Render Logs and Metrics for memory spikes.