# Beans Extractor web demo

A small web version of [Beans Extractor](https://github.com/CoffeeUnderFlow/Beans-Extractor), made to be embedded in a website.

## Deploy
1. **Upstash:** create a free Redis database at upstash.com. Copy the REST URL and REST token.
2. **GitHub:** push these files to a new repo.
3. **Render:** New > Blueprint, pick the repo, then paste the two Upstash values when asked.
4. Open the `onrender.com` address and type today's date (India time).

Without the Upstash values, downloads are refused on Render.

## Embed
Replace `YOUR-APP` in both places.

```html
<iframe id="beans" src="https://YOUR-APP.onrender.com/?theme=dark" title="Beans Extractor"
        style="width:100%;border:0;height:600px" allow="clipboard-read"></iframe>
<script>
const beans = document.getElementById('beans');
const BEANS = 'https://YOUR-APP.onrender.com';
// call this whenever your site's theme changes: beansTheme('light') or beansTheme('dark')
let theme = 'dark';
function beansTheme(t){ theme = t; beans.contentWindow.postMessage({type:'beans-theme', theme:t}, BEANS); }
addEventListener('message', e => {
  if (e.origin !== BEANS) return;
  if (e.data.type === 'beans-ready') beansTheme(theme);
  if (e.data.type === 'beans-height') beans.style.height = e.data.height + 'px';
});
</script>
```

If you add a `sandbox` attribute, it needs `allow-scripts allow-same-origin allow-forms allow-downloads allow-popups allow-popups-to-escape-sandbox`.
The page uses a solid background. To match your site, change `--bg-main` and the other colours at the top of `static/style.css`.
If your site has another address, change `ALLOWED_ORIGINS` in Render.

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
