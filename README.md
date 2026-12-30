# Beans Extractor web demo

A small web version of [Beans Extractor](https://github.com/CoffeeUnderFlow/Beans-Extractor), made to be embedded in a website.

It does less than the desktop app: video (MP4), audio (MP3) and image downloads, one at a time, with a 200 MB file limit and 2 files per IP per day. It has no playlists, subtitles or cookies. The full app has none of these limits.

## Deploy
1. **Upstash:** create a free Redis database at upstash.com. Copy the REST URL and REST token.
2. **GitHub:** push these files to a new repo.
3. **Render:** New > Blueprint, pick the repo, then paste the two Upstash values when asked.
4. Open the `onrender.com` address and type today's date (India time).

Without the Upstash values, downloads are refused on Render.

## Embed
Replace `YOUR-APP` in both places. Put this on the page where the demo should appear.

```html
<iframe id="beans" src="https://YOUR-APP.onrender.com/?theme=dark" title="Beans Extractor"
        style="width:100%;border:0;height:600px" allow="clipboard-read; clipboard-write"></iframe>
<script>
const beans = document.getElementById('beans');
const BEANS = 'https://YOUR-APP.onrender.com';

// Is your site dark right now? Change this to match how your theme button works.
const isDark = () => {
  const r = document.documentElement;
  if (r.dataset.theme) return r.dataset.theme === 'dark';
  if (r.classList.contains('dark')) return true;
  if (r.classList.contains('light')) return false;
  return matchMedia('(prefers-color-scheme: dark)').matches;
};

let theme = isDark() ? 'dark' : 'light';
const beansTheme = t => { theme = t; beans.contentWindow.postMessage({ type: 'beans-theme', theme: t }, BEANS); };

addEventListener('message', e => {
  if (e.origin !== BEANS) return;
  if (e.data.type === 'beans-ready') beansTheme(theme);                          // first load
  if (e.data.type === 'beans-height') beans.style.height = e.data.height + 'px'; // frame grows with the page
  if (e.data.type === 'beans-open' && String(e.data.url).startsWith('https://github.com/CoffeeUnderFlow/'))
    window.open(e.data.url, '_blank', 'noopener');                               // only needed if the frame has a sandbox
});

// Follow your theme button: this watches <html> for a data-theme or class change.
new MutationObserver(() => beansTheme(isDark() ? 'dark' : 'light'))
  .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] });
</script>
```

If your theme is kept somewhere else (for example on `<body>`), watch that element instead, or call `beansTheme('light')` or `beansTheme('dark')` from your own theme button.

## Fixing problems on your site
| What you see | Cause and fix |
|---|---|
| Paste button says "This browser blocked the paste button" | The iframe needs `allow="clipboard-read; clipboard-write"`. The browser also asks the visitor once. If they pressed Block, they can re-allow it in the address bar. Ctrl+V in the box always works. |
| "Download from GitHub" does nothing | The iframe has a `sandbox` attribute without `allow-popups`. Add `allow-popups allow-popups-to-escape-sandbox`, or keep the `beans-open` line above so your site opens the link. The page also shows the address to copy. |
| Theme only changes after a refresh | Your site has to tell the frame when the theme changes. Use the `MutationObserver` above, or call `beansTheme()` from your theme button. |

If you use a `sandbox` attribute, it needs `allow-scripts allow-same-origin allow-forms allow-downloads allow-popups allow-popups-to-escape-sandbox`.

## Size and colours
- **UI size:** change `--ui-scale` at the top of `static/style.css` (`1.1` by default). Higher makes everything bigger inside the iframe, lower makes it smaller.
- **Colours:** the tokens are under "1. TOKENS" in the same file. The page uses a solid background (`--bg-main`).
- If your site has another address, change `ALLOWED_ORIGINS` in Render.

## Settings (environment variables)
| Name | Default |
|---|---|
| `MAX_FILE_MB` | 200 |
| `FILES_PER_DAY` | 2 |
| `MONTHLY_CAP_MB` | 4000 |
| `JOB_TIMEOUT` (seconds) | 1200 |

## Put this on your site's privacy page
The demo stores a scrambled (hashed) form of your IP address for up to 24 hours to enforce download limits. Download history stays in your browser. Files are deleted from the server after you download them, or after about 10 minutes.

## Good to know
- YouTube and Instagram often block server addresses.
- The free server sleeps when idle and takes about a minute to wake.
- To update yt-dlp: Manual Deploy > Clear build cache & deploy.
- The date login only stops simple bots. Anyone can guess it.

## Test on your PC
Needs Python 3.10+ and FFmpeg. `pip install -r requirements.txt`, then `python app.py` and open http://127.0.0.1:5000. Limits are kept in memory locally. On Windows, Cancel may leave FFmpeg running.

## Files
| File | What it does |
|---|---|
| `app.py` | Flask routes, sign-in, security headers |
| `media.py` | Inspect, download queue, progress, ZIP for images |
| `limits.py` | Daily and monthly limits in Upstash Redis |
| `guard.py` | Blocks links to private and internal addresses |
| `static/` | The page: `index.html`, `style.css`, `main.js` |
| `Dockerfile`, `render.yaml` | Render deploy |
| `agent.md` | Notes for working on this project |

## License
This project is licensed under the **GNU General Public License v2.0 only (GPL-2.0-only)**, the same as the desktop app. The full text is in the [`LICENSE`](LICENSE) file.

It runs these tools on the server:
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense)
- [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0)
- [FFmpeg](https://ffmpeg.org/) (installed from Debian packages, GPL)
- [Flask](https://flask.palletsprojects.com/) (BSD-3)

If you copy or change this project, you must keep the same license and make your source available.

This is a personal, educational project. Download only what you have the right to download.
