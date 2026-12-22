# Botler — Self-Hosted Multi-User AI Agent

**Botler** is a self-hosted, multi-user Python AI agent platform built on **Microsoft Agent Framework**, **FastAPI**, **PostgreSQL 16**, and **Redis 7**. It is the flagship control plane of the modular **Botler Suite**:

- **Botler** (this repository) — Stateless multi-worker AI agent, Chat Console, Memory Vault, Skills & Plugins, RBAC/SSO, and `/mcp` server.
- **[Botler Bridge](https://github.com/JoelMiller74/botler-bridge)** — Standalone authenticated Streamable HTTP MCP Gateway for local `stdio` (`uvx`/`npx`/`python`/`node`) and upstream HTTP MCP servers.
- **Model Gateway (LiteLLM)** — Optional OpenAI-compatible model router for centralized LLM provider keys, virtual API keys, budgets, and telemetry.

> **Architecture Docs:** [Platform Evolution Roadmap](./docs/architecture/roadmap.md) · [ADR-001: Sandbox Isolation](./docs/architecture/adr-001-sandbox-isolation.md)

---

## 1. Capabilities

| Area | What Can Be Managed |
| :--- | :--- |
| **Multi-Provider LLMs** | Global, group, and personal LLM providers (**Ollama**, **Google Gemini**, **OpenAI**, **Anthropic**, and **OpenAI-Compatible** endpoints), live model discovery, Fernet-encrypted API keys, and per-session model switching |
| **Authenticated & Scoped MCP Servers** | Global, group, and personal remote Streamable HTTP MCP servers with 6 standard auth types (`none`, `bearer`, `api_key`, `basic`, `custom_headers`, `oauth2_client_credentials`), Fernet encryption at rest, per-user tool/prompt isolation, and `mcp.servers.manage_own` vs `mcp.servers.manage_all` RBAC |
| **Skills & Plugins** | Scoped (`global`, `group`, `user`) reusable workflows invocable via `/<slug>` in chat, always-on `auto_apply` mode, native `list_skills` / `load_skill` agent tools, and one-click JSON Plugin Bundle import (`POST /api/skills/import-bundle`) |
| **Memory Vault** | Scoped persistent memories (`global`, `group`, `user`) with search, tags, importance, automatic prompt injection, and autonomous agent tools (`remember_fact`, `recall_memories`, `forget_memory`) |
| **Stateless Horizontal Scaling** | Multi-worker Uvicorn (`BOTLER_WORKERS=2`) backed by PostgreSQL 16 + Redis 7 (shared OIDC state, shared OAuth2 token cache, distributed session locks, cold-worker conversation history rehydration, and Redis `runtime_version` reload sync) |
| **Users, RBAC & SSO** | Local users, OIDC SSO Providers (Authentik, Authelia, Entra ID, Keycloak, Cloudflare Access), Trusted Reverse Proxy SSO headers, role-inheriting groups, granular permission matrix, and live Audit Log |

---

## 2. Quickstart (Docker Compose)

```bash
cp .env.example .env
# Edit .env and set BOTLER_PG_PASSWORD, BOTLER_SESSION_SECRET, and BOTLER_ADMIN_PASSWORD
docker compose up -d
```

Open `http://localhost:8200` and sign in with your configured `BOTLER_ADMIN_USERNAME` / `BOTLER_ADMIN_PASSWORD` (if `BOTLER_ADMIN_PASSWORD` is left blank, a one-time bootstrap password is printed in container logs).

Pre-built images are published to GitHub Container Registry on every `main` commit and release tag:
```
ghcr.io/joelmiller74/botler:latest
```

---

## 3. Local Development & Testing

Botler automatically falls back to lightweight local SQLite + in-memory cache when `BOTLER_DATABASE_URL` / `BOTLER_REDIS_URL` are unset.

```powershell
# Live-reload dev preview via uv:
./scripts/Start-BotlerDevPreview.ps1 -AuthMode open_lan -ResetData

# Local Docker build preview:
./scripts/Start-BotlerDockerPreview.ps1 -AuthMode open_lan

# Run unit test suite:
uv run python -m unittest discover -s tests -v
```

---

## 4. Connecting an IDE via MCP (`/mcp`)

Expose Botler itself as a Streamable HTTP MCP server in your IDE's `.mcp.json`:

```json
{
  "mcpServers": {
    "botler": {
      "type": "http",
      "url": "http://localhost:8200/mcp",
      "headers": {
        "Authorization": "Bearer ${AGENT_API_KEY}"
      }
    }
  }
}
```
