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

## Extension points

These are the places an extension can hook into core:

| Extension point                   | Type                                                       |
| --------------------------------- | ---------------------------------------------------------- |
| Admin settings nav items          | `OmniExtension.adminNav` (`AdminNavItem`)                  |
| The `chat.afterMessages` slot     | `OmniExtension.slots` (`ChatSlotProps`)                    |
| Chat page data                    | `OmniServerExtension.chatPageLoad` (`ChatPageLoadContext`) |
| Request handle                    | `OmniServerExtension.handle`                               |
| Core event listeners              | `OmniServerExtension.on` (`OmniEvents`)                    |
| Pages in the `(extensions)` group | SvelteKit routes                                           |
| Vite config                       | `web/vite.extensions.ts`                                   |

The types live in `src/lib/extensions/types.ts`, `src/lib/server/extensions/types.ts` and `src/lib/server/extensions/events.ts`.

Changing any of these types in a way that can break an existing extension is a breaking change. Removing or renaming a field, making a field required, or changing its type all count. A breaking change needs a release note.

CI installs the extension in `tests/fixtures/extensions/contract/`, which uses every extension point, and type-checks and builds the app with it. If you add an extension point, use it in that extension too. To run the check locally, run `scripts/check-extension-contract.sh` from `web/`.
