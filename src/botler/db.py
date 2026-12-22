"""SQLite persistence layer for Botler settings, MCP servers, RBAC, SSO, memory, and sessions."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # pragma: no cover - fallback for minimal local test envs
    Fernet = None  # type: ignore[assignment]
    InvalidToken = Exception  # type: ignore[assignment,misc]

try:
    import psycopg
    from psycopg.rows import dict_row as _pg_dict_row
    from psycopg_pool import ConnectionPool as _PGConnectionPool

    _INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:  # pragma: no cover - SQLite-only local test environments
    psycopg = None  # type: ignore[assignment]
    _pg_dict_row = None  # type: ignore[assignment]
    _PGConnectionPool = None  # type: ignore[assignment,misc]
    _INTEGRITY_ERRORS = (sqlite3.IntegrityError,)

from .config import BootstrapSettings

logger = logging.getLogger(__name__)

VALID_LLM_PROVIDER_TYPES = frozenset({"ollama", "gemini", "openai", "anthropic", "openai_compatible"})
VALID_PROVIDER_SCOPES = frozenset({"global", "group", "user"})
VALID_MODEL_SCOPES = frozenset({"inherit", "global", "group", "user"})
VALID_MCP_SCOPES = frozenset({"global", "group", "user"})
VALID_SKILL_SCOPES = frozenset({"global", "group", "user"})
_SKILL_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
VALID_MCP_AUTH_TYPES = frozenset(
    {
        "none",
        "bearer",
        "api_key",
        "basic",
        "custom_headers",
        "oauth2_client_credentials",
    }
)
VALID_OAUTH2_TOKEN_AUTH_METHODS = frozenset({"client_secret_post", "client_secret_basic"})


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256."""
    salt_bytes = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 260_000)
    return f"pbkdf2_sha256$260000${salt_bytes.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not stored_hash or not stored_hash.startswith("pbkdf2_sha256$"):
        return False
    try:
        _, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iter_str)
        )
        return secrets.compare_digest(dk.hex(), hash_hex)
    except Exception:  # noqa: BLE001
        return False


DEFAULT_PERMISSIONS: list[tuple[str, str, str]] = [
    ("pages.chat", "pages", "Access the Chat Console page and conversation workspace"),
    ("pages.memory", "pages", "Access the Memory Vault page"),
    ("pages.models", "pages", "Access the Models & LLM Providers page"),
    ("pages.skills", "pages", "Access the Skills & Plugins page"),
    ("pages.admin", "pages", "Access the Admin Console page"),
    ("pages.mcp", "pages", "View the MCP Servers sidebar menu and inspect server details"),
    ("chat.use", "chat", "Send prompts to Botler and receive responses"),
    ("chat.stream", "chat", "Use real-time SSE streaming responses"),
    ("chat.sessions.manage", "chat", "Create, rename, and delete own chat sessions"),
    ("mcp.endpoint.use", "mcp", "Invoke Botler via the /mcp Streamable HTTP endpoint"),
    ("mcp.servers.view", "mcp", "View configured downstream MCP servers and status"),
    ("mcp.servers.manage", "mcp", "Add, edit, toggle, delete, and reload MCP servers"),
    ("mcp.servers.manage_own", "mcp", "Add, edit, toggle, and delete own personal remote MCP servers"),
    ("mcp.servers.manage_all", "mcp", "Publish and manage global and group-scoped MCP servers across all users"),
    ("memory.read", "memory", "View and search accessible memories"),
    ("memory.write", "memory", "Create, edit, and delete own memories"),
    ("memory.manage_all", "memory", "Manage global and group-scoped memories"),
    ("llm.providers.manage_own", "llm", "Add, edit, discover, and remove own personal LLM providers and models"),
    ("llm.providers.manage_all", "llm", "Publish and manage global and group-scoped LLM providers and models"),
    ("skills.manage_own", "skills", "Create, edit, and delete own personal Botler skills"),
    ("skills.manage_all", "skills", "Publish and manage global and group-scoped Botler skills and plugins"),
    ("settings.view", "settings", "View Botler runtime settings"),
    ("settings.manage", "settings", "Modify Botler settings and hot-apply changes"),
    ("users.view", "iam", "View users, roles, and groups"),
    ("users.manage", "iam", "Create, edit, deactivate, and assign users"),
    ("roles.manage", "iam", "Create and edit roles and permission assignments"),
    ("groups.view_all", "iam", "View and target all groups across scoped features without being a member"),
    ("groups.manage", "iam", "Create and edit groups and SSO group mappings"),
    ("sso.manage", "iam", "Configure OIDC and reverse-proxy SSO providers"),
    ("audit.view", "audit", "Inspect the administrative and security audit log"),
]

DEFAULT_PERMISSION_DISPLAY_NAMES: dict[str, str] = {
    "pages.chat": "Access Chat Console",
    "pages.memory": "Access Memory Vault",
    "pages.models": "Access Models & Providers",
    "pages.skills": "Access Skills & Plugins",
    "pages.admin": "Access Admin Console",
    "pages.mcp": "View MCP Servers Menu",
    "chat.use": "Use Chat Console",
    "chat.stream": "Stream Chat Responses",
    "chat.sessions.manage": "Manage Own Chat Sessions",
    "mcp.endpoint.use": "Use Botler MCP Endpoint",
    "mcp.servers.view": "View MCP Servers",
    "mcp.servers.manage": "Manage MCP Servers",
    "mcp.servers.manage_own": "Manage Own MCP Servers",
    "mcp.servers.manage_all": "Manage All MCP Servers",
    "memory.read": "Read Accessible Memories",
    "memory.write": "Write Own & Group Memories",
    "memory.manage_all": "Manage All Memories",
    "llm.providers.manage_own": "Manage Own LLM Providers",
    "llm.providers.manage_all": "Manage All LLM Providers",
    "skills.manage_own": "Manage Own Skills",
    "skills.manage_all": "Manage All Skills & Plugins",
    "settings.view": "View Runtime Settings",
    "settings.manage": "Manage Runtime Settings",
    "users.view": "View Users, Roles & Groups",
    "users.manage": "Manage Users",
    "roles.manage": "Manage Roles & Permissions",
    "groups.view_all": "View & Target All Groups",
    "groups.manage": "Manage Groups & SSO Mapping",
    "sso.manage": "Manage SSO Providers",
    "audit.view": "View Security Audit Log",
}


def _slugify_role_code(name: str) -> str:
    slug = "".join(c if c.isalnum() else "_" for c in name.strip().lower())
    slug = "_".join(part for part in slug.split("_") if part)
    return f"role.{slug or 'custom'}"


def _default_permission_display_name(code: str) -> str:
    if code in DEFAULT_PERMISSION_DISPLAY_NAMES:
        return DEFAULT_PERMISSION_DISPLAY_NAMES[code]
    parts = [p for p in code.replace("_", ".").split(".") if p]
    return " ".join(p.upper() if p in {"mcp", "llm", "sso", "iam", "api"} else p.capitalize() for p in parts) or code


DEFAULT_ROLES: dict[str, tuple[str, list[str]]] = {
    "Super Admin": (
        "Full administrative control over Botler, IAM, SSO, MCP servers, and memory.",
        [code for code, _, _ in DEFAULT_PERMISSIONS],
    ),
    "Operator": (
        "Chat with Botler, use connected MCP tools, manage personal memory and LLM providers, and view settings.",
        [
            "pages.chat",
            "pages.memory",
            "pages.models",
            "pages.skills",
            "pages.mcp",
            "chat.use",
            "chat.stream",
            "chat.sessions.manage",
            "mcp.endpoint.use",
            "mcp.servers.view",
            "mcp.servers.manage_own",
            "memory.read",
            "memory.write",
            "llm.providers.manage_own",
            "skills.manage_own",
            "settings.view",
            "users.view",
        ],
    ),
    "Viewer": (
        "Standard chat and read-only memory/MCP visibility.",
        [
            "pages.chat",
            "pages.memory",
            "pages.models",
            "pages.skills",
            "pages.mcp",
            "chat.use",
            "chat.stream",
            "chat.sessions.manage",
            "mcp.servers.view",
            "mcp.servers.manage_own",
            "memory.read",
            "llm.providers.manage_own",
            "skills.manage_own",
        ],
    ),
    "MCP Service": (
        "Programmatic service role for IDE and external MCP clients.",
        ["mcp.endpoint.use", "mcp.servers.view", "memory.read"],
    ),
}

DEFAULT_GROUPS: list[tuple[str, str, str, list[str]]] = [
    ("Administrators", "Full system administrators", "botler-admins", ["Super Admin"]),
    ("Operators", "Users with expanded tool and configuration visibility", "botler-operators", ["Operator"]),
    ("Users", "Standard Botler users", "botler-users", ["Viewer"]),
]


_PRAGMA_TABLE_INFO_RE = re.compile(
    r"^\s*PRAGMA\s+table_info\(\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\)\s*;?\s*$",
    re.IGNORECASE,
)
_INSERT_OR_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)


def _translate_sql_for_postgres(sql: str) -> tuple[str, tuple[Any, ...] | None]:
    """Translate Botler's portable SQLite-flavored SQL into valid PostgreSQL SQL."""
    pragma_match = _PRAGMA_TABLE_INFO_RE.match(sql)
    if pragma_match:
        return (
            "SELECT column_name AS name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (pragma_match.group(1),),
        )

    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif not in_single and ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    translated = "".join(out)

    if _INSERT_OR_IGNORE_RE.search(translated):
        translated = _INSERT_OR_IGNORE_RE.sub("INSERT INTO", translated, count=1).rstrip()
        has_semi = translated.endswith(";")
        if has_semi:
            translated = translated[:-1].rstrip()
        translated = f"{translated} ON CONFLICT DO NOTHING" + (";" if has_semi else "")

    return translated, None


def _split_sql_script(script: str) -> list[str]:
    """Split a multi-statement SQL DDL script on semicolons outside string literals."""
    stmts: list[str] = []
    buf: list[str] = []
    in_single = False
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if ch == "'":
            buf.append(ch)
            if in_single and i + 1 < n and script[i + 1] == "'":
                buf.append("'")
                i += 2
                continue
            in_single = not in_single
        elif not in_single and ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


class _PGConnAdapter:
    """Thin adapter exposing sqlite3.Connection-compatible execute/executescript over psycopg."""

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, sql: str, params: Any = None) -> Any:
        pg_sql, override_params = _translate_sql_for_postgres(sql)
        if override_params is not None:
            return self._conn.execute(pg_sql, override_params)
        if params is None:
            return self._conn.execute(pg_sql)
        return self._conn.execute(pg_sql, tuple(params))

    def executescript(self, script: str) -> None:
        for stmt in _split_sql_script(script):
            self.execute(stmt)


class BotlerDB:
    """Thread-safe PostgreSQL / SQLite repository for Botler."""

    def __init__(self, db_path: Path | str | None = None, *, database_url: str = "") -> None:
        url = (database_url or "").strip()
        if url.startswith(("postgres://", "postgresql://")):
            self.backend = "postgresql"
            self.database_url = url
            self.db_path = Path(db_path) if db_path is not None else Path("botler.db")
        else:
            self.backend = "sqlite"
            self.database_url = url
            if url.startswith("sqlite:///"):
                self.db_path = Path(url.removeprefix("sqlite:///"))
            elif db_path is not None:
                self.db_path = Path(db_path)
            else:
                self.db_path = Path("/data/botler.db")
        self._pg_pool: Any = None
        self._pg_lock = threading.Lock()

    def _get_pg_pool(self) -> Any:
        if self._pg_pool is not None:
            return self._pg_pool
        with self._pg_lock:
            if self._pg_pool is not None:
                return self._pg_pool
            if _PGConnectionPool is None or _pg_dict_row is None:
                raise RuntimeError(
                    "PostgreSQL DATABASE_URL is configured, but 'psycopg' / 'psycopg-pool' is not installed."
                )
            self._pg_pool = _PGConnectionPool(
                conninfo=self.database_url,
                min_size=1,
                max_size=10,
                kwargs={"row_factory": _pg_dict_row},
                open=True,
            )
            return self._pg_pool

    def close(self) -> None:
        if self._pg_pool is not None:
            try:
                self._pg_pool.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error closing PostgreSQL pool: %s", exc)
            self._pg_pool = None

    def ping(self) -> bool:
        try:
            with self.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:  # noqa: BLE001
            return False

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if self.backend == "postgresql":
            pool = self._get_pg_pool()
            with pool.connection() as raw_conn:
                adapter = _PGConnAdapter(raw_conn)
                try:
                    yield adapter
                    raw_conn.commit()
                except Exception:
                    raw_conn.rollback()
                    raise
            return

        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_and_seed(self, bootstrap: BootstrapSettings) -> None:
        """Create schema tables and seed defaults on first boot."""
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    value_type TEXT NOT NULL DEFAULT 'string',
                    is_secret INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT NOT NULL DEFAULT 'system'
                );

                CREATE TABLE IF NOT EXISTS permissions (
                    id TEXT PRIMARY KEY,
                    code TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS roles (
                    id TEXT PRIMARY KEY,
                    code TEXT NOT NULL DEFAULT '',
                    name TEXT UNIQUE NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    is_system INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS role_permissions (
                    role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                    permission_id TEXT NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
                    PRIMARY KEY (role_id, permission_id)
                );

                CREATE TABLE IF NOT EXISTS groups (
                    id TEXT PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    sso_group_claim TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS group_roles (
                    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                    role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                    PRIMARY KEY (group_id, role_id)
                );

                CREATE TABLE IF NOT EXISTS group_hierarchy (
                    parent_group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                    child_group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                    PRIMARY KEY (parent_group_id, child_group_id)
                );

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL DEFAULT '',
                    sso_provider TEXT NOT NULL DEFAULT '',
                    sso_subject TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS user_roles (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                    PRIMARY KEY (user_id, role_id)
                );

                CREATE TABLE IF NOT EXISTS user_groups (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                    PRIMARY KEY (user_id, group_id)
                );

                CREATE TABLE IF NOT EXISTS sso_providers (
                    id TEXT PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL,
                    provider_type TEXT NOT NULL DEFAULT 'oidc',
                    issuer_url TEXT NOT NULL DEFAULT '',
                    client_id TEXT NOT NULL DEFAULT '',
                    client_secret TEXT NOT NULL DEFAULT '',
                    scopes TEXT NOT NULL DEFAULT 'openid profile email groups',
                    group_claim TEXT NOT NULL DEFAULT 'groups',
                    auto_provision INTEGER NOT NULL DEFAULT 1,
                    default_role_id TEXT REFERENCES roles(id) ON DELETE SET NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mcp_servers (
                    id TEXT PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL,
                    url TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    request_timeout REAL NOT NULL DEFAULT 30.0,
                    headers_json TEXT NOT NULL DEFAULT '{}',
                    auth_type TEXT NOT NULL DEFAULT 'none',
                    auth_config_enc TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'global',
                    owner_user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    owner_group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
                    disabled_tools_json TEXT NOT NULL DEFAULT '[]',
                    server_title TEXT NOT NULL DEFAULT '',
                    server_version TEXT NOT NULL DEFAULT '',
                    server_description TEXT NOT NULL DEFAULT '',
                    website_url TEXT NOT NULL DEFAULT '',
                    icons_json TEXT NOT NULL DEFAULT '[]',
                    instructions TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL DEFAULT 'global',
                    owner_user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    owner_group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
                    category TEXT NOT NULL DEFAULT 'general',
                    key TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    importance INTEGER NOT NULL DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skills (
                    id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL,
                    allowed_mcp_servers_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    scope TEXT NOT NULL DEFAULT 'user',
                    owner_user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    owner_group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
                    auto_apply INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL DEFAULT 'New Conversation',
                    provider_id TEXT NOT NULL DEFAULT '',
                    model_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS llm_providers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    provider_type TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'user',
                    owner_user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    owner_group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
                    base_url TEXT NOT NULL DEFAULT '',
                    api_key_enc TEXT NOT NULL DEFAULT '',
                    api_key_preview TEXT NOT NULL DEFAULT '',
                    default_model TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS llm_models (
                    id TEXT PRIMARY KEY,
                    provider_id TEXT NOT NULL REFERENCES llm_providers(id) ON DELETE CASCADE,
                    model_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'inherit',
                    owner_user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
                    owner_group_id TEXT REFERENCES groups(id) ON DELETE CASCADE,
                    context_window INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(provider_id, model_id)
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )

            now = utc_now()

            # Lightweight schema migrations for existing SQLite databases
            session_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(chat_sessions)").fetchall()
            }
            if "provider_id" not in session_cols:
                conn.execute("ALTER TABLE chat_sessions ADD COLUMN provider_id TEXT NOT NULL DEFAULT ''")

            mcp_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(mcp_servers)").fetchall()
            }
            for col_name, col_def in [
                ("auth_type", "TEXT NOT NULL DEFAULT 'none'"),
                ("auth_config_enc", "TEXT NOT NULL DEFAULT ''"),
                ("scope", "TEXT NOT NULL DEFAULT 'global'"),
                ("owner_user_id", "TEXT REFERENCES users(id) ON DELETE CASCADE"),
                ("owner_group_id", "TEXT REFERENCES groups(id) ON DELETE CASCADE"),
                ("disabled_tools_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("server_title", "TEXT NOT NULL DEFAULT ''"),
                ("server_version", "TEXT NOT NULL DEFAULT ''"),
                ("server_description", "TEXT NOT NULL DEFAULT ''"),
                ("website_url", "TEXT NOT NULL DEFAULT ''"),
                ("icons_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("instructions", "TEXT NOT NULL DEFAULT ''"),
            ]:
                if col_name not in mcp_cols:
                    conn.execute(f"ALTER TABLE mcp_servers ADD COLUMN {col_name} {col_def}")

            msg_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()
            }
            if "stats_json" not in msg_cols:
                conn.execute("ALTER TABLE chat_messages ADD COLUMN stats_json TEXT NOT NULL DEFAULT '{}'")

            perm_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(permissions)").fetchall()
            }
            if "display_name" not in perm_cols:
                conn.execute("ALTER TABLE permissions ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")

            role_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(roles)").fetchall()
            }
            if "code" not in role_cols:
                conn.execute("ALTER TABLE roles ADD COLUMN code TEXT NOT NULL DEFAULT ''")

            # 1. Seed permissions
            perm_ids: dict[str, str] = {}
            for code, category, desc in DEFAULT_PERMISSIONS:
                display_name = _default_permission_display_name(code)
                row = conn.execute(
                    "SELECT id, display_name FROM permissions WHERE code = ?", (code,)
                ).fetchone()
                if row:
                    perm_ids[code] = row["id"]
                    if not (row["display_name"] or "").strip():
                        conn.execute(
                            "UPDATE permissions SET display_name = ? WHERE id = ?",
                            (display_name, row["id"]),
                        )
                else:
                    pid = str(uuid.uuid4())
                    conn.execute(
                        "INSERT INTO permissions (id, code, display_name, category, description) VALUES (?, ?, ?, ?, ?)",
                        (pid, code, display_name, category, desc),
                    )
                    perm_ids[code] = pid

            # 2. Seed roles
            role_ids: dict[str, str] = {}
            for role_name, (desc, codes) in DEFAULT_ROLES.items():
                role_code = _slugify_role_code(role_name)
                row = conn.execute(
                    "SELECT id, code FROM roles WHERE name = ?", (role_name,)
                ).fetchone()
                if row:
                    role_ids[role_name] = row["id"]
                    if not (row["code"] or "").strip():
                        conn.execute("UPDATE roles SET code = ? WHERE id = ?", (role_code, row["id"]))
                    if role_name in {"Super Admin", "Operator", "Viewer"}:
                        for new_code in (
                            "pages.chat",
                            "pages.memory",
                            "pages.models",
                            "pages.skills",
                            "pages.admin",
                            "pages.mcp",
                            "llm.providers.manage_own",
                            "llm.providers.manage_all",
                            "mcp.servers.manage_own",
                            "mcp.servers.manage_all",
                            "skills.manage_own",
                            "skills.manage_all",
                            "groups.view_all",
                        ):
                            if new_code in codes and new_code in perm_ids:
                                conn.execute(
                                    "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?, ?)",
                                    (row["id"], perm_ids[new_code]),
                                )
                else:
                    rid = str(uuid.uuid4())
                    conn.execute(
                        "INSERT INTO roles (id, code, name, description, is_system, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                        (rid, role_code, role_name, desc, now),
                    )
                    role_ids[role_name] = rid
                    for code in codes:
                        if code in perm_ids:
                            conn.execute(
                                "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?, ?)",
                                (rid, perm_ids[code]),
                            )

            for r_row in conn.execute("SELECT id, name, code FROM roles").fetchall():
                if not (r_row["code"] or "").strip():
                    conn.execute(
                        "UPDATE roles SET code = ? WHERE id = ?",
                        (_slugify_role_code(r_row["name"]), r_row["id"]),
                    )

            # 3. Seed groups
            group_ids: dict[str, str] = {}
            for gname, gdesc, claim, g_roles in DEFAULT_GROUPS:
                row = conn.execute(
                    "SELECT id FROM groups WHERE name = ?", (gname,)
                ).fetchone()
                if row:
                    group_ids[gname] = row["id"]
                else:
                    gid = str(uuid.uuid4())
                    conn.execute(
                        "INSERT INTO groups (id, name, description, sso_group_claim, created_at) VALUES (?, ?, ?, ?, ?)",
                        (gid, gname, gdesc, claim, now),
                    )
                    group_ids[gname] = gid
                    for rname in g_roles:
                        if rname in role_ids:
                            conn.execute(
                                "INSERT OR IGNORE INTO group_roles (group_id, role_id) VALUES (?, ?)",
                                (gid, role_ids[rname]),
                            )

            # 4. Seed bootstrap admin user if no users exist
            user_count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
            if user_count == 0:
                admin_pw = bootstrap.admin_password.strip()
                generated = False
                if not admin_pw:
                    admin_pw = secrets.token_urlsafe(14)
                    generated = True
                uid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO users (id, username, email, display_name, password_hash, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        uid,
                        bootstrap.admin_username,
                        bootstrap.admin_email,
                        "Botler Administrator",
                        hash_password(admin_pw),
                        now,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)",
                    (uid, role_ids["Super Admin"]),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO user_groups (user_id, group_id) VALUES (?, ?)",
                    (uid, group_ids["Administrators"]),
                )
                if generated:
                    logger.warning(
                        "Bootstrap admin '%s' created with generated password: %s "
                        "(set BOTLER_ADMIN_PASSWORD or change it in Admin -> Users)",
                        bootstrap.admin_username,
                        admin_pw,
                    )
                else:
                    logger.info("Bootstrap admin '%s' created.", bootstrap.admin_username)

            # 5. Seed settings (insert-if-missing so user edits persist across restarts)
            session_secret = bootstrap.session_secret.strip() or secrets.token_hex(32)
            default_settings: list[tuple[str, str, str, str, str, int]] = [
                ("ollama_host", bootstrap.ollama_host, "inference", "Local Ollama API base URL", "string", 0),
                ("ollama_model_id", bootstrap.ollama_model_id, "inference", "Default Ollama chat/tool-calling model", "string", 0),
                ("ollama_num_ctx", "16384", "inference", "Ollama context window size in tokens (num_ctx)", "number", 0),
                ("temperature", "0.3", "inference", "Sampling temperature (0.0 - 2.0)", "number", 0),
                ("max_tokens", "4096", "inference", "Maximum response tokens per turn", "number", 0),
                ("llm_request_timeout", "45", "inference", "Per-request timeout (seconds) for cloud LLM API calls (Gemini, OpenAI, Anthropic)", "number", 0),
                ("llm_max_retries", "0", "inference", "Max automatic retries on transient LLM errors like 503/429 (0 = fail immediately)", "number", 0),
                ("agent_name", bootstrap.agent_name, "agent", "Display name & MCP server name", "string", 0),
                (
                    "agent_instructions",
                    (
                        "You are Botler, a helpful general-purpose AI assistant. "
                        "Use your connected MCP tools and Memory Vault when relevant to provide accurate, "
                        "clear, and concise answers. Confirm before performing destructive or irreversible actions."
                    ),
                    "agent",
                    "System prompt / persona instructions for Botler",
                    "textarea",
                    0,
                ),
                ("max_history_messages", "24", "agent", "Maximum recent messages retained per session", "number", 0),
                ("memory_injection_enabled", "true", "memory", "Automatically inject relevant stored memories into prompts", "boolean", 0),
                ("memory_max_items", "8", "memory", "Maximum memory entries injected per request", "number", 0),
                ("memory_agent_tools_enabled", "true", "memory", "Allow Botler to call remember/recall/forget tools autonomously", "boolean", 0),
                ("mcp_request_timeout", str(bootstrap.mcp_request_timeout), "mcp", "Default timeout (seconds) for downstream MCP tool calls", "number", 0),
                ("mcp_tool_mode", "lazy", "mcp", "MCP tool binding mode: lazy (on-demand discovery, recommended for local models) or direct (bind all raw tools)", "select:lazy,direct", 0),
                ("mcp_server_enabled", "true", "mcp", "Expose Botler as a Streamable HTTP MCP server at /mcp", "boolean", 0),
                ("mcp_require_auth", "false", "mcp", "Require Bearer token (AGENT_API_KEY or user token) for /mcp", "boolean", 0),
                ("auth_mode", bootstrap.auth_mode, "security", "Authentication mode: local, sso_required, or open_lan", "select:local,sso_required,open_lan", 0),
                ("session_ttl_hours", "24", "security", "Web session cookie lifetime in hours", "number", 0),
                ("trusted_proxy_headers", "false", "security", "Trust Remote-User / Cf-Access-Authenticated-User-Email SSO headers", "boolean", 0),
                ("session_secret", session_secret, "security", "Internal HMAC signing secret for session cookies", "string", 1),
                ("default_theme", "dark", "ui", "Default UI theme (dark or light)", "select:dark,light", 0),
                ("audit_logging_enabled", "true", "ui", "Record administrative, RBAC, and auth events to audit log", "boolean", 0),
            ]
            for key, val, cat, desc, vtype, is_sec in default_settings:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings (key, value, category, description, value_type, is_secret, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (key, val, cat, desc, vtype, is_sec, now),
                )

            # 6. Seed default Global Local Ollama provider if llm_providers is empty
            llm_count = conn.execute("SELECT COUNT(*) AS c FROM llm_providers").fetchone()["c"]
            if llm_count == 0:
                ollama_host_row = conn.execute(
                    "SELECT value FROM settings WHERE key = 'ollama_host'"
                ).fetchone()
                ollama_model_row = conn.execute(
                    "SELECT value FROM settings WHERE key = 'ollama_model_id'"
                ).fetchone()
                seed_host = ollama_host_row["value"] if ollama_host_row else bootstrap.ollama_host
                seed_model = ollama_model_row["value"] if ollama_model_row else bootstrap.ollama_model_id
                pid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO llm_providers
                    (id, name, provider_type, scope, owner_user_id, owner_group_id, base_url,
                     api_key_enc, api_key_preview, default_model, enabled, is_default, extra_json, created_at, updated_at)
                    VALUES (?, ?, 'ollama', 'global', NULL, NULL, ?, '', '', ?, 1, 1, '{}', ?, ?)
                    """,
                    (pid, "Local Ollama", seed_host, seed_model, now, now),
                )
                if seed_model:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO llm_models
                        (id, provider_id, model_id, display_name, scope, owner_user_id, owner_group_id,
                         context_window, enabled, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 'inherit', NULL, NULL, 16384, 1, ?, ?)
                        """,
                        (str(uuid.uuid4()), pid, seed_model, seed_model, now, now),
                    )

            # 7. Seed MCP servers from mcp_servers.json only if table is empty
            mcp_count = conn.execute("SELECT COUNT(*) AS c FROM mcp_servers").fetchone()["c"]
            if mcp_count == 0:
                sec_row = conn.execute("SELECT value FROM settings WHERE key = 'session_secret'").fetchone()
                active_secret = sec_row["value"] if sec_row else session_secret
                for srv in bootstrap.load_seed_mcp_servers():
                    seed_auth_type = str(getattr(srv, "auth_type", "none") or "none").strip().lower()
                    seed_auth_cfg = dict(getattr(srv, "auth_config", None) or {})
                    if seed_auth_type == "none" and srv.headers:
                        seed_auth_type = "custom_headers"
                        seed_auth_cfg = {"headers": dict(srv.headers)}
                    if seed_auth_type not in VALID_MCP_AUTH_TYPES:
                        seed_auth_type = "none"
                        seed_auth_cfg = {}
                    auth_config_enc = (
                        self._encrypt_secret(json.dumps(seed_auth_cfg), secret=active_secret)
                        if seed_auth_type != "none" and seed_auth_cfg
                        else ""
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO mcp_servers
                        (id, name, url, description, enabled, request_timeout, headers_json, auth_type, auth_config_enc, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            srv.name,
                            srv.url,
                            srv.description,
                            1 if srv.enabled else 0,
                            srv.request_timeout,
                            seed_auth_type,
                            auth_config_enc,
                            now,
                            now,
                        ),
                    )

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: str = "") -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def get_setting_bool(self, key: str, default: bool = False) -> bool:
        val = self.get_setting(key, "true" if default else "false").strip().lower()
        return val in {"1", "true", "yes", "on"}

    def get_setting_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get_setting(key, str(default)))
        except ValueError:
            return default

    def get_setting_int(self, key: str, default: int = 0) -> int:
        try:
            return int(float(self.get_setting(key, str(default))))
        except ValueError:
            return default

    def list_settings(self, include_secrets: bool = False) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key, value, category, description, value_type, is_secret, updated_at, updated_by "
                "FROM settings ORDER BY category, key"
            ).fetchall()
            out = []
            for r in rows:
                if r["is_secret"] and not include_secrets:
                    continue
                out.append(dict(r))
            return out

    def update_settings(self, updates: dict[str, str], actor: str) -> None:
        now = utc_now()
        with self.connect() as conn:
            for key, value in updates.items():
                if key == "session_secret":
                    continue
                conn.execute(
                    "UPDATE settings SET value = ?, updated_at = ?, updated_by = ? WHERE key = ?",
                    (str(value), now, actor, key),
                )
        self.log_audit(actor, "settings.update", "settings", {"keys": list(updates.keys())})

    # ------------------------------------------------------------------
    # MCP Servers
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_header_name(name: str) -> str:
        clean = name.strip()
        if not clean or any(ch in clean for ch in ("\r", "\n", ":")):
            raise ValueError(f"Invalid HTTP header name: '{name}'.")
        return clean

    @staticmethod
    def _mcp_auth_summary(auth_type: str, raw_config: dict[str, Any]) -> str:
        if auth_type == "bearer":
            return "Bearer Token"
        if auth_type == "api_key":
            hname = str(raw_config.get("header_name") or "X-API-Key").strip() or "X-API-Key"
            return f"API Key ({hname})"
        if auth_type == "basic":
            user = str(raw_config.get("username") or "").strip()
            return f"Basic Auth ({user})" if user else "Basic Auth"
        if auth_type == "custom_headers":
            hdrs = raw_config.get("headers") if isinstance(raw_config.get("headers"), dict) else {}
            count = len(hdrs)
            return f"Custom Headers ({count})" if count else "Custom Headers"
        if auth_type == "oauth2_client_credentials":
            return "OAuth 2.0 (Client Credentials)"
        return "None"

    def _sanitize_mcp_auth_config(self, auth_type: str, raw_config: dict[str, Any]) -> dict[str, Any]:
        if auth_type == "bearer":
            token = str(raw_config.get("token") or "")
            return {
                "has_token": bool(token),
                "token_preview": self._mask_api_key(token) if token else "",
            }
        if auth_type == "api_key":
            api_key = str(raw_config.get("api_key") or "")
            return {
                "header_name": str(raw_config.get("header_name") or "X-API-Key"),
                "key_prefix": str(raw_config.get("key_prefix") or ""),
                "has_api_key": bool(api_key),
                "api_key_preview": self._mask_api_key(api_key) if api_key else "",
            }
        if auth_type == "basic":
            password = str(raw_config.get("password") or "")
            return {
                "username": str(raw_config.get("username") or ""),
                "has_password": bool(password),
                "password_preview": "••••" if password else "",
            }
        if auth_type == "custom_headers":
            hdrs = raw_config.get("headers") if isinstance(raw_config.get("headers"), dict) else {}
            return {
                "headers": [
                    {
                        "name": str(k),
                        "has_value": bool(str(v)),
                        "value_preview": self._mask_api_key(str(v)) if str(v) else "",
                    }
                    for k, v in hdrs.items()
                ]
            }
        if auth_type == "oauth2_client_credentials":
            secret = str(raw_config.get("client_secret") or "")
            return {
                "token_url": str(raw_config.get("token_url") or ""),
                "client_id": str(raw_config.get("client_id") or ""),
                "scopes": str(raw_config.get("scopes") or ""),
                "audience": str(raw_config.get("audience") or ""),
                "token_auth_method": str(raw_config.get("token_auth_method") or "client_secret_post"),
                "has_client_secret": bool(secret),
                "client_secret_preview": self._mask_api_key(secret) if secret else "",
            }
        return {}

    def _decrypt_mcp_auth_config(self, row: sqlite3.Row) -> tuple[str, dict[str, Any]]:
        auth_type = str(row["auth_type"] if "auth_type" in row.keys() else "none").strip().lower() or "none"
        if auth_type not in VALID_MCP_AUTH_TYPES:
            auth_type = "none"
        enc = str(row["auth_config_enc"] if "auth_config_enc" in row.keys() else "") or ""
        raw_config: dict[str, Any] = {}
        if enc:
            decrypted = self._decrypt_secret(enc)
            if decrypted:
                try:
                    loaded = json.loads(decrypted)
                    if isinstance(loaded, dict):
                        raw_config = loaded
                except json.JSONDecodeError:
                    logger.warning("Failed to parse decrypted MCP auth config for server '%s'.", row["name"])
        if auth_type == "none" and not raw_config:
            legacy_headers = json.loads(row["headers_json"] or "{}")
            if isinstance(legacy_headers, dict) and legacy_headers:
                auth_type = "custom_headers"
                raw_config = {"headers": {str(k): str(v) for k, v in legacy_headers.items()}}
        return auth_type, raw_config

    def _normalize_mcp_auth(
        self,
        payload: dict[str, Any],
        *,
        existing_auth_type: str = "none",
        existing_raw_config: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        existing_cfg = existing_raw_config or {}
        clear_secret = bool(payload.get("clear_auth_secret", False))
        raw_type = str(payload.get("auth_type") or "none").strip().lower()
        cfg = payload.get("auth_config") if isinstance(payload.get("auth_config"), dict) else {}
        top_headers = payload.get("headers") if isinstance(payload.get("headers"), dict) else {}

        # Backward compatibility: if caller passed legacy top-level headers with default auth_type='none'
        if raw_type == "none" and not cfg and top_headers:
            raw_type = "custom_headers"

        if raw_type not in VALID_MCP_AUTH_TYPES:
            raise ValueError(f"Unsupported MCP auth_type '{raw_type}'.")

        same_type = raw_type == existing_auth_type and not clear_secret

        if raw_type == "none":
            return "none", {}

        if raw_type == "bearer":
            token = str(cfg.get("token") or "").strip()
            if not token and same_type:
                token = str(existing_cfg.get("token") or "").strip()
            if not token:
                raise ValueError("Bearer token is required for Bearer Token authentication.")
            return "bearer", {"token": token}

        if raw_type == "api_key":
            header_name = self._validate_header_name(str(cfg.get("header_name") or "X-API-Key"))
            key_prefix = str(cfg.get("key_prefix") or "").replace("\r", "").replace("\n", "")
            api_key = str(cfg.get("api_key") or "").strip()
            if not api_key and same_type:
                api_key = str(existing_cfg.get("api_key") or "").strip()
            if not api_key:
                raise ValueError("API key is required for API Key authentication.")
            return "api_key", {
                "header_name": header_name,
                "key_prefix": key_prefix,
                "api_key": api_key,
            }

        if raw_type == "basic":
            username = str(cfg.get("username") or "").strip()
            password = str(cfg.get("password") or "")
            if not password and same_type:
                password = str(existing_cfg.get("password") or "")
            if not username:
                raise ValueError("Username is required for HTTP Basic authentication.")
            if not password:
                raise ValueError("Password is required for HTTP Basic authentication.")
            return "basic", {"username": username, "password": password}

        if raw_type == "custom_headers":
            existing_hdrs = (
                existing_cfg.get("headers")
                if same_type and isinstance(existing_cfg.get("headers"), dict)
                else {}
            )
            raw_hdrs = cfg.get("headers")
            pairs: list[tuple[str, str]] = []
            if isinstance(raw_hdrs, list):
                for item in raw_hdrs:
                    if isinstance(item, dict):
                        pairs.append((str(item.get("name") or ""), str(item.get("value") or "")))
            elif isinstance(raw_hdrs, dict):
                for k, v in raw_hdrs.items():
                    pairs.append((str(k), str(v or "")))
            elif top_headers:
                for k, v in top_headers.items():
                    pairs.append((str(k), str(v or "")))

            resolved_hdrs: dict[str, str] = {}
            for raw_k, raw_v in pairs:
                k_clean = raw_k.strip()
                if not k_clean:
                    continue
                k_valid = self._validate_header_name(k_clean)
                v_clean = raw_v.replace("\r", "").replace("\n", "")
                if not v_clean and k_valid in existing_hdrs:
                    v_clean = str(existing_hdrs[k_valid])
                if not v_clean:
                    raise ValueError(f"Header '{k_valid}' requires a value.")
                resolved_hdrs[k_valid] = v_clean

            if not resolved_hdrs:
                raise ValueError("At least one custom HTTP header is required.")
            return "custom_headers", {"headers": resolved_hdrs}

        if raw_type == "oauth2_client_credentials":
            token_url = str(cfg.get("token_url") or "").strip()
            client_id = str(cfg.get("client_id") or "").strip()
            client_secret = str(cfg.get("client_secret") or "").strip()
            scopes = str(cfg.get("scopes") or "").strip()
            audience = str(cfg.get("audience") or "").strip()
            token_auth_method = str(cfg.get("token_auth_method") or "client_secret_post").strip().lower()
            if token_auth_method not in VALID_OAUTH2_TOKEN_AUTH_METHODS:
                raise ValueError(
                    "token_auth_method must be 'client_secret_post' or 'client_secret_basic'."
                )
            if not client_secret and same_type:
                client_secret = str(existing_cfg.get("client_secret") or "").strip()
            if not token_url or not token_url.lower().startswith(("https://", "http://")):
                raise ValueError("A valid http(s) Token URL is required for OAuth 2.0 Client Credentials.")
            if not client_id:
                raise ValueError("Client ID is required for OAuth 2.0 Client Credentials.")
            if not client_secret:
                raise ValueError("Client Secret is required for OAuth 2.0 Client Credentials.")
            return "oauth2_client_credentials", {
                "token_url": token_url,
                "client_id": client_id,
                "client_secret": client_secret,
                "scopes": scopes,
                "audience": audience,
                "token_auth_method": token_auth_method,
            }

        return "none", {}

    @staticmethod
    def _mcp_server_visible_to(
        server: dict[str, Any],
        user_id: str | None,
        group_ids: list[str] | None,
        include_all: bool = False,
    ) -> bool:
        if include_all:
            return True
        scope = str(server.get("scope") or "global").strip().lower()
        if scope == "global":
            return True
        if scope == "user" and user_id and server.get("owner_user_id") == user_id:
            return True
        if scope == "group" and group_ids and server.get("owner_group_id") in group_ids:
            return True
        return False

    def _hydrate_mcp_server(
        self,
        row: sqlite3.Row,
        *,
        include_secret: bool = False,
        group_names: dict[str, str] | None = None,
        user_names: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        d = dict(row)
        d["enabled"] = bool(d["enabled"])
        scope = str(d.get("scope") or "global").strip().lower()
        if scope not in VALID_MCP_SCOPES:
            scope = "global"
        d["scope"] = scope
        d["owner_user_id"] = d.get("owner_user_id") or None
        d["owner_group_id"] = d.get("owner_group_id") or None
        if group_names is not None:
            d["owner_group_name"] = group_names.get(d["owner_group_id"] or "", "")
        if user_names is not None:
            d["owner_username"] = user_names.get(d["owner_user_id"] or "", "")
        auth_type, raw_config = self._decrypt_mcp_auth_config(row)
        d.pop("headers_json", None)
        d.pop("auth_config_enc", None)
        d["auth_type"] = auth_type
        d["auth_summary"] = self._mcp_auth_summary(auth_type, raw_config)
        d["has_auth_secret"] = auth_type != "none" and bool(raw_config)
        if include_secret:
            d["auth_config"] = raw_config
            d["headers"] = dict(raw_config.get("headers") or {}) if auth_type == "custom_headers" else {}
        else:
            d["auth_config"] = self._sanitize_mcp_auth_config(auth_type, raw_config)
            d["headers"] = {}
        d["disabled_tools"] = json.loads(d.pop("disabled_tools_json", "[]") or "[]")
        d["icons"] = json.loads(d.pop("icons_json", "[]") or "[]")
        d["server_title"] = d.get("server_title") or ""
        d["server_version"] = d.get("server_version") or ""
        d["server_description"] = d.get("server_description") or ""
        d["website_url"] = d.get("website_url") or ""
        d["instructions"] = d.get("instructions") or ""
        return d

    def list_mcp_servers(
        self,
        user_id: str | None = None,
        group_ids: list[str] | None = None,
        *,
        include_all: bool = True,
        include_secret: bool = False,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM mcp_servers ORDER BY scope ASC, name ASC").fetchall()
            g_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM groups").fetchall()}
            u_names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users").fetchall()}
        out: list[dict[str, Any]] = []
        for r in rows:
            srv = self._hydrate_mcp_server(
                r,
                include_secret=include_secret,
                group_names=g_names,
                user_names=u_names,
            )
            if self._mcp_server_visible_to(srv, user_id, group_ids, include_all=include_all):
                srv["can_edit"] = include_all or (
                    srv["scope"] == "user" and bool(user_id) and srv.get("owner_user_id") == user_id
                )
                out.append(srv)
        return out

    def get_mcp_server(self, server_id: str, *, include_secret: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
            if not row:
                return None
            g_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM groups").fetchall()}
            u_names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users").fetchall()}
            return self._hydrate_mcp_server(
                row,
                include_secret=include_secret,
                group_names=g_names,
                user_names=u_names,
            )

    def upsert_mcp_server(self, payload: dict[str, Any], actor: str, server_id: str | None = None) -> dict[str, Any]:
        now = utc_now()
        sid = server_id or str(uuid.uuid4())
        scope = str(payload.get("scope") or "global").strip().lower()
        if scope not in VALID_MCP_SCOPES:
            raise ValueError(f"Invalid MCP server scope '{scope}'.")
        owner_user_id = payload.get("owner_user_id") if scope == "user" else None
        owner_group_id = payload.get("owner_group_id") if scope == "group" else None
        if scope == "group" and not owner_group_id:
            raise ValueError("Target group is required for group-scoped MCP servers.")
        if scope == "user" and not owner_user_id:
            raise ValueError("Owner user is required for personal MCP servers.")

        disabled_tools = sorted({str(t).strip() for t in (payload.get("disabled_tools") or []) if str(t).strip()})
        disabled_tools_json = json.dumps(disabled_tools)
        try:
            with self.connect() as conn:
                existing_auth_type = "none"
                existing_raw_config: dict[str, Any] = {}
                if server_id:
                    existing_row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
                    if existing_row:
                        existing_auth_type, existing_raw_config = self._decrypt_mcp_auth_config(existing_row)

                auth_type, auth_config = self._normalize_mcp_auth(
                    payload,
                    existing_auth_type=existing_auth_type,
                    existing_raw_config=existing_raw_config,
                )
                auth_config_enc = (
                    self._encrypt_secret(json.dumps(auth_config)) if auth_type != "none" and auth_config else ""
                )

                if server_id:
                    conn.execute(
                        """
                        UPDATE mcp_servers
                        SET name = ?, url = ?, description = ?, enabled = ?, request_timeout = ?,
                            headers_json = '{}', auth_type = ?, auth_config_enc = ?,
                            scope = ?, owner_user_id = ?, owner_group_id = ?,
                            disabled_tools_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            payload["name"],
                            payload["url"],
                            payload.get("description", ""),
                            1 if payload.get("enabled", True) else 0,
                            float(payload.get("request_timeout", 30.0)),
                            auth_type,
                            auth_config_enc,
                            scope,
                            owner_user_id,
                            owner_group_id,
                            disabled_tools_json,
                            now,
                            sid,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO mcp_servers
                        (id, name, url, description, enabled, request_timeout, headers_json, auth_type, auth_config_enc,
                         scope, owner_user_id, owner_group_id, disabled_tools_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sid,
                            payload["name"],
                            payload["url"],
                            payload.get("description", ""),
                            1 if payload.get("enabled", True) else 0,
                            float(payload.get("request_timeout", 30.0)),
                            auth_type,
                            auth_config_enc,
                            scope,
                            owner_user_id,
                            owner_group_id,
                            disabled_tools_json,
                            now,
                            now,
                        ),
                    )
        except _INTEGRITY_ERRORS as exc:
            raise ValueError(f"An MCP server named '{payload['name']}' already exists.") from exc

        self.log_audit(
            actor,
            "mcp_server.upsert",
            payload["name"],
            {"id": sid, "url": payload["url"], "auth_type": auth_type, "scope": scope},
        )
        result = self.get_mcp_server(sid, include_secret=False)
        assert result is not None
        return result

    def update_mcp_server_description(self, server_id: str, description: str, actor: str = "botler-ai") -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE mcp_servers SET description = ?, updated_at = ? WHERE id = ?",
                (description.strip(), now, server_id),
            )
            row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            return None
        self.log_audit(actor, "mcp_server.auto_describe", row["name"], {"id": server_id})
        return self._hydrate_mcp_server(row)

    def update_mcp_server_metadata(self, server_id: str, metadata: dict[str, Any]) -> dict[str, Any] | None:
        """Persist standard MCP InitializeResult metadata (serverInfo + instructions). Never raises on missing fields."""
        server_title = str(metadata.get("server_title") or "").strip()[:160]
        server_version = str(metadata.get("server_version") or "").strip()[:64]
        server_description = str(metadata.get("server_description") or "").strip()[:1000]
        website_url = str(metadata.get("website_url") or "").strip()[:512]
        if website_url and not website_url.lower().startswith(("https://", "http://")):
            website_url = ""
        instructions = str(metadata.get("instructions") or "").strip()[:16000]

        sanitized_icons: list[dict[str, Any]] = []
        raw_icons = metadata.get("icons")
        if isinstance(raw_icons, list):
            for item in raw_icons[:12]:
                if not isinstance(item, dict):
                    continue
                src = str(item.get("src") or "").strip()
                src_lower = src.lower()
                if not (
                    src_lower.startswith("https://")
                    or src_lower.startswith("http://")
                    or src_lower.startswith("data:image/")
                ):
                    continue
                if len(src) > 131072:
                    continue
                icon_obj: dict[str, Any] = {"src": src}
                mime = str(item.get("mimeType") or item.get("mime_type") or "").strip()
                if mime:
                    icon_obj["mimeType"] = mime[:64]
                sizes = item.get("sizes")
                if isinstance(sizes, list):
                    icon_obj["sizes"] = [str(s).strip()[:32] for s in sizes[:8] if str(s).strip()]
                theme = str(item.get("theme") or "").strip().lower()
                if theme in {"light", "dark"}:
                    icon_obj["theme"] = theme
                sanitized_icons.append(icon_obj)

        now = utc_now()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
            if not row:
                return None
            # If user has not set a description yet and serverInfo provides one, adopt it automatically
            current_desc = str(row["description"] or "").strip()
            effective_desc = current_desc or server_description
            conn.execute(
                """
                UPDATE mcp_servers
                SET description = ?,
                    server_title = ?,
                    server_version = ?,
                    server_description = ?,
                    website_url = ?,
                    icons_json = ?,
                    instructions = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    effective_desc,
                    server_title,
                    server_version,
                    server_description,
                    website_url,
                    json.dumps(sanitized_icons),
                    instructions,
                    now,
                    server_id,
                ),
            )
            updated = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
        return self._hydrate_mcp_server(updated) if updated else None

    def set_mcp_server_enabled(self, server_id: str, enabled: bool, actor: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE mcp_servers SET enabled = ?, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, now, server_id),
            )
            row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            return None
        self.log_audit(actor, "mcp_server.toggle", row["name"], {"id": server_id, "enabled": enabled})
        return self._hydrate_mcp_server(row)

    def delete_mcp_server(self, server_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "mcp_server.delete", server_id, {})
        return deleted

    # ------------------------------------------------------------------
    # Users, Roles, Groups, Permissions (RBAC)
    # ------------------------------------------------------------------
    def _expand_effective_group_ids(
        self,
        conn: sqlite3.Connection,
        direct_group_ids: list[str],
    ) -> list[str]:
        """Return all effective group IDs (direct + recursively inherited parent groups), cycle-safe."""
        seen: set[str] = set()
        queue: list[str] = []
        for gid in direct_group_ids:
            if gid and gid not in seen:
                seen.add(gid)
                queue.append(gid)
        while queue:
            cur_gid = queue.pop(0)
            parents = conn.execute(
                "SELECT parent_group_id FROM group_hierarchy WHERE child_group_id = ?",
                (cur_gid,),
            ).fetchall()
            for p in parents:
                pid = p["parent_group_id"]
                if pid and pid not in seen:
                    seen.add(pid)
                    queue.append(pid)
        return list(seen)

    def _hydrate_user(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        uid = row["id"]
        roles = [
            dict(r)
            for r in conn.execute(
                "SELECT r.id, r.name FROM roles r JOIN user_roles ur ON r.id = ur.role_id WHERE ur.user_id = ?",
                (uid,),
            ).fetchall()
        ]
        direct_rows = conn.execute(
            "SELECT g.id, g.name FROM groups g JOIN user_groups ug ON g.id = ug.group_id WHERE ug.user_id = ? ORDER BY g.name",
            (uid,),
        ).fetchall()
        direct_ids = [g["id"] for g in direct_rows]
        direct_id_set = set(direct_ids)
        effective_ids = self._expand_effective_group_ids(conn, direct_ids)

        if effective_ids:
            placeholders = ",".join("?" for _ in effective_ids)
            eff_rows = conn.execute(
                f"SELECT id, name FROM groups WHERE id IN ({placeholders}) ORDER BY name",
                effective_ids,
            ).fetchall()
            groups = [
                {"id": g["id"], "name": g["name"], "inherited": g["id"] not in direct_id_set}
                for g in eff_rows
            ]
            perm_rows = conn.execute(
                f"""
                SELECT DISTINCT p.code
                FROM permissions p
                JOIN role_permissions rp ON p.id = rp.permission_id
                WHERE rp.role_id IN (
                    SELECT role_id FROM user_roles WHERE user_id = ?
                    UNION
                    SELECT gr.role_id FROM group_roles gr
                    WHERE gr.group_id IN ({placeholders})
                )
                ORDER BY p.code
                """,
                [uid, *effective_ids],
            ).fetchall()
            perms = [p["code"] for p in perm_rows]
        else:
            groups = []
            perms = [
                p["code"]
                for p in conn.execute(
                    """
                    SELECT DISTINCT p.code
                    FROM permissions p
                    JOIN role_permissions rp ON p.id = rp.permission_id
                    WHERE rp.role_id IN (SELECT role_id FROM user_roles WHERE user_id = ?)
                    ORDER BY p.code
                    """,
                    (uid,),
                ).fetchall()
            ]
        return {
            "id": uid,
            "username": row["username"],
            "email": row["email"],
            "display_name": row["display_name"],
            "sso_provider": row["sso_provider"],
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
            "last_login_at": row["last_login_at"],
            "roles": roles,
            "groups": groups,
            "permissions": perms,
        }

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._hydrate_user(conn, row) if row else None

    def get_user_by_username_or_email(self, identifier: str) -> tuple[dict[str, Any], str] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE lower(username) = lower(?) OR lower(email) = lower(?)",
                (identifier, identifier),
            ).fetchone()
            if not row:
                return None
            return self._hydrate_user(conn, row), row["password_hash"]

    def get_first_admin_user(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE is_active = 1 ORDER BY created_at LIMIT 1").fetchone()
            return self._hydrate_user(conn, row) if row else None

    def touch_last_login(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utc_now(), user_id))

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY username").fetchall()
            return [self._hydrate_user(conn, r) for r in rows]

    def create_user(self, payload: dict[str, Any], actor: str) -> dict[str, Any]:
        uid = str(uuid.uuid4())
        now = utc_now()
        pw = payload.get("password") or ""
        pw_hash = hash_password(pw) if pw else ""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, username, email, display_name, password_hash, sso_provider, sso_subject, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    payload["username"].strip(),
                    payload["email"].strip(),
                    payload.get("display_name") or payload["username"].strip(),
                    pw_hash,
                    payload.get("sso_provider", ""),
                    payload.get("sso_subject", ""),
                    1 if payload.get("is_active", True) else 0,
                    now,
                ),
            )
            for rid in payload.get("role_ids", []):
                conn.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)", (uid, rid))
            for gid in payload.get("group_ids", []):
                conn.execute("INSERT OR IGNORE INTO user_groups (user_id, group_id) VALUES (?, ?)", (uid, gid))
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            user = self._hydrate_user(conn, row)
        self.log_audit(actor, "user.create", user["username"], {"id": uid})
        return user

    def update_user(self, user_id: str, payload: dict[str, Any], actor: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            pw_hash = row["password_hash"]
            if payload.get("password"):
                pw_hash = hash_password(payload["password"])
            conn.execute(
                """
                UPDATE users
                SET display_name = ?, email = ?, is_active = ?, password_hash = ?
                WHERE id = ?
                """,
                (
                    payload.get("display_name", row["display_name"]),
                    payload.get("email", row["email"]),
                    1 if payload.get("is_active", bool(row["is_active"])) else 0,
                    pw_hash,
                    user_id,
                ),
            )
            if "role_ids" in payload and payload["role_ids"] is not None:
                conn.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
                for rid in payload["role_ids"]:
                    conn.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)", (user_id, rid))
            if "group_ids" in payload and payload["group_ids"] is not None:
                conn.execute("DELETE FROM user_groups WHERE user_id = ?", (user_id,))
                for gid in payload["group_ids"]:
                    conn.execute("INSERT OR IGNORE INTO user_groups (user_id, group_id) VALUES (?, ?)", (user_id, gid))
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            user = self._hydrate_user(conn, updated)
        self.log_audit(actor, "user.update", user["username"], {"id": user_id})
        return user

    def update_self_profile(
        self,
        user_id: str,
        *,
        display_name: str,
        email: str,
        current_password: str | None = None,
        new_password: str | None = None,
    ) -> dict[str, Any]:
        """Allow an authenticated user to update only their own profile details (never roles/groups/security)."""
        clean_email = email.strip()
        clean_display = display_name.strip()
        if not clean_email or "@" not in clean_email:
            raise ValueError("A valid email address is required.")

        password_changed = False
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise ValueError("User account not found.")

            conflict = conn.execute(
                "SELECT id FROM users WHERE lower(email) = lower(?) AND id != ?",
                (clean_email, user_id),
            ).fetchone()
            if conflict:
                raise ValueError("That email address is already in use by another account.")

            pw_hash = row["password_hash"]
            if new_password:
                if row["sso_provider"]:
                    raise ValueError("Password changes are managed by your external SSO identity provider.")
                if not current_password or not verify_password(current_password, pw_hash):
                    raise ValueError("Current password is incorrect.")
                if len(new_password) < 8:
                    raise ValueError("New password must be at least 8 characters long.")
                pw_hash = hash_password(new_password)
                password_changed = True

            conn.execute(
                """
                UPDATE users
                SET display_name = ?, email = ?, password_hash = ?
                WHERE id = ?
                """,
                (clean_display, clean_email, pw_hash, user_id),
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            user = self._hydrate_user(conn, updated)
        self.log_audit(
            user["username"],
            "profile.update",
            user["username"],
            {"id": user_id, "password_changed": password_changed},
        )
        return user

    def delete_user(self, user_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "user.delete", user_id, {})
        return deleted

    def provision_sso_user(
        self,
        username: str,
        email: str,
        display_name: str,
        provider_name: str,
        subject: str,
        external_groups: list[str],
        default_role_id: str | None = None,
    ) -> dict[str, Any]:
        """Find or create a user from SSO claims and sync SSO-mapped groups."""
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE (sso_provider = ? AND sso_subject = ? AND sso_subject != '') "
                "OR lower(email) = lower(?) OR lower(username) = lower(?)",
                (provider_name, subject, email, username),
            ).fetchone()
            if row:
                uid = row["id"]
                conn.execute(
                    "UPDATE users SET display_name = ?, sso_provider = ?, sso_subject = ?, last_login_at = ? WHERE id = ?",
                    (display_name or row["display_name"], provider_name, subject, now, uid),
                )
            else:
                uid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO users (id, username, email, display_name, password_hash, sso_provider, sso_subject, is_active, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, '', ?, ?, 1, ?, ?)
                    """,
                    (uid, username, email, display_name or username, provider_name, subject, now, now),
                )
                if default_role_id:
                    conn.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)", (uid, default_role_id))
                else:
                    viewer = conn.execute("SELECT id FROM roles WHERE name = 'Viewer'").fetchone()
                    if viewer:
                        conn.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)", (uid, viewer["id"]))

            # Sync SSO group claims to local groups
            if external_groups:
                lower_claims = {g.strip().lower() for g in external_groups if g.strip()}
                all_groups = conn.execute("SELECT id, sso_group_claim FROM groups WHERE sso_group_claim != ''").fetchall()
                for g in all_groups:
                    if g["sso_group_claim"].strip().lower() in lower_claims:
                        conn.execute("INSERT OR IGNORE INTO user_groups (user_id, group_id) VALUES (?, ?)", (uid, g["id"]))

            hydrated = self._hydrate_user(conn, conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
        self.log_audit(username, "auth.sso_login", provider_name, {"groups": external_groups})
        return hydrated

    def list_permissions(self) -> list[dict[str, Any]]:
        builtin_codes = {code for code, _, _ in DEFAULT_PERMISSIONS}
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM permissions ORDER BY category, code").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["display_name"] = (d.get("display_name") or "").strip() or _default_permission_display_name(d["code"])
                d["is_system"] = d["code"] in builtin_codes
                d["roles"] = [
                    dict(role_row)
                    for role_row in conn.execute(
                        "SELECT r.id, r.code, r.name FROM roles r JOIN role_permissions rp ON r.id = rp.role_id WHERE rp.permission_id = ? ORDER BY r.name",
                        (d["id"],),
                    ).fetchall()
                ]
                out.append(d)
            return out

    def upsert_permission(
        self,
        payload: dict[str, Any],
        actor: str,
        permission_id: str | None = None,
    ) -> dict[str, Any]:
        pid = permission_id or str(uuid.uuid4())
        code = str(payload.get("code") or "").strip()
        if not code:
            raise ValueError("Permission dot name (code) is required.")
        display_name = str(payload.get("display_name") or "").strip() or _default_permission_display_name(code)
        category = str(payload.get("category") or "custom").strip() or "custom"
        description = str(payload.get("description") or "").strip()

        with self.connect() as conn:
            conflict = conn.execute(
                "SELECT id FROM permissions WHERE lower(code) = lower(?) AND id != ?",
                (code, pid),
            ).fetchone()
            if conflict:
                raise ValueError(f"Permission code '{code}' already exists.")

            if permission_id:
                existing = conn.execute("SELECT id FROM permissions WHERE id = ?", (pid,)).fetchone()
                if not existing:
                    raise ValueError("Permission not found.")
                conn.execute(
                    "UPDATE permissions SET code = ?, display_name = ?, category = ?, description = ? WHERE id = ?",
                    (code, display_name, category, description, pid),
                )
            else:
                conn.execute(
                    "INSERT INTO permissions (id, code, display_name, category, description) VALUES (?, ?, ?, ?, ?)",
                    (pid, code, display_name, category, description),
                )

            if "role_ids" in payload and payload["role_ids"] is not None:
                conn.execute("DELETE FROM role_permissions WHERE permission_id = ?", (pid,))
                for rid in payload["role_ids"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?, ?)",
                        (rid, pid),
                    )
        self.log_audit(actor, "permission.upsert", code, {"id": pid})
        return next(p for p in self.list_permissions() if p["id"] == pid)

    def delete_permission(self, permission_id: str, actor: str) -> bool:
        builtin_codes = {code for code, _, _ in DEFAULT_PERMISSIONS}
        with self.connect() as conn:
            row = conn.execute("SELECT code FROM permissions WHERE id = ?", (permission_id,)).fetchone()
            if not row or row["code"] in builtin_codes:
                return False
            cur = conn.execute("DELETE FROM permissions WHERE id = ?", (permission_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "permission.delete", row["code"], {"id": permission_id})
        return deleted

    def list_roles(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            roles = conn.execute("SELECT * FROM roles ORDER BY is_system DESC, name").fetchall()
            out = []
            for r in roles:
                perms = [
                    p["code"]
                    for p in conn.execute(
                        "SELECT p.code FROM permissions p JOIN role_permissions rp ON p.id = rp.permission_id WHERE rp.role_id = ? ORDER BY p.code",
                        (r["id"],),
                    ).fetchall()
                ]
                users = [
                    dict(u)
                    for u in conn.execute(
                        "SELECT u.id, u.username, u.display_name FROM users u JOIN user_roles ur ON u.id = ur.user_id WHERE ur.role_id = ? ORDER BY u.username",
                        (r["id"],),
                    ).fetchall()
                ]
                groups = [
                    dict(g)
                    for g in conn.execute(
                        "SELECT g.id, g.name FROM groups g JOIN group_roles gr ON g.id = gr.group_id WHERE gr.role_id = ? ORDER BY g.name",
                        (r["id"],),
                    ).fetchall()
                ]
                d = dict(r)
                d["code"] = (d.get("code") or "").strip() or _slugify_role_code(d["name"])
                d["is_system"] = bool(d["is_system"])
                d["permissions"] = perms
                d["users"] = users
                d["groups"] = groups
                out.append(d)
            return out

    def upsert_role(self, payload: dict[str, Any], actor: str, role_id: str | None = None) -> dict[str, Any]:
        rid = role_id or str(uuid.uuid4())
        now = utc_now()
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("Role friendly name is required.")
        code = str(payload.get("code") or "").strip() or _slugify_role_code(name)
        description = str(payload.get("description") or "").strip()

        with self.connect() as conn:
            if role_id:
                conn.execute(
                    "UPDATE roles SET code = ?, name = ?, description = ? WHERE id = ?",
                    (code, name, description, rid),
                )
            else:
                conn.execute(
                    "INSERT INTO roles (id, code, name, description, is_system, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                    (rid, code, name, description, now),
                )
            if "permissions" in payload and payload["permissions"] is not None:
                conn.execute("DELETE FROM role_permissions WHERE role_id = ?", (rid,))
                for pcode in payload["permissions"]:
                    p = conn.execute("SELECT id FROM permissions WHERE code = ?", (pcode,)).fetchone()
                    if p:
                        conn.execute(
                            "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?, ?)",
                            (rid, p["id"]),
                        )
            if "user_ids" in payload and payload["user_ids"] is not None:
                conn.execute("DELETE FROM user_roles WHERE role_id = ?", (rid,))
                for uid in payload["user_ids"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)",
                        (uid, rid),
                    )
            if "group_ids" in payload and payload["group_ids"] is not None:
                conn.execute("DELETE FROM group_roles WHERE role_id = ?", (rid,))
                for gid in payload["group_ids"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO group_roles (group_id, role_id) VALUES (?, ?)",
                        (gid, rid),
                    )
        self.log_audit(actor, "role.upsert", name, {"id": rid, "code": code})
        return next(r for r in self.list_roles() if r["id"] == rid)

    def delete_role(self, role_id: str, actor: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT is_system FROM roles WHERE id = ?", (role_id,)).fetchone()
            if not row or row["is_system"]:
                return False
            cur = conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "role.delete", role_id, {})
        return deleted

    def list_groups(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            groups = conn.execute("SELECT * FROM groups ORDER BY name").fetchall()
            out = []
            for g in groups:
                roles = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT r.id, r.name FROM roles r JOIN group_roles gr ON r.id = gr.role_id WHERE gr.group_id = ?",
                        (g["id"],),
                    ).fetchall()
                ]
                parent_groups = [
                    dict(p)
                    for p in conn.execute(
                        "SELECT pg.id, pg.name FROM groups pg JOIN group_hierarchy gh ON pg.id = gh.parent_group_id WHERE gh.child_group_id = ? ORDER BY pg.name",
                        (g["id"],),
                    ).fetchall()
                ]
                child_groups = [
                    dict(c)
                    for c in conn.execute(
                        "SELECT cg.id, cg.name FROM groups cg JOIN group_hierarchy gh ON cg.id = gh.child_group_id WHERE gh.parent_group_id = ? ORDER BY cg.name",
                        (g["id"],),
                    ).fetchall()
                ]
                member_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM user_groups WHERE group_id = ?", (g["id"],)
                ).fetchone()["c"]
                d = dict(g)
                d["roles"] = roles
                d["parent_groups"] = parent_groups
                d["child_groups"] = child_groups
                d["member_count"] = member_count
                out.append(d)
            return out

    def upsert_group(self, payload: dict[str, Any], actor: str, group_id: str | None = None) -> dict[str, Any]:
        gid = group_id or str(uuid.uuid4())
        now = utc_now()
        parent_group_ids = [
            str(pid).strip() for pid in (payload.get("parent_group_ids") or []) if str(pid).strip()
        ]
        if gid in parent_group_ids:
            raise ValueError("A group cannot be nested inside itself.")

        with self.connect() as conn:
            for pid in parent_group_ids:
                ancestors = set(self._expand_effective_group_ids(conn, [pid]))
                if gid in ancestors:
                    raise ValueError("Circular group nesting is not allowed.")

            if group_id:
                conn.execute(
                    "UPDATE groups SET name = ?, description = ?, sso_group_claim = ? WHERE id = ?",
                    (
                        payload["name"].strip(),
                        payload.get("description", ""),
                        payload.get("sso_group_claim", "").strip(),
                        gid,
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO groups (id, name, description, sso_group_claim, created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        gid,
                        payload["name"].strip(),
                        payload.get("description", ""),
                        payload.get("sso_group_claim", "").strip(),
                        now,
                    ),
                )
            if "role_ids" in payload and payload["role_ids"] is not None:
                conn.execute("DELETE FROM group_roles WHERE group_id = ?", (gid,))
                for rid in payload["role_ids"]:
                    conn.execute("INSERT OR IGNORE INTO group_roles (group_id, role_id) VALUES (?, ?)", (gid, rid))
            if "parent_group_ids" in payload and payload["parent_group_ids"] is not None:
                conn.execute("DELETE FROM group_hierarchy WHERE child_group_id = ?", (gid,))
                for pid in parent_group_ids:
                    conn.execute(
                        "INSERT OR IGNORE INTO group_hierarchy (parent_group_id, child_group_id) VALUES (?, ?)",
                        (pid, gid),
                    )
        self.log_audit(actor, "group.upsert", payload["name"], {"id": gid})
        return next(g for g in self.list_groups() if g["id"] == gid)

    def delete_group(self, group_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "group.delete", group_id, {})
        return deleted

    # ------------------------------------------------------------------
    # SSO Providers
    # ------------------------------------------------------------------
    def list_sso_providers(self, mask_secrets: bool = True) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM sso_providers ORDER BY name").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d["enabled"])
                d["auto_provision"] = bool(d["auto_provision"])
                if mask_secrets and d["client_secret"]:
                    d["client_secret"] = "••••••••"
                out.append(d)
            return out

    def get_sso_provider(self, provider_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sso_providers WHERE id = ?", (provider_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["enabled"] = bool(d["enabled"])
            d["auto_provision"] = bool(d["auto_provision"])
            return d

    def upsert_sso_provider(self, payload: dict[str, Any], actor: str, provider_id: str | None = None) -> dict[str, Any]:
        pid = provider_id or str(uuid.uuid4())
        now = utc_now()
        with self.connect() as conn:
            existing_secret = ""
            if provider_id:
                row = conn.execute("SELECT client_secret FROM sso_providers WHERE id = ?", (pid,)).fetchone()
                existing_secret = row["client_secret"] if row else ""
            incoming_secret = payload.get("client_secret", "")
            secret_to_save = existing_secret if incoming_secret in {"", "••••••••"} else incoming_secret
            if provider_id:
                conn.execute(
                    """
                    UPDATE sso_providers
                    SET name = ?, provider_type = ?, issuer_url = ?, client_id = ?, client_secret = ?,
                        scopes = ?, group_claim = ?, auto_provision = ?, default_role_id = ?, enabled = ?
                    WHERE id = ?
                    """,
                    (
                        payload["name"].strip(),
                        payload.get("provider_type", "oidc"),
                        payload.get("issuer_url", "").strip(),
                        payload.get("client_id", "").strip(),
                        secret_to_save,
                        payload.get("scopes", "openid profile email groups"),
                        payload.get("group_claim", "groups"),
                        1 if payload.get("auto_provision", True) else 0,
                        payload.get("default_role_id") or None,
                        1 if payload.get("enabled", False) else 0,
                        pid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO sso_providers
                    (id, name, provider_type, issuer_url, client_id, client_secret, scopes, group_claim, auto_provision, default_role_id, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        payload["name"].strip(),
                        payload.get("provider_type", "oidc"),
                        payload.get("issuer_url", "").strip(),
                        payload.get("client_id", "").strip(),
                        secret_to_save,
                        payload.get("scopes", "openid profile email groups"),
                        payload.get("group_claim", "groups"),
                        1 if payload.get("auto_provision", True) else 0,
                        payload.get("default_role_id") or None,
                        1 if payload.get("enabled", False) else 0,
                        now,
                    ),
                )
        self.log_audit(actor, "sso_provider.upsert", payload["name"], {"id": pid})
        return next(p for p in self.list_sso_providers() if p["id"] == pid)

    def delete_sso_provider(self, provider_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM sso_providers WHERE id = ?", (provider_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "sso_provider.delete", provider_id, {})
        return deleted

    # ------------------------------------------------------------------
    # Memory Vault
    # ------------------------------------------------------------------
    def list_memories(
        self,
        user_id: str | None = None,
        group_ids: list[str] | None = None,
        scope: str | None = None,
        query: str | None = None,
        limit: int = 100,
        include_all: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        with self.connect() as conn:
            effective_group_ids = (
                self._expand_effective_group_ids(conn, group_ids) if group_ids else []
            )
            if not include_all:
                access_parts = ["m.scope = 'global'"]
                if user_id:
                    access_parts.append("(m.scope = 'user' AND m.owner_user_id = ?)")
                    params.append(user_id)
                if effective_group_ids:
                    placeholders = ",".join("?" for _ in effective_group_ids)
                    access_parts.append(f"(m.scope = 'group' AND m.owner_group_id IN ({placeholders}))")
                    params.extend(effective_group_ids)
                clauses.append(f"({' OR '.join(access_parts)})")

            if scope:
                clauses.append("m.scope = ?")
                params.append(scope)

            if query and query.strip():
                like = f"%{query.strip()}%"
                clauses.append("(m.key LIKE ? OR m.content LIKE ? OR m.category LIKE ? OR m.tags_json LIKE ?)")
                params.extend([like, like, like, like])

            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = (
                f"SELECT m.*, g.name AS owner_group_name "
                f"FROM memories m LEFT JOIN groups g ON m.owner_group_id = g.id "
                f"{where} ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?"
            )
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d.pop("tags_json") or "[]")
                out.append(d)
            return out

    def upsert_memory(self, payload: dict[str, Any], actor: str, memory_id: str | None = None) -> dict[str, Any]:
        now = utc_now()
        mid = memory_id or str(uuid.uuid4())
        tags_json = json.dumps(payload.get("tags") or [])
        with self.connect() as conn:
            if memory_id:
                conn.execute(
                    """
                    UPDATE memories
                    SET scope = ?, owner_user_id = ?, owner_group_id = ?, category = ?,
                        key = ?, content = ?, tags_json = ?, importance = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        payload.get("scope", "global"),
                        payload.get("owner_user_id"),
                        payload.get("owner_group_id"),
                        payload.get("category", "general"),
                        payload["key"].strip(),
                        payload["content"].strip(),
                        tags_json,
                        int(payload.get("importance", 3)),
                        now,
                        mid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO memories
                    (id, scope, owner_user_id, owner_group_id, category, key, content, tags_json, importance, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        payload.get("scope", "global"),
                        payload.get("owner_user_id"),
                        payload.get("owner_group_id"),
                        payload.get("category", "general"),
                        payload["key"].strip(),
                        payload["content"].strip(),
                        tags_json,
                        int(payload.get("importance", 3)),
                        now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
        self.log_audit(actor, "memory.upsert", payload["key"], {"id": mid, "scope": payload.get("scope", "global")})
        d = dict(row)
        d["tags"] = json.loads(d.pop("tags_json") or "[]")
        return d

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["tags"] = json.loads(d.pop("tags_json") or "[]")
            return d

    def delete_memory(self, memory_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "memory.delete", memory_id, {})
        return deleted

    # ------------------------------------------------------------------
    # LLM Providers & Models (Multi-Provider, Scoped Global / Group / User)
    # ------------------------------------------------------------------
    def _fernet(self, secret: str | None = None) -> Any | None:
        if Fernet is None:
            return None
        resolved_secret = secret if secret is not None else self.get_setting("session_secret", "")
        resolved_secret = resolved_secret or "botler-fallback-key"
        key = base64.urlsafe_b64encode(hashlib.sha256(resolved_secret.encode("utf-8")).digest())
        return Fernet(key)

    def _encrypt_secret(self, plaintext: str, *, secret: str | None = None) -> str:
        raw = plaintext.strip()
        if not raw:
            return ""
        f = self._fernet(secret=secret)
        if f is None:
            return f"plain:{raw}"
        return f"fernet:{f.encrypt(raw.encode('utf-8')).decode('ascii')}"

    def _decrypt_secret(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        if ciphertext.startswith("plain:"):
            return ciphertext[6:]
        if ciphertext.startswith("fernet:"):
            f = self._fernet()
            if f is None:
                return ""
            try:
                return f.decrypt(ciphertext[7:].encode("ascii")).decode("utf-8")
            except InvalidToken:
                logger.warning("Failed to decrypt stored LLM API key (session_secret may have changed).")
                return ""
        return ciphertext

    @staticmethod
    def _mask_api_key(plaintext: str) -> str:
        raw = plaintext.strip()
        if not raw:
            return ""
        if len(raw) <= 8:
            return "••••"
        return f"{raw[:4]}••••{raw[-4:]}"

    def _hydrate_provider(
        self,
        row: sqlite3.Row,
        models: list[dict[str, Any]] | None = None,
        *,
        include_secret: bool = False,
    ) -> dict[str, Any]:
        d = dict(row)
        enc = d.pop("api_key_enc", "") or ""
        d["enabled"] = bool(d.get("enabled", 1))
        d["is_default"] = bool(d.get("is_default", 0))
        d["extra"] = json.loads(d.pop("extra_json", "{}") or "{}")
        d["has_api_key"] = bool(enc)
        if include_secret:
            d["api_key"] = self._decrypt_secret(enc)
        if models is not None:
            d["models"] = models
        return d

    def _hydrate_model(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["enabled"] = bool(d.get("enabled", 1))
        return d

    def _provider_visible_to(
        self,
        provider: dict[str, Any],
        user_id: str | None,
        group_ids: list[str] | None,
        include_all: bool = False,
    ) -> bool:
        if include_all:
            return True
        scope = provider.get("scope", "user")
        if scope == "global":
            return True
        if scope == "user" and user_id and provider.get("owner_user_id") == user_id:
            return True
        if scope == "group" and group_ids and provider.get("owner_group_id") in group_ids:
            return True
        return False

    def _model_visible_to(
        self,
        model: dict[str, Any],
        provider: dict[str, Any],
        user_id: str | None,
        group_ids: list[str] | None,
        include_all: bool = False,
    ) -> bool:
        if include_all:
            return True
        m_scope = model.get("scope", "inherit")
        if m_scope == "inherit":
            return self._provider_visible_to(provider, user_id, group_ids, include_all=False)
        if m_scope == "global":
            return True
        if m_scope == "user" and user_id and model.get("owner_user_id") == user_id:
            return True
        if m_scope == "group" and group_ids and model.get("owner_group_id") in group_ids:
            return True
        return False

    def list_llm_providers(
        self,
        user_id: str | None = None,
        group_ids: list[str] | None = None,
        *,
        include_all: bool = False,
        only_enabled: bool = False,
        include_secret: bool = False,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            p_rows = conn.execute(
                "SELECT * FROM llm_providers ORDER BY is_default DESC, scope ASC, name ASC"
            ).fetchall()
            m_rows = conn.execute(
                "SELECT * FROM llm_models ORDER BY display_name ASC, model_id ASC"
            ).fetchall()

        models_by_provider: dict[str, list[dict[str, Any]]] = {}
        for mr in m_rows:
            md = self._hydrate_model(mr)
            models_by_provider.setdefault(md["provider_id"], []).append(md)

        out: list[dict[str, Any]] = []
        for pr in p_rows:
            pd = self._hydrate_provider(pr, include_secret=include_secret)
            if only_enabled and not pd["enabled"]:
                continue
            raw_models = models_by_provider.get(pd["id"], [])
            visible_models = [
                m
                for m in raw_models
                if (not only_enabled or m["enabled"])
                and self._model_visible_to(m, pd, user_id, group_ids, include_all=include_all)
            ]
            provider_visible = self._provider_visible_to(pd, user_id, group_ids, include_all=include_all)
            # Surface provider if user can see the provider OR has access to any explicitly shared model on it
            if provider_visible or visible_models:
                pd["models"] = visible_models
                pd["can_edit"] = include_all or (pd["scope"] == "user" and pd.get("owner_user_id") == user_id)
                out.append(pd)
        return out

    def get_llm_provider(
        self,
        provider_id: str,
        *,
        include_secret: bool = False,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM llm_providers WHERE id = ?", (provider_id,)).fetchone()
            if not row:
                return None
            m_rows = conn.execute(
                "SELECT * FROM llm_models WHERE provider_id = ? ORDER BY display_name ASC, model_id ASC",
                (provider_id,),
            ).fetchall()
        models = [self._hydrate_model(r) for r in m_rows]
        return self._hydrate_provider(row, models=models, include_secret=include_secret)

    def get_default_llm_provider(self, *, include_secret: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM llm_providers
                WHERE enabled = 1 AND scope = 'global'
                ORDER BY is_default DESC, created_at ASC
                LIMIT 1
                """
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT * FROM llm_providers WHERE enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
                ).fetchone()
            if not row:
                return None
            m_rows = conn.execute(
                "SELECT * FROM llm_models WHERE provider_id = ? ORDER BY display_name ASC, model_id ASC",
                (row["id"],),
            ).fetchall()
        models = [self._hydrate_model(r) for r in m_rows]
        return self._hydrate_provider(row, models=models, include_secret=include_secret)

    def upsert_llm_provider(
        self,
        payload: dict[str, Any],
        actor: str,
        provider_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        pid = provider_id or str(uuid.uuid4())
        ptype = str(payload.get("provider_type", "openai_compatible")).strip().lower()
        if ptype not in VALID_LLM_PROVIDER_TYPES:
            raise ValueError(f"Unsupported provider_type '{ptype}'.")
        scope = str(payload.get("scope", "user")).strip().lower()
        if scope not in VALID_PROVIDER_SCOPES:
            raise ValueError(f"Invalid scope '{scope}'.")

        owner_user_id = payload.get("owner_user_id") if scope == "user" else None
        owner_group_id = payload.get("owner_group_id") if scope == "group" else None
        is_default = 1 if (payload.get("is_default") and scope == "global") else 0
        extra_json = json.dumps(payload.get("extra") or {})
        raw_api_key = payload.get("api_key")

        with self.connect() as conn:
            if is_default:
                conn.execute("UPDATE llm_providers SET is_default = 0 WHERE scope = 'global'")

            if provider_id:
                existing = conn.execute(
                    "SELECT api_key_enc, api_key_preview FROM llm_providers WHERE id = ?",
                    (provider_id,),
                ).fetchone()
                if not existing:
                    raise ValueError(f"LLM provider '{provider_id}' not found.")
                if raw_api_key is not None and str(raw_api_key).strip():
                    api_key_enc = self._encrypt_secret(str(raw_api_key))
                    api_key_preview = self._mask_api_key(str(raw_api_key))
                elif payload.get("clear_api_key"):
                    api_key_enc = ""
                    api_key_preview = ""
                else:
                    api_key_enc = existing["api_key_enc"]
                    api_key_preview = existing["api_key_preview"]

                conn.execute(
                    """
                    UPDATE llm_providers
                    SET name = ?, provider_type = ?, scope = ?, owner_user_id = ?, owner_group_id = ?,
                        base_url = ?, api_key_enc = ?, api_key_preview = ?, default_model = ?,
                        enabled = ?, is_default = ?, extra_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        payload["name"].strip(),
                        ptype,
                        scope,
                        owner_user_id,
                        owner_group_id,
                        str(payload.get("base_url") or "").strip(),
                        api_key_enc,
                        api_key_preview,
                        str(payload.get("default_model") or "").strip(),
                        1 if payload.get("enabled", True) else 0,
                        is_default,
                        extra_json,
                        now,
                        pid,
                    ),
                )
            else:
                api_key_str = str(raw_api_key or "").strip()
                api_key_enc = self._encrypt_secret(api_key_str) if api_key_str else ""
                api_key_preview = self._mask_api_key(api_key_str) if api_key_str else ""
                conn.execute(
                    """
                    INSERT INTO llm_providers
                    (id, name, provider_type, scope, owner_user_id, owner_group_id, base_url,
                     api_key_enc, api_key_preview, default_model, enabled, is_default, extra_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        payload["name"].strip(),
                        ptype,
                        scope,
                        owner_user_id,
                        owner_group_id,
                        str(payload.get("base_url") or "").strip(),
                        api_key_enc,
                        api_key_preview,
                        str(payload.get("default_model") or "").strip(),
                        1 if payload.get("enabled", True) else 0,
                        is_default,
                        extra_json,
                        now,
                        now,
                    ),
                )

            default_model = str(payload.get("default_model") or "").strip()
            if default_model:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO llm_models
                    (id, provider_id, model_id, display_name, scope, owner_user_id, owner_group_id,
                     context_window, enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'inherit', NULL, NULL, 0, 1, ?, ?)
                    """,
                    (str(uuid.uuid4()), pid, default_model, default_model, now, now),
                )

        self.log_audit(
            actor,
            "llm_provider.upsert",
            payload["name"].strip(),
            {"id": pid, "provider_type": ptype, "scope": scope},
        )
        result = self.get_llm_provider(pid, include_secret=False)
        assert result is not None
        return result

    def delete_llm_provider(self, provider_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM llm_providers WHERE id = ?", (provider_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "llm_provider.delete", provider_id, {})
        return deleted

    def get_llm_model(self, model_row_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM llm_models WHERE id = ?", (model_row_id,)).fetchone()
            return self._hydrate_model(row) if row else None

    def upsert_llm_model(
        self,
        provider_id: str,
        payload: dict[str, Any],
        actor: str,
        model_row_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        mid_row = model_row_id or str(uuid.uuid4())
        model_id = str(payload["model_id"]).strip()
        display_name = str(payload.get("display_name") or "").strip() or model_id
        scope = str(payload.get("scope", "inherit")).strip().lower()
        if scope not in VALID_MODEL_SCOPES:
            raise ValueError(f"Invalid model scope '{scope}'.")
        owner_user_id = payload.get("owner_user_id") if scope == "user" else None
        owner_group_id = payload.get("owner_group_id") if scope == "group" else None
        ctx_window = max(0, int(payload.get("context_window") or 0))
        enabled = 1 if payload.get("enabled", True) else 0

        with self.connect() as conn:
            if model_row_id:
                conn.execute(
                    """
                    UPDATE llm_models
                    SET model_id = ?, display_name = ?, scope = ?, owner_user_id = ?, owner_group_id = ?,
                        context_window = ?, enabled = ?, updated_at = ?
                    WHERE id = ? AND provider_id = ?
                    """,
                    (
                        model_id,
                        display_name,
                        scope,
                        owner_user_id,
                        owner_group_id,
                        ctx_window,
                        enabled,
                        now,
                        mid_row,
                        provider_id,
                    ),
                )
            else:
                existing = conn.execute(
                    "SELECT id FROM llm_models WHERE provider_id = ? AND model_id = ?",
                    (provider_id, model_id),
                ).fetchone()
                if existing:
                    mid_row = existing["id"]
                    conn.execute(
                        """
                        UPDATE llm_models
                        SET display_name = ?, scope = ?, owner_user_id = ?, owner_group_id = ?,
                            context_window = ?, enabled = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            display_name,
                            scope,
                            owner_user_id,
                            owner_group_id,
                            ctx_window,
                            enabled,
                            now,
                            mid_row,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO llm_models
                        (id, provider_id, model_id, display_name, scope, owner_user_id, owner_group_id,
                         context_window, enabled, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mid_row,
                            provider_id,
                            model_id,
                            display_name,
                            scope,
                            owner_user_id,
                            owner_group_id,
                            ctx_window,
                            enabled,
                            now,
                            now,
                        ),
                    )
            row = conn.execute("SELECT * FROM llm_models WHERE id = ?", (mid_row,)).fetchone()
        self.log_audit(
            actor,
            "llm_model.upsert",
            model_id,
            {"id": mid_row, "provider_id": provider_id, "scope": scope},
        )
        assert row is not None
        return self._hydrate_model(row)

    def delete_llm_model(self, model_row_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM llm_models WHERE id = ?", (model_row_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "llm_model.delete", model_row_id, {})
        return deleted

    def list_accessible_models(
        self,
        user_id: str | None = None,
        group_ids: list[str] | None = None,
        *,
        include_all: bool = False,
    ) -> list[dict[str, Any]]:
        """Return flattened list of enabled models accessible to the user, grouped-ready with provider info."""
        providers = self.list_llm_providers(
            user_id=user_id,
            group_ids=group_ids,
            include_all=include_all,
            only_enabled=True,
            include_secret=False,
        )
        catalog: list[dict[str, Any]] = []
        for p in providers:
            models = p.get("models") or []
            if not models and p.get("default_model"):
                catalog.append(
                    {
                        "id": f"default:{p['id']}",
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "provider_type": p["provider_type"],
                        "provider_scope": p["scope"],
                        "model_id": p["default_model"],
                        "display_name": p["default_model"],
                        "scope": "inherit",
                        "context_window": 0,
                        "is_default_provider": p["is_default"],
                    }
                )
            for m in models:
                catalog.append(
                    {
                        "id": m["id"],
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "provider_type": p["provider_type"],
                        "provider_scope": p["scope"],
                        "model_id": m["model_id"],
                        "display_name": m["display_name"] or m["model_id"],
                        "scope": m["scope"],
                        "context_window": m.get("context_window", 0),
                        "is_default_provider": p["is_default"],
                    }
                )
        return catalog

    # ------------------------------------------------------------------
    # Chat Sessions & History
    # ------------------------------------------------------------------
    def list_sessions(self, user_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if user_id:
                rows = conn.execute(
                    "SELECT * FROM chat_sessions WHERE user_id = ? OR user_id IS NULL ORDER BY updated_at DESC LIMIT 50",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM chat_sessions ORDER BY updated_at DESC LIMIT 50").fetchall()
            return [dict(r) for r in rows]

    def ensure_session(
        self,
        session_id: str,
        user_id: str | None,
        title: str,
        model_id: str,
        provider_id: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                conn.execute(
                    """
                    INSERT INTO chat_sessions (id, user_id, title, provider_id, model_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, user_id, title[:80], provider_id, model_id, now, now),
                )
                row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            else:
                conn.execute(
                    "UPDATE chat_sessions SET provider_id = ?, model_id = ?, updated_at = ? WHERE id = ?",
                    (provider_id or row["provider_id"], model_id or row["model_id"], now, session_id),
                )
            return dict(row)

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        stats: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now()
        stats_json = json.dumps(stats or {})
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, role, content, stats_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), session_id, role, content, stats_json, now),
            )
            conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, session_id))

    def get_session_messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC LIMIT ?",
                (session_id, limit),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                raw_stats = d.pop("stats_json", "{}") or "{}"
                try:
                    d["stats"] = json.loads(raw_stats)
                except json.JSONDecodeError:
                    d["stats"] = {}
                result.append(d)
            return result

    def delete_session(self, session_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Skills & Plugins (Scoped Global / Group / User)
    # ------------------------------------------------------------------
    @staticmethod
    def _skill_visible_to(
        skill: dict[str, Any],
        user_id: str | None,
        group_ids: list[str] | None,
        include_all: bool = False,
    ) -> bool:
        if include_all:
            return True
        scope = str(skill.get("scope") or "user").strip().lower()
        if scope == "global":
            return True
        if scope == "user" and user_id and skill.get("owner_user_id") == user_id:
            return True
        if scope == "group" and group_ids and skill.get("owner_group_id") in group_ids:
            return True
        return False

    @staticmethod
    def _hydrate_skill(
        row: Any,
        *,
        group_names: dict[str, str] | None = None,
        user_names: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        d = dict(row)
        d["enabled"] = bool(d.get("enabled", 1))
        d["auto_apply"] = bool(d.get("auto_apply", 0))
        d["allowed_mcp_servers"] = json.loads(d.pop("allowed_mcp_servers_json", "[]") or "[]")
        d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
        d["owner_user_id"] = d.get("owner_user_id") or None
        d["owner_group_id"] = d.get("owner_group_id") or None
        if group_names is not None:
            d["owner_group_name"] = group_names.get(d["owner_group_id"] or "", "")
        if user_names is not None:
            d["owner_username"] = user_names.get(d["owner_user_id"] or "", "")
        return d

    def list_skills(
        self,
        user_id: str | None = None,
        group_ids: list[str] | None = None,
        *,
        include_all: bool = False,
        only_enabled: bool = False,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM skills ORDER BY auto_apply DESC, scope ASC, slug ASC").fetchall()
            g_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM groups").fetchall()}
            u_names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users").fetchall()}
        out: list[dict[str, Any]] = []
        for r in rows:
            sk = self._hydrate_skill(r, group_names=g_names, user_names=u_names)
            if only_enabled and not sk["enabled"]:
                continue
            if self._skill_visible_to(sk, user_id, group_ids, include_all=include_all):
                sk["can_edit"] = include_all or (
                    sk["scope"] == "user" and bool(user_id) and sk.get("owner_user_id") == user_id
                )
                out.append(sk)
        return out

    def get_skill(self, skill_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
            if not row:
                return None
            g_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM groups").fetchall()}
            u_names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users").fetchall()}
            return self._hydrate_skill(row, group_names=g_names, user_names=u_names)

    def upsert_skill(
        self,
        payload: dict[str, Any],
        actor: str,
        skill_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        sid = skill_id or str(uuid.uuid4())
        slug = str(payload.get("slug") or "").strip().lower()
        if not _SKILL_SLUG_RE.match(slug):
            raise ValueError(
                "Skill slug must be lowercase alphanumeric with hyphens/underscores (1-63 chars, e.g. 'homelab-health')."
            )
        name = str(payload.get("name") or slug).strip()
        description = str(payload.get("description") or "").strip()
        instructions = str(payload.get("instructions") or "").strip()
        if not instructions:
            raise ValueError("Skill instructions are required.")

        scope = str(payload.get("scope") or "user").strip().lower()
        if scope not in VALID_SKILL_SCOPES:
            raise ValueError(f"Invalid skill scope '{scope}'.")
        owner_user_id = payload.get("owner_user_id") if scope == "user" else None
        owner_group_id = payload.get("owner_group_id") if scope == "group" else None
        if scope == "group" and not owner_group_id:
            raise ValueError("Target group is required for group-scoped skills.")
        if scope == "user" and not owner_user_id:
            raise ValueError("Owner user is required for personal skills.")

        allowed_mcps = sorted(
            {str(s).strip() for s in (payload.get("allowed_mcp_servers") or []) if str(s).strip()}
        )
        tags = sorted({str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()})
        auto_apply = 1 if payload.get("auto_apply", False) else 0
        enabled = 1 if payload.get("enabled", True) else 0

        with self.connect() as conn:
            if skill_id:
                conn.execute(
                    """
                    UPDATE skills
                    SET slug = ?, name = ?, description = ?, instructions = ?,
                        allowed_mcp_servers_json = ?, tags_json = ?, scope = ?,
                        owner_user_id = ?, owner_group_id = ?, auto_apply = ?, enabled = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        slug,
                        name,
                        description,
                        instructions,
                        json.dumps(allowed_mcps),
                        json.dumps(tags),
                        scope,
                        owner_user_id,
                        owner_group_id,
                        auto_apply,
                        enabled,
                        now,
                        sid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO skills
                    (id, slug, name, description, instructions, allowed_mcp_servers_json, tags_json,
                     scope, owner_user_id, owner_group_id, auto_apply, enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        slug,
                        name,
                        description,
                        instructions,
                        json.dumps(allowed_mcps),
                        json.dumps(tags),
                        scope,
                        owner_user_id,
                        owner_group_id,
                        auto_apply,
                        enabled,
                        now,
                        now,
                    ),
                )
        self.log_audit(actor, "skill.upsert", slug, {"id": sid, "scope": scope, "auto_apply": bool(auto_apply)})
        result = self.get_skill(sid)
        assert result is not None
        return result

    def delete_skill(self, skill_id: str, actor: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
            deleted = cur.rowcount > 0
        if deleted:
            self.log_audit(actor, "skill.delete", skill_id, {})
        return deleted

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------
    def log_audit(self, actor: str, action: str, target: str, details: dict[str, Any]) -> None:
        with self.connect() as conn:
            enabled = conn.execute("SELECT value FROM settings WHERE key = 'audit_logging_enabled'").fetchone()
            if enabled and enabled["value"].lower() == "false":
                return
            conn.execute(
                "INSERT INTO audit_logs (id, actor, action, target, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), actor, action, target, json.dumps(details), utc_now()),
            )

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out
