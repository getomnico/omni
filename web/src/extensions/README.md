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

`request` carries the ip, user agent and request ID for the event. Build it from the current request with `requestInfo(event)` from `$lib/server/extensions/events`.
