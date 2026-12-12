# Omni desktop

An Electron app that opens one Omni workspace in its own window. It's a thin shell around the web app: everything you see comes from the workspace.

## Signing in

By default the app signs in through Omni Cloud:

1. "Sign in" opens the system browser at Omni Cloud's `/desktop` page. The app listens on `127.0.0.1` on a random port for the answer, for up to 5 minutes. The request carries a PKCE (S256) challenge and a random `state`.
2. The user picks a workspace. Omni Cloud wakes it if it's asleep, and the workspace asks the user to allow the device.
3. The workspace sends the browser back to the app with a one-time code, the `state` and `iss`, the workspace's address. The app only accepts `iss` of the form `https://<slug>.<base domain>`.
4. The app trades the code for a device token at `<workspace>/api/desktop/token`. The token is stored encrypted with Electron's `safeStorage` (Keychain, DPAPI or the Linux secret store). The workspace address and slug go in `account.json` in the app's data folder.

On every launch the app asks Omni Cloud for the workspace's status (`/wake/<slug>/status`, which also wakes it if it's asleep), then gets a session from `/api/desktop/session` and opens the workspace. If the workspace later sends the window to its login page, the app gets a new session the same way. If the device was revoked, the app forgets it and shows "Sign in" again. File → Sign out revokes the device at the workspace (`DELETE /api/desktop/device`) and forgets it.

On Linux the app needs a secret store such as GNOME Keyring or KWallet to keep the token. Without one, sign-in stops with a message.

For development, `OMNI_CLOUD_URL` sets the Cloud address (default `https://app.cloud.getomni.co`) and `OMNI_CLOUD_BASE_DOMAIN` the workspaces' domain (default `cloud.getomni.co`). With the base domain `localhost`, `iss` may use http and a port, such as `http://acme.localhost:3000`.

## Pointing it at a workspace by hand

To skip Omni Cloud, for a self-hosted workspace or local development, set the workspace address. The app reads it from, in order:

1. The `OMNI_WORKSPACE_URL` environment variable.
2. `workspaceUrl` in `settings.json` in the app's data folder:
   - macOS: `~/Library/Application Support/Omni/settings.json`
   - Windows: `%APPDATA%\Omni\settings.json`
   - Linux: `~/.config/Omni/settings.json`

```json
{ "workspaceUrl": "https://omni.example.com" }
```

The address must use https. Plain http is allowed only for `localhost`, `127.0.0.1` and `[::1]`, for local development. The workspace's own login page is used then.

## Running it

```bash
cd desktop
npm ci
OMNI_WORKSPACE_URL=http://localhost:3000 npm start
```

## Tests

```bash
npm test
```

These cover PKCE, the `iss` check and the loopback listener.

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
