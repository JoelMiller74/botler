"""Bootstrap environment configuration for Botler."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.parse import quote_plus

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class SeedMCPServer(BaseModel):
    """Initial MCP server definition loaded from mcp_servers.json."""

    name: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    description: str = ""
    enabled: bool = True
    request_timeout: float = 30.0
    headers: dict[str, str] = Field(default_factory=dict)
    auth_type: str = "none"
    auth_config: dict[str, object] = Field(default_factory=dict)
    scope: str = "global"


class BootstrapSettings(BaseSettings):
    """Environment-level bootstrap configuration (runtime settings live in SQLite)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    port: int = Field(default=8200, alias="PORT")
    data_dir: str = Field(default="/data", alias="BOTLER_DATA_DIR")
    database_url: str = Field(default="", alias="BOTLER_DATABASE_URL")
    pg_host: str = Field(default="", alias="BOTLER_PG_HOST")
    pg_port: int = Field(default=5432, alias="BOTLER_PG_PORT")
    pg_db: str = Field(default="botler", alias="BOTLER_PG_DB")
    pg_user: str = Field(default="botler", alias="BOTLER_PG_USER")
    pg_password: str = Field(default="", alias="BOTLER_PG_PASSWORD")
    redis_url: str = Field(default="", alias="BOTLER_REDIS_URL")

    ollama_host: str = Field(default="http://host.docker.internal:11434", alias="OLLAMA_HOST")
    ollama_model_id: str = Field(default="qwen3:8b", alias="OLLAMA_MODEL_ID")

    agent_name: str = Field(default="Botler", alias="AGENT_NAME")
    mcp_servers_config: str = Field(
        default="/app/mcp_servers.json", alias="MCP_SERVERS_CONFIG"
    )
    mcp_request_timeout: float = Field(default=30.0, alias="MCP_REQUEST_TIMEOUT")

    session_secret: str = Field(default="", alias="BOTLER_SESSION_SECRET")
    admin_username: str = Field(default="admin", alias="BOTLER_ADMIN_USERNAME")
    admin_email: str = Field(default="admin@example.com", alias="BOTLER_ADMIN_EMAIL")
    admin_password: str = Field(default="", alias="BOTLER_ADMIN_PASSWORD")
    auth_mode: str = Field(default="local", alias="BOTLER_AUTH_MODE")
    agent_api_key: str = Field(default="", alias="AGENT_API_KEY")

    @property
    def resolved_database_url(self) -> str:
        """Return explicit BOTLER_DATABASE_URL or safely build a PostgreSQL URL from BOTLER_PG_* vars."""
        explicit = self.database_url.strip()
        if explicit:
            return explicit
        host = self.pg_host.strip()
        if host and self.pg_password:
            user = quote_plus(self.pg_user.strip() or "botler")
            pw = quote_plus(self.pg_password)
            db = quote_plus(self.pg_db.strip() or "botler")
            return f"postgresql://{user}:{pw}@{host}:{int(self.pg_port)}/{db}"
        return ""

    @property
    def db_path(self) -> Path:
        data_path = Path(self.data_dir)
        data_path.mkdir(parents=True, exist_ok=True)
        return data_path / "botler.db"

    def load_seed_mcp_servers(self) -> list[SeedMCPServer]:
        """Load initial MCP servers from mcp_servers.json for first-boot seeding."""
        path = Path(self.mcp_servers_config)
        if not path.is_file():
            logger.warning("Seed MCP servers file not found at %s", path)
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("servers", []) if isinstance(raw, dict) else raw
        return [SeedMCPServer.model_validate(item) for item in entries]
