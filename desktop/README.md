# Omni desktop

An Electron app that opens one Omni workspace in its own window. It's a thin shell around the web app: everything you see comes from the workspace.

## Pointing it at a workspace

Sign-in isn't built yet, so for now the workspace address is a setting. The app reads it from, in order:

1. The `OMNI_WORKSPACE_URL` environment variable.
2. `workspaceUrl` in `settings.json` in the app's data folder:
   - macOS: `~/Library/Application Support/Omni/settings.json`
   - Windows: `%APPDATA%\Omni\settings.json`
   - Linux: `~/.config/Omni/settings.json`

```json
{ "workspaceUrl": "https://omni.example.com" }
```

The address must use https. Plain http is allowed only for `localhost`, `127.0.0.1` and `[::1]`, for local development. With no address set, the app shows a page explaining where to set one.

## Running it

```bash
cd desktop
npm ci
OMNI_WORKSPACE_URL=http://localhost:3000 npm start
```

## Building installers

```bash
npm run dist        # all three platforms
npm run dist:linux  # AppImage and deb
npm run dist:win    # NSIS installer
npm run dist:mac    # DMG and zip
```

Builds land in `release/` and are unsigned.

- The DMG can only be built on macOS.
- On Linux, the Windows installer needs Wine. Without it, build inside electron-builder's image:
  `docker run --rm -v "$PWD":/project -w /project electronuserland/builder:wine npx electron-builder --win`

## How the window behaves

- It stays on the workspace's origin. Other links, and anything opened with `window.open`, go to the system browser, and only https links are opened.
- The page runs with context isolation and the renderer sandbox on, Node off and no `<webview>`.
- It can use the clipboard and show notifications. All other permission requests are refused.
- `window.omniDesktop` is only there on pages from the workspace's origin. It has the app version and platform, `openExternal(url)` for opening https links or links on the workspace in the system browser (used for connector sign-in, since providers refuse embedded windows), plus placeholders for connector sign-in, local tools and folder picking, which reject until those are built.
- If the workspace can't be loaded, it shows a "You're offline" or "Can't reach your workspace" page with a button to try again.
- Window size and position are remembered. Opening the app a second time focuses the existing window.

## Releases and updates

Tagged releases are built by CI and the app updates itself. See [RELEASING.md](RELEASING.md).
