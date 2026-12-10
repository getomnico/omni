# omni-ai extensions

An extension is a Python package installed next to omni-ai that can:

- **gate** model calls: allow or refuse a call before it is made, and
- **enrich** usage records: add a team id to each row of the `token_usage_events` ledger.

With no extension installed, omni-ai behaves exactly as before and makes no extra database or Redis calls.

## Registering an extension

omni-ai reads the `omni_ai.extensions` entry point group when it starts. In your package's `pyproject.toml`:

```toml
[project.entry-points."omni_ai.extensions"]
my_extension = "my_package.extension:MyExtension"
```

The entry point can name an `AiExtension` instance, or a class or function that returns one when called with no arguments. Entry points load in order of their names.

If an extension can't be loaded, returns something other than an `AiExtension`, has no `id`, shares an `id` with another extension, or raises in `startup`, omni-ai logs the reason and refuses to start.

## Interfaces

All types are in the `extensions` package. The context a gate or enricher receives is `services.usage.UsageContext`.

```python
from datetime import UTC, datetime, timedelta

from extensions import AiExtension, Allow, Deny, GateDecision, UsageAttribution
from services.usage import UsageContext
from state import AppState


class MyGate:
    async def check(self, ctx: UsageContext) -> GateDecision:
        if over_limit(ctx.user_id):
            return Deny(
                reason="You've reached your usage limit for today.",
                scope="user",
                resets_at=datetime.now(UTC) + timedelta(hours=3),
            )
        return Allow()


class MyEnricher:
    async def enrich(self, ctx: UsageContext) -> UsageAttribution:
        return UsageAttribution(team_id=lookup_team(ctx.user_id))


class MyExtension(AiExtension):
    id = "my-extension"
    gate = MyGate()
    enricher = MyEnricher()

    async def startup(self, app_state: AppState) -> None:
        ...  # open connections, warm caches

    async def shutdown(self) -> None:
        ...
```

`gate`, `enricher`, `startup` and `shutdown` are all optional.

### `UsageContext`

| Field | Meaning |
| --- | --- |
| `user_id` | User the call is made for. `None` for org-wide agents and `/prompt`. |
| `model_id`, `model_name`, `provider_type` | The model record, wire model name and provider. |
| `purpose` | `chat`, `title_generation`, `compaction`, `agent_run`, `agent_summary` or `prompt`. |
| `chat_id`, `agent_id`, `agent_run_id` | Set when the call belongs to a chat or an agent run. |

### Usage gate

`check(ctx)` runs before every model call: each chat turn step, title generation, compaction, each agent run step, the agent run summary, and `/prompt`. Every installed gate is called, at the same time. If any returns `Deny`, the call is not made:

| Where | What happens on `Deny` |
| --- | --- |
| Chat | The turn ends with a `stream_error` event whose `usageDenied` field holds `reason`, `scope` and `resetsAt`. The chat page shows the reason and reset time. |
| Agent run | The run fails with `reason` as its error. |
| `/prompt` | Returns HTTP 429 with `reason` as the detail. |
| Title generation | Skipped; the chat keeps its current title. |

`reason` is shown to users as written. `scope` is a short label of your choosing, such as `user` or `team`. `resets_at` should be timezone-aware, or `None` if there is no known reset time.

A gate that raises, takes longer than 200 ms, or returns anything other than `Allow` or `Deny` counts as `Allow`, and omni-ai logs an error. Keep gates fast: read from memory or a cache, not from a slow service.

### Usage enricher

`enrich(ctx)` runs when a ledger row is written, after the model call, off the request path. The first non-null `team_id` from the installed enrichers is stored on the row. An enricher that raises or returns anything other than `UsageAttribution` is logged and skipped.
