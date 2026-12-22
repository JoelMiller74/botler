# Botler Platform Architecture & Completed Implementation Roadmap

> **Status:** All Stages Complete (Stages 0–6 Delivered & Verified)  
> **Products:** (1) **Botler** (Agent Core) · (2) **[Botler Bridge](https://github.com/JoelMiller74/botler-bridge)** (MCP Gateway) · (3) **Model Gateway** (LiteLLM Proxy)

This document records the completed evolution of **Botler** from a single-container SQLite agent into a decoupled, multi-user AI platform composed of three independent, standards-based products.

---

## 1. Implemented Architecture: Three Decoupled, Composable Products

```mermaid
flowchart LR
    Users["Users & External Clients\n(Browser, VS Code, Claude, Cursor)"]

    subgraph P1["Product 1: Botler (Agent Core)\n:8200"]
        BotlerApp["Botler App (Multi-Worker Stateless)\nFastAPI + Agent Framework + Skills + RBAC"]
        PG[("PostgreSQL 16\nUsers, RBAC, Memory, Skills, Configs")]
        Redis[("Redis 7\nOIDC State, OAuth2 Cache, Locks, Sync")]
        BotlerApp --> PG
        BotlerApp --> Redis
    end

    subgraph P2["Product 2: Botler Bridge (MCP Gateway)\n:8300"]
        MCPUI["Admin Web UI & Auth Gateway\n(POST /mcp/<slug> + bbr_ Keys + ACLs)"]
        Sandbox["Hardened Stdio Runtime\n(uvx/npx + Allowlist + Idle Reap -> gVisor)"]
        MCPUI --> Sandbox
    end

    subgraph P3["Product 3: Model Gateway (LiteLLM Proxy)\n:8400"]
        LLMUI["LiteLLM Proxy & Admin UI\n(OpenAI-Compatible API + Virtual Keys + Telemetry)"]
    end

    InternetMCP["Remote Internet MCPs\n(Microsoft Learn, GitHub, Linear, etc.)"]
    LLMProviders["LLM Backends\n(Ollama, Gemini, OpenAI, Anthropic)"]

    Users -->|"HTTPS"| BotlerApp
    Users -->|"Bearer bbr_... MCP"| MCPUI
    Users -->|"OpenAI API"| LLMUI

    BotlerApp -->|"Bearer bbr_... Streamable HTTP"| MCPUI
    BotlerApp -->|"Authenticated Streamable HTTP"| InternetMCP
    BotlerApp -->|"OpenAI-Compatible API"| LLMUI
    LLMUI --> LLMProviders
```

### Architectural Principles
1. **Stateless Control Plane (1 → N Scaling):** Botler runs multi-worker Uvicorn (`BOTLER_WORKERS=2`) backed by PostgreSQL 16 + Redis 7 (`runtime_version` sync, distributed session locks, shared OIDC/OAuth2 caches, cold-worker history rehydration).
2. **Decoupled MCP Execution (`botler-bridge`):** Local `stdio` MCP servers (`uvx`, `npx`, `python`, `node`) and proxied HTTP MCP servers run in **Botler Bridge** behind authenticated Streamable HTTP (`/mcp/<slug>`), shared cleanly by Botler and IDEs.
3. **Isolation Where It Matters:** Per [ADR-001](adr-001-sandbox-isolation.md), admin-curated `stdio` connectors run hardened inside `botler-bridge` with idle auto-reaping, and **gVisor (`runsc`)** is selected as the Tier 2 multi-tenant sandbox runtime (with Kata microVMs as an optional `/dev/kvm` upgrade path).
4. **Proven Frameworks First:** **LiteLLM Proxy** powers Product #3 for centralized model management, virtual API keys, budgets, and spend tracking.

---

## 2. Completed Stage Progression

| Stage | Scope | Status | Verification Completed |
| :--- | :--- | :--- | :--- |
| **Stage 0** | Authenticated Remote HTTP MCP Client (`none`, `bearer`, `api_key`, `basic`, `custom_headers`, `oauth2_client_credentials`, Fernet encryption at rest) | **Completed** | Unit tests ([test_mcp_auth.py](../../tests/test_mcp_auth.py)) for all 6 auth types, encryption/masking, OAuth2 `401` refresh, and origin scoping |
| **Stage 1** | Multi-User Scoped MCP Servers & RBAC in Botler (`global` / `group` / `user` scopes, `mcp.servers.manage_own` vs `mcp.servers.manage_all`, per-user runtime tool filtering) | **Completed** | Unit & API RBAC tests ([test_mcp_scoping.py](../../tests/test_mcp_scoping.py)) verifying strict user/group isolation across UI, API, and chat tool calls |
| **Stage 2** | Botler Data Layer Modernization: PostgreSQL 16 + Redis 7 in `compose.yaml`, SQLite → Postgres migration, legacy SQLite cleanup | **Completed** | Full schema migration verified + unit tests ([test_postgres_redis.py](../../tests/test_postgres_redis.py)) |
| **Stage 3** | Product #2: Standalone **[Botler Bridge](https://github.com/JoelMiller74/botler-bridge)** with Admin UI, authenticated Streamable HTTP, and hardened `stdio` execution | **Completed** | End-to-end gateway tests + live verification of stdio and upstream HTTP MCP connectors |
| **Stage 4** | Isolation Deep-Dive Spike: Hardened Docker (`runc`) vs. gVisor (`runsc`) vs. Firecracker/Kata microVMs | **Completed** | Linux host benchmark (692 ms median hardened `runc`) & [ADR-001](adr-001-sandbox-isolation.md) selecting gVisor (`runsc`) |
| **Stage 5** | Product #3: Standalone Model Gateway powered by **LiteLLM Proxy**, integrated with Botler via `openai_compatible` | **Completed** | Virtual keys, budgets, and live model discovery verified in Botler |
| **Stage 6** | Botler Skills, Plugins & Horizontal Scaling (scoped Skills, `/slug` + `auto_apply`, JSON Plugin Bundles, multi-worker Uvicorn + Redis `runtime_version` sync) | **Completed** | Unit tests ([test_skills_and_scaling.py](../../tests/test_skills_and_scaling.py)) + multi-worker deployment verified |

---

## 3. Operational Notes

- **PostgreSQL Storage:** Keep PostgreSQL `PGDATA` on local block storage (not NFSv3) for safe POSIX locking and `fsync`, paired with scheduled `pg_dump` backups.
- **Zero-Trust MCP Posture:** Front all `stdio` MCP servers with **Botler Bridge** (`/mcp/<slug>`) using SHA-256 hashed `bbr_...` Bearer keys and per-key connector ACLs.
