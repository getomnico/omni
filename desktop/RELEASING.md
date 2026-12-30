# Releasing the desktop app

Builds are **unsigned** for now. They are for testing only:

- macOS shows a "can't be opened" warning.
- Windows shows a SmartScreen warning.
- Linux needs no signing.

Code signing will be added once the signing accounts are chosen. Update signing (below) is separate and works without it.

## Releases

The app ships with each Omni release and has the same version number. Pushing an Omni release tag such as `v0.2.6` starts the `Desktop release` workflow. It builds the app with the version from the tag and attaches the installers to that tag's GitHub release. There's no separate desktop tag.

- It runs apart from CI, so a failed desktop build doesn't hold up the server release. To retry, run the workflow by hand from the Actions tab and give it the tag.
- `PLATFORMS` at the top of the workflow lists the platforms that go on the release. It's `linux` for now, because the macOS and Windows builds are unsigned. Add `macos` and `windows` to ship them too. Linux gets an AppImage and a deb, macOS a universal DMG, and Windows an NSIS installer.
- The workflow waits for CI to create the release, then uploads the installers. If the update key is set up, it uploads `latest.json` last.

Release builds leave out the `cloud` feature, so they only sign in to a server by its address. To turn on Omni Cloud for everyone, add `--features cloud` to the build step and cut a new release. Apps that update to it get the Omni Cloud button.

Installed apps check on launch and every 6 hours, download in the background, and show "Restart to update" in the File menu. They never restart on their own. A downloaded update is also installed when the user quits.

## Update signing key

The updater only installs files signed with the app's update key. Builds made without the key don't check for updates at all.

Set it up once:

1. Generate the key pair, with a password:

   ```bash
   cd desktop
   npx tauri signer generate -w ~/.tauri/omni-desktop.key
   ```

2. Add the private key file's contents as the repository secret `DESKTOP_TAURI_SIGNING_PRIVATE_KEY`, and its password as `DESKTOP_TAURI_SIGNING_PRIVATE_KEY_PASSWORD`.
3. Add the public key (`omni-desktop.key.pub`) as the repository variable `DESKTOP_TAURI_UPDATER_PUBKEY`. It's compiled into the app.
4. **Back up the private key and its password** in the team password manager. If the key is lost, installed apps can never update again. Users would have to download a new build by hand.

If the private key leaks, anyone who can also serve files to the app can push an update. Generate a new pair, publish a release signed with the old key that carries the new public key, then switch the secrets to the new key.

The app rejects an update whose signed version doesn't match the version in `latest.json`, so an old signed build can't be passed off as a new one.

## Updates

- The updater looks at published Omni releases (`v*` tags) and picks the newest one that has the app's files. A self-updating install needs `latest.json`. A deb install needs a `.deb`. A release without the app, for example because its desktop build failed, is skipped.
- AppImage, Windows and macOS update themselves. A deb install can't, so the app shows a "New version available" menu item that opens the release page.
- Update checks and downloads go through the same proxy support as the rest of the app.
- To test against another feed, set `OMNI_UPDATE_FEED_URL` to a `latest.json` (https, or http on localhost). Debug builds only check for updates when this is set.

## Pull a bad release

Delete the app's files from the release, or set the release back to draft. Apps then stop seeing it. Apps that already installed it won't roll back, so publish a fixed, higher version.

## Building locally

See the README. Each platform's installers have to be built on that platform.
