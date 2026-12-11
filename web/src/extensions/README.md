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

## Calling core from an extension

Server code in an extension can import these functions from `$lib/server/users`. They are the same ones core's own routes use, so the same events fire.

- `createUser({ email, fullName, role, method, authMethod, passwordHash, mustChangePassword, actor, request })` adds a user and emits `user.created`. It throws `UserEmailTakenError` if the email is in use. Without an `actor`, the new user is the actor.
- `updateUserProfile({ userId, fullName, email, actor, request })` changes a user's name and email and emits `user.profileChanged` with the old and new email and the list of fields that changed. Fields you leave out are not touched. If nothing changes, it writes nothing and emits no event. It throws `UserNotFoundError` or `UserEmailTakenError`.
- `setUserActive({ userId, isActive, actor, request })` activates or deactivates a user and emits `user.activeChanged`. Deactivating also ends the user's sessions, and their API keys stop working. Setting the state a user already has does nothing and emits no event, so a repeated call is safe.

`actor` says who made the change. Use `userActor(user)` for a signed-in user, and `systemActor({ id, label })` for an integration acting on its own, such as a SCIM connection, so its changes are not recorded as anonymous. Both come from `$lib/server/extensions/events`.

`request` carries the ip, user agent and request ID for the event. Build it from the current request with `requestInfo(event)` from `$lib/server/extensions/events`.

## Sources owned by an extension

An extension can own a source and report people into it, the same way a connector does. Import these from `$lib/server/sources/extension-sources`. The connector manager never schedules or runs a sync for such a source, and it is hidden from the source lists in settings.

- `createExtensionSource({ name, actor })` creates an org-wide source and returns it. `actor` must be a user actor, who is recorded as the source's creator.
- `deleteExtensionSource(sourceId)` deletes the source. Background cleanup then removes everything it reported, including its entries on people. It throws `ExtensionSourceNotFoundError` if there is no such extension source.
- `emitPersonSync(sourceId, record)` adds or updates one person, as `PersonSyncRecord`. The indexer stores it in `people.source_data` for this source, like a connector's person event.
- `emitPersonDeleted(sourceId, email)` removes this source's entry for one person.

The two emit functions keep one sync run open for the source and open a new one if it was closed. They throw `ConnectorManagerRequestError` if the connector manager rejects the event.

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
| User functions                    | `createUser`, `updateUserProfile`, `setUserActive`         |
| Extension sources                 | `createExtensionSource`, `emitPersonSync`, and others      |
| Event actors                      | `Actor` (`userActor`, `systemActor`, `anonymousActor`)     |

The types live in `src/lib/extensions/types.ts`, `src/lib/server/extensions/types.ts`, `src/lib/server/extensions/events.ts`, `src/lib/server/users.ts` and `src/lib/server/sources/extension-sources.ts`.

Changing any of these types in a way that can break an existing extension is a breaking change. Removing or renaming a field or function, making a field required, or changing its type all count. A breaking change needs a release note.

CI installs the extension in `tests/fixtures/extensions/contract/`, which uses every extension point, and type-checks and builds the app with it. If you add an extension point, use it in that extension too. To run the check locally, run `scripts/check-extension-contract.sh` from `web/`.
