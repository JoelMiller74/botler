"""Microsoft Agent Framework runtime for Botler (Ollama + MCP tools + Memory tools)."""

from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import inspect
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import httpx
from agent_framework import Agent, AgentSession, MCPStreamableHTTPTool
from agent_framework.ollama import OllamaChatClient, OllamaChatOptions

from . import __version__
from .cache import BotlerCache
from .db import BotlerDB

logger = logging.getLogger(__name__)

# Async-safe per-request user context so shared memory tools enforce user/group/global isolation
_active_chat_user: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "botler_active_chat_user", default=None
)

MAX_TOOL_RESULT_CHARS = 16_000

# Approximate USD pricing per 1M tokens (input, output) for common cloud models.
# Local Ollama models report $0.00 (local). Unknown cloud models omit cost rather than guessing.
MODEL_PRICING_PER_1M: list[tuple[str, tuple[float, float]]] = [
    ("gemini-2.5-flash-lite", (0.10, 0.40)),
    ("gemini-flash-lite", (0.10, 0.40)),
    ("gemini-2.5-flash", (0.30, 2.50)),
    ("gemini-flash-latest", (0.30, 2.50)),
    ("gemini-2.5-pro", (1.25, 10.00)),
    ("gemini-2.0-flash-lite", (0.075, 0.30)),
    ("gemini-2.0-flash", (0.10, 0.40)),
    ("gpt-4.1-nano", (0.10, 0.40)),
    ("gpt-4.1-mini", (0.40, 1.60)),
    ("gpt-4.1", (2.00, 8.00)),
    ("gpt-4o-mini", (0.15, 0.60)),
    ("gpt-4o", (2.50, 10.00)),
    ("o4-mini", (1.10, 4.40)),
    ("o3-mini", (1.10, 4.40)),
    ("claude-3-5-haiku", (0.80, 4.00)),
    ("claude-haiku-4", (1.00, 5.00)),
    ("claude-sonnet-4", (3.00, 15.00)),
    ("claude-3-5-sonnet", (3.00, 15.00)),
    ("claude-opus-4", (15.00, 75.00)),
]


_GEMINI_HARD_EXCLUDE_TOKENS = ("embedding", "imagen", "veo", "-tts", "lyria", "aqa")
_GEMINI_SPECIALIZED_TOKENS = (
    "-image",
    "nano-banana",
    "gemini-live",
    "-live-",
    "transcribe",
    "gemini-omni",
    "deep-research",
    "antigravity",
    "robotics",
    "genie-",
    "computer-use",
    "customtools",
)
_GEMINI_VERSIONED_RE = re.compile(r"^gemini-(\d+)(?:\.(\d+))?-([a-z][a-z0-9-]*)$")
_GEMINI_DATED_RE = re.compile(r"-(?:\d{2}-\d{4}|\d{4})$")


def _classify_and_sort_gemini_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Classify discovered Gemini models into chat-relevant tiers and sort recommended first."""
    versioned_entries: dict[str, tuple[int, int, str]] = {}
    max_minor_by_group: dict[tuple[int, str], int] = {}
    max_major = 0

    for item in models:
        mid_lower = str(item.get("model_id", "")).strip().lower()
        if (
            any(tok in mid_lower for tok in _GEMINI_SPECIALIZED_TOKENS)
            or mid_lower.startswith("gemma-")
            or "-preview" in mid_lower
            or "-exp" in mid_lower
            or _GEMINI_DATED_RE.search(mid_lower)
            or mid_lower.endswith("-latest")
        ):
            continue
        match = _GEMINI_VERSIONED_RE.match(mid_lower)
        if match:
            major = int(match.group(1))
            minor = int(match.group(2) or 0)
            variant = match.group(3)
            versioned_entries[mid_lower] = (major, minor, variant)
            group_key = (major, variant)
            if minor > max_minor_by_group.get(group_key, -1):
                max_minor_by_group[group_key] = minor
            if major > max_major:
                max_major = major

    enriched: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    for item in models:
        mid = str(item.get("model_id", "")).strip()
        mid_lower = mid.lower()
        entry = dict(item)

        if any(tok in mid_lower for tok in _GEMINI_SPECIALIZED_TOKENS):
            category, recommended, sort_key = "specialized", False, (6, 0, 0, mid_lower)
        elif mid_lower.startswith("gemma-"):
            category, recommended, sort_key = "open-weight", False, (5, 0, 0, mid_lower)
        elif (
            "-preview" in mid_lower
            or "-exp" in mid_lower
            or _GEMINI_DATED_RE.search(mid_lower)
        ):
            category, recommended, sort_key = "preview", False, (4, 0, 0, mid_lower)
        elif mid_lower.startswith("gemini-") and mid_lower.endswith("-latest"):
            category, recommended, sort_key = "alias", True, (0, 0, 0, mid_lower)
        elif mid_lower in versioned_entries:
            major, minor, variant = versioned_entries[mid_lower]
            if (major, minor) < (2, 5) or minor < max_minor_by_group[(major, variant)]:
                category, recommended, sort_key = "older", False, (3, -major, -minor, variant)
            elif major == max_major and max_major >= 4:
                category, recommended, sort_key = "recommended", True, (1, -major, -minor, variant)
            else:
                category, recommended, sort_key = "stable", True, (2, -major, -minor, variant)
        elif mid_lower.startswith("gemini-"):
            category, recommended, sort_key = "recommended", True, (1, -999, 0, mid_lower)
        else:
            category, recommended, sort_key = "other", False, (5, 0, 0, mid_lower)

        entry["category"] = category
        entry["recommended"] = recommended
        enriched.append((sort_key, entry))

    enriched.sort(key=lambda pair: pair[0])
    return [entry for _, entry in enriched]


def _estimate_cost_usd(
    provider_type: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
) -> float | None:
    """Return estimated USD cost for a request, 0.0 for local Ollama, or None if pricing is unknown."""
    ptype = (provider_type or "").strip().lower()
    if ptype == "ollama":
        return 0.0
    if input_tokens <= 0 and output_tokens <= 0:
        return None
    mid = (model_id or "").strip().lower()
    for prefix, (in_rate, out_rate) in MODEL_PRICING_PER_1M:
        if prefix in mid:
            return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0, 6)
    return None


def _extract_chunk_telemetry(chunk: Any) -> tuple[int, int, int, int]:
    """Extract (input_tokens, output_tokens, total_tokens, tool_calls) from an AgentResponseUpdate."""
    in_tok = 0
    out_tok = 0
    tot_tok = 0
    tool_calls = 0
    contents = getattr(chunk, "contents", None) or []
    for c in contents:
        ctype = getattr(c, "type", None)
        if ctype == "usage":
            details = getattr(c, "usage_details", None) or {}
            if isinstance(details, dict):
                in_tok += int(details.get("input_token_count") or 0)
                out_tok += int(details.get("output_token_count") or 0)
                tot_tok += int(details.get("total_token_count") or 0)
            else:
                in_tok += int(getattr(details, "input_token_count", 0) or 0)
                out_tok += int(getattr(details, "output_token_count", 0) or 0)
                tot_tok += int(getattr(details, "total_token_count", 0) or 0)
        elif ctype == "function_call":
            tool_calls += 1
    return in_tok, out_tok, tot_tok, tool_calls


def _extract_chunk_activity(chunk: Any) -> list[dict[str, Any]]:
    """Extract live thinking and tool-call activity events from an AgentResponseUpdate."""
    events: list[dict[str, Any]] = []
    contents = getattr(chunk, "contents", None) or []
    for c in contents:
        ctype = getattr(c, "type", None)
        if ctype == "text_reasoning":
            text = getattr(c, "text", None)
            if text:
                events.append({"type": "thinking", "text": str(text)})
        elif ctype in ("function_call", "mcp_server_tool_call"):
            name = str(getattr(c, "name", "") or "tool").strip()
            events.append({"type": "tool_call", "name": name})
        elif ctype in ("function_result", "mcp_server_tool_result"):
            name = str(getattr(c, "name", "") or "").strip()
            events.append({"type": "tool_result", "name": name})
    return events


@dataclass
class MCPServerStatus:
    """Live connection state for a configured downstream MCP server."""

    id: str
    name: str
    url: str
    description: str
    enabled: bool
    request_timeout: float = 30.0
    auth_type: str = "none"
    auth_summary: str = "None"
    scope: str = "global"
    owner_user_id: str | None = None
    owner_group_id: str | None = None
    owner_group_name: str = ""
    owner_username: str = ""
    connected: bool = False
    error: str | None = None
    tool_count: int = 0
    total_tool_count: int = 0
    disabled_tools: list[str] = field(default_factory=list)
    server_title: str = ""
    server_version: str = ""
    server_description: str = ""
    website_url: str = ""
    icons: list[dict[str, Any]] = field(default_factory=list)
    instructions: str = ""


@dataclass
class ConnectedMCPServer:
    """Live MCPStreamableHTTPTool handle and discovered FunctionTool metadata."""

    status: MCPServerStatus
    tool: MCPStreamableHTTPTool
    functions: list[Any] = field(default_factory=list)
    all_functions: list[Any] = field(default_factory=list)
    disabled_tools: set[str] = field(default_factory=set)


@dataclass
class SessionEntry:
    """In-memory AgentSession and per-session concurrency lock."""

    session: AgentSession
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _normalize_server_key(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name.strip().lower()).strip("_")


def _extract_remote_tool_name(func: Any) -> str:
    extra = getattr(func, "additional_properties", None)
    if isinstance(extra, dict):
        remote = extra.get("mcp_remote_name")
        if isinstance(remote, str) and remote:
            return remote
    return str(getattr(func, "name", ""))


def _extract_tool_schema(func: Any) -> dict[str, Any]:
    params_fn = getattr(func, "parameters", None)
    if callable(params_fn):
        try:
            schema = params_fn()
            if isinstance(schema, dict):
                return schema
        except Exception:  # noqa: BLE001
            pass
    return {}


def _normalize_icon_item(item: Any) -> dict[str, Any] | None:
    """Convert an MCP Icon model or dict into a plain dict, ignoring malformed entries."""
    if item is None:
        return None
    if hasattr(item, "model_dump") and callable(item.model_dump):
        data = item.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(item, dict):
        data = item
    else:
        return None
    src = str(data.get("src") or "").strip()
    if not src:
        return None
    out: dict[str, Any] = {"src": src}
    mime = data.get("mimeType") or data.get("mime_type")
    if isinstance(mime, str) and mime.strip():
        out["mimeType"] = mime.strip()
    sizes = data.get("sizes")
    if isinstance(sizes, list):
        out["sizes"] = [str(s).strip() for s in sizes if str(s).strip()]
    theme = data.get("theme")
    if isinstance(theme, str) and theme.strip().lower() in {"light", "dark"}:
        out["theme"] = theme.strip().lower()
    return out


def _parse_initialize_result(result: Any) -> dict[str, Any]:
    """Extract standard MCP 2025-11-25 serverInfo + instructions from an InitializeResult object or dict."""
    if result is None:
        return {}
    if hasattr(result, "model_dump") and callable(result.model_dump):
        data = result.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(result, dict):
        data = result
    else:
        return {}

    server_info = data.get("serverInfo") or data.get("server_info") or {}
    if hasattr(server_info, "model_dump") and callable(server_info.model_dump):
        server_info = server_info.model_dump(by_alias=True, exclude_none=True)
    if not isinstance(server_info, dict):
        server_info = {}

    raw_icons = server_info.get("icons")
    icons: list[dict[str, Any]] = []
    if isinstance(raw_icons, list):
        for ic in raw_icons:
            norm = _normalize_icon_item(ic)
            if norm:
                icons.append(norm)

    title = str(server_info.get("title") or server_info.get("name") or "").strip()
    version = str(server_info.get("version") or "").strip()
    desc = str(server_info.get("description") or "").strip()
    website = str(server_info.get("websiteUrl") or server_info.get("website_url") or "").strip()
    instructions = str(data.get("instructions") or "").strip()

    if not any([title, version, desc, website, icons, instructions]):
        return {}
    return {
        "server_title": title,
        "server_version": version,
        "server_description": desc,
        "website_url": website,
        "icons": icons,
        "instructions": instructions,
    }


def _extract_mcp_metadata_from_tool(mcp_tool: Any) -> dict[str, Any]:
    """Try to read InitializeResult directly from an active MCPStreamableHTTPTool / ClientSession."""
    candidates: list[Any] = [
        getattr(mcp_tool, "_initialize_result", None),
        getattr(mcp_tool, "initialize_result", None),
    ]
    session = getattr(mcp_tool, "session", None) or getattr(mcp_tool, "_session", None)
    if session is not None:
        candidates.extend(
            [
                getattr(session, "_init_result", None),
                getattr(session, "initialize_result", None),
                getattr(session, "_initialize_result", None),
            ]
        )
    for cand in candidates:
        parsed = _parse_initialize_result(cand)
        if parsed:
            return parsed
    return {}


async def _probe_mcp_initialize_metadata(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Best-effort JSON-RPC initialize probe (handles JSON and SSE) to capture serverInfo + instructions."""
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if headers:
        req_headers.update({str(k): str(v) for k, v in headers.items()})
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "botler", "version": __version__},
        },
    }
    try:
        async with httpx.AsyncClient(timeout=min(max(timeout, 2.0), 8.0), follow_redirects=True) as client:
            resp = await client.post(url, json=payload, headers=req_headers)
            if resp.status_code >= 400:
                return {}
            ctype = (resp.headers.get("content-type") or "").lower()
            rpc_obj: dict[str, Any] | None = None
            if "text/event-stream" in ctype:
                for line in resp.text.splitlines():
                    line = line.strip()
                    if line.startswith("data:"):
                        chunk = line[5:].strip()
                        if not chunk:
                            continue
                        try:
                            candidate = json.loads(chunk)
                            if isinstance(candidate, dict) and "result" in candidate:
                                rpc_obj = candidate
                                break
                        except json.JSONDecodeError:
                            continue
            else:
                candidate = resp.json()
                if isinstance(candidate, dict):
                    rpc_obj = candidate
            if isinstance(rpc_obj, dict) and isinstance(rpc_obj.get("result"), dict):
                return _parse_initialize_result(rpc_obj["result"])
    except Exception:  # noqa: BLE001
        return {}
    return {}


def _url_origin_tuple(url: Any) -> tuple[str, str, int]:
    """Return normalized (scheme, host, port) origin tuple for an httpx/httpx2 URL."""
    scheme = str(getattr(url, "scheme", "") or "").lower()
    host = str(getattr(url, "host", "") or "").lower()
    port = getattr(url, "port", None)
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, int(port))


def _build_static_mcp_headers(
    auth_type: str,
    auth_config: dict[str, Any] | None,
    legacy_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build static HTTP authentication headers for non-OAuth2 remote MCP servers."""
    atype = (auth_type or "none").strip().lower()
    cfg = auth_config if isinstance(auth_config, dict) else {}

    if atype == "bearer":
        token = str(cfg.get("token") or "").strip()
        return {"Authorization": f"Bearer {token}"} if token else {}

    if atype == "api_key":
        header_name = str(cfg.get("header_name") or "X-API-Key").strip() or "X-API-Key"
        key_prefix = str(cfg.get("key_prefix") or "")
        api_key = str(cfg.get("api_key") or "").strip()
        return {header_name: f"{key_prefix}{api_key}"} if api_key else {}

    if atype == "basic":
        username = str(cfg.get("username") or "")
        password = str(cfg.get("password") or "")
        if not username and not password:
            return {}
        encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}

    if atype == "custom_headers":
        hdrs = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else (legacy_headers or {})
        return {str(k): str(v) for k, v in hdrs.items() if str(k).strip() and str(v)}

    return {}


class OAuth2ClientCredentialsTokenManager:
    """Async OAuth 2.0 Client Credentials token fetcher with expiry caching and concurrency locking."""

    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        client_secret: str,
        scopes: str = "",
        audience: str = "",
        token_auth_method: str = "client_secret_post",
        timeout: float = 15.0,
        cache: BotlerCache | None = None,
        cache_key: str = "",
    ) -> None:
        self.token_url = token_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes.strip()
        self.audience = audience.strip()
        self.token_auth_method = (token_auth_method or "client_secret_post").strip().lower()
        self.timeout = max(5.0, min(float(timeout), 30.0))
        self._cache = cache
        self._cache_key = cache_key
        self._lock = asyncio.Lock()
        self._access_token: str = ""
        self._expires_at: float = 0.0

    async def get_token(self, *, force_refresh: bool = False) -> str:
        if not force_refresh and self._cache is not None and self._cache_key:
            cached = self._cache.get_json(self._cache_key)
            if isinstance(cached, dict) and cached.get("access_token"):
                remaining = float(cached.get("expires_at_wall", 0)) - time.time()
                if remaining > 5:
                    self._access_token = str(cached["access_token"])
                    self._expires_at = time.monotonic() + remaining
                    return self._access_token
            # Shared cache is authoritative across workers; miss means fetch fresh token
            self._access_token = ""
            self._expires_at = 0.0
        elif not force_refresh and self._access_token and time.monotonic() < self._expires_at:
            return self._access_token

        async with self._lock:
            now = time.monotonic()
            if not force_refresh and self._access_token and now < self._expires_at:
                return self._access_token

            data: dict[str, str] = {"grant_type": "client_credentials"}
            if self.scopes:
                data["scope"] = self.scopes
            if self.audience:
                data["audience"] = self.audience
                data["resource"] = self.audience

            auth: tuple[str, str] | None = None
            if self.token_auth_method == "client_secret_basic":
                auth = (self.client_id, self.client_secret)
            else:
                data["client_id"] = self.client_id
                data["client_secret"] = self.client_secret

            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.post(
                    self.token_url,
                    data=data,
                    auth=auth,
                    headers={"Accept": "application/json"},
                )

            if resp.status_code >= 400:
                detail = ""
                try:
                    err_body = resp.json()
                    if isinstance(err_body, dict):
                        err_code = str(err_body.get("error") or "").strip()
                        err_desc = str(err_body.get("error_description") or "").strip()
                        detail = ": ".join(p for p in (err_code, err_desc) if p)
                except Exception:  # noqa: BLE001
                    detail = resp.text.strip()[:200]
                raise RuntimeError(
                    f"OAuth2 token request failed (HTTP {resp.status_code})"
                    + (f" — {detail}" if detail else "")
                )

            payload = resp.json()
            if not isinstance(payload, dict) or not payload.get("access_token"):
                raise RuntimeError("OAuth2 token endpoint response did not include an access_token.")

            token = str(payload["access_token"]).strip()
            try:
                expires_in = int(float(payload.get("expires_in", 3600)))
            except (TypeError, ValueError):
                expires_in = 3600
            # Refresh 60s before expiry (minimum 10s cache for very short-lived tokens)
            ttl = max(expires_in - 60, 10) if expires_in > 15 else max(expires_in - 2, 1)
            self._access_token = token
            self._expires_at = time.monotonic() + ttl
            if self._cache is not None and self._cache_key:
                self._cache.set_json(
                    self._cache_key,
                    {"access_token": token, "expires_at_wall": time.time() + ttl},
                    ttl=ttl,
                )
            return token

    def invalidate(self) -> None:
        self._access_token = ""
        self._expires_at = 0.0
        if self._cache is not None and self._cache_key:
            self._cache.delete(self._cache_key)


def _create_oauth2_httpx2_client(
    target_url: str,
    token_manager: OAuth2ClientCredentialsTokenManager,
    request_timeout: float,
) -> Any:
    """Create an origin-scoped httpx2.AsyncClient authenticated via OAuth2 Client Credentials."""
    import httpx2

    target_origin = _url_origin_tuple(httpx2.URL(target_url))

    class _OAuth2ClientCredentialsAuth(httpx2.Auth):
        def sync_auth_flow(self, request: httpx2.Request):
            raise RuntimeError("OAuth2ClientCredentialsAuth requires httpx2.AsyncClient")

        async def async_auth_flow(self, request: httpx2.Request):
            if _url_origin_tuple(request.url) != target_origin:
                request.headers.pop("Authorization", None)
                yield request
                return

            token = await token_manager.get_token()
            request.headers["Authorization"] = f"Bearer {token}"
            response = yield request
            if response.status_code == 401:
                await response.aread()
                token_manager.invalidate()
                fresh_token = await token_manager.get_token(force_refresh=True)
                request.headers["Authorization"] = f"Bearer {fresh_token}"
                yield request

    return httpx2.AsyncClient(
        auth=_OAuth2ClientCredentialsAuth(),
        follow_redirects=True,
        timeout=httpx2.Timeout(max(float(request_timeout), 5.0), read=300.0),
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
    )


def _format_mcp_result(result: Any, max_chars: int = MAX_TOOL_RESULT_CHARS) -> str:
    """Convert an MCPStreamableHTTPTool.call_tool result into a bounded string."""
    if result is None:
        return ""
    if isinstance(result, str):
        text = result
    elif isinstance(result, list):
        parts: list[str] = []
        for item in result:
            item_text = getattr(item, "text", None)
            if isinstance(item_text, str) and item_text:
                parts.append(item_text)
            elif hasattr(item, "to_dict") and callable(item.to_dict):
                parts.append(json.dumps(item.to_dict(), default=str))
            else:
                parts.append(str(item))
        text = "\n".join(parts)
    elif hasattr(result, "to_dict") and callable(result.to_dict):
        text = json.dumps(result.to_dict(), default=str)
    else:
        text = str(result)

    if len(text) > max_chars:
        omitted = len(text) - max_chars
        return f"{text[:max_chars]}\n\n[Output truncated: {omitted} characters omitted]"
    return text


class BotlerRuntime:
    """Manages OllamaChatClient, downstream MCP tools, native memory tools, and Agent lifecycle."""

    def __init__(self, db: BotlerDB, cache: BotlerCache | None = None) -> None:
        self.db = db
        self.cache = cache or BotlerCache()
        self._stack: AsyncExitStack | None = None
        self._client: OllamaChatClient | None = None
        self._agent: Agent | None = None
        self._server_statuses: list[MCPServerStatus] = []
        self._connected_servers: dict[str, ConnectedMCPServer] = {}
        self._shared_tools: list[Any] = []
        self._effective_instructions: str = "You are Botler."
        self._agent_name: str = "Botler"
        self._agent_cache: dict[tuple[str, str, str], tuple[Agent, Any]] = {}
        self._default_provider_id: str = ""
        self._default_model_id: str = "qwen3:8b"
        self._sessions: dict[str, SessionEntry] = {}
        self._runtime_version: str = ""
        self._reload_lock = asyncio.Lock()

    @property
    def agent(self) -> Agent:
        if self._agent is None:
            raise RuntimeError("BotlerRuntime is not started.")
        return self._agent

    @property
    def server_statuses(self) -> list[MCPServerStatus]:
        return list(self._server_statuses)

    async def start(self) -> None:
        async with self._reload_lock:
            await self._start_unlocked()
            cached = self.cache.get_json("botler:runtime_version")
            if isinstance(cached, dict) and cached.get("v"):
                self._runtime_version = str(cached["v"])
            else:
                self.bump_runtime_version()

    async def stop(self) -> None:
        async with self._reload_lock:
            await self._stop_unlocked()

    def bump_runtime_version(self) -> str:
        """Broadcast a config/MCP change version to Redis so sibling workers reload automatically."""
        ver = str(uuid.uuid4())
        self._runtime_version = ver
        self.cache.set_json("botler:runtime_version", {"v": ver}, ttl=86400 * 30)
        return ver

    async def sync_if_stale(self) -> bool:
        """Reload this worker if another replica/worker published a newer runtime_version in Redis."""
        cached = self.cache.get_json("botler:runtime_version")
        remote_v = str(cached.get("v") or "") if isinstance(cached, dict) else ""
        if remote_v and remote_v != self._runtime_version:
            async with self._reload_lock:
                # Re-check under lock
                cached2 = self.cache.get_json("botler:runtime_version")
                remote_v2 = str(cached2.get("v") or "") if isinstance(cached2, dict) else ""
                if remote_v2 and remote_v2 != self._runtime_version:
                    logger.info("Detected runtime config update from sibling worker; reloading...")
                    await self._stop_unlocked()
                    await self._start_unlocked()
                    self._runtime_version = remote_v2
                    return True
        return False

    async def reload(self, *, broadcast: bool = True) -> list[MCPServerStatus]:
        """Hot-reload settings and downstream MCP server connections from DB (and notify sibling workers)."""
        async with self._reload_lock:
            await self._stop_unlocked()
            await self._start_unlocked()
            if broadcast:
                self.bump_runtime_version()
            return list(self._server_statuses)

    def _build_skill_tools(self) -> list[Any]:
        """Create native tools allowing Botler to discover and load user-accessible skills."""
        db = self.db

        def list_skills() -> str:
            """List all enabled Botler skills accessible to the current user."""
            user = _active_chat_user.get()
            user_id = user["id"] if user else None
            group_ids = [g["id"] for g in user.get("groups", [])] if user else []
            skills = db.list_skills(
                user_id=user_id,
                group_ids=group_ids,
                include_all=False,
                only_enabled=True,
            )
            return json.dumps(
                [
                    {
                        "slug": s["slug"],
                        "name": s["name"],
                        "scope": s["scope"],
                        "description": s["description"],
                        "auto_apply": s["auto_apply"],
                        "allowed_mcp_servers": s["allowed_mcp_servers"],
                    }
                    for s in skills
                ],
                indent=2,
            )

        def load_skill(slug: str) -> str:
            """Load the full instructions and workflow steps for a specific Botler skill by its slug."""
            user = _active_chat_user.get()
            user_id = user["id"] if user else None
            group_ids = [g["id"] for g in user.get("groups", [])] if user else []
            target = slug.strip().lower().lstrip("/")
            skills = db.list_skills(
                user_id=user_id,
                group_ids=group_ids,
                include_all=False,
                only_enabled=True,
            )
            matched = next((s for s in skills if s["slug"].lower() == target), None)
            if not matched:
                available = [s["slug"] for s in skills]
                return json.dumps(
                    {
                        "error": f"Skill '{slug}' not found or not accessible.",
                        "available_skills": available,
                    },
                    indent=2,
                )
            return json.dumps(
                {
                    "slug": matched["slug"],
                    "name": matched["name"],
                    "description": matched["description"],
                    "allowed_mcp_servers": matched["allowed_mcp_servers"],
                    "instructions": matched["instructions"],
                },
                indent=2,
            )

        return [list_skills, load_skill]

    def _build_memory_tools(self) -> list[Any]:
        """Create native Python function tools backed by BotlerDB's Memory Vault, scoped to the active user."""
        db = self.db

        def remember_fact(
            key: str,
            content: str,
            category: str = "general",
            importance: int = 3,
            tags: str = "",
            scope: str = "user",
            group_name: str = "",
        ) -> str:
            """Store a persistent fact or preference in Botler's Memory Vault. Use scope='user' (default), scope='group' (requires group_name), or scope='global' (admin)."""
            user = _active_chat_user.get()
            tag_list = [t.strip() for t in tags.split(",") if t.strip()]
            requested_scope = (scope or "user").strip().lower()
            if requested_scope not in {"user", "group", "global"}:
                requested_scope = "user"

            owner_user_id: str | None = None
            owner_group_id: str | None = None

            if user is not None:
                perms = set(user.get("permissions") or [])
                if "memory.write" not in perms:
                    return "Permission denied: your account does not have permission to write memories."
                can_manage_all = "memory.manage_all" in perms
                can_view_all_groups = "groups.view_all" in perms
                if requested_scope == "global" and not can_manage_all:
                    requested_scope = "user"
                if requested_scope == "group":
                    candidate_groups = db.list_groups() if can_view_all_groups else (user.get("groups") or [])
                    target_name = (group_name or "").strip().lower()
                    matched = next(
                        (
                            g
                            for g in candidate_groups
                            if g["name"].strip().lower() == target_name or g["id"] == group_name.strip()
                        ),
                        None,
                    )
                    if not matched:
                        names = ", ".join(g["name"] for g in candidate_groups) or "none"
                        return (
                            f"Target group is required for group-scoped memory. "
                            f"Specify group_name from your available groups: {names}."
                        )
                    owner_group_id = matched["id"]
                elif requested_scope == "user":
                    owner_user_id = user["id"]
                actor = f"botler-agent:{user.get('username', 'user')}"
            else:
                requested_scope = "global"
                actor = "botler-agent"

            mem = db.upsert_memory(
                {
                    "scope": requested_scope,
                    "owner_user_id": owner_user_id,
                    "owner_group_id": owner_group_id,
                    "category": category or "general",
                    "key": key,
                    "content": content,
                    "tags": tag_list,
                    "importance": max(1, min(5, int(importance))),
                },
                actor=actor,
            )
            return f"Saved {mem['scope']} memory '{mem['key']}' (id={mem['id']}, category={mem['category']})."

        def recall_memories(query: str = "", limit: int = 8) -> str:
            """Search Botler's Memory Vault for stored facts, preferences, or notes accessible to the current user."""
            user = _active_chat_user.get()
            capped_limit = max(1, min(25, int(limit)))
            if user is not None:
                if "memory.read" not in (user.get("permissions") or []):
                    return "Permission denied: your account does not have permission to read memories."
                group_ids = [g["id"] for g in user.get("groups", [])]
                items = db.list_memories(
                    user_id=user["id"],
                    group_ids=group_ids,
                    query=query,
                    limit=capped_limit,
                    include_all=False,
                )
            else:
                items = db.list_memories(
                    scope="global",
                    query=query,
                    limit=capped_limit,
                    include_all=False,
                )
            if not items:
                return "No matching memories found."
            return json.dumps(
                [
                    {
                        "id": m["id"],
                        "scope": m["scope"],
                        "key": m["key"],
                        "category": m["category"],
                        "importance": m["importance"],
                        "content": m["content"],
                        "tags": m["tags"],
                    }
                    for m in items
                ],
                indent=2,
            )

        def forget_memory(memory_id: str) -> str:
            """Delete a memory entry by its ID from Botler's Memory Vault (only memories the current user is allowed to delete)."""
            user = _active_chat_user.get()
            existing = db.get_memory(memory_id)
            if not existing:
                return f"Memory {memory_id} not found."

            if user is not None:
                perms = set(user.get("permissions") or [])
                if "memory.write" not in perms:
                    return "Permission denied: your account does not have permission to delete memories."
                can_manage_all = "memory.manage_all" in perms
                is_owner = existing.get("scope") == "user" and existing.get("owner_user_id") == user["id"]
                if not is_owner and not can_manage_all:
                    return "Permission denied: you can only delete your own personal memories."
                actor = f"botler-agent:{user.get('username', 'user')}"
            else:
                if existing.get("scope") != "global":
                    return "Permission denied: cannot delete user or group scoped memory without user context."
                actor = "botler-agent"

            deleted = db.delete_memory(memory_id, actor=actor)
            return f"Deleted memory {memory_id}." if deleted else f"Memory {memory_id} not found."

        return [remember_fact, recall_memories, forget_memory]

    def _server_visible_to_user(
        self,
        status: MCPServerStatus,
        user: dict[str, Any] | None,
        *,
        include_all: bool = False,
    ) -> bool:
        if include_all:
            return True
        user_id = user.get("id") if user else None
        group_ids = [g["id"] for g in user.get("groups", [])] if user else []
        return self.db._mcp_server_visible_to(
            {
                "scope": status.scope,
                "owner_user_id": status.owner_user_id,
                "owner_group_id": status.owner_group_id,
            },
            user_id,
            group_ids,
            include_all=False,
        )

    def _visible_server_statuses(
        self,
        user: dict[str, Any] | None,
        *,
        include_all: bool = False,
    ) -> list[MCPServerStatus]:
        return [
            s
            for s in self._server_statuses
            if self._server_visible_to_user(s, user, include_all=include_all)
        ]

    def _visible_connected_servers(
        self,
        user: dict[str, Any] | None,
    ) -> list[ConnectedMCPServer]:
        return [
            entry
            for entry in self._connected_servers.values()
            if self._server_visible_to_user(entry.status, user, include_all=False)
        ]

    def _resolve_connected_server(
        self,
        server_name: str,
        user: dict[str, Any] | None = None,
    ) -> ConnectedMCPServer | None:
        key = _normalize_server_key(server_name)
        if not key:
            return None
        if key in self._connected_servers:
            entry = self._connected_servers[key]
            if self._server_visible_to_user(entry.status, user, include_all=False):
                return entry
        for k, entry in self._connected_servers.items():
            if not self._server_visible_to_user(entry.status, user, include_all=False):
                continue
            if entry.status.name.strip().lower() == server_name.strip().lower() or k == key:
                return entry
        return None

    def _build_mcp_discovery_tools(self) -> list[Any]:
        """Create lightweight meta-tools for on-demand MCP tool discovery and execution."""
        runtime = self

        def list_mcp_servers() -> str:
            """List all downstream MCP servers accessible to the current user, with descriptions, status, and tool counts."""
            user = _active_chat_user.get()
            servers = [
                {
                    "name": s.name,
                    "scope": s.scope,
                    "description": s.description,
                    "enabled": s.enabled,
                    "connected": s.connected,
                    "tool_count": s.tool_count,
                    "error": s.error,
                }
                for s in runtime._visible_server_statuses(user)
            ]
            return json.dumps(servers, indent=2)

        def search_mcp_tools(server: str = "", query: str = "", limit: int = 12) -> str:
            """Search available MCP tools accessible to the current user by server name and/or keywords."""
            user = _active_chat_user.get()
            capped_limit = max(1, min(30, int(limit)))
            visible_connected = runtime._visible_connected_servers(user)
            if server.strip():
                resolved = runtime._resolve_connected_server(server, user=user)
                if resolved is None:
                    available = [c.status.name for c in visible_connected]
                    return json.dumps(
                        {
                            "error": f"MCP server '{server}' is not accessible or not connected.",
                            "available_servers": available,
                        },
                        indent=2,
                    )
                targets = [resolved]
            else:
                targets = visible_connected

            tokens = [t for t in query.strip().lower().split() if t]
            scored: list[tuple[int, str, str, str, dict[str, Any]]] = []
            for entry in targets:
                srv_name = entry.status.name
                for func in entry.functions:
                    t_name = str(getattr(func, "name", ""))
                    t_desc = str(getattr(func, "description", "") or "")
                    haystack_name = t_name.lower()
                    haystack_desc = t_desc.lower()
                    if not tokens:
                        score = 1
                    else:
                        score = 0
                        for tok in tokens:
                            if tok in haystack_name:
                                score += 3
                            elif tok in haystack_desc:
                                score += 1
                            elif tok in srv_name.lower():
                                score += 1
                        if score == 0:
                            continue
                    short_desc = t_desc if len(t_desc) <= 240 else f"{t_desc[:237]}..."
                    scored.append((score, srv_name, t_name, short_desc, _extract_tool_schema(func)))

            scored.sort(key=lambda item: (-item[0], item[1], item[2]))
            matches = [
                {
                    "server": srv_name,
                    "tool_name": t_name,
                    "description": short_desc,
                    "parameters": schema,
                }
                for _, srv_name, t_name, short_desc, schema in scored[:capped_limit]
            ]
            return json.dumps(
                {
                    "total_matches": len(scored),
                    "returned": len(matches),
                    "tools": matches,
                },
                indent=2,
            )

        async def call_mcp_tool(
            server: str,
            tool_name: str,
            arguments: dict[str, Any] | None = None,
        ) -> str:
            """Execute a specific tool on a connected MCP server accessible to the current user. Use search_mcp_tools first to discover exact tool names and parameter schemas."""
            user = _active_chat_user.get()
            resolved = runtime._resolve_connected_server(server, user=user)
            if resolved is None:
                available = [c.status.name for c in runtime._visible_connected_servers(user)]
                return json.dumps(
                    {
                        "error": f"MCP server '{server}' is not accessible or not connected.",
                        "available_servers": available,
                    },
                    indent=2,
                )

            requested = tool_name.strip()
            prefix = f"{_normalize_server_key(resolved.status.name)}_"
            candidate_names = {requested}
            if requested.lower().startswith(prefix):
                candidate_names.add(requested[len(prefix) :])

            matched_func = None
            for func in resolved.functions:
                fname = str(getattr(func, "name", ""))
                rname = _extract_remote_tool_name(func)
                if fname in candidate_names or rname in candidate_names:
                    matched_func = func
                    break
            if matched_func is None:
                lower_candidates = {c.lower() for c in candidate_names}
                for func in resolved.functions:
                    fname = str(getattr(func, "name", "")).lower()
                    rname = _extract_remote_tool_name(func).lower()
                    if fname in lower_candidates or rname in lower_candidates:
                        matched_func = func
                        break

            if matched_func is None:
                return json.dumps(
                    {
                        "error": f"Tool '{tool_name}' not found on MCP server '{resolved.status.name}'.",
                        "hint": f"Call search_mcp_tools(server='{resolved.status.name}') to inspect valid tool names.",
                    },
                    indent=2,
                )

            parsed_args: dict[str, Any]
            if arguments is None:
                parsed_args = {}
            elif isinstance(arguments, str):
                raw = arguments.strip()
                if not raw:
                    parsed_args = {}
                else:
                    try:
                        loaded = json.loads(raw)
                        if not isinstance(loaded, dict):
                            return json.dumps({"error": "arguments must be a JSON object."})
                        parsed_args = loaded
                    except json.JSONDecodeError as exc:
                        return json.dumps({"error": f"Invalid JSON in arguments: {exc}"})
            elif isinstance(arguments, dict):
                parsed_args = arguments
            else:
                return json.dumps({"error": "arguments must be a JSON object."})

            remote_name = _extract_remote_tool_name(matched_func)
            try:
                result = await resolved.tool.call_tool(remote_name, **parsed_args)
                return _format_mcp_result(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "MCP tool call failed (%s/%s): %s",
                    resolved.status.name,
                    remote_name,
                    exc,
                )
                return json.dumps(
                    {
                        "error": f"Tool call '{remote_name}' on '{resolved.status.name}' failed: {exc}",
                    },
                    indent=2,
                )

        return [list_mcp_servers, search_mcp_tools, call_mcp_tool]

    def _build_effective_instructions(
        self,
        base_instructions: str,
        statuses: list[MCPServerStatus],
        mcp_tool_mode: str,
    ) -> str:
        """Append lazy-discovery MCP guidance to the shared system prompt without leaking scoped server names."""
        if not any(s.connected for s in statuses):
            return base_instructions

        parts = [base_instructions.strip()]
        if mcp_tool_mode != "direct":
            parts.extend(
                [
                    "",
                    "To use any connected MCP server accessible to the current user, call "
                    "search_mcp_tools(server=..., query=...) to inspect its tool names and parameter schemas, "
                    "then invoke the tool with call_mcp_tool(server=..., tool_name=..., arguments={...}). "
                    "Use list_mcp_servers() to verify live server status.",
                ]
            )
        return "\n".join(parts)

    async def _start_unlocked(self) -> None:
        stack = AsyncExitStack()
        self._stack = stack
        self._connected_servers = {}

        ollama_host = self.db.get_setting("ollama_host", "http://host.docker.internal:11434")
        ollama_model = self.db.get_setting("ollama_model_id", "qwen3:8b")
        temperature = self.db.get_setting_float("temperature", 0.3)
        max_tokens = self.db.get_setting_int("max_tokens", 4096)
        num_ctx = self.db.get_setting_int("ollama_num_ctx", 16384)
        agent_name = self.db.get_setting("agent_name", "Botler")
        instructions = self.db.get_setting("agent_instructions", "You are Botler.")
        default_timeout = self.db.get_setting_float("mcp_request_timeout", 30.0)
        mcp_tool_mode = self.db.get_setting("mcp_tool_mode", "lazy").strip().lower()
        if mcp_tool_mode not in {"lazy", "direct"}:
            mcp_tool_mode = "lazy"

        tools: list[Any] = []
        if self.db.get_setting_bool("memory_agent_tools_enabled", True):
            tools.extend(self._build_memory_tools())
        tools.extend(self._build_skill_tools())

        statuses: list[MCPServerStatus] = []
        direct_tools: list[Any] = []
        for srv in self.db.list_mcp_servers(include_secret=True):
            status = await self._connect_mcp_server(
                stack,
                srv,
                default_timeout,
                direct_tools,
                use_prefix=(mcp_tool_mode == "direct"),
            )
            statuses.append(status)

        self._server_statuses = statuses
        if mcp_tool_mode == "direct":
            tools.extend(direct_tools)
        elif statuses:
            tools.extend(self._build_mcp_discovery_tools())

        effective_instructions = self._build_effective_instructions(
            instructions, statuses, mcp_tool_mode
        )
        self._shared_tools = tools
        self._effective_instructions = effective_instructions
        self._agent_name = agent_name
        self._agent_cache.clear()

        default_provider = self.db.get_default_llm_provider(include_secret=True)
        if default_provider:
            default_model = (
                default_provider.get("default_model")
                or (default_provider.get("models") or [{}])[0].get("model_id", "")
                or ollama_model
            )
            self._default_provider_id = default_provider["id"]
            self._default_model_id = default_model
            self._agent, self._client = self._get_or_create_agent(default_provider, default_model)
            active_provider_label = f"{default_provider['name']} ({default_provider['provider_type']})"
        else:
            self._default_provider_id = ""
            self._default_model_id = ollama_model
            self._client = OllamaChatClient(host=ollama_host, model=ollama_model)
            default_options: OllamaChatOptions = {
                "temperature": temperature,
                "max_tokens": max_tokens,
                "num_ctx": num_ctx,
            }
            self._agent = Agent(
                client=self._client,
                name=agent_name,
                description=(
                    "Botler — General-purpose AI agent backed by multi-provider LLMs, persistent memory, "
                    "and MCP tools."
                ),
                instructions=effective_instructions,
                tools=tools,
                default_options=default_options,
            )
            active_provider_label = f"ollama ({ollama_host})"

        connected_count = sum(1 for s in statuses if s.connected)
        total_mcp_tools = sum(s.tool_count for s in statuses if s.connected)
        logger.info(
            "BotlerRuntime started (provider=%s, model=%s, num_ctx=%d, mcp_mode=%s, mcp_connected=%d/%d, mcp_tools=%d)",
            active_provider_label,
            self._default_model_id,
            num_ctx,
            mcp_tool_mode,
            connected_count,
            len(statuses),
            total_mcp_tools,
        )

    def _create_chat_client(
        self,
        provider: dict[str, Any],
        model_id: str,
        context_window: int = 0,
    ) -> tuple[Any, dict[str, Any]]:
        """Instantiate the appropriate Microsoft Agent Framework chat client for a provider."""
        ptype = str(provider.get("provider_type", "ollama")).strip().lower()
        base_url = str(provider.get("base_url") or "").strip().rstrip("/")
        api_key = str(provider.get("api_key") or "").strip()
        temperature = self.db.get_setting_float("temperature", 0.3)
        max_tokens = self.db.get_setting_int("max_tokens", 4096)
        default_num_ctx = self.db.get_setting_int("ollama_num_ctx", 16384)
        llm_timeout_sec = max(5.0, min(self.db.get_setting_float("llm_request_timeout", 45.0), 300.0))
        llm_max_retries = max(0, min(self.db.get_setting_int("llm_max_retries", 0), 5))

        if ptype == "ollama":
            host = base_url or self.db.get_setting("ollama_host", "http://host.docker.internal:11434").rstrip("/")
            client: Any = OllamaChatClient(host=host, model=model_id)
            options: dict[str, Any] = {
                "temperature": temperature,
                "max_tokens": max_tokens,
                "num_ctx": context_window or default_num_ctx,
            }
            return client, options

        if ptype == "gemini":
            if not api_key:
                raise ValueError(
                    f"Provider '{provider['name']}' requires a Google Gemini API key."
                )
            if base_url:
                from openai import AsyncOpenAI
                from agent_framework.openai import OpenAIChatCompletionClient

                async_client = AsyncOpenAI(
                    api_key=api_key,
                    base_url=base_url,
                    timeout=llm_timeout_sec,
                    max_retries=llm_max_retries,
                )
                client = OpenAIChatCompletionClient(
                    model=model_id,
                    async_client=async_client,
                )
            else:
                from google import genai
                from google.genai import types as genai_types
                from agent_framework.gemini import GeminiChatClient

                # Align Gemini chat requests with v1beta (same API version used by model discovery)
                # so aliases like gemini-flash-latest, gemini-flash-lite-latest, and preview models work.
                # Apply fail-fast timeout (ms) and bounded retry attempts instead of SDK defaults
                # (5 attempts with up to 60s backoff) so 503 UNAVAILABLE errors surface quickly.
                http_options = genai_types.HttpOptions(
                    api_version="v1beta",
                    timeout=int(llm_timeout_sec * 1000),
                    retry_options=genai_types.HttpRetryOptions(
                        attempts=llm_max_retries + 1,
                        initial_delay=1.0,
                        max_delay=3.0,
                    ),
                )
                genai_client = genai.Client(api_key=api_key, http_options=http_options)
                client = GeminiChatClient(model=model_id, client=genai_client)
            gemini_options: dict[str, Any] = {"temperature": temperature, "max_tokens": max_tokens}
            mid_lower = model_id.strip().lower()
            if not base_url and not any(tok in mid_lower for tok in ("gemma", "gemini-1.", "gemini-2.0")):
                gemini_options["thinking_config"] = {"include_thoughts": True}
            return client, gemini_options

        if ptype in {"openai", "openai_compatible"}:
            from openai import AsyncOpenAI
            from agent_framework.openai import OpenAIChatCompletionClient

            if ptype == "openai_compatible" and not base_url:
                raise ValueError(
                    f"OpenAI-compatible provider '{provider['name']}' requires a Base URL."
                )
            if ptype == "openai" and not api_key:
                raise ValueError(f"OpenAI provider '{provider['name']}' requires an API key.")
            openai_kwargs: dict[str, Any] = {
                "api_key": api_key or "not-required",
                "timeout": llm_timeout_sec,
                "max_retries": llm_max_retries,
            }
            if base_url:
                openai_kwargs["base_url"] = base_url
            async_client = AsyncOpenAI(**openai_kwargs)
            client = OpenAIChatCompletionClient(model=model_id, async_client=async_client)
            return client, {"temperature": temperature, "max_tokens": max_tokens}

        if ptype == "anthropic":
            from agent_framework.anthropic import AnthropicClient

            if not api_key:
                raise ValueError(
                    f"Anthropic provider '{provider['name']}' requires an API key."
                )
            sig = inspect.signature(AnthropicClient.__init__)
            kwargs = {}
            if "model" in sig.parameters:
                kwargs["model"] = model_id
            elif "model_id" in sig.parameters:
                kwargs["model_id"] = model_id
            if "anthropic_client" in sig.parameters:
                from anthropic import AsyncAnthropic

                anth_kwargs: dict[str, Any] = {
                    "api_key": api_key,
                    "timeout": llm_timeout_sec,
                    "max_retries": llm_max_retries,
                }
                if base_url:
                    anth_kwargs["base_url"] = base_url
                kwargs["anthropic_client"] = AsyncAnthropic(**anth_kwargs)
            else:
                kwargs["api_key"] = api_key
            client = AnthropicClient(**kwargs)
            return client, {"temperature": temperature, "max_tokens": max_tokens}

        raise ValueError(f"Unsupported LLM provider type: '{ptype}'.")

    def _get_or_create_agent(
        self,
        provider: dict[str, Any],
        model_id: str,
        context_window: int = 0,
    ) -> tuple[Agent, Any]:
        cache_key = (provider["id"], str(provider.get("updated_at", "")), model_id)
        cached = self._agent_cache.get(cache_key)
        if cached is not None:
            return cached

        client, default_options = self._create_chat_client(
            provider, model_id, context_window=context_window
        )
        agent = Agent(
            client=client,
            name=self._agent_name,
            description=(
                "Botler — General-purpose AI agent backed by multi-provider LLMs, persistent memory, "
                "and MCP tools."
            ),
            instructions=self._effective_instructions,
            tools=self._shared_tools,
            default_options=default_options,
        )
        self._agent_cache[cache_key] = (agent, client)
        return agent, client

    async def invalidate_provider_cache(self, provider_id: str | None = None) -> None:
        """Close and evict cached LLM clients/agents for a provider (or all providers)."""
        keys_to_drop = [
            k for k in self._agent_cache if provider_id is None or k[0] == provider_id
        ]
        for k in keys_to_drop:
            _, client = self._agent_cache.pop(k)
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Error closing cached LLM client %s: %s", k[0], exc)

    def resolve_target_agent(
        self,
        user: dict[str, Any] | None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> tuple[Agent, str, str]:
        """Resolve and authorize the target (Agent, provider_id, model_id) for a chat request."""
        if not provider_id:
            if not model_id or model_id == self._default_model_id:
                return self.agent, self._default_provider_id, self._default_model_id
            default_provider = self.db.get_default_llm_provider(include_secret=True)
            if default_provider:
                agent, _ = self._get_or_create_agent(default_provider, model_id)
                return agent, default_provider["id"], model_id
            return self.agent, self._default_provider_id, self._default_model_id

        provider = self.db.get_llm_provider(provider_id, include_secret=True)
        if not provider or not provider.get("enabled", True):
            raise ValueError("Selected LLM provider is not available or disabled.")

        user_id = user["id"] if user else None
        group_ids = [g["id"] for g in user.get("groups", [])] if user else []
        is_admin = bool(user and "llm.providers.manage_all" in user.get("permissions", []))

        provider_visible = self.db._provider_visible_to(
            provider, user_id, group_ids, include_all=(user is None or is_admin)
        )
        chosen_model = (model_id or provider.get("default_model") or "").strip()
        matched_model = next(
            (m for m in provider.get("models") or [] if m["model_id"] == chosen_model),
            None,
        )

        if matched_model is not None:
            if not matched_model.get("enabled", True):
                raise ValueError(f"Model '{chosen_model}' is disabled.")
            if not self.db._model_visible_to(
                matched_model, provider, user_id, group_ids, include_all=(user is None or is_admin)
            ):
                raise PermissionError(f"You do not have access to model '{chosen_model}'.")
        elif not provider_visible:
            raise PermissionError("You do not have access to the selected LLM provider.")

        if not chosen_model:
            models = provider.get("models") or []
            if models:
                chosen_model = models[0]["model_id"]
            else:
                raise ValueError(f"No model selected for provider '{provider['name']}'.")

        ctx_window = int(matched_model.get("context_window", 0)) if matched_model else 0
        agent, _ = self._get_or_create_agent(provider, chosen_model, context_window=ctx_window)
        return agent, provider["id"], chosen_model

    async def _connect_mcp_server(
        self,
        stack: AsyncExitStack,
        srv: dict[str, Any],
        default_timeout: float,
        tools_out: list[Any],
        *,
        use_prefix: bool = True,
    ) -> MCPServerStatus:
        disabled_list = sorted({str(t).strip() for t in (srv.get("disabled_tools") or []) if str(t).strip()})
        disabled_set = set(disabled_list)
        auth_type = str(srv.get("auth_type") or "none").strip().lower()
        auth_config = srv.get("auth_config") if isinstance(srv.get("auth_config"), dict) else {}
        status = MCPServerStatus(
            id=srv["id"],
            name=srv["name"],
            url=srv["url"],
            description=srv.get("description", ""),
            enabled=bool(srv.get("enabled", True)),
            request_timeout=float(srv.get("request_timeout") or default_timeout),
            auth_type=auth_type,
            auth_summary=str(srv.get("auth_summary") or "None"),
            scope=str(srv.get("scope") or "global"),
            owner_user_id=srv.get("owner_user_id"),
            owner_group_id=srv.get("owner_group_id"),
            owner_group_name=str(srv.get("owner_group_name") or ""),
            owner_username=str(srv.get("owner_username") or ""),
            disabled_tools=disabled_list,
            server_title=str(srv.get("server_title") or ""),
            server_version=str(srv.get("server_version") or ""),
            server_description=str(srv.get("server_description") or ""),
            website_url=str(srv.get("website_url") or ""),
            icons=list(srv.get("icons") or []),
            instructions=str(srv.get("instructions") or ""),
        )
        if not status.enabled:
            return status

        prefix = _normalize_server_key(srv["name"])
        effective_timeout = float(srv.get("request_timeout") or default_timeout)
        kwargs: dict[str, Any] = {
            "name": srv["name"],
            "url": srv["url"],
            "description": srv.get("description") or f"MCP server {srv['name']}",
            "tool_name_prefix": f"{prefix}_" if (use_prefix and prefix) else None,
            "request_timeout": int(effective_timeout),
        }

        probe_headers: dict[str, str] = {}
        try:
            if auth_type == "oauth2_client_credentials":
                cache_digest = hashlib.sha256(
                    f"{srv['id']}|{auth_config.get('token_url')}|{auth_config.get('client_id')}|{auth_config.get('scopes')}".encode(
                        "utf-8"
                    )
                ).hexdigest()[:24]
                token_manager = OAuth2ClientCredentialsTokenManager(
                    token_url=str(auth_config.get("token_url") or ""),
                    client_id=str(auth_config.get("client_id") or ""),
                    client_secret=str(auth_config.get("client_secret") or ""),
                    scopes=str(auth_config.get("scopes") or ""),
                    audience=str(auth_config.get("audience") or ""),
                    token_auth_method=str(auth_config.get("token_auth_method") or "client_secret_post"),
                    timeout=min(effective_timeout, 15.0),
                    cache=self.cache,
                    cache_key=f"botler:oauth2:{cache_digest}",
                )
                initial_token = await token_manager.get_token()
                probe_headers = {"Authorization": f"Bearer {initial_token}"}
                oauth_client = _create_oauth2_httpx2_client(
                    srv["url"],
                    token_manager,
                    effective_timeout,
                )
                stack.push_async_callback(oauth_client.aclose)
                kwargs["http_client"] = oauth_client
            else:
                resolved_headers = _build_static_mcp_headers(
                    auth_type,
                    auth_config,
                    srv.get("headers"),
                )
                if resolved_headers:
                    kwargs["static_headers"] = resolved_headers
                    probe_headers = resolved_headers

            mcp_tool = MCPStreamableHTTPTool(**kwargs)
            await stack.enter_async_context(mcp_tool)
            status.connected = True
            all_functions = list(getattr(mcp_tool, "functions", None) or [])
            enabled_functions = [
                f
                for f in all_functions
                if str(getattr(f, "name", "")) not in disabled_set
                and _extract_remote_tool_name(f) not in disabled_set
            ]
            if disabled_set:
                tools_out.extend(enabled_functions)
            else:
                tools_out.append(mcp_tool)
            status.total_tool_count = len(all_functions)
            status.tool_count = len(enabled_functions)

            # Capture standard MCP InitializeResult metadata (serverInfo + instructions) safely
            try:
                meta = _extract_mcp_metadata_from_tool(mcp_tool)
                if not meta:
                    meta = await _probe_mcp_initialize_metadata(
                        srv["url"],
                        headers=probe_headers,
                        timeout=min(effective_timeout, 6.0),
                    )
                if meta:
                    updated_srv = self.db.update_mcp_server_metadata(srv["id"], meta)
                    if updated_srv:
                        status.description = updated_srv.get("description", status.description)
                        status.server_title = updated_srv.get("server_title", "")
                        status.server_version = updated_srv.get("server_version", "")
                        status.server_description = updated_srv.get("server_description", "")
                        status.website_url = updated_srv.get("website_url", "")
                        status.icons = list(updated_srv.get("icons") or [])
                        status.instructions = updated_srv.get("instructions", "")
            except Exception as meta_exc:  # noqa: BLE001
                logger.debug("Ignoring optional MCP metadata capture error for '%s': %s", srv["name"], meta_exc)

            self._connected_servers[prefix or srv["name"].strip().lower()] = ConnectedMCPServer(
                status=status,
                tool=mcp_tool,
                functions=enabled_functions,
                all_functions=all_functions,
                disabled_tools=disabled_set,
            )
            logger.info(
                "Connected MCP server '%s' (%s, auth=%s) with %d/%d enabled tools",
                srv["name"],
                srv["url"],
                auth_type,
                status.tool_count,
                status.total_tool_count,
            )
        except Exception as exc:  # noqa: BLE001
            status.connected = False
            status.error = str(exc)
            logger.warning("Failed to connect MCP server '%s' at %s: %s", srv["name"], srv["url"], exc)

        return status

    async def _stop_unlocked(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error closing MCP stack: %s", exc)
            self._stack = None
        await self.invalidate_provider_cache()
        if self._client is not None:
            close_fn = getattr(self._client, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Error closing default LLM client: %s", exc)
            self._client = None
        self._agent = None
        self._shared_tools = []
        self._connected_servers.clear()
        self._sessions.clear()

    def _get_or_create_session(
        self, session_id: str | None, agent: Agent | None = None
    ) -> tuple[SessionEntry | None, list[dict[str, Any]]]:
        if not session_id:
            return None, []
        entry = self._sessions.get(session_id)
        if entry is None:
            max_hist = max(2, min(self.db.get_setting_int("max_history_messages", 24), 60))
            prior_messages = self.db.get_session_messages(session_id, limit=max_hist)
            target = agent or self.agent
            entry = SessionEntry(session=target.create_session())
            self._sessions[session_id] = entry
            return entry, prior_messages
        return entry, []

    def reset_session(self, session_id: str) -> bool:
        self._sessions.pop(session_id, None)
        return self.db.delete_session(session_id)

    def _augment_with_memory(
        self,
        message: str,
        user: dict[str, Any] | None,
        *,
        prior_messages: list[dict[str, Any]] | None = None,
    ) -> str:
        """Prepend user-accessible MCP servers, rehydrated conversation history, and top relevant memories."""
        sections: list[str] = []

        visible_connected = [s for s in self._visible_server_statuses(user) if s.connected]
        if visible_connected:
            srv_lines = [
                f"- {s.name} [{s.scope}] ({s.tool_count} tools): {s.description or s.url}"
                for s in visible_connected
            ]
            sections.append("[Accessible MCP Servers]\n" + "\n".join(srv_lines))

        # Skills: inject explicit /slug skill, always-on auto_apply skills, and catalog of on-demand skills
        user_id_for_skills = user["id"] if user else None
        group_ids_for_skills = [g["id"] for g in user.get("groups", [])] if user else []
        visible_skills = self.db.list_skills(
            user_id=user_id_for_skills,
            group_ids=group_ids_for_skills,
            include_all=False,
            only_enabled=True,
        )
        if visible_skills:
            stripped_msg = message.strip()
            invoked_slug = ""
            if stripped_msg.startswith("/"):
                first_tok = stripped_msg.split(None, 1)[0][1:].strip().lower()
                invoked_slug = first_tok

            injected_ids: set[str] = set()
            for sk in visible_skills:
                if invoked_slug and sk["slug"].lower() == invoked_slug:
                    mcp_hint = (
                        f"\nPreferred MCP Servers: {', '.join(sk['allowed_mcp_servers'])}"
                        if sk.get("allowed_mcp_servers")
                        else ""
                    )
                    sections.append(
                        f"[Active Skill: {sk['name']} (/{sk['slug']})]{mcp_hint}\n{sk['instructions']}"
                    )
                    injected_ids.add(sk["id"])
                elif sk.get("auto_apply"):
                    sections.append(f"[Always-On Skill: {sk['name']}]\n{sk['instructions']}")
                    injected_ids.add(sk["id"])

            on_demand = [sk for sk in visible_skills if sk["id"] not in injected_ids]
            if on_demand:
                sk_lines = [
                    f"- /{sk['slug']} ({sk['name']}): {sk['description'] or 'Call load_skill to read instructions'}"
                    for sk in on_demand
                ]
                sections.append(
                    "[Available Skills — call load_skill(slug) when relevant]\n" + "\n".join(sk_lines)
                )

        if self.db.get_setting_bool("memory_injection_enabled", True):
            max_items = self.db.get_setting_int("memory_max_items", 8)
            user_id = user["id"] if user else None
            group_ids = [g["id"] for g in user.get("groups", [])] if user else []
            memories = self.db.list_memories(
                user_id=user_id,
                group_ids=group_ids,
                limit=max_items,
                include_all=(user is None),
            )
            if memories:
                lines = [f"- [{m['category']}/{m['scope']}] {m['key']}: {m['content']}" for m in memories]
                sections.append("[Relevant Stored Memory]\n" + "\n".join(lines))

        if prior_messages:
            hist_lines = [
                f"{str(m.get('role', 'user')).upper()}: {str(m.get('content', ''))[:1500]}"
                for m in prior_messages
            ]
            sections.append("[Recent Conversation History]\n" + "\n".join(hist_lines))

        if not sections:
            return message
        return "\n\n".join(sections) + f"\n\n[User Request]\n{message}"

    async def run(
        self,
        message: str,
        session_id: str | None = None,
        user: dict[str, Any] | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> Any:
        target_agent, resolved_provider_id, resolved_model_id = self.resolve_target_agent(
            user, provider_id=provider_id, model_id=model_id
        )
        entry, prior_messages = self._get_or_create_session(session_id, agent=target_agent)
        prompt = self._augment_with_memory(message, user, prior_messages=prior_messages)
        if session_id:
            self.db.ensure_session(
                session_id,
                user["id"] if user else None,
                message[:64],
                resolved_model_id,
                provider_id=resolved_provider_id,
            )
            self.db.append_message(session_id, "user", message)

        ctx_token = _active_chat_user.set(user)
        try:
            if entry is None:
                result = await target_agent.run(prompt)
            else:
                async with self.cache.distributed_lock(f"botler:sesslock:{session_id}"):
                    async with entry.lock:
                        result = await target_agent.run(prompt, session=entry.session)
        finally:
            _active_chat_user.reset(ctx_token)

        if session_id:
            self.db.append_message(session_id, "assistant", str(result))
        return result

    async def stream_events(
        self,
        message: str,
        session_id: str | None = None,
        user: dict[str, Any] | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Stream response tokens followed by a final micro-telemetry stats event."""
        t0 = time.perf_counter()
        first_token_t: float | None = None
        target_agent, resolved_provider_id, resolved_model_id = self.resolve_target_agent(
            user, provider_id=provider_id, model_id=model_id
        )
        entry, prior_messages = self._get_or_create_session(session_id, agent=target_agent)
        prompt = self._augment_with_memory(message, user, prior_messages=prior_messages)
        provider_obj = (
            self.db.get_llm_provider(resolved_provider_id, include_secret=False)
            if resolved_provider_id
            else None
        )
        provider_type = (provider_obj or {}).get("provider_type", "ollama")

        if session_id:
            self.db.ensure_session(
                session_id,
                user["id"] if user else None,
                message[:64],
                resolved_model_id,
                provider_id=resolved_provider_id,
            )
            self.db.append_message(session_id, "user", message)

        chunks: list[str] = []
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        tool_calls = 0

        ctx_token = _active_chat_user.set(user)
        current_stage = "waiting"
        yield {
            "type": "status",
            "stage": "waiting",
            "message": f"Waiting for {resolved_model_id}...",
        }

        async def _iter_chunks() -> AsyncGenerator[Any, None]:
            if entry is None:
                async for c in target_agent.run(prompt, stream=True):
                    yield c
            else:
                async with entry.lock:
                    async for c in target_agent.run(prompt, session=entry.session, stream=True):
                        yield c

        try:
            async for chunk in _iter_chunks():
                i_t, o_t, t_t, tc = _extract_chunk_telemetry(chunk)
                input_tokens += i_t
                output_tokens += o_t
                total_tokens += t_t
                tool_calls += tc

                for act in _extract_chunk_activity(chunk):
                    atype = act["type"]
                    if atype == "thinking":
                        if current_stage != "thinking":
                            current_stage = "thinking"
                            yield {
                                "type": "status",
                                "stage": "thinking",
                                "message": f"{resolved_model_id} is thinking...",
                            }
                        yield {"type": "thinking", "text": act["text"]}
                    elif atype == "tool_call":
                        current_stage = "tool"
                        yield {
                            "type": "status",
                            "stage": "tool",
                            "message": f"Running tool: {act['name']}...",
                            "tool": act["name"],
                        }
                    elif atype == "tool_result":
                        current_stage = "waiting"
                        yield {
                            "type": "status",
                            "stage": "waiting",
                            "message": f"Waiting for {resolved_model_id} after tool result...",
                        }

                if chunk.text:
                    if first_token_t is None:
                        first_token_t = time.perf_counter()
                    if current_stage != "responding":
                        current_stage = "responding"
                        yield {
                            "type": "status",
                            "stage": "responding",
                            "message": f"Receiving response from {resolved_model_id}...",
                        }
                    chunks.append(chunk.text)
                    yield {"type": "token", "text": chunk.text}
        finally:
            _active_chat_user.reset(ctx_token)

        duration_s = max(time.perf_counter() - t0, 0.001)
        if total_tokens == 0 and (input_tokens > 0 or output_tokens > 0):
            total_tokens = input_tokens + output_tokens
        tokens_per_sec = round(output_tokens / duration_s, 1) if output_tokens > 0 else None
        est_cost = _estimate_cost_usd(provider_type, resolved_model_id, input_tokens, output_tokens)

        stats: dict[str, Any] = {
            "model": resolved_model_id,
            "provider_type": provider_type,
            "duration_s": round(duration_s, 2),
            "ttft_s": round(first_token_t - t0, 2) if first_token_t is not None else None,
            "input_tokens": input_tokens or None,
            "output_tokens": output_tokens or None,
            "total_tokens": total_tokens or None,
            "tokens_per_sec": tokens_per_sec,
            "tool_calls": tool_calls or 0,
            "estimated_cost_usd": est_cost,
        }

        if session_id and chunks:
            self.db.append_message(session_id, "assistant", "".join(chunks), stats=stats)

        yield {"type": "stats", "stats": stats}

    async def stream(
        self,
        message: str,
        session_id: str | None = None,
        user: dict[str, Any] | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> AsyncGenerator[str, None]:
        async for ev in self.stream_events(
            message,
            session_id=session_id,
            user=user,
            provider_id=provider_id,
            model_id=model_id,
        ):
            if ev.get("type") == "token":
                yield ev["text"]

    async def discover_provider_models(self, provider: dict[str, Any]) -> dict[str, Any]:
        """Discover available models live from a configured LLM provider."""
        ptype = str(provider.get("provider_type", "")).strip().lower()
        base_url = str(provider.get("base_url") or "").strip().rstrip("/")
        api_key = str(provider.get("api_key") or "").strip()

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                if ptype == "ollama":
                    host = base_url or self.db.get_setting("ollama_host", "http://host.docker.internal:11434").rstrip("/")
                    resp = await client.get(f"{host}/api/tags")
                    resp.raise_for_status()
                    data = resp.json()
                    models = [
                        {
                            "model_id": m.get("name", ""),
                            "display_name": m.get("name", ""),
                            "context_window": 0,
                        }
                        for m in data.get("models", [])
                        if m.get("name")
                    ]
                    return {"reachable": True, "provider_type": ptype, "models": models}

                if ptype == "gemini":
                    if not api_key:
                        return {
                            "reachable": False,
                            "provider_type": ptype,
                            "models": [],
                            "error": "API key is required to discover Google Gemini models.",
                        }
                    endpoint = (
                        f"{base_url}/models"
                        if base_url
                        else "https://generativelanguage.googleapis.com/v1beta/models"
                    )
                    headers = {"Authorization": f"Bearer {api_key}"} if base_url else {}
                    params = {} if base_url else {"key": api_key, "pageSize": 100}
                    resp = await client.get(endpoint, headers=headers, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                    models = []
                    if "models" in data:
                        for m in data.get("models", []):
                            methods = m.get("supportedGenerationMethods") or []
                            if methods and "generateContent" not in methods:
                                continue
                            raw_name = str(m.get("name", ""))
                            mid = raw_name.removeprefix("models/")
                            mid_lower = mid.lower()
                            if not mid or any(
                                skip in mid_lower for skip in _GEMINI_HARD_EXCLUDE_TOKENS
                            ):
                                continue
                            models.append(
                                {
                                    "model_id": mid,
                                    "display_name": m.get("displayName") or mid,
                                    "context_window": int(m.get("inputTokenLimit") or 0),
                                }
                            )
                    elif "data" in data:
                        for m in data.get("data", []):
                            mid = str(m.get("id", ""))
                            if mid:
                                models.append({"model_id": mid, "display_name": mid, "context_window": 0})
                    models = _classify_and_sort_gemini_models(models)
                    return {"reachable": True, "provider_type": ptype, "models": models}

                if ptype in {"openai", "openai_compatible"}:
                    endpoint_base = base_url or "https://api.openai.com/v1"
                    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                    resp = await client.get(f"{endpoint_base}/models", headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                    models = [
                        {
                            "model_id": str(m.get("id", "")),
                            "display_name": str(m.get("id", "")),
                            "context_window": 0,
                        }
                        for m in data.get("data", [])
                        if m.get("id")
                    ]
                    models.sort(key=lambda x: x["model_id"])
                    return {"reachable": True, "provider_type": ptype, "models": models}

                if ptype == "anthropic":
                    if not api_key:
                        return {
                            "reachable": False,
                            "provider_type": ptype,
                            "models": [],
                            "error": "API key is required to discover Anthropic models.",
                        }
                    endpoint_base = base_url or "https://api.anthropic.com"
                    resp = await client.get(
                        f"{endpoint_base}/v1/models",
                        headers={
                            "x-api-key": api_key,
                            "anthropic-version": "2023-06-01",
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    models = [
                        {
                            "model_id": str(m.get("id", "")),
                            "display_name": str(m.get("display_name") or m.get("id", "")),
                            "context_window": 0,
                        }
                        for m in data.get("data", [])
                        if m.get("id")
                    ]
                    return {"reachable": True, "provider_type": ptype, "models": models}

                return {
                    "reachable": False,
                    "provider_type": ptype,
                    "models": [],
                    "error": f"Unsupported provider type '{ptype}'.",
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "reachable": False,
                "provider_type": ptype,
                "models": [],
                "error": str(exc),
            }

    async def list_ollama_models(self) -> dict[str, Any]:
        """Query the configured Ollama instance for available local models."""
        host = self.db.get_setting("ollama_host", "http://host.docker.internal:11434").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{host}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                models = [
                    {
                        "name": m.get("name", ""),
                        "size": m.get("size", 0),
                        "modified_at": m.get("modified_at", ""),
                    }
                    for m in data.get("models", [])
                ]
                return {"reachable": True, "host": host, "models": models}
        except Exception as exc:  # noqa: BLE001
            return {"reachable": False, "host": host, "models": [], "error": str(exc)}

    def get_mcp_server_details(self, server_id: str) -> dict[str, Any] | None:
        """Return full MCP server metadata, connection status, and all discovered tools with enabled flags."""
        srv = self.db.get_mcp_server(server_id)
        if not srv:
            return None
        live = next((s for s in self._server_statuses if s.id == server_id), None)
        connected_entry = next(
            (c for c in self._connected_servers.values() if c.status.id == server_id),
            None,
        )
        disabled_set = set(srv.get("disabled_tools") or [])
        tools: list[dict[str, Any]] = []
        if connected_entry is not None:
            for func in connected_entry.all_functions:
                fname = str(getattr(func, "name", ""))
                rname = _extract_remote_tool_name(func)
                t_desc = str(getattr(func, "description", "") or "").strip()
                is_enabled = fname not in disabled_set and rname not in disabled_set
                tools.append(
                    {
                        "name": rname or fname,
                        "tool_name": fname,
                        "description": t_desc,
                        "enabled": is_enabled,
                    }
                )
            tools.sort(key=lambda t: t["name"].lower())

        return {
            **srv,
            "connected": live.connected if live else False,
            "error": live.error if live else None,
            "tool_count": live.tool_count if live else 0,
            "total_tool_count": live.total_tool_count if live else len(tools),
            "tools": tools,
        }

    async def generate_mcp_description(
        self,
        server_name: str,
        tools: list[dict[str, Any]],
        *,
        server_title: str = "",
        instructions: str = "",
    ) -> str:
        """Use the active LLM client to infer a concise description for an MCP server from its name, instructions, and tools."""
        if self._client is None:
            return ""
        tool_lines = []
        for t in tools[:40]:
            tname = str(t.get("name") or t.get("tool_name") or "").strip()
            tdesc = str(t.get("description") or "").strip().replace("\n", " ")
            if len(tdesc) > 140:
                tdesc = f"{tdesc[:137]}..."
            tool_lines.append(f"- {tname}: {tdesc}" if tdesc else f"- {tname}")
        tools_block = "\n".join(tool_lines) if tool_lines else "(no tools discovered yet)"
        title_line = f"Official server title: {server_title}\n" if server_title else ""
        instr_excerpt = instructions.strip()[:800]
        instr_block = f"Server instructions excerpt:\n{instr_excerpt}\n\n" if instr_excerpt else ""
        prompt = (
            f"MCP server name: {server_name}\n"
            f"{title_line}"
            f"{instr_block}"
            f"Discovered tools ({len(tools)} total):\n{tools_block}\n\n"
            "Write a concise, technical 1-sentence description (under 180 characters) summarizing what this MCP server does. "
            "Output only the plain sentence with no quotes, prefix, or markdown."
        )
        try:
            describer = Agent(
                client=self._client,
                name="botler-mcp-describer",
                instructions="You write brief, direct technical descriptions for MCP servers based on their name and tool list.",
                tools=[],
            )
            result = await asyncio.wait_for(describer.run(prompt), timeout=20.0)
            text = str(result or "").strip().strip('"').strip("'").replace("\n", " ")
            text = " ".join(text.split())
            if len(text) > 240:
                text = f"{text[:237]}..."
            return text
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to auto-generate MCP description for '%s': %s", server_name, exc)
            return ""

    def status_dict(
        self,
        user: dict[str, Any] | None = None,
        *,
        include_all: bool = False,
    ) -> dict[str, Any]:
        visible_statuses = self._visible_server_statuses(user, include_all=include_all)
        return {
            "status": "ok" if self._agent is not None else "starting",
            "version": __version__,
            "agent_name": self.db.get_setting("agent_name", "Botler"),
            "ollama_host": self.db.get_setting("ollama_host", "http://host.docker.internal:11434"),
            "ollama_model_id": self._default_model_id or self.db.get_setting("ollama_model_id", "qwen3:8b"),
            "default_provider_id": self._default_provider_id,
            "default_model_id": self._default_model_id,
            "ollama_num_ctx": self.db.get_setting_int("ollama_num_ctx", 16384),
            "mcp_tool_mode": self.db.get_setting("mcp_tool_mode", "lazy"),
            "mcp_server_enabled": self.db.get_setting_bool("mcp_server_enabled", True),
            "active_sessions": len(self._sessions),
            "mcp_servers": [
                {
                    "id": s.id,
                    "name": s.name,
                    "url": s.url,
                    "description": s.description,
                    "enabled": s.enabled,
                    "request_timeout": s.request_timeout,
                    "auth_type": s.auth_type,
                    "auth_summary": s.auth_summary,
                    "scope": s.scope,
                    "owner_user_id": s.owner_user_id,
                    "owner_group_id": s.owner_group_id,
                    "owner_group_name": s.owner_group_name,
                    "owner_username": s.owner_username,
                    "connected": s.connected,
                    "tool_count": s.tool_count,
                    "total_tool_count": s.total_tool_count,
                    "disabled_tools": s.disabled_tools,
                    "server_title": s.server_title,
                    "server_version": s.server_version,
                    "server_description": s.server_description,
                    "website_url": s.website_url,
                    "icons": s.icons,
                    "instructions": s.instructions,
                    "error": s.error,
                }
                for s in visible_statuses
            ],
        }
