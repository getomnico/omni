// Runs in the workspace page before its own scripts. It has no IPC: it only describes the app to
// the page and routes links through the system browser and the workspace's own endpoints.
(() => {
    'use strict';
    const ORIGIN = __OMNI_ORIGIN__;
    const DEVICE_ID = __OMNI_DEVICE_ID__;
    const VERSION = __OMNI_VERSION__;
    const PLATFORM = __OMNI_PLATFORM__;

    // Windows also runs this in iframes; only the workspace's own top-level page gets the object.
    if (window.top !== window || window.location.origin !== ORIGIN) return;

    const nativeOpen = window.open.bind(window);

    function externalUrl(raw) {
        let url;
        try {
            url = new URL(String(raw), window.location.href);
        } catch {
            return null;
        }
        if (url.username || url.password) return null;
        return url.protocol === 'https:' || url.origin === ORIGIN ? url : null;
    }

    // The app opens every new window in the system browser and never shows it itself.
    function openExternal(raw) {
        const url = externalUrl(raw);
        if (url === null) return Promise.reject(new Error('Only https links or links on this workspace can be opened'));
        nativeOpen(url.toString(), '_blank', 'noopener');
        return Promise.resolve();
    }

    // A plain link to another site would navigate the window, which the app refuses; open it in the browser instead.
    document.addEventListener(
        'click',
        (event) => {
            if (event.defaultPrevented || event.button !== 0) return;
            const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null;
            if (anchor === null || anchor.hasAttribute('download')) return;
            let url;
            try {
                url = new URL(anchor.href, window.location.href);
            } catch {
                return;
            }
            if (url.origin === ORIGIN || (url.protocol !== 'https:' && url.protocol !== 'http:')) return;
            event.preventDefault();
            if (externalUrl(url) !== null) nativeOpen(url.toString(), '_blank', 'noopener');
        },
        true,
    );

    async function devices() {
        const response = await fetch('/api/local-folders', { credentials: 'same-origin', cache: 'no-store' });
        if (!response.ok) throw new Error(`Couldn't list folders (${response.status})`);
        const body = await response.json();
        return Array.isArray(body.devices) ? body.devices : [];
    }

    const files = Object.freeze({
        // The folders this device shares, as the workspace last heard them over the device channel.
        listFolders: async () => {
            const device = (await devices()).find((d) => d.deviceId === DEVICE_ID);
            if (!device || !Array.isArray(device.roots)) return [];
            return device.roots.map((r) => ({ root_id: r.rootId, label: r.label, read_only: r.readOnly === true }));
        },
        // The workspace asks the app over the device channel, and the app shows its own picker.
        pickFolder: async () => {
            const response = await fetch('/api/desktop/folders/pick', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ deviceId: DEVICE_ID }),
            });
            const body = await response.json().catch(() => null);
            if (!response.ok) throw new Error(body && body.error ? String(body.error) : `Couldn't share a folder (${response.status})`);
            return body.folder ?? null;
        },
    });

    // A workspace opened by address, without signing in through Omni Cloud, has no device to share folders.
    const bridge = { version: VERSION, platform: PLATFORM, openExternal };
    if (DEVICE_ID !== null) Object.assign(bridge, { deviceId: DEVICE_ID, files });
    Object.defineProperty(window, 'omniDesktop', {
        value: Object.freeze(bridge),
        writable: false,
        configurable: false,
        enumerable: false,
    });
})();
