/* Beans Extractor web. Flow follows the desktop main.js, one screen at a time:
   login -> input -> pick -> progress -> done. */
'use strict';

const $ = id => document.getElementById(id);

const SCREENS = { login: 'login-form', input: 'phase-2', pick: 'phase-3', progress: 'progress', done: 'done' };

let token = '';
let screen = 'login';
let activeMedia = null;
let selectedFormat = { mode: 'video', height: 0 };
let imageGallery = [];
let currentImageIndex = 0;
let selectedImageIndexes = new Set();
let inspectController = null;
let errorTimeout = null;
let taskId = null;
let pollTimer = null;
let limitReached = false;   // today's files are used up
let linkFailed = false;     // the last link could not be read
let origins = [];
let maxMb = 200;

// Browsers can refuse storage (private windows, blocked cookies), so every use is guarded.
const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* ignore */ } }
};

/* ---------- Theme and iframe messages (the host site controls the theme) ---------- */

const setTheme = value => {
    if (value === 'light' || value === 'dark') document.documentElement.dataset.theme = value;
};
setTheme(new URLSearchParams(location.search).get('theme'));
// Only the page that embeds this one can change the theme. The embedding addresses are already
// limited by the frame-ancestors header, so no address list is needed here.
window.addEventListener('message', e => {
    if (e.source === window.parent && e.data && e.data.type === 'beans-theme') setTheme(e.data.theme);
});
const tellParentReady = () => { if (window.parent !== window) window.parent.postMessage({ type: 'beans-ready' }, '*'); };
tellParentReady();
fetch('/api/config').then(r => r.json()).then(c => {
    origins = c.origins || [];
    maxMb = c.max_mb || 200;
    tellParentReady();
}).catch(() => {});
new ResizeObserver(() => {
    if (window.parent !== window) {
        window.parent.postMessage({ type: 'beans-height', height: Math.ceil(document.body.getBoundingClientRect().height) }, '*');
    }
}).observe(document.body);

/* ---------- Info icons: open on click only (no hover) ---------- */

const tipEl = document.createElement('div');
tipEl.className = 'beans-tip';
tipEl.setAttribute('role', 'tooltip');
document.body.appendChild(tipEl);
let tipOwner = null;

const showTip = anchor => {
    tipEl.textContent = anchor.dataset.tip;
    tipEl.classList.add('show');
    const rect = anchor.getBoundingClientRect();
    const width = tipEl.offsetWidth;
    const height = tipEl.offsetHeight;
    const left = Math.max(8, Math.min(window.innerWidth - width - 8, rect.left + rect.width / 2 - width / 2));
    const above = rect.top - height - 8;
    tipEl.style.left = `${left}px`;
    tipEl.style.top = `${above >= 8 ? above : rect.bottom + 8}px`;
};
const hideTip = () => {
    tipOwner = null;
    tipEl.classList.remove('show');
};
document.addEventListener('click', event => {
    const anchor = event.target.closest('.beans-info[data-tip]');
    if (anchor) {
        event.preventDefault();
        event.stopPropagation();
        if (tipOwner === anchor) hideTip();
        else { tipOwner = anchor; showTip(anchor); }
    } else if (tipOwner) {
        hideTip();
    }
}, true);
document.addEventListener('keydown', event => { if (event.key === 'Escape' && tipOwner) hideTip(); });
document.addEventListener('scroll', hideTip, true);
window.addEventListener('resize', hideTip);

/* ---------- Errors (banner above the page) ---------- */

const clearError = () => {
    clearTimeout(errorTimeout);
    $('error-banner').hidden = true;
};
const showError = (msg, sticky = false) => {
    clearError();
    $('error-banner').textContent = String(msg);
    $('error-banner').hidden = false;
    if (!sticky) errorTimeout = setTimeout(clearError, 7000);
};

/* ---------- Screens ---------- */

const APP_REASONS = {
    ok: 'Your file is on its way. The app does more, with no web limits.',
    fail: "That didn't work here. The app runs on your own PC and often succeeds where a shared server is blocked.",
    limit: "You've used today's free downloads. The app has no daily limit."
};
const setAppReason = kind => { $('app-reason').textContent = APP_REASONS[kind]; };

const showScreen = (name, keepError = false) => {
    screen = name;
    for (const [key, id] of Object.entries(SCREENS)) $(id).hidden = key !== name;
    $('hero').hidden = !(name === 'login' || name === 'input');
    // The app card sits below the result, and under the link box when the limit is used up or a link failed.
    $('app-card').hidden = !(name === 'done' || (name === 'input' && (limitReached || linkFailed)));
    if (!keepError) clearError();
    hideTip();
};

const api = async (path, body, signal) => {
    const response = await fetch(path, {
        method: body ? 'POST' : 'GET',
        signal,
        headers: { 'Content-Type': 'application/json', 'X-Beans-Token': token },
        body: body ? JSON.stringify(body) : undefined
    });
    const data = await response.json().catch(() => ({ error: 'The server is waking up or busy. Try again in a minute.' }));
    if (!response.ok) {
        if (response.status === 401 && path !== '/api/login') showLogin();
        throw new Error(data.error || 'Request failed.');
    }
    return data;
};

const formatDuration = value => {
    const total = Number(value || 0);
    if (!total) return '';
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = Math.floor(total % 60);
    return h
        ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
        : `${m}:${String(s).padStart(2, '0')}`;
};
const sizeText = bytes => (bytes ? `~${Math.max(1, Math.round(bytes / 1048576))} MB` : '');

/* ---------- Screen 1: sign in ---------- */

const showLogin = () => {
    token = '';
    clearTimeout(pollTimer);
    showScreen('login', true);
};

$('date-input').addEventListener('input', e => {
    if (e.inputType && e.inputType.startsWith('delete')) return;
    const digits = e.target.value.replace(/\D/g, '').slice(0, 8);
    e.target.value = [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4)].filter(Boolean).join('-');
});

$('login-form').addEventListener('submit', async e => {
    e.preventDefault();
    clearError();
    const typed = $('date-input').value.trim();
    if (!typed) { showError('No date entered. Type today\'s date.'); $('date-input').focus(); return; }
    if (typed.replace(/\D/g, '').length < 8) { showError('Enter the full date as DD-MM-YYYY.'); $('date-input').focus(); return; }
    $('login-btn').disabled = true;
    try {
        token = (await api('/api/login', { date: typed })).token;
        goInput();
    } catch (err) {
        showError(err.message);
    }
    $('login-btn').disabled = false;
});

/* ---------- Screen 2: the link box ---------- */

// Quota is shown only when today's files are used up; then the box is locked.
const refreshQuota = async () => {
    try {
        const q = await api('/api/quota');
        limitReached = !q.left;
        $('quota').hidden = !limitReached;
        $('quota').textContent = `Daily limit used. Back in about ${Math.max(1, Math.ceil((q.wait || 0) / 3600))} hours.`;
        $('inspect-form').classList.toggle('locked', limitReached);
        if (limitReached && screen === 'input' && !linkFailed) setAppReason('limit');
        if (screen === 'input') $('app-card').hidden = !(limitReached || linkFailed);
    } catch { /* keep the old state */ }
};

const goInput = () => {
    activeMedia = null;
    imageGallery = [];
    selectedImageIndexes = new Set();
    linkFailed = false;
    $('url-input').value = '';
    syncInspectButton();
    showScreen('input');
    refreshQuota();
    if (!limitReached) $('url-input').focus();
};

const stopInspect = () => inspectController && inspectController.abort();
$('inspect-stop').addEventListener('click', stopInspect);
document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && inspectController) stopInspect();
});

$('inspect-form').addEventListener('submit', async e => {
    e.preventDefault();
    if (inspectController || limitReached) return;
    clearError();

    const input = $('url-input');
    const url = input.value.trim();
    const btn = $('inspect-btn');

    if (!url) {
        await pasteFromClipboard();   // empty field: the button acts as Paste
        return;
    }

    inspectController = new AbortController();
    linkFailed = false;
    $('app-card').hidden = !limitReached;
    btn.disabled = true;
    $('btn-text').hidden = true;
    $('btn-loader').hidden = false;
    $('inspect-stop').hidden = false;
    input.readOnly = true;
    syncInspectButton();

    try {
        const data = await api('/api/inspect', { url }, inspectController.signal);
        activeMedia = { ...data.data, url: data.data.url || url };
        showScreen('pick');
        renderDashboard(activeMedia);
    } catch (err) {
        if (err.name === 'AbortError') return;   // stopped by the user: nothing to report
        if (!token) return;                       // signed out: the login screen is showing
        showError(err.message || 'Could not read this link.');
        linkFailed = true;
        setAppReason('fail');
        $('app-card').hidden = false;
        input.select();
    } finally {
        inspectController = null;
        btn.disabled = false;
        $('btn-text').hidden = false;
        $('btn-loader').hidden = true;
        $('inspect-stop').hidden = true;
        input.readOnly = false;
        syncInspectButton();
    }
});

/* ---------- Paste / Extract / Clear button ----------
   Empty field: "Paste" fills it from the clipboard. With a link it says "Extract".
   "Clear" shows only while the whole link is selected, and never during a lookup. */

const syncInspectButton = () => {
    const input = $('url-input');
    const busy = Boolean(inspectController);
    if (!busy) $('btn-text').textContent = input.value.trim() ? 'Extract' : 'Paste';

    const clear = $('inspect-clear');
    const allSelected = Boolean(input.value) && input.selectionStart === 0 && input.selectionEnd === input.value.length;
    const focused = document.activeElement === input || document.activeElement === clear;
    clear.hidden = busy || !(allSelected && focused);
};

const pasteFromClipboard = async () => {
    const input = $('url-input');
    let blocked = false;
    try {
        input.value = (await navigator.clipboard.readText()).trim();
    } catch {
        blocked = true;
    }
    input.focus();
    if (blocked) {
        input.select();
        showError('This browser blocked the paste button. Press Ctrl+V in the box, or long-press it.');
    }
    syncInspectButton();
};

$('url-input').addEventListener('paste', clearError);
['input', 'select', 'keyup', 'mouseup', 'focus'].forEach(type => $('url-input').addEventListener(type, syncInspectButton));
document.addEventListener('selectionchange', syncInspectButton);
$('url-input').addEventListener('blur', () => setTimeout(syncInspectButton, 0));
$('inspect-clear').addEventListener('mousedown', e => e.preventDefault());   // keep the selection while clicking
$('inspect-clear').addEventListener('click', () => {
    const input = $('url-input');
    input.value = '';
    clearError();
    input.focus();
    syncInspectButton();
});

/* ---------- Desktop app link ----------
   A frame with a sandbox attribute but no allow-popups blocks new tabs, so a plain link does nothing.
   Then the page asks the embedding site to open it, and shows the address to copy. */

$('get-app').addEventListener('click', e => {
    e.preventDefault();
    const url = e.currentTarget.href;
    const tab = window.open(url, '_blank');
    if (tab) { try { tab.opener = null; } catch { /* ignore */ } return; }
    if (window.parent !== window) window.parent.postMessage({ type: 'beans-open', url }, '*');
    $('app-link-note').hidden = false;
});

/* ---------- Screen 3: pick a format or images ---------- */

const renderDashboard = media => {
    const isImg = media.type === 'images';
    $('video-ui').hidden = isImg;
    $('image-ui').hidden = !isImg;
    if (isImg) renderImageUI(media);
    else renderVideoUI(media);
};

// YouTube Music links are about audio, so MP3 is preselected for them.
const isMusicLink = url => {
    try { return new URL(url).hostname === 'music.youtube.com'; } catch { return false; }
};

const selectPill = (el, mode, height) => {
    document.querySelectorAll('#quality-grid .pill-btn').forEach(b => b.classList.remove('active'));
    el.classList.add('active');
    selectedFormat = { mode, height };
};

const showImage = (img, src) => {
    img.classList.add('is-loading');
    img.removeAttribute('src');
    img.onload = img.onerror = () => img.classList.remove('is-loading');
    if (src) img.src = src;
    else img.classList.remove('is-loading');
};

const INFO_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>';

const renderVideoUI = media => {
    showImage($('meta-thumb'), media.thumbnail);
    $('meta-thumb').hidden = !media.thumbnail;
    $('meta-title').textContent = media.title || 'Unknown Title';
    $('meta-duration').textContent = media.duration ? `Duration: ${formatDuration(media.duration)}` : '';

    const grid = $('quality-grid');
    grid.innerHTML = '';
    const pills = [];

    const addPill = (label, size, tooBig, isAudio, action) => {
        const slot = document.createElement('div');
        slot.className = isAudio ? 'pill-slot audio' : 'pill-slot';

        const pill = document.createElement('button');
        pill.type = 'button';
        pill.className = 'pill-btn';
        pill.disabled = tooBig;
        pill.textContent = label;
        const detail = sizeText(size);
        if (detail) {
            const small = document.createElement('small');
            small.textContent = detail;
            pill.appendChild(small);
        }
        pill.onclick = () => action(pill);
        slot.appendChild(pill);

        // A greyed pill explains itself with an info icon (opens on click).
        if (tooBig) {
            const info = document.createElement('button');
            info.type = 'button';
            info.className = 'beans-info';
            info.dataset.tip = `Over ${maxMb} MB. No limit in the desktop app.`;
            info.setAttribute('aria-label', 'Why is this greyed out?');
            info.innerHTML = INFO_ICON;
            slot.appendChild(info);
        }

        grid.appendChild(slot);
        pills.push(pill);
        return pill;
    };

    // The server already lists one entry per height, highest first.
    media.formats.forEach(f => {
        addPill(f.height ? `${f.height}p` : 'Best Quality', f.size, f.too_big, false,
            pill => selectPill(pill, 'video', f.height));
    });
    const audio = addPill('Audio·MP3', media.mp3.size, media.mp3.too_big, true,
        pill => selectPill(pill, 'mp3', 0));

    const first = (isMusicLink(media.url) && !audio.disabled) ? audio : pills.find(p => !p.disabled);
    $('download-btn').disabled = !first;
    if (first) first.click();
    if (!first) showError(`Every option is over ${maxMb} MB. Use the desktop app.`);
};

/* ---------- Image gallery ---------- */

const updateCarousel = idx => {
    if (!imageGallery[idx]) return;
    currentImageIndex = idx;
    showImage($('carousel-main-img'), imageGallery[idx].url);
    $('carousel-prev').disabled = idx === 0;
    $('carousel-next').disabled = idx === imageGallery.length - 1;
};

const updateMainDownloadButton = () => {
    const btn = $('dl-selected-btn');
    const count = selectedImageIndexes.size;
    btn.textContent = count ? `Download ${count} Image${count > 1 ? 's' : ''}` : 'Select an image to download';
    btn.disabled = !count;
};

const renderImageGrid = () => {
    const grid = $('image-grid');
    grid.innerHTML = '';

    imageGallery.forEach((_, i) => {
        const pill = document.createElement('button');
        pill.type = 'button';
        pill.id = `img-pill-${i}`;
        pill.className = `pill-btn ${selectedImageIndexes.has(i) ? 'active' : ''}`;
        pill.textContent = `Image ${i + 1}`;
        pill.onclick = () => {
            if (selectedImageIndexes.has(i)) selectedImageIndexes.delete(i);
            else selectedImageIndexes.add(i);
            pill.classList.toggle('active');
            updateCarousel(i);
            updateMainDownloadButton();
        };
        grid.appendChild(pill);
    });

    if (imageGallery.length > 1) {
        const allPill = document.createElement('button');
        allPill.type = 'button';
        allPill.className = 'pill-btn';
        allPill.textContent = 'Select All';
        allPill.onclick = () => {
            const selectAll = selectedImageIndexes.size !== imageGallery.length;
            selectedImageIndexes.clear();
            imageGallery.forEach((_, i) => {
                if (selectAll) selectedImageIndexes.add(i);
                $(`img-pill-${i}`).classList.toggle('active', selectAll);
            });
            allPill.classList.toggle('active', selectAll);
            updateMainDownloadButton();
        };
        grid.appendChild(allPill);
    }
    updateMainDownloadButton();
};

const renderImageUI = media => {
    imageGallery = media.images || [];
    currentImageIndex = 0;
    selectedImageIndexes = new Set(imageGallery.length ? [0] : []);

    const visibility = imageGallery.length > 1 ? 'visible' : 'hidden';
    $('carousel-prev').style.visibility = visibility;
    $('carousel-next').style.visibility = visibility;
    $('carousel-prev').onclick = () => currentImageIndex > 0 && updateCarousel(currentImageIndex - 1);
    $('carousel-next').onclick = () => currentImageIndex < imageGallery.length - 1 && updateCarousel(currentImageIndex + 1);
    updateCarousel(0);
    renderImageGrid();
};

$('back-btn').addEventListener('click', goInput);

/* ---------- Start the download ---------- */

// Links are remembered in this browser only. Nothing shows them yet.
const rememberLink = media => {
    let items = [];
    try { items = JSON.parse(store.get('beans-web-history')) || []; } catch { /* start fresh */ }
    items = items.filter(i => i.url !== media.url);
    items.unshift({ url: media.url, title: media.title || media.url });
    store.set('beans-web-history', JSON.stringify(items.slice(0, 20)));
};

const startDownload = async body => {
    clearError();
    const media = activeMedia;
    $('download-btn').disabled = $('dl-selected-btn').disabled = true;
    try {
        const { task } = await api('/api/download', body);
        taskId = task.id;
        rememberLink(media);
        $('progress-title').textContent = media.title || '';
        $('cancel-btn').hidden = false;
        update(task);
        showScreen('progress');
        poll(0);
    } catch (err) {
        if (!token) return;   // signed out: the login screen is showing
        $('download-btn').disabled = false;
        if (media.type === 'images') updateMainDownloadButton();
        failed(err.message || 'Failed to start download.');
    }
};

$('download-btn').addEventListener('click', () => {
    if (!activeMedia) return showError('Paste a link first.');
    startDownload({ url: activeMedia.url, ...selectedFormat });
});

$('dl-selected-btn').addEventListener('click', () => {
    if (!activeMedia) return showError('No media has been analyzed yet.');
    const images = Array.from(selectedImageIndexes).sort((a, b) => a - b).map(i => imageGallery[i].index);
    if (!images.length) return showError('No images selected.');
    startDownload({ url: activeMedia.url, mode: 'image', images });
});

/* ---------- Screen 4: downloading ---------- */

const update = t => {
    $('fill').style.width = `${t.percent || 0}%`;
    $('status').textContent = {
        queued: `Waiting in the queue (position ${t.position || 1})`,
        downloading: `Downloading… ${t.percent || 0}%`,
        processing: 'Preparing your file. This is slow on the free server.',
        ready: 'Ready.',
        failed: 'Failed'
    }[t.status] || '';
};

const poll = misses => {
    pollTimer = setTimeout(async () => {
        try {
            const { task } = await api(`/api/task/${taskId}`);
            update(task);
            if (task.status === 'ready') return done(task);
            if (task.status === 'failed') return failed(task.error);
            poll(0);
        } catch (err) {
            if (!token) return;
            if (misses < 5) poll(misses + 1);
            else failed(err.message);
        }
    }, 1500);
};

$('cancel-btn').addEventListener('click', () => {
    $('status').textContent = 'Cancelling…';
    $('cancel-btn').hidden = true;
    api(`/api/task/${taskId}/cancel`, {}).catch(() => {});
});

/* ---------- Screen 5: done ---------- */

const done = task => {
    clearTimeout(pollTimer);
    const link = $('save-link');
    link.href = `/api/file/${task.id}`;
    link.download = task.name;
    link.hidden = false;
    link.onclick = () => setTimeout(() => { link.hidden = true; }, 500);

    // Hand the file to the browser's own downloader.
    const auto = Object.assign(document.createElement('a'), { href: link.href, download: task.name });
    document.body.appendChild(auto);
    auto.click();
    auto.remove();

    $('done-status').textContent = 'Ready. Your file should be in your browser downloads.';
    setAppReason('ok');
    showScreen('done');
    refreshQuota();
};

const failed = message => {
    clearTimeout(pollTimer);
    if (message === 'Cancelled.') { goInput(); return; }   // the visitor cancelled: back to the link box
    $('done-status').textContent = "This download didn't finish.";
    $('save-link').hidden = true;
    setAppReason('fail');
    showScreen('done');
    showError(message, true);
    refreshQuota();
};

$('another-btn').addEventListener('click', goInput);

showScreen('login');
