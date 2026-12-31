# agent.md — Beans Extractor web version

Notes for the author (CoffeeUnderFlow) and for Claude. Read this before changing anything.

## 1. What this is
A small web version of the desktop app [Beans Extractor](https://github.com/CoffeeUnderFlow/Beans-Extractor). It is made to be **embedded as an iframe** on https://coffeeunderflow.in/ and runs on Render's free plan. The site owns the header, about page and legal pages, so this page has **no header, no "web demo" wording and no tagline**. It only has the app's own screens.

License: GPL-2.0-only (`LICENSE`), same as the desktop app.

## 2. Features
**Kept:** link inspection, MP4 video, MP3 audio, image galleries (ZIP), one download at a time, simple progress, history in the browser, theme set by the host site.
**Dropped:** playlists, subtitles, cookies, settings, about and legal pages.

**Limits**
- Sign in by typing today's date (India time, DD-MM-YYYY). It only stops simple bots. 5 wrong tries lock the visitor for 15 minutes. An empty or unfinished date shows "No date entered" or "Enter the full date" and does **not** count as a wrong try.
- 200 MB per file. Options over that are greyed out with an info icon.
- 2 files per IP per day. After the limit, the visitor is blocked for 24 hours.
- 30 link inspections per IP per hour.
- 4 GB per month in total (`MONTHLY_CAP_MB`), so Render does not suspend the service.
- After every download, successful or not, the page shows the desktop app card (reason, bullets, GitHub Releases link).

## 3. Stack
- Python 3.12, Flask, gunicorn (`-w 1 --threads 8`). **One worker only**: the queue and tasks live in memory.
- yt-dlp, gallery-dl, FFmpeg, curl_cffi, deno (JavaScript runtime for yt-dlp).
- Upstash Redis (REST) for limits. Locally, an in-memory store is used for tests.
- Front end: plain HTML, CSS and JavaScript. No framework, no build step, no CDN.
- Docker on Render free plan (`render.yaml`, Blueprint).

## 4. Layout
```text
beans-web/
├── app.py            # routes, sign-in token, CSP header
├── media.py          # inspect, queue, run, finish, cleaner
├── limits.py         # Upstash / Memory / Missing stores, Lua scripts
├── guard.py          # SSRF guard: local proxy + URL check
├── static/
│   ├── index.html    # all screens
│   ├── style.css     # tokens from the desktop sidebar.css + pill styles
│   └── main.js       # screens, inspect, download, polling
├── Dockerfile  render.yaml  requirements.txt
├── README.md  agent.md  LICENSE  .gitignore  .dockerignore
```

## 5. Routes
| Route | Use |
|---|---|
| `GET /` | the page |
| `GET /healthz` | Render health check, returns `ok` |
| `GET /api/config` | allowed origins for theme messages |
| `POST /api/login` | check the date, return a token (12 h) |
| `GET /api/quota` | files left today |
| `POST /api/inspect` | read a link |
| `POST /api/download` | start a download |
| `GET /api/task/<id>` and `POST /api/task/<id>/cancel` | progress, cancel |
| `GET /api/file/<id>` | the file; 2 fetches, then deleted |

The token goes in the `X-Beans-Token` header. `/api/file/<id>` uses the unguessable task id because a plain browser download cannot send headers.

## 6. Security rules (do not weaken)
- **IPs are stored only as HMAC-SHA256 hashes** (key `SECRET_KEY`, first 24 hex chars). Keys: `files:<hash>` 24 h, `bad:<hash>` 15 min, `inspect:<hash>` 1 h, `bytes:YYYY-MM` 40 days.
- **Client IP:** `CF-Connecting-IP` on Render, otherwise `request.remote_addr`. `X-Forwarded-For` is deliberately not used. This is **not yet tested on Render**; check per-IP counting from two networks after deploy.
- **SSRF guard:** `guard.py` runs a local proxy on 127.0.0.1 that refuses non-public addresses (all addresses a name resolves to must be public; IPv4 is preferred, IPv4-mapped IPv6 is checked as IPv4) and ports other than 80, 443, 8080, 8443. yt-dlp, gallery-dl and FFmpeg are forced through it. Their environment has no Upstash token and no `SECRET_KEY`.
- **CSP:** `default-src 'self'; img-src 'self' https: data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self' <ALLOWED_ORIGINS>`. This **blocks inline `style="..."`**. Use classes and the `hidden` attribute. Setting `element.style.x` from JavaScript is allowed.
- Without the Upstash variables on Render, downloads are refused (the `Missing` store).
- No secrets in the repo. Set them in Render.

## 7. Front end
- Screens (separate, one at a time): `login`, `input`, `pick`, `progress`, `done`. `showScreen(name)` in `main.js`.
- **Hero** ("Paste a link. Get the file." and the sub line, same as the desktop home screen) shows on the `login` and `input` screens only. To drop the sub line, remove `.hero-sub` from `index.html`.
- **UI size:** `--ui-scale` at the top of `style.css` (CSS `zoom` on `.extractor-card`). The tooltip sits outside the card, so it scales itself with `calc(... * var(--ui-scale))`.
- Colours: the "1. TOKENS" block in `style.css` (warm dark / warm light) is the owner's. Do not change it without being asked. Button text and the loading dots use `--on-accent`.
- Format pills are kept short on purpose (about 44 px before scaling).
- **Paste button:** reads the clipboard. If the browser refuses, it focuses and selects the box and shows a Ctrl+V hint. The embedding iframe needs `allow="clipboard-read; clipboard-write"`.
- **Desktop app link:** `window.open`; a sandboxed iframe without `allow-popups` blocks that, so the page posts `beans-open` to the parent and shows the address to copy.
- Input screen: only the link box. Errors go in a banner above it. The app card shows below the result.
- Greyed pills have an info icon (`.beans-info`). **All info icons open on click, never on hover.** Click again, click elsewhere or press Esc to close.
- Loading dots animation is named `bouncePattern` (1.2 s, 4 dots).
- Selection colour: `greenyellow`.
- Theme: `?theme=dark|light`, and `postMessage({type:'beans-theme', theme})` from the host. The page accepts it only from its parent window (`e.source === window.parent`), so any site address works. The host site has to send it when its theme button is used (see the README snippet). The page sends `beans-ready`, `beans-height` and `beans-open` to the parent.
- The page uses a solid `--bg-main` background because the iframe is as tall as its content.

## 8. Rules the owner decided
- Short answers. Give complete files or patch scripts, never half snippets.
- No native confirm dialogs. No pulsing buttons.
- Do not propose again: a top pill or strip for updates, a spinner for restart, theme change by clicking the whole row, a language switcher next to the theme.
- Do not say the real UI was seen from a sandbox unless it was actually tested.
- Keep the look the same as the desktop app. Take tokens from its `sidebar.css`, do not guess them.

## 9. Testing
- Backend: Flask test client. Lua scripts tested with `fakeredis[lua]`.
- UI: Playwright (Chromium), phone 390 px and desktop 1000 px, dark and light. **Treat any CSP warning as a failure** (inline style, style-src, script-src).
- Run locally: `pip install -r requirements.txt`, then `python app.py`, open http://127.0.0.1:5000. Needs FFmpeg.

## 9b. Logs (Render > Logs tab)
- On every start or wake-up: `beans-web started: limits store <Upstash|Memory|Missing>, max file ..., ...`. If the store is `Missing`, a warning says the Upstash variables are not set.
- A failed inspect or download: `inspect failed for <host>: ...` or `<mode> download failed for <host> (exit N): ...`, with the real yt-dlp / gallery-dl error. Link query strings are removed and only the host is logged, never the full link or the visitor's IP.
- An unexpected error in the download worker is logged with a traceback (the visitor only sees "Something went wrong on the server.").
- The code uses the `gunicorn.error` logger, so everything lands in the same log as gunicorn.

## 10. Known gaps
- Not tested: the Docker build, real Render and Upstash, the real iframe on the site, the `CF-Connecting-IP` assumption, Cancel during a slow download.
- YouTube and Instagram often block Render's IPs.
- The free server sleeps after 15 minutes idle (about 1 minute to wake) and loses state on restart.
- Files that report no size are only stopped when they pass 200 MB during the download.
- Links are saved in `localStorage['beans-web-history']` but no screen shows them yet.
- On Windows, Cancel may leave FFmpeg running (local testing only).

## 11. Updating
- yt-dlp: Render > Manual Deploy > Clear build cache & deploy, about monthly.
- Watch Render bandwidth in the first week. The 4 GB cap is a guess.
- When the desktop design changes, copy the new tokens from its `sidebar.css`.
