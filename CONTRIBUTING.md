# Contributing to Omni

## Getting Started

1. Fork the repository on GitHub
2. Clone your fork locally:
   ```bash
   git clone https://github.com/<your_gh_username>/omni.git
   cd omni
   ```
3. Add upstream remote:
   ```bash
   git remote add upstream https://github.com/getomnico/omni.git
   ```

## Development Setup

### Prerequisites

- **Docker** and Docker Compose (primary requirement — all services run in containers)
- **Rust** 1.75+ (install via [rustup](https://rustup.rs/)) — only needed for development outside containers
- **Node.js** 22+ — only needed for frontend development outside containers
- **Python** 3.12+ and [uv](https://docs.astral.sh/uv/) — only needed for AI service development outside containers

### Initial Setup

1. Configure environment:
   ```bash
   [ -f .env ] || cp .env.example .env
   keystore="${OMNI_DEV_KEYSTORE:-$HOME/.config/omni/dev-encryption.env}"
   mkdir -p "$(dirname "$keystore")"
   [ -f "$keystore" ] || { umask 077; printf 'ENCRYPTION_KEY=%s\nENCRYPTION_SALT=%s\n' "$(openssl rand -base64 48)" "$(openssl rand -hex 16)" > "$keystore"; }
   sed -i '/^ENCRYPTION_KEY=/d; /^ENCRYPTION_SALT=/d' .env
   cat "$keystore" >> .env
   ```

2. Start the development environment:
   ```bash
   docker compose -f docker/docker-compose.yml -f docker/docker-compose.dev.yml --env-file .env up -d --build
   ```

3. Access the web UI at http://localhost:3000

### Development Workflow

- `omni-web` (SvelteKit) and `omni-ai` (Python/FastAPI) hot-reload when you edit source files
- To point the stack at another worktree, plain `up -d` from there is enough; rebuild only services your branch changed (include `migrator` if it adds migrations)
- Rust services need to be rebuilt after changes:
  ```bash
  docker compose -f docker/docker-compose.yml -f docker/docker-compose.dev.yml --env-file .env up -d --build searcher
  ```

### Local Development (Optional)

If you prefer developing outside containers:

```bash
# Rust services
cargo build --workspace

# Frontend
cd web && npm install

# AI service
cd services/ai && uv sync
```

## Project Structure

```
omni/
├── services/
│   ├── searcher/               # Search engine (Rust)
│   ├── indexer/                # Document indexing (Rust)
│   ├── ai/                    # LLM orchestration, agent (Python)
│   ├── connector-manager/     # Connector orchestration (Rust)
│   ├── sandbox/               # Code execution sandbox (Rust)
│   └── migrations/            # SQL migrations
├── connectors/                # One container per data source
│   ├── google/                #   Google Drive & Gmail (Rust)
│   ├── slack/                 #   Slack (Rust)
│   ├── atlassian/             #   Confluence & Jira (Rust)
│   └── ...
├── web/                       # SvelteKit frontend
├── sdk/                       # Connector SDKs (Python, TypeScript)
├── shared/                    # Shared Rust libraries
└── docker/                    # Compose files
```

## Testing

### Running Tests

**Rust:**
```bash
cargo test --workspace

# Specific service
cargo test -p indexer

# With logs
RUST_LOG=debug cargo test --workspace
```

**Python (AI service):**
```bash
cd services/ai
uv run pytest
```

### Writing Tests

- Prefer integration tests over unit tests. We use testcontainers to bring up real Postgres (ParadeDB) and Redis instances — the existing test harnesses in most services already do this.
- For Python connector tests, there's a testing harness at `sdk/python/omni_connector/testing`.
- Avoid unit tests just for coverage. If the behavior is better tested against a real database instance, do that instead.

## Submitting Changes

1. Create a feature branch:
   ```bash
   git checkout -b feature/your-feature-name
   ```
2. Make your changes and test against the local dev deployment
3. Update your fork and push:
   ```bash
   git fetch upstream
   git rebase upstream/main
   git push origin feature/your-feature-name
   ```
4. Create a Pull Request on GitHub

## Building a Connector

If you're building a new connector, we have a Claude Code skill that covers the entire process — SDK usage, manifest structure, content storage, testing, frontend integration, Docker/Terraform setup, and more.

Just invoke `/build-connector <service name>` in Claude Code — e.g., `/build-connector Asana`. The skill is auto-discovered from `.claude/skills/` in the repo.

## Adding a Provider

Omni has pluggable providers for web search, web page fetch and embeddings. We welcome new ones, including from the companies that run them. To keep the list easy to maintain, a provider PR has to follow these rules.

### Put everything in one file

A provider is a single Python module in `services/ai/web_providers/` or `services/ai/embeddings/`. The module holds the provider class and a `register(ProviderSpec(...))` call at the bottom. Omni imports every module in those folders at startup, so that call is all it takes to add the provider.

The settings page reads the provider list from omni-ai. You don't need a database migration, a change to `factory.py`, or any change under `web/`. Look at `services/ai/web_providers/keenable.py` for a complete example.

Add tests for the new module under `services/ai/tests/unit/`. Mock the HTTP calls so the tests don't need an API key.

### Don't change shared code

Don't change shared clients, base classes or other providers to make yours work. For example, an embedding provider that speaks the OpenAI API should configure `OpenAIEmbeddingProvider` from its own module, not add options to `embeddings/openai.py`. If you really need a change to shared code, open an issue first so we can talk about it.

### Mark it as a community provider and name a maintainer

Set `tier=ProviderTier.COMMUNITY` and fill in `maintainer` with a name and a way to reach you, such as a GitHub profile or a support email. The settings page shows a "Community" tag on the provider, and tells admins to contact you if it breaks. Only providers the Omni maintainers look after are featured at the top of the page.

### Keep the description factual

The label and description show up as they are in the admin UI. Describe what the provider does in one sentence of up to 140 characters. Leave out links, pricing, sign-up offers and claims like "fastest" or "best". If the service logs or keeps queries, say so. Put setup instructions in `docs_url` instead.

### We remove providers that break

If a community provider stops working, or its maintainer doesn't respond to an issue within 30 days, we may remove it in a later release. We'll tag the maintainer on the issue before we do.

## Getting Help

- **GitHub Issues**: Bug reports and feature requests
- **GitHub Discussions**: Questions and ideas
