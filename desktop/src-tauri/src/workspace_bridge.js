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

    // WebKitGTK hands a pasted image to the page as an empty clipboard, and never inserts pasted
    // text into an editable element. The async clipboard API still reads the image, so that paste
    // is replayed with the image attached as a file; text the page leaves alone is inserted here.
    const PASTE_SEEN = '__omniPasteSeen';
    document.addEventListener(
        'paste',
        (event) => {
            const data = event.clipboardData;
            if (!event.isTrusted || data === null || data.files.length > 0 || event[PASTE_SEEN]) return;
            event[PASTE_SEEN] = true;
            if (data.getData('text/plain') !== '' || data.getData('text/html') !== '') return;
            if (!navigator.clipboard || typeof navigator.clipboard.read !== 'function') return;
            const target = event.target;
            event.preventDefault();
            navigator.clipboard
                .read()
                .then(async (items) => {
                    const transfer = new DataTransfer();
                    for (const item of items) {
                        const type = item.types.find((t) => t.startsWith('image/'));
                        if (type === undefined) continue;
                        const blob = await item.getType(type);
                        const ext = type.slice('image/'.length).replace(/[^a-z0-9]/gi, '') || 'png';
                        transfer.items.add(new File([blob], `pasted-image.${ext}`, { type }));
                    }
                    if (transfer.files.length === 0) return;
                    target.dispatchEvent(
                        new ClipboardEvent('paste', { clipboardData: transfer, bubbles: true, cancelable: true }),
                    );
                })
                .catch(() => {});
        },
        true,
    );
    window.addEventListener('paste', (event) => {
        const target = event.target;
        if (!event.isTrusted || event.defaultPrevented || event.clipboardData === null) return;
        if (!(target instanceof HTMLElement) || !target.isContentEditable) return;
        const text = event.clipboardData.getData('text/plain');
        if (text === '') return;
        event.preventDefault();
        document.execCommand('insertText', false, text);
    });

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
        // Opens the app's Local folders window, where the user changes what each folder allows.
        openSettings: () => askApp('omni-shell://local-folders'),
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

    // The app refuses this address and shows a native notification for it. WebView2 runs
    // beforeunload handlers before the app can refuse a navigation, so Windows opens it instead.
    const notifications = Object.freeze({
        show: ({ chatId, title, body }) => {
            const address = `omni-notify://show?${new URLSearchParams({ chatId, title, body })}`;
            if (PLATFORM === 'windows') nativeOpen(address, '_blank', 'noopener');
            else window.location.assign(address);
        },
    });

    // Signing out of the workspace alone would leave the device signed in, and the app would open
    // a new session right away. This signs the app out: it revokes the device and forgets it.
    // The app refuses omni-shell: addresses and acts on them. Windows opens them, as with notifications.
    function askApp(address) {
        if (PLATFORM === 'windows') nativeOpen(address, '_blank', 'noopener');
        else window.location.assign(address);
    }

    function signOut() {
        askApp('omni-shell://sign-out');
    }

    // So the window frame, the menu bar and the app's own pages match the page's light or dark choice.
    function setTheme(preference) {
        if (preference !== 'light' && preference !== 'dark' && preference !== 'system') return;
        askApp('omni-shell://theme?preference=' + preference);
    }

    // WebKitGTK draws GTK's overlay scrollbars above everything, so a menu that opens over a
    // scrolled list gets a scrollbar painted through it. Styled scrollbars are drawn in place.
    if (PLATFORM === 'linux') {
        const style = document.createElement('style');
        style.textContent = [
            '::-webkit-scrollbar { width: 8px; height: 8px; background: transparent; }',
            '::-webkit-scrollbar-thumb { border-radius: 4px; border: 2px solid transparent;',
            '  background-clip: padding-box; background-color: color-mix(in srgb, currentColor 25%, transparent); }',
            '::-webkit-scrollbar-thumb:hover { background-color: color-mix(in srgb, currentColor 40%, transparent); }',
            '::-webkit-scrollbar-corner { background: transparent; }',
        ].join('\n');
        const add = () => document.head.appendChild(style);
        if (document.head) add();
        else document.addEventListener('DOMContentLoaded', add, { once: true });
    }

    // A workspace opened by address, without signing in through Omni Cloud, has no device to share folders.
    const bridge = { version: VERSION, platform: PLATFORM, openExternal, notifications, signOut, setTheme };
    if (DEVICE_ID !== null) Object.assign(bridge, { deviceId: DEVICE_ID, files });
    Object.defineProperty(window, 'omniDesktop', {
        value: Object.freeze(bridge),
        writable: false,
        configurable: false,
        enumerable: false,
    });
})();
