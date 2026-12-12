'use strict';

const params = new URLSearchParams(window.location.search);

function retryUrl() {
    const raw = params.get('retry');
    if (raw === null) return null;
    try {
        const url = new URL(raw);
        return url.protocol === 'https:' || url.protocol === 'http:' ? url.toString() : null;
    } catch {
        return null;
    }
}

function retry() {
    const url = retryUrl();
    if (url !== null) window.location.href = url;
}

for (const el of document.querySelectorAll('[data-param]')) {
    const value = params.get(el.dataset.param);
    if (value === null) {
        el.hidden = true;
    } else {
        const target = el.querySelector('[data-value]') ?? el;
        target.textContent = value;
    }
}

document.getElementById('retry')?.addEventListener('click', retry);

if (document.body.dataset.retryWhenOnline === 'true') {
    window.addEventListener('online', retry);
}

for (const el of document.querySelectorAll('[data-show-if]')) {
    el.hidden = params.get(el.dataset.showIf) === null;
}
for (const el of document.querySelectorAll('[data-hide-if]')) {
    el.hidden = params.get(el.dataset.hideIf) !== null;
}
if (params.get('title') !== null) document.title = params.get('title');

// Bundled pages talk to the app through window.omniShell, which the preload only gives file: pages.
for (const el of document.querySelectorAll('[data-action]')) {
    el.addEventListener('click', () => window.omniShell?.action(el.dataset.action));
}
