# omni-ai extensions

An extension is a Python package installed next to omni-ai that can:

- **gate** model calls: allow or refuse a call before it is made,
- **enrich** usage records: add a team id to each row of the `token_usage_events` ledger, and
- **route** Auto chats: choose the tier of model for a chat's first message,
- **add tools** the model can call in chats and agent runs, and
- **watch tool calls** as they finish.

With no extension installed, omni-ai behaves exactly as before and makes no extra database or Redis calls.

## Registering an extension

omni-ai reads the `omni_ai.extensions` entry point group when it starts. In your package's `pyproject.toml`:

```toml
[project.entry-points."omni_ai.extensions"]
my_extension = "my_package.extension:MyExtension"
```

The entry point can name an `AIExtension` instance, or a class or function that returns one when called with no arguments. Entry points load in order of their names.

If an extension can't be loaded, returns something other than an `AIExtension`, has no `id`, shares an `id` with another extension, or raises in `startup`, omni-ai logs the reason and refuses to start.

## Interfaces

All types are in the `extensions` package. The context a gate or enricher receives is `services.usage.UsageContext`.

```python
from datetime import UTC, datetime, timedelta

from extensions import AIExtension, Allow, Deny, GateDecision, UsageAttribution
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


class MyExtension(AIExtension):
    id = "my-extension"
    gate = MyGate()
    enricher = MyEnricher()

    async def startup(self, app_state: AppState) -> None:
        ...  # open connections, warm caches

    async def shutdown(self) -> None:
        ...
```

`gate`, `enricher`, `router`, `tool_handlers`, `toolset_handlers`, `on_tool_call`, `startup` and `shutdown` are all optional.

### `UsageContext`

| Field | Meaning |
| --- | --- |
| `user_id` | User the call is made for. `None` for org-wide agents and `/prompt`. |
| `model_id`, `model_name`, `provider_type` | The model record, wire model name and provider. |
| `purpose` | `chat`, `title_generation`, `compaction`, `model_routing`, `agent_run`, `agent_summary` or `prompt`, among others. |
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

### Tool handlers

`tool_handlers(app_state)` runs each time a chat turn or agent run builds its tools. Return `tools.registry.ToolHandler` objects, or an empty list to offer none, for example when the extension's feature is switched off. The tools are always on, so keep their descriptions short, and make them read-only unless `requires_approval` says otherwise. Handlers from every installed extension are added.

`toolset_handlers(app_state)` runs at the same time and returns `ToolsetHandler(toolset, handler)` pairs. Each handler's tools join one of core's built-in toolsets, which the model sees only after it loads the toolset with `load_tool_set(toolset=...)` or loads a tool by name. The only toolset today is `"people"` (`extensions.PEOPLE_TOOLSET`), for people-directory and org chart tools. Prefer it to `tool_handlers` for tools that few chats need. An unknown toolset name is an error.

### Tool calls

`on_tool_call(event)` runs after each tool call in a chat, sub-agent or agent run.

```python
from extensions import AIExtension, ToolCallEvent


class MyExtension(AIExtension):
    id = "my-extension"

    async def on_tool_call(self, event: ToolCallEvent) -> None:
        if event.is_write:
            await save(event.user_email, event.source_type, event.action_name, event.outcome)
```

| Field | Meaning |
| --- | --- |
| `tool_name` | The name the model called. |
| `user_id`, `user_email` | The person the call was made for. Both `None` for an org agent's scheduled run. |
| `chat_id` | `None` for an agent's scheduled run. |
| `agent_id`, `agent_run_id` | The agent, and the agent run or sub-agent run, when there is one. |
| `tool_call_id`, `approval_id` | The model's call, and the approval that let it run, if it needed one. |
| `source_id`, `source_type`, `source_name`, `action_name`, `is_write` | Set for connector actions, `None` for every other tool. |
| `outcome` | `success`, `error` or `cancelled`. A cancelled call may still have changed something at the source. |
| `started_at`, `duration_ms` | When the call started (UTC) and how long it took. |

The event never holds the call's input or result.

- A call that pauses for an approval or a sign-in emits nothing. It emits once when it runs.
- A tool name that no handler knows emits nothing, and so do denied calls, which never run.
- A sub-agent's tools for messaging the agent that started it emit nothing.

Every extension's hook runs at the same time. The tool call waits up to 2 seconds for them, then carries on while they finish. A hook that raises is logged with your extension's id and the exception type, and the call is unaffected. On shutdown, unfinished hooks get 5 seconds before they are cancelled and `shutdown` is called.

### Model router

A chat created with Auto has no model until its first message is streamed. omni-ai then asks a router which tier the message needs (`fast`, `balanced` or `frontier`), picks a configured model of that tier, and keeps it for the rest of the chat. By default the router asks the workspace's secondary model a few yes/no questions about the message.

An extension can replace that router:

```python
from extensions import AIExtension
from routing import ModelTier, RoutingInput, TierDecision


class MyRouter:
    name = "my-router"

    async def route(self, routing_input: RoutingInput) -> TierDecision:
        if routing_input.has_image or routing_input.approx_input_tokens > 20_000:
            return TierDecision(tier=ModelTier.FRONTIER)
        return TierDecision(tier=ModelTier.BALANCED)


class MyExtension(AIExtension):
    id = "my-extension"
    router = MyRouter()
```

`RoutingInput` holds the first message (cut to 2,000 characters), a token estimate for the whole message, a summary of each attachment (content type, token estimate, whether it is an image), the number of mentioned documents and whether the chat is in a project. It never holds attachment contents.

The core still runs around your router:

- If it raises or takes longer than 1.5 s, the chat gets a Balanced model.
- Images only go to models that can see them, and models whose context is too small for the input are skipped.
- If the workspace has no model in the tier, the next tier up is used, then the next one down.
- The decision is logged with your router's `name`.

Only one router is used: the first one, in extension load order. Calls your router makes to a model are not recorded in the usage ledger unless you record them.
