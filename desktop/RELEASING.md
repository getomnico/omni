# Releasing the desktop app

Builds are **unsigned** for now. They are for testing only:

- macOS shows a "can't be opened" warning, and macOS auto-update doesn't work without signing.
- Windows shows a SmartScreen warning.
- Linux needs no signing.

Signing will be added once the signing accounts are chosen.

## Cut a release

1. Tag the commit you want to ship and push the tag. The version comes from the tag, so there is nothing to bump in `package.json`.

   ```bash
   git tag desktop-v0.2.0
   git push origin desktop-v0.2.0
   ```

2. The `Desktop release` workflow builds macOS (DMG and zip), Windows (NSIS installer) and Linux (AppImage and deb), adds `SHA256SUMS.txt`, and creates a **draft** GitHub release.
3. Install a build and check it starts. Then edit the draft's notes and publish it.

Installed apps only see a release once it's published. They check on launch and every 6 hours, download in the background, and show "Restart to update". They never restart on their own.

## Updates

- The updater finds the newest published release whose tag starts with `desktop-v` and reads its `latest*.yml` files. Server releases in the same repo are ignored.
- AppImage, Windows and macOS update themselves. A deb install can't, so the app shows a "New version available" menu item that opens the release page.
- To test against another feed, set `OMNI_UPDATE_FEED_URL` to a folder holding the `latest*.yml` and installer (https, or http on localhost).

## Pull a bad release

Unpublish it: set the release back to draft on GitHub, or delete it. Apps then stop seeing it. Apps that already installed it won't roll back, so publish a fixed, higher version.

## Rotating certificates

Not applicable until signing is added.

## Building locally

See the README. The DMG needs a Mac. The Windows installer can be built on Linux with the `electronuserland/builder:wine` image.
