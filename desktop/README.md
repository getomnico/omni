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

These cover PKCE, the `iss` check, the loopback listener, and for local folders: path handling, the deny list, each tool and the channel client.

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
- `window.omniDesktop` is only there on pages from the workspace's origin. It has the app version and platform, `openExternal(url)` for opening https links or links on the workspace in the system browser (used for connector sign-in, since providers refuse embedded windows), and `files.listFolders()` and `files.pickFolder()` for local folders (below).
- If the workspace can't be loaded, it shows a "You're offline" or "Can't reach your workspace" page with a button to try again.
- Window size and position are remembered. Opening the app a second time focuses the existing window.

## Local folders

The user can share folders on this computer with their workspace, so the assistant can work with the files in them. File → Local folders… lists the shared folders and the last 500 requests, and adds and removes folders. The first time a folder is added, the app explains that files the assistant reads are sent to the workspace and to its AI model.

- The app keeps a server-sent event stream open to `<workspace>/api/desktop/channel` with the device token, and sends results to `/api/desktop/channel/results`. It tells the workspace each folder's id, label and whether it's read-only (`PUT /api/desktop/channel/roots`). Absolute paths never leave the device.
- It reconnects with backoff, but first asks Omni Cloud's `/redirect/<slug>` whether the workspace is asleep. That check doesn't wake it, and the app doesn't reconnect to a sleeping workspace.
- Tool requests only arrive over that stream, in the main process. The workspace page can only list folder labels and open the folder picker.
- The tools are `local_list_dir`, `local_glob`, `local_grep`, `local_read_file`, `local_edit_file` and `local_write_file`. Paths are relative to a shared folder. Every path is resolved with the OS's `realpath`, and anything outside the folder, including through symlinks, is refused.
- `.ssh`, `.aws`, `.gnupg`, `.kube` and other credential folders, keychains and browser profiles are always refused. `.env` files are refused unless the user turns them on for that folder.
- `local_glob` and `local_grep` follow `.gitignore` and skip `node_modules`, `.git` and binary files. Search patterns run on RE2, so a pattern can't hang the app.
- Edits and writes need an approval id from the workspace and are refused on read-only folders. They write a temporary file and rename it over the target.

Shared folders are kept in `folders.json` and the request log in `tool-log.json`, in the app's data folder.

## Releases and updates

Tagged releases are built by CI and the app updates itself. See [RELEASING.md](RELEASING.md).
