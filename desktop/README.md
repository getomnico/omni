# Omni desktop

A Tauri 2 app that opens one Omni workspace in its own window. It's a thin shell around the web app: everything you see comes from the workspace. The app itself is Rust (`src-tauri/`), the proxy support is in `net/`, and the app's own pages (sign-in, status, Local folders, command approval) are plain HTML in `pages/`.

## Signing in

The app signs in the same way to any Omni server: through the browser, ending with a device token. The sign-in page offers Omni Cloud, or the address of your own server.

1. The app listens on `127.0.0.1` on a random port for the answer, for up to 5 minutes, and opens the system browser. The request carries a PKCE (S256) challenge and a random `state`.
   - Omni Cloud: the browser opens Omni Cloud's `/desktop` page. The user picks a workspace, and Omni Cloud wakes it if it's asleep and sends the browser on to the workspace's `/desktop/authorize`.
   - Your own server: the app first checks that `<server>/desktop/authorize` exists: without the sign-in parameters it must answer 400, or a redirect for a server behind a sign-in proxy. A server on a version of Omni without the desktop sign-in gets a message saying so. Then the browser opens that page directly.
2. The workspace asks the user to allow the device, then sends the browser back to the app with a one-time code, the `state` and `iss`, the workspace's address (its `APP_URL`).
3. The app checks `iss`. For Omni Cloud it must be `https://<slug>.<base domain>`. For your own server it must be exactly the address you chose. If the server says it lives at another address, the app shows that address so you can sign in with it.
4. The app trades the code for a device token at `<workspace>/api/desktop/token`. The token is stored in the system keychain (macOS Keychain, Windows Credential Manager or the Linux Secret Service). The workspace address, and its slug for an Omni Cloud workspace, go in `account.json` in the app's data folder.

On every launch the app gets a session from `/api/desktop/session` and opens the workspace. For an Omni Cloud workspace it first asks Omni Cloud for the workspace's status (`/wake/<slug>/status`, which also wakes it if it's asleep). If the workspace later sends the window to its login page, the app gets a new session the same way. If the device was revoked, the app forgets it and shows "Sign in" again. File → Sign out revokes the device at the workspace (`DELETE /api/desktop/device`) and forgets it.

A server address must use https. Plain http is allowed only for `localhost`, `127.0.0.1` and `[::1]`. Names under `.localhost` need https too, because some systems look them up in DNS.

On Linux the app needs a secret store such as GNOME Keyring or KWallet to keep the token. Without one, sign-in stops with a message.

For development, `OMNI_CLOUD_URL` sets the Cloud address (default `https://app.cloud.getomni.co`) and `OMNI_CLOUD_BASE_DOMAIN` the workspaces' domain (default `cloud.getomni.co`). With the base domain `localhost`, `iss` may use http and a port, such as `http://acme.localhost:3000`.

### Setting the server address ahead of time

The sign-in page fills in the server address from, in order:

1. The `OMNI_WORKSPACE_URL` environment variable.
2. `workspaceUrl` in `settings.json` in the app's data folder:
   - macOS: `~/Library/Application Support/co.getomni.desktop/settings.json`
   - Windows: `%APPDATA%\co.getomni.desktop\settings.json`
   - Linux: `~/.local/share/co.getomni.desktop/settings.json`

```json
{ "workspaceUrl": "https://omni.example.com" }
```

It only fills in the field. If the app is already signed in, it opens that workspace.

## Running it

You need Rust 1.93 or newer and, on Linux, the WebKitGTK 4.1 and GTK 3 development packages (`libwebkit2gtk-4.1-dev`, `libgtk-3-dev`).

```bash
cd desktop
npm ci
OMNI_WORKSPACE_URL=http://localhost:3000 npm start
```

## Tests

```bash
cargo test -j 2 -- --test-threads=2
```

These cover PKCE, server addresses, the `iss` checks, the loopback listener, the navigation rules, the proxy code, and for local folders: path handling, the deny list, each tool, the command policy and runner, and the channel client against a fake workspace.

## Building installers

```bash
npm run build
```

This builds the installers for the platform you're on: AppImage and deb on Linux, an NSIS installer on Windows, and a DMG and app bundle on macOS. They land in `target/release/bundle/` and are unsigned. Each platform has to be built on that platform, which is what the release workflow does.

## How the window behaves

- It stays on the workspace's origin. Other links, and anything opened with `window.open`, go to the system browser, and only https links (or links on the workspace) are opened.
- The workspace page has no access to the app's commands. Tauri only lets the app's own bundled pages call them, and each command also checks which window is asking. So a script injected into the workspace gets nothing more than it would in a browser.
- `window.omniDesktop` is a plain object the app adds to the workspace page. It has the app version and platform, `openExternal(url)` (it calls `window.open`, which the app sends to the system browser; connector sign-in uses it because providers refuse embedded windows), and `files.listFolders()` and `files.pickFolder()` for local folders. Both folder calls go to the workspace's own API, and the workspace asks the app over the device channel.
- It can use the clipboard and show notifications, including a native one when an agent run finishes. All other permission requests, including camera and microphone, are refused.
- Downloads go to the Downloads folder, never overwrite a file, and are shown in the file manager when done.
- The app doesn't use the workspace's service worker, and its webview's own drag and drop handling is off so files can be dropped onto the page.
- Window size and position are remembered. Opening the app a second time focuses the existing window.
- On Linux the app turns off WebKitGTK's DMA-BUF renderer, which shows a blank window on many GPU setups.

## Local folders

The user can share folders on this computer with their workspace, so the assistant can work with the files in them. File → Local folders… lists the shared folders and the last 500 requests, and adds and removes folders. The first time a folder is added, the app explains that files the assistant reads are sent to the workspace and to its AI model.

- The app keeps a server-sent event stream open to `<workspace>/api/desktop/channel` with the device token, and sends results to `/api/desktop/channel/results`. It tells the workspace each folder's id, label and whether it's read-only (`PUT /api/desktop/channel/roots`). Absolute paths never leave the device.
- It reconnects with backoff. For an Omni Cloud workspace it first asks Omni Cloud's `/redirect/<slug>` whether the workspace is asleep. That check doesn't wake it, and the app doesn't reconnect to a sleeping workspace.
- Tool requests only arrive over that stream, in the Rust process. The workspace page can only list folder labels and ask, through the workspace, for the folder picker.
- The tools are `local_list_dir`, `local_glob`, `local_grep`, `local_read_file`, `local_edit_file` and `local_write_file`. Paths are relative to a shared folder. Every path is resolved with the OS's `realpath`, and anything outside the folder, including through symlinks, is refused.
- `.ssh`, `.aws`, `.gnupg`, `.kube` and other credential folders, keychains and browser profiles are always refused. `.env` files are refused unless the user turns them on for that folder.
- `local_glob` and `local_grep` follow `.gitignore` and skip `node_modules`, `.git` and binary files. Search patterns use Rust's `regex` crate, which runs in linear time, so a pattern can't hang the app.
- Edits and writes need an approval id from the workspace and are refused on read-only folders. They write a temporary file and rename it over the target.

Commands (`local_run_command`) only run in folders where the user turned them on. The app asks about each one in its own small window that shows the full command and the folder. The user can also choose to always allow commands that start with the same words. Commands run in the user's login shell with a timeout. "Stop" in the workspace kills the whole process group.

Shared folders are kept in `folders.json` and the request log in `tool-log.json`, in the app's data folder.

## Releases and updates

Tagged releases are built by CI and the app updates itself. See [RELEASING.md](RELEASING.md).
