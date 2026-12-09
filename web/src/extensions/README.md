# Extensions

This folder is reserved for extensions added by a downstream build. Core never adds files here.

Each subfolder is one extension:

- `index.ts` (optional) runs in the browser and on the server. It default-exports an `OmniExtension`.
- `server.ts` (optional) runs on the server only. It default-exports an `OmniServerExtension`.
  It can add a request `handle`, which runs after core's own handles so `event.locals.user` is set, and listeners for core events under `on` (see `src/lib/server/extensions/events.ts`).

A downstream build can also add `web/vite.extensions.ts`. If it exists, its default export is merged into the Vite config.

The registries in `src/lib/extensions` and `src/lib/server/extensions` find these files at build time. With no subfolders, the registries are empty and the app behaves as it does without extensions.

## Routes

Core never creates a route group named `(extensions)`. A downstream build can use that name for its own pages, for example `src/routes/(admin)/admin/settings/(extensions)/usage/`.
