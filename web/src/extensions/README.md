# Extensions

This folder is reserved for extensions added by a downstream build. Core never adds files here.

Each subfolder is one extension:

- `index.ts` (optional) runs in the browser and on the server. It default-exports an `OmniExtension`.
- `server.ts` (optional) runs on the server only. It default-exports an `OmniServerExtension`.
  It can add a request `handle`, which runs after core's own handles so `event.locals.user` is set, and listeners for core events under `on` and `onAwaited` (see [Core events](#core-events)).

A downstream build can also add `web/vite.extensions.ts`. If it exists, its default export is merged into the Vite config.

The registries in `src/lib/extensions` and `src/lib/server/extensions` find these files at build time. With no subfolders, the registries are empty and the app behaves as it does without extensions.

## Routes

Core never creates a route group named `(extensions)`. A downstream build can use that name for its own pages, for example `src/routes/(admin)/admin/settings/(extensions)/usage/`.

## Core events

Core emits an event after a change has been made. `src/lib/server/extensions/events.ts` lists every event and its payload.

A listener under `on` runs after the caller has moved on, so it can lose an event if the process stops. A listener under `onAwaited` is waited for, for up to 2 seconds. Use it when the event has to be saved before the request is answered. If it throws or takes longer, core logs it and carries on, and the user's action still succeeds. A listener that takes too long isn't cancelled.

`actor` says who did it. When a request is authenticated with an API key, the actor is still `type: 'user'` for the key's owner, and `apiKeyId` names the key.

Admin changes are covered by these events:

| Event                        | When it's emitted                                                                                          |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `user.deleted`               | An admin deletes a user.                                                                                   |
| `user.passwordChanged`       | An admin resets a password, or the user resets or changes it.                                              |
| `user.twoFactorChanged`      | A user changes their own two-step verification: authenticator app, passkeys or recovery codes.             |
| `user.twoFactorReset`        | An admin resets a user's two-step verification.                                                            |
| `source.created`             | A source is added.                                                                                         |
| `source.updated`             | A source's settings change, including being turned on or off.                                              |
| `source.disconnected`        | An admin disconnects a source, which also removes it. For a push source, its access is revoked.            |
| `source.deleted`             | A source is deleted.                                                                                       |
| `serviceCredentials.changed` | A source's credentials are added, updated or removed on their own.                                         |
| `connectorConfig.changed`    | A connector's config, such as its OAuth client, is added or updated.                                       |
| `provider.changed`           | A model, embedding, web search, web fetch or email provider is added, changed or removed, or made current. |
| `model.changed`              | A model is added, changed or removed.                                                                      |
| `settings.changed`           | A sign-in or workspace setting changes.                                                                    |

A request that changes a source and its credentials emits one event for each. A save that changes nothing emits nothing, and storing a secret again counts as a change. Credentials removed because their source was removed don't get their own event.

`changes` names the fields that changed. It has the old and new values only for fields that are known to be safe, so a payload never holds a password, key or token.

What people do in chats and with documents is covered by these:

| Event                  | When it's emitted                                                             |
| ---------------------- | ----------------------------------------------------------------------------- |
| `chat.created`         | A user starts a chat.                                                         |
| `chat.deleted`         | A user deletes a chat.                                                        |
| `document.opened`      | A document's content is returned, to the in-app preview or the documents API. |
| `toolApproval.decided` | A user approves or denies a tool call.                                        |

Their payloads hold ids and types only. They never carry a title, a message, a tool's input or an answer. A document's title can be an email's subject, which an admin may not be allowed to read. A tool call that runs without asking has no `toolApproval.decided`, and neither does an answer to a question the agent asked.

## Calling core from an extension

Server code in an extension can import these functions from `$lib/server/users`. They are the same ones core's own routes use, so the same events fire.

- `createUser({ email, fullName, role, method, authMethod, passwordHash, mustChangePassword, actor, request })` adds a user and emits `user.created`. It throws `UserEmailTakenError` if the email is in use. Without an `actor`, the new user is the actor.
- `updateUserProfile({ userId, fullName, email, actor, request })` changes a user's name and email and emits `user.profileChanged` with the old and new email and the list of fields that changed. Fields you leave out are not touched. If nothing changes, it writes nothing and emits no event. It throws `UserNotFoundError` or `UserEmailTakenError`.
- `setUserActive({ userId, isActive, actor, request })` activates or deactivates a user and emits `user.activeChanged`. Deactivating also ends the user's sessions, and their API keys stop working. Setting the state a user already has does nothing and emits no event, so a repeated call is safe.

`actor` says who made the change. Use `userActor(user)` for a signed-in user, and `systemActor({ id, label })` for an integration acting on its own, such as a SCIM connection, so its changes are not recorded as anonymous. Both come from `$lib/server/extensions/events`.

`request` carries the ip, user agent and request ID for the event. Build it from the current request with `requestInfo(event)` from `$lib/server/extensions/events`.

## Sources that an extension pushes data into

An extension can own a source and push people into it, for example a SCIM endpoint that an identity provider calls. Such a source is an ordinary row in `sources`. Its source type belongs to a push connector. The connector manager only syncs sources whose connector delivers by pull, so it never syncs a push source: not on a schedule, not from "Sync now" and not on create. The admin integrations page lists the source with its last sync time, without the Sync and Settings buttons.

Use one source type for the protocol, such as `scim`, not one per vendor. Keep the vendor (Okta, Entra ID and so on) in the source's `config`. A source that speaks for the identity provider or the HR system sets `directory_tier` on every person it sends, to `identity_provider` or `hr`, so its values win over other apps'.

First register the connector and its source type with `registerPushConnector({ id, displayName, sourceTypes })` from `$lib/server/db/connectors`. Registering again with the same values is safe. It throws `SourceTypeConflictError` if another connector owns the slug.

Then import these from `$lib/server/sources/push-sources`:

- `createPushSource({ name, sourceType, config, actor })` creates an org-wide source with no sync interval and returns it. It throws `NotAPushSourceTypeError` unless a push connector owns `sourceType`. `actor` must be a user actor, who is recorded as the source's creator.
- `pushPersonEvents(sourceId, { upserts, deletedEmails })` sends a batch of changes: a `person_sync` event for each `PersonSyncRecord` in `upserts` and a `person_deleted` event for each email in `deletedEmails`. The events go into the source's open sync run, which is opened on the first call and completed after 30 seconds without calls, so a burst of calls is one run. If another web server already has a run open for the source, the call joins it. The indexer stores each person in `people.source_data` for this source, as it does for a connector. If sending fails, it marks the run failed and throws `ConnectorManagerRequestError`.
- `revokePushSource(sourceId, { actor, request })` turns the source off when whatever pushes into it loses its access, for example a revoked SCIM token. The source and what it reported stay, and the Sources page shows it as revoked. It throws `PushSourceNotFoundError` if there is no such source.
- `deletePushSource(sourceId, { actor, request })` deletes the source. Background cleanup then removes everything it reported, including its entries on people. It throws `PushSourceNotFoundError` if there is no such source.

Creating, revoking and deleting a push source emit `source.created`, `source.disconnected` and `source.deleted`. Pass `request` with `requestInfo(event)` when there is one. `actor` and `request` are optional on revoke and delete. Without an actor, the event names the extension as a system actor.

Call it once for each change as it happens. There's no need to batch changes yourself. `completeOpenRuns()` completes every open run at once, for example on shutdown.

## Setup steps

The full-screen setup at `/setup` walks admins through setting up the workspace and members through connecting their own accounts. An extension can add a step in two parts:

- In `server.ts`, list it in `setupSteps` as a `SetupStepDefinition` from `$lib/server/setup/types`. It names the step, says whether it's for admins or members, and gives its `order`. Core's admin steps use 10 (Models), 20 (Sources) and 80 (Users). `status` says whether the step applies to this user and whether it's done, judged from real settings. `load`, if given, returns the data for the step's page.
- In `index.ts`, put the step's component in `setupSteps` under the same id. The setup page shows the step's `title` and `description` in its header, so the component renders only the body, built from `$lib/components/app`. It gets the data from `load` and whether the step is done.

Admin setup counts as unfinished until every step that isn't `optional` is done. If `status` throws, the step is left out and the error is logged. A step with the same id as a core step replaces it.

## Extension points

These are the places an extension can hook into core:

| Extension point                   | Type                                                                                                                        |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| Admin settings nav items          | `OmniExtension.adminNav` (`AdminNavItem`)                                                                                   |
| The `chat.afterMessages` slot     | `OmniExtension.slots` (`ChatSlotProps`)                                                                                     |
| Chat page data                    | `OmniServerExtension.chatPageLoad` (`ChatPageLoadContext`)                                                                  |
| Setup steps                       | `OmniServerExtension.setupSteps` (`SetupStepDefinition`) and `OmniExtension.setupSteps` (`SetupStepProps`)                  |
| Request handle                    | `OmniServerExtension.handle`                                                                                                |
| Core event listeners              | `OmniServerExtension.on` and `onAwaited` (`OmniEvents`)                                                                     |
| Pages in the `(extensions)` group | SvelteKit routes                                                                                                            |
| Vite config                       | `web/vite.extensions.ts`                                                                                                    |
| User functions                    | `createUser`, `updateUserProfile`, `setUserActive`                                                                          |
| Push sources                      | `registerPushConnector`, `createPushSource`, `pushPersonEvents`, `revokePushSource`, `deletePushSource`, `completeOpenRuns` |
| Event actors                      | `Actor` (`userActor`, `systemActor`, `anonymousActor`)                                                                      |

The types live in `src/lib/extensions/types.ts`, `src/lib/server/extensions/types.ts`, `src/lib/server/extensions/events.ts`, `src/lib/server/users.ts` and `src/lib/server/sources/push-sources.ts` and `src/lib/server/db/connectors.ts`.

Changing any of these types in a way that can break an existing extension is a breaking change. Removing or renaming a field or function, making a field required, or changing its type all count. A breaking change needs a release note.

CI installs the extension in `tests/fixtures/extensions/contract/`, which uses every extension point, and type-checks and builds the app with it. If you add an extension point, use it in that extension too. To run the check locally, run `scripts/check-extension-contract.sh` from `web/`.
