"""FastAPI ASGI server for Botler: Web UI, REST/SSE API, Admin Console, RBAC/SSO, Memory, and /mcp."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .agent_runtime import BotlerRuntime
from .auth import AuthManager, make_auth_dependencies
from .cache import BotlerCache
from .config import BootstrapSettings
from .db import BotlerDB
from .mcp_endpoint import create_mcp_server

bootstrap = BootstrapSettings()

logging.basicConfig(
    level=getattr(logging, bootstrap.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

resolved_db_url = bootstrap.resolved_database_url
db = BotlerDB(
    bootstrap.db_path if not resolved_db_url else None,
    database_url=resolved_db_url,
)
db.init_and_seed(bootstrap)

cache = BotlerCache(bootstrap.redis_url)
auth = AuthManager(db, bootstrap, cache=cache)
get_current_user, require_permission = make_auth_dependencies(auth)

runtime = BotlerRuntime(db, cache=cache)
mcp_server = create_mcp_server(runtime)
mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    host="0.0.0.0",
)

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    await runtime.start()
    async with mcp_server.session_manager.run():
        try:
            yield
        finally:
            await runtime.stop()
            cache.close()
            db.close()


app = FastAPI(
    title="Botler",
    description="General-Purpose AI Agent — Microsoft Agent Framework + Multi-Provider LLMs + MCP SDK 2.x",
    version=__version__,
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def guard_mcp_endpoint(request: Request, call_next):
    """Enforce optional authentication on /mcp, pages.admin on /api/admin/*, and prevent stale SPA JS/CSS caching."""
    path = request.url.path
    if path.startswith("/mcp"):
        if not db.get_setting_bool("mcp_server_enabled", True):
            raise HTTPException(status_code=503, detail="Botler MCP server is disabled in settings.")
        if db.get_setting_bool("mcp_require_auth", False):
            user = auth.resolve_request_user(request)
            if not user or "mcp.endpoint.use" not in user.get("permissions", []):
                raise HTTPException(status_code=401, detail="Unauthorized MCP request.")
    elif path.startswith("/api/admin/"):
        user = auth.resolve_request_user(request)
        if not user:
            return Response(
                content=json.dumps({"detail": "Authentication required."}),
                status_code=401,
                media_type="application/json",
            )
        if "pages.admin" not in user.get("permissions", []):
            return Response(
                content=json.dumps({"detail": "Access denied: requires pages.admin permission."}),
                status_code=403,
                media_type="application/json",
            )
    response = await call_next(request)
    if path in {"/", "/static/app.js", "/static/styles.css"}:
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class ProfileUpdatePayload(BaseModel):
    display_name: str = Field(default="", max_length=120)
    email: str = Field(..., min_length=3, max_length=160)
    current_password: str | None = Field(default=None, max_length=128)
    new_password: str | None = Field(default=None, max_length=128)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str | None = Field(default=None, max_length=128)
    provider_id: str | None = Field(default=None, max_length=128)
    model_id: str | None = Field(default=None, max_length=256)


class LLMProviderPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    provider_type: str = Field(
        default="gemini",
        pattern="^(ollama|gemini|openai|anthropic|openai_compatible)$",
    )
    scope: str = Field(default="user", pattern="^(global|group|user)$")
    owner_group_id: str | None = None
    base_url: str = ""
    api_key: str | None = None
    clear_api_key: bool = False
    default_model: str = ""
    enabled: bool = True
    is_default: bool = False


class LLMModelPayload(BaseModel):
    model_id: str = Field(..., min_length=1, max_length=256)
    display_name: str = ""
    scope: str = Field(default="inherit", pattern="^(inherit|global|group|user)$")
    owner_group_id: str | None = None
    context_window: int = Field(default=0, ge=0, le=10_000_000)
    enabled: bool = True


class SettingsUpdateRequest(BaseModel):
    updates: dict[str, str]
    reload_runtime: bool = True


class MCPServerPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    url: str = Field(..., min_length=1)
    description: str = ""
    enabled: bool = True
    request_timeout: float = 30.0
    scope: str = Field(default="global", pattern="^(global|group|user)$")
    owner_group_id: str | None = None
    auth_type: str = Field(
        default="none",
        pattern="^(none|bearer|api_key|basic|custom_headers|oauth2_client_credentials)$",
    )
    auth_config: dict[str, Any] = Field(default_factory=dict)
    clear_auth_secret: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    disabled_tools: list[str] = Field(default_factory=list)


class MCPServerTogglePayload(BaseModel):
    enabled: bool


class UserCreatePayload(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    email: str = Field(..., min_length=3, max_length=128)
    display_name: str = ""
    password: str = ""
    is_active: bool = True
    role_ids: list[str] = Field(default_factory=list)
    group_ids: list[str] = Field(default_factory=list)


class UserUpdatePayload(BaseModel):
    display_name: str | None = None
    email: str | None = None
    password: str | None = None
    is_active: bool | None = None
    role_ids: list[str] | None = None
    group_ids: list[str] | None = None


class RolePayload(BaseModel):
    code: str = Field(default="", max_length=80)
    name: str = Field(..., min_length=2, max_length=64)
    description: str = ""
    permissions: list[str] = Field(default_factory=list)
    user_ids: list[str] | None = None
    group_ids: list[str] | None = None


class PermissionPayload(BaseModel):
    code: str = Field(..., min_length=2, max_length=80)
    display_name: str = Field(default="", max_length=120)
    category: str = Field(default="custom", max_length=40)
    description: str = Field(default="", max_length=400)
    role_ids: list[str] | None = None


class GroupPayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=64)
    description: str = ""
    sso_group_claim: str = ""
    role_ids: list[str] = Field(default_factory=list)
    parent_group_ids: list[str] = Field(default_factory=list)


class SSOProviderPayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=64)
    provider_type: str = "oidc"
    issuer_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    scopes: str = "openid profile email groups"
    group_claim: str = "groups"
    auto_provision: bool = True
    default_role_id: str | None = None
    enabled: bool = False


class MemoryPayload(BaseModel):
    scope: str = Field(default="global", pattern="^(global|group|user)$")
    owner_group_id: str | None = None
    category: str = Field(default="general", max_length=64)
    key: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1)
    tags: list[str] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)


class SkillPayload(BaseModel):
    slug: str = Field(..., min_length=1, max_length=63)
    name: str = Field(..., min_length=1, max_length=100)
    description: str = ""
    instructions: str = Field(..., min_length=1)
    allowed_mcp_servers: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    scope: str = Field(default="user", pattern="^(global|group|user)$")
    owner_group_id: str | None = None
    auto_apply: bool = False
    enabled: bool = True


class PluginBundlePayload(BaseModel):
    """Portable Botler Plugin manifest bundling skills and optional remote/Botler-Bridge MCP servers."""

    name: str = Field(default="Imported Plugin", max_length=100)
    scope: str = Field(default="user", pattern="^(global|group|user)$")
    owner_group_id: str | None = None
    skills: list[SkillPayload] = Field(default_factory=list)
    mcp_servers: list[MCPServerPayload] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Web UI & Health
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index() -> HTMLResponse:
    return HTMLResponse(content=(STATIC_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    info = runtime.status_dict(include_all=True)
    connected = sum(1 for s in info["mcp_servers"] if s["connected"])
    return {
        "status": info["status"],
        "agent": info["agent_name"],
        "model": info["ollama_model_id"],
        "worker_pid": os.getpid(),
        "db_backend": db.backend,
        "db_ok": db.ping(),
        "cache_backend": cache.backend,
        "cache_ok": cache.ping(),
        "mcp_connected": connected,
        "mcp_total": len(info["mcp_servers"]),
    }


# ---------------------------------------------------------------------------
# Authentication & SSO
# ---------------------------------------------------------------------------
@app.get("/api/auth/me")
async def auth_me(request: Request) -> dict[str, Any]:
    user = auth.resolve_request_user(request)
    providers = [
        {"id": p["id"], "name": p["name"], "provider_type": p["provider_type"]}
        for p in db.list_sso_providers()
        if p["enabled"]
    ]
    return {
        "authenticated": user is not None,
        "auth_mode": db.get_setting("auth_mode", "local"),
        "default_theme": db.get_setting("default_theme", "dark"),
        "agent_name": db.get_setting("agent_name", "Botler"),
        "version": __version__,
        "sso_providers": providers,
        "user": user,
    }


@app.post("/api/auth/login")
async def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    if db.get_setting("auth_mode", "local") == "sso_required":
        raise HTTPException(status_code=403, detail="Local password login is disabled; use SSO.")
    user = auth.authenticate_local(req.identifier, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    auth.set_session_cookie(response, user["id"], secure=is_https)
    return {"user": user}


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> dict[str, bool]:
    auth.clear_session_cookie(response)
    return {"ok": True}


@app.put("/api/auth/profile")
async def auth_update_profile(
    payload: ProfileUpdatePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Self-service profile update: display name, email, and optional local password only."""
    try:
        updated = db.update_self_profile(
            user["id"],
            display_name=payload.display_name,
            email=payload.email,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
        return {"user": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/auth/sso/{provider_id}/login")
async def sso_login(provider_id: str, request: Request) -> RedirectResponse:
    callback_url = str(request.url_for("sso_callback", provider_id=provider_id))
    auth_url = await auth.build_oidc_authorize_url(provider_id, callback_url)
    return RedirectResponse(url=auth_url)


@app.get("/api/auth/sso/{provider_id}/callback", name="sso_callback")
async def sso_callback(provider_id: str, code: str, state: str, request: Request) -> RedirectResponse:
    callback_url = str(request.url_for("sso_callback", provider_id=provider_id))
    user = await auth.handle_oidc_callback(provider_id, code, state, callback_url)
    resp = RedirectResponse(url="/")
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    auth.set_session_cookie(resp, user["id"], secure=is_https)
    return resp


# ---------------------------------------------------------------------------
# Runtime Status, Ollama Models, Chat & Sessions
# ---------------------------------------------------------------------------
def _can_manage_all_mcps(user: dict[str, Any]) -> bool:
    perms = set(user.get("permissions", []))
    return "mcp.servers.manage_all" in perms or "mcp.servers.manage" in perms


def _can_manage_own_mcps(user: dict[str, Any]) -> bool:
    perms = set(user.get("permissions", []))
    return "mcp.servers.manage_own" in perms or _can_manage_all_mcps(user)


def _require_mcp_write_perm(user: dict[str, Any]) -> None:
    if not _can_manage_own_mcps(user):
        raise HTTPException(
            status_code=403,
            detail="Missing permission: mcp.servers.manage_own",
        )


def _assert_can_edit_mcp_server(server: dict[str, Any], user: dict[str, Any]) -> None:
    if _can_manage_all_mcps(user):
        return
    if (
        _can_manage_own_mcps(user)
        and server.get("scope") == "user"
        and server.get("owner_user_id") == user["id"]
    ):
        return
    raise HTTPException(
        status_code=403,
        detail="You can only modify your own personal MCP servers.",
    )


def _prepare_scoped_mcp_payload(
    req: MCPServerPayload,
    user: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    is_admin = _can_manage_all_mcps(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires mcp.servers.manage_all to publish global or group MCP servers.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = (
            existing.get("owner_user_id")
            if is_admin and existing and existing.get("owner_user_id")
            else user["id"]
        )
        data["owner_group_id"] = None
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
    return data


async def _create_mcp_server_impl(req: MCPServerPayload, user: dict[str, Any]) -> dict[str, Any]:
    _require_mcp_write_perm(user)
    data = _prepare_scoped_mcp_payload(req, user)
    needs_auto_desc = not req.description.strip()
    try:
        srv = db.upsert_mcp_server(data, actor=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runtime.reload()
    auto_described = False
    description_source = "user" if not needs_auto_desc else "none"
    if needs_auto_desc:
        details = runtime.get_mcp_server_details(srv["id"])
        if details and str(details.get("description") or "").strip():
            description_source = "mcp_server"
        else:
            tools = details.get("tools", []) if details else []
            generated = await runtime.generate_mcp_description(
                srv["name"],
                tools,
                server_title=str(details.get("server_title") or "") if details else "",
                instructions=str(details.get("instructions") or "") if details else "",
            )
            if generated:
                updated = db.update_mcp_server_description(srv["id"], generated, actor=user["username"])
                if updated:
                    srv = updated
                    auto_described = True
                    description_source = "ai"
                    await runtime.reload()
    final_details = runtime.get_mcp_server_details(srv["id"]) or srv
    final_details["can_edit"] = True
    return {
        "server": final_details,
        "auto_described": auto_described,
        "description_source": description_source,
    }


async def _update_mcp_server_impl(
    server_id: str, req: MCPServerPayload, user: dict[str, Any]
) -> dict[str, Any]:
    _require_mcp_write_perm(user)
    existing = db.get_mcp_server(server_id, include_secret=False)
    if not existing:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    _assert_can_edit_mcp_server(existing, user)
    data = _prepare_scoped_mcp_payload(req, user, existing=existing)
    try:
        srv = db.upsert_mcp_server(data, actor=user["username"], server_id=server_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runtime.reload()
    final_details = runtime.get_mcp_server_details(srv["id"]) or srv
    final_details["can_edit"] = True
    return {"server": final_details}


async def _toggle_mcp_server_impl(
    server_id: str, req: MCPServerTogglePayload, user: dict[str, Any]
) -> dict[str, Any]:
    _require_mcp_write_perm(user)
    existing = db.get_mcp_server(server_id, include_secret=False)
    if not existing:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    _assert_can_edit_mcp_server(existing, user)
    srv = db.set_mcp_server_enabled(server_id, req.enabled, actor=user["username"])
    if not srv:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    await runtime.reload()
    final_details = runtime.get_mcp_server_details(server_id) or srv
    final_details["can_edit"] = True
    return {"server": final_details}


async def _delete_mcp_server_impl(server_id: str, user: dict[str, Any]) -> dict[str, bool]:
    _require_mcp_write_perm(user)
    existing = db.get_mcp_server(server_id, include_secret=False)
    if not existing:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    _assert_can_edit_mcp_server(existing, user)
    deleted = db.delete_mcp_server(server_id, actor=user["username"])
    await runtime.reload()
    return {"deleted": deleted}


def _list_scoped_mcp_servers_impl(user: dict[str, Any], *, include_all_if_admin: bool = True) -> dict[str, Any]:
    is_admin = _can_manage_all_mcps(user)
    group_ids = [g["id"] for g in user.get("groups", [])]
    live = {s.id: s for s in runtime.server_statuses}
    servers = []
    for srv in db.list_mcp_servers(
        user_id=user["id"],
        group_ids=group_ids,
        include_all=(is_admin and include_all_if_admin),
        include_secret=False,
    ):
        st = live.get(srv["id"])
        srv["connected"] = st.connected if st else False
        srv["tool_count"] = st.tool_count if st else 0
        srv["error"] = st.error if st else None
        if not srv.get("can_edit"):
            srv = {k: v for k, v in srv.items() if k not in {"headers", "auth_config"}}
        servers.append(srv)
    return {
        "servers": servers,
        "groups": _visible_groups_for_user(user),
        "can_manage_all": is_admin,
        "can_manage_own": _can_manage_own_mcps(user),
    }


@app.get("/api/status")
async def api_status(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    await runtime.sync_if_stale()
    return runtime.status_dict(user=user)


@app.get("/api/mcp-servers")
async def api_list_mcp_servers(
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    perms = set(user.get("permissions", []))
    if not ({"pages.mcp", "mcp.servers.view", "pages.admin"} & perms):
        raise HTTPException(status_code=403, detail="Access denied: requires pages.mcp or mcp.servers.view permission.")
    return _list_scoped_mcp_servers_impl(user, include_all_if_admin=True)


@app.post("/api/mcp-servers", status_code=status.HTTP_201_CREATED)
async def api_create_mcp_server(
    req: MCPServerPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _create_mcp_server_impl(req, user)


@app.get("/api/mcp-servers/{server_id}")
async def api_get_mcp_server_details(
    server_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    perms = set(user.get("permissions", []))
    if not ({"pages.mcp", "mcp.servers.view", "pages.admin"} & perms):
        raise HTTPException(status_code=403, detail="Access denied: requires pages.mcp permission.")
    details = runtime.get_mcp_server_details(server_id)
    if not details:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    is_admin = _can_manage_all_mcps(user)
    group_ids = [g["id"] for g in user.get("groups", [])]
    if not db._mcp_server_visible_to(details, user["id"], group_ids, include_all=is_admin):
        raise HTTPException(status_code=403, detail="You do not have access to this MCP server.")
    can_edit = is_admin or (
        _can_manage_own_mcps(user)
        and details.get("scope") == "user"
        and details.get("owner_user_id") == user["id"]
    )
    details["can_edit"] = can_edit
    if not can_edit:
        details = {k: v for k, v in details.items() if k not in {"headers", "auth_config"}}
    return {"server": details}


@app.put("/api/mcp-servers/{server_id}")
async def api_update_mcp_server(
    server_id: str,
    req: MCPServerPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _update_mcp_server_impl(server_id, req, user)


@app.patch("/api/mcp-servers/{server_id}/toggle")
async def api_toggle_mcp_server(
    server_id: str,
    req: MCPServerTogglePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _toggle_mcp_server_impl(server_id, req, user)


@app.delete("/api/mcp-servers/{server_id}")
async def api_delete_mcp_server(
    server_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    return await _delete_mcp_server_impl(server_id, user)


@app.get("/api/ollama/models")
async def api_ollama_models(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return await runtime.list_ollama_models()


@app.get("/api/sessions")
async def api_list_sessions(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"sessions": db.list_sessions(user["id"])}


@app.get("/api/sessions/{session_id}/messages")
async def api_session_messages(
    session_id: str, _user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    return {"messages": db.get_session_messages(session_id)}


@app.delete("/api/sessions/{session_id}")
async def api_delete_session(
    session_id: str, _user: dict[str, Any] = Depends(require_permission("chat.sessions.manage"))
) -> dict[str, Any]:
    return {"session_id": session_id, "removed": runtime.reset_session(session_id)}


def _format_llm_error(exc: Exception, model_id: str, timeout_sec: float) -> str:
    """Translate raw LLM SDK exceptions into concise, actionable user-facing messages."""
    model_label = model_id or "the selected model"
    timeout_label = f"{int(round(timeout_sec))}s"

    # Inspect the exception chain and tuple args (e.g. ServiceResponseException('...', ReadTimeout('')))
    chain: list[Any] = []
    seen: set[int] = set()
    queue: list[Any] = [exc]
    while queue:
        cur = queue.pop(0)
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        chain.append(cur)
        if isinstance(cur, BaseException):
            if cur.__cause__ is not None:
                queue.append(cur.__cause__)
            if cur.__context__ is not None:
                queue.append(cur.__context__)
            for arg in cur.args:
                if isinstance(arg, BaseException):
                    queue.append(arg)

    combined = " ".join(f"{type(item).__name__}: {item}" for item in chain)
    lower = combined.lower()

    is_timeout = any(
        isinstance(item, TimeoutError)
        or "timeout" in type(item).__name__.lower()
        for item in chain
        if isinstance(item, BaseException)
    ) or any(tok in lower for tok in ("readtimeout", "connecttimeout", "pooltimeout", "timed out"))

    if is_timeout:
        return (
            f"Timed out after {timeout_label} waiting for '{model_label}'. "
            "The model may be experiencing high demand or still processing a complex prompt — "
            "try again, switch to a faster model (e.g. gemini-flash-lite-latest), or raise "
            "'llm_request_timeout' in Admin -> Settings -> Inference."
        )

    if any(tok in lower for tok in ("503", "unavailable", "high demand", "overloaded")):
        return (
            f"Model '{model_label}' is temporarily overloaded (503 UNAVAILABLE). "
            "Try again shortly or switch to another model (e.g. gemini-flash-lite-latest)."
        )

    if any(tok in lower for tok in ("429", "resource_exhausted", "rate limit", "quota")):
        return (
            f"Rate limit or quota exceeded (429) for '{model_label}'. "
            "Wait a moment or switch to another model."
        )

    if any(
        tok in lower
        for tok in ("401", "403", "api_key_invalid", "invalid api key", "unauthorized", "permission_denied")
    ):
        return (
            f"Authentication failed for '{model_label}'. "
            "Verify your provider API key and permissions in Models & Providers."
        )

    if any(tok in lower for tok in ("404", "not_found", "model not found", "is not found for api version")):
        return f"Model '{model_label}' was not found or is unavailable on this provider."

    return str(exc)


@app.post("/api/chat")
async def api_chat(
    req: ChatRequest, user: dict[str, Any] = Depends(require_permission("chat.use"))
) -> dict[str, Any]:
    await runtime.sync_if_stale()
    resolved_model_id = req.model_id or runtime._default_model_id
    try:
        result = await runtime.run(
            req.message,
            session_id=req.session_id,
            user=user,
            provider_id=req.provider_id,
            model_id=req.model_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Chat error")
        timeout_sec = db.get_setting_float("llm_request_timeout", 45.0)
        raise HTTPException(
            status_code=502,
            detail=_format_llm_error(exc, resolved_model_id, timeout_sec),
        ) from exc
    return {
        "reply": str(result),
        "session_id": req.session_id,
        "provider_id": req.provider_id or runtime._default_provider_id,
        "model": resolved_model_id,
    }


@app.post("/api/chat/stream")
async def api_chat_stream(
    req: ChatRequest, user: dict[str, Any] = Depends(require_permission("chat.stream"))
) -> StreamingResponse:
    await runtime.sync_if_stale()
    # Validate provider/model access before starting SSE stream so HTTP 400/403 is returned cleanly
    try:
        _, _, resolved_model_id = runtime.resolve_target_agent(
            user, provider_id=req.provider_id, model_id=req.model_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def event_stream() -> AsyncGenerator[str, None]:
        final_stats: dict[str, Any] | None = None
        try:
            async for ev in runtime.stream_events(
                req.message,
                session_id=req.session_id,
                user=user,
                provider_id=req.provider_id,
                model_id=req.model_id,
            ):
                if ev.get("type") == "token":
                    yield f"data: {json.dumps({'token': ev['text']})}\n\n"
                elif ev.get("type") == "thinking":
                    yield f"data: {json.dumps({'thinking': ev['text']})}\n\n"
                elif ev.get("type") == "status":
                    yield f"data: {json.dumps({'status': ev.get('message', ''), 'stage': ev.get('stage', '')})}\n\n"
                elif ev.get("type") == "stats":
                    final_stats = ev.get("stats")
            yield f"data: {json.dumps({'done': True, 'stats': final_stats})}\n\n"
        except Exception as exc:  # noqa: BLE001
            logger.exception("Streaming error")
            timeout_sec = db.get_setting_float("llm_request_timeout", 45.0)
            msg = _format_llm_error(exc, resolved_model_id, timeout_sec)
            yield f"data: {json.dumps({'error': msg})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Multi-Provider LLM Registry & Model Catalog (Global / Group / Personal)
# ---------------------------------------------------------------------------
def _can_manage_all_llms(user: dict[str, Any]) -> bool:
    return "llm.providers.manage_all" in user.get("permissions", [])


def _can_view_all_groups(user: dict[str, Any]) -> bool:
    return "groups.view_all" in user.get("permissions", [])


def _visible_groups_for_user(user: dict[str, Any]) -> list[dict[str, str]]:
    """Return all groups if the user holds groups.view_all, otherwise only their own direct + nested groups."""
    groups = db.list_groups() if _can_view_all_groups(user) else (user.get("groups") or [])
    return [{"id": g["id"], "name": g["name"]} for g in groups]


def _assert_can_target_group(user: dict[str, Any], group_id: str | None) -> None:
    """Enforce that a user may only target a group they belong to unless they hold groups.view_all."""
    if not group_id:
        raise HTTPException(status_code=400, detail="Select a target group for group-scoped items.")
    all_groups = db.list_groups()
    if not any(g["id"] == group_id for g in all_groups):
        raise HTTPException(status_code=400, detail="Selected target group does not exist.")
    if _can_view_all_groups(user):
        return
    user_group_ids = {g["id"] for g in user.get("groups", [])}
    if group_id not in user_group_ids:
        raise HTTPException(
            status_code=403,
            detail="You do not have access to the selected group. Only members or users with groups.view_all can target it.",
        )


def _require_llm_write_perm(user: dict[str, Any]) -> None:
    perms = set(user.get("permissions", []))
    if "llm.providers.manage_own" not in perms and "llm.providers.manage_all" not in perms:
        raise HTTPException(
            status_code=403,
            detail="Missing permission: llm.providers.manage_own",
        )


def _assert_can_edit_provider(provider: dict[str, Any], user: dict[str, Any]) -> None:
    if _can_manage_all_llms(user):
        return
    if provider.get("scope") == "user" and provider.get("owner_user_id") == user["id"]:
        return
    raise HTTPException(
        status_code=403,
        detail="You can only modify your own personal LLM providers.",
    )


@app.get("/api/llm/models")
async def api_list_llm_models(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    group_ids = [g["id"] for g in user.get("groups", [])]
    models = db.list_accessible_models(
        user_id=user["id"],
        group_ids=group_ids,
        include_all=False,
    )
    return {
        "models": models,
        "default_provider_id": runtime._default_provider_id,
        "default_model_id": runtime._default_model_id,
    }


@app.get("/api/llm/providers")
async def api_list_llm_providers(user: dict[str, Any] = Depends(require_permission("pages.models"))) -> dict[str, Any]:
    is_admin = _can_manage_all_llms(user)
    group_ids = [g["id"] for g in user.get("groups", [])]
    providers = db.list_llm_providers(
        user_id=user["id"],
        group_ids=group_ids,
        include_all=is_admin,
        only_enabled=False,
        include_secret=False,
    )
    return {
        "providers": providers,
        "groups": _visible_groups_for_user(user),
        "can_manage_all": is_admin,
        "can_manage_own": "llm.providers.manage_own" in user.get("permissions", []) or is_admin,
    }


@app.post("/api/llm/providers", status_code=status.HTTP_201_CREATED)
async def api_create_llm_provider(
    req: LLMProviderPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _require_llm_write_perm(user)
    is_admin = _can_manage_all_llms(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires llm.providers.manage_all to publish global or group LLM providers.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = user["id"]
        data["owner_group_id"] = None
        data["is_default"] = False
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
        data["is_default"] = False

    try:
        provider = db.upsert_llm_provider(data, actor=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if provider.get("is_default"):
        await runtime.reload()
    return {"provider": provider}


@app.put("/api/llm/providers/{provider_id}")
async def api_update_llm_provider(
    provider_id: str,
    req: LLMProviderPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _require_llm_write_perm(user)
    existing = db.get_llm_provider(provider_id, include_secret=False)
    if not existing:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    _assert_can_edit_provider(existing, user)

    is_admin = _can_manage_all_llms(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires llm.providers.manage_all to publish global or group LLM providers.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = existing.get("owner_user_id") or user["id"]
        data["owner_group_id"] = None
        data["is_default"] = False
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
        data["is_default"] = False

    try:
        provider = db.upsert_llm_provider(data, actor=user["username"], provider_id=provider_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runtime.invalidate_provider_cache(provider_id)
    if provider.get("is_default") or existing.get("is_default"):
        await runtime.reload()
    return {"provider": provider}


@app.delete("/api/llm/providers/{provider_id}")
async def api_delete_llm_provider(
    provider_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    _require_llm_write_perm(user)
    existing = db.get_llm_provider(provider_id, include_secret=False)
    if not existing:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    _assert_can_edit_provider(existing, user)
    deleted = db.delete_llm_provider(provider_id, actor=user["username"])
    await runtime.invalidate_provider_cache(provider_id)
    if existing.get("is_default"):
        await runtime.reload()
    return {"deleted": deleted}


@app.post("/api/llm/providers/{provider_id}/discover")
async def api_discover_llm_provider_models(
    provider_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    provider = db.get_llm_provider(provider_id, include_secret=True)
    if not provider:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    is_admin = _can_manage_all_llms(user)
    group_ids = [g["id"] for g in user.get("groups", [])]
    if not db._provider_visible_to(provider, user["id"], group_ids, include_all=is_admin):
        raise HTTPException(status_code=403, detail="You do not have access to this LLM provider.")
    return await runtime.discover_provider_models(provider)


@app.post("/api/llm/providers/{provider_id}/models", status_code=status.HTTP_201_CREATED)
async def api_upsert_llm_model(
    provider_id: str,
    req: LLMModelPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _require_llm_write_perm(user)
    provider = db.get_llm_provider(provider_id, include_secret=False)
    if not provider:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    _assert_can_edit_provider(provider, user)

    is_admin = _can_manage_all_llms(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires llm.providers.manage_all to publish global or group-scoped models.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = user["id"]
        data["owner_group_id"] = None
    elif req.scope in {"inherit", "global"}:
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None

    try:
        model = db.upsert_llm_model(provider_id, data, actor=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": model}


@app.put("/api/llm/providers/{provider_id}/models/{model_row_id}")
async def api_update_llm_model(
    provider_id: str,
    model_row_id: str,
    req: LLMModelPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _require_llm_write_perm(user)
    provider = db.get_llm_provider(provider_id, include_secret=False)
    if not provider:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    _assert_can_edit_provider(provider, user)

    is_admin = _can_manage_all_llms(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires llm.providers.manage_all to publish global or group-scoped models.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = user["id"]
        data["owner_group_id"] = None
    elif req.scope in {"inherit", "global"}:
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None

    try:
        model = db.upsert_llm_model(
            provider_id, data, actor=user["username"], model_row_id=model_row_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": model}


@app.delete("/api/llm/providers/{provider_id}/models/{model_row_id}")
async def api_delete_llm_model(
    provider_id: str,
    model_row_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    _require_llm_write_perm(user)
    provider = db.get_llm_provider(provider_id, include_secret=False)
    if not provider:
        raise HTTPException(status_code=404, detail="LLM provider not found.")
    _assert_can_edit_provider(provider, user)
    return {"deleted": db.delete_llm_model(model_row_id, actor=user["username"])}


# ---------------------------------------------------------------------------
# Memory Vault
# ---------------------------------------------------------------------------
@app.get("/api/memories")
async def api_list_memories(
    q: str = "",
    scope: str = "",
    user: dict[str, Any] = Depends(require_permission("memory.read")),
) -> dict[str, Any]:
    if "pages.memory" not in user.get("permissions", []):
        raise HTTPException(status_code=403, detail="Access denied: requires pages.memory permission.")
    can_manage_all = "memory.manage_all" in user.get("permissions", [])
    group_ids = [g["id"] for g in user.get("groups", [])]
    items = db.list_memories(
        user_id=user["id"],
        group_ids=group_ids,
        scope=scope or None,
        query=q or None,
        include_all=can_manage_all,
    )
    return {
        "memories": items,
        "groups": _visible_groups_for_user(user),
        "can_manage_all": can_manage_all,
    }


@app.post("/api/memories", status_code=status.HTTP_201_CREATED)
async def api_create_memory(
    req: MemoryPayload, user: dict[str, Any] = Depends(require_permission("memory.write"))
) -> dict[str, Any]:
    can_manage_all = "memory.manage_all" in user.get("permissions", [])
    if req.scope == "global" and not can_manage_all:
        raise HTTPException(status_code=403, detail="Requires memory.manage_all for global memories.")
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)
    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = user["id"]
        data["owner_group_id"] = None
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
    return {"memory": db.upsert_memory(data, actor=user["username"])}


@app.put("/api/memories/{memory_id}")
async def api_update_memory(
    memory_id: str,
    req: MemoryPayload,
    user: dict[str, Any] = Depends(require_permission("memory.write")),
) -> dict[str, Any]:
    existing = db.get_memory(memory_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Memory not found.")
    can_manage_all = "memory.manage_all" in user.get("permissions", [])
    user_group_ids = {g["id"] for g in user.get("groups", [])}
    if not can_manage_all:
        owns_existing = existing.get("scope") == "user" and existing.get("owner_user_id") == user["id"]
        in_existing_group = existing.get("scope") == "group" and existing.get("owner_group_id") in user_group_ids
        if not (owns_existing or in_existing_group):
            raise HTTPException(status_code=403, detail="You can only edit your own personal or group memories.")
        if req.scope == "global":
            raise HTTPException(status_code=403, detail="Requires memory.manage_all for global memories.")
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)
    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = existing.get("owner_user_id") if can_manage_all and existing.get("owner_user_id") else user["id"]
        data["owner_group_id"] = None
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
    return {"memory": db.upsert_memory(data, actor=user["username"], memory_id=memory_id)}


@app.delete("/api/memories/{memory_id}")
async def api_delete_memory(
    memory_id: str, user: dict[str, Any] = Depends(require_permission("memory.write"))
) -> dict[str, bool]:
    existing = db.get_memory(memory_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Memory not found.")
    can_manage_all = "memory.manage_all" in user.get("permissions", [])
    user_group_ids = {g["id"] for g in user.get("groups", [])}
    owns_existing = existing.get("scope") == "user" and existing.get("owner_user_id") == user["id"]
    in_existing_group = existing.get("scope") == "group" and existing.get("owner_group_id") in user_group_ids
    if not can_manage_all and not (owns_existing or in_existing_group):
        raise HTTPException(status_code=403, detail="You can only delete your own personal or group memories.")
    return {"deleted": db.delete_memory(memory_id, actor=user["username"])}


# ---------------------------------------------------------------------------
# Skills & Declarative Plugin Bundles (Global / Group / User)
# ---------------------------------------------------------------------------
def _can_manage_all_skills(user: dict[str, Any]) -> bool:
    return "skills.manage_all" in user.get("permissions", [])


def _can_manage_own_skills(user: dict[str, Any]) -> bool:
    perms = set(user.get("permissions", []))
    return "skills.manage_own" in perms or "skills.manage_all" in perms


def _prepare_scoped_skill_payload(
    req: SkillPayload,
    user: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    is_admin = _can_manage_all_skills(user)
    if req.scope in {"global", "group"} and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Requires skills.manage_all to publish global or group skills.",
        )
    if req.scope == "group":
        _assert_can_target_group(user, req.owner_group_id)

    data = req.model_dump()
    if req.scope == "user":
        data["owner_user_id"] = (
            existing.get("owner_user_id")
            if is_admin and existing and existing.get("owner_user_id")
            else user["id"]
        )
        data["owner_group_id"] = None
    elif req.scope == "global":
        data["owner_user_id"] = None
        data["owner_group_id"] = None
    else:
        data["owner_user_id"] = None
    return data


@app.get("/api/skills")
async def api_list_skills(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    perms = set(user.get("permissions", []))
    if not ({"pages.skills", "pages.chat", "pages.admin"} & perms):
        raise HTTPException(status_code=403, detail="Access denied: requires pages.skills permission.")
    is_admin = _can_manage_all_skills(user)
    group_ids = [g["id"] for g in user.get("groups", [])]
    skills = db.list_skills(
        user_id=user["id"],
        group_ids=group_ids,
        include_all=is_admin,
        only_enabled=False,
    )
    return {
        "skills": skills,
        "groups": _visible_groups_for_user(user),
        "can_manage_all": is_admin,
        "can_manage_own": _can_manage_own_skills(user),
    }


@app.post("/api/skills", status_code=status.HTTP_201_CREATED)
async def api_create_skill(
    req: SkillPayload, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    if not _can_manage_own_skills(user):
        raise HTTPException(status_code=403, detail="Missing permission: skills.manage_own")
    data = _prepare_scoped_skill_payload(req, user)
    try:
        skill = db.upsert_skill(data, actor=user["username"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    skill["can_edit"] = True
    return {"skill": skill}


@app.put("/api/skills/{skill_id}")
async def api_update_skill(
    skill_id: str, req: SkillPayload, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    if not _can_manage_own_skills(user):
        raise HTTPException(status_code=403, detail="Missing permission: skills.manage_own")
    existing = db.get_skill(skill_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Skill not found.")
    if not _can_manage_all_skills(user) and not (
        existing.get("scope") == "user" and existing.get("owner_user_id") == user["id"]
    ):
        raise HTTPException(status_code=403, detail="You can only edit your own personal skills.")
    data = _prepare_scoped_skill_payload(req, user, existing=existing)
    try:
        skill = db.upsert_skill(data, actor=user["username"], skill_id=skill_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    skill["can_edit"] = True
    return {"skill": skill}


@app.delete("/api/skills/{skill_id}")
async def api_delete_skill(
    skill_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not _can_manage_own_skills(user):
        raise HTTPException(status_code=403, detail="Missing permission: skills.manage_own")
    existing = db.get_skill(skill_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Skill not found.")
    if not _can_manage_all_skills(user) and not (
        existing.get("scope") == "user" and existing.get("owner_user_id") == user["id"]
    ):
        raise HTTPException(status_code=403, detail="You can only delete your own personal skills.")
    return {"deleted": db.delete_skill(skill_id, actor=user["username"])}


@app.post("/api/skills/import-bundle", status_code=status.HTTP_201_CREATED)
async def api_import_plugin_bundle(
    req: PluginBundlePayload, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """Import a declarative Botler Plugin JSON bundle (skills + optional remote/Botler-Bridge MCP servers)."""
    if not req.skills and not req.mcp_servers:
        raise HTTPException(status_code=400, detail="Plugin bundle must include at least one skill or MCP server.")

    imported_skills = []
    imported_mcps = []

    if req.skills:
        if not _can_manage_own_skills(user):
            raise HTTPException(status_code=403, detail="Missing permission: skills.manage_own")
        for sk in req.skills:
            sk_copy = sk.model_copy(update={"scope": req.scope, "owner_group_id": req.owner_group_id})
            data = _prepare_scoped_skill_payload(sk_copy, user)
            try:
                imported_skills.append(db.upsert_skill(data, actor=user["username"]))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    if req.mcp_servers:
        _require_mcp_write_perm(user)
        for srv in req.mcp_servers:
            srv_copy = srv.model_copy(update={"scope": req.scope, "owner_group_id": req.owner_group_id})
            data = _prepare_scoped_mcp_payload(srv_copy, user)
            try:
                imported_mcps.append(db.upsert_mcp_server(data, actor=user["username"]))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        await runtime.reload()

    db.log_audit(
        user["username"],
        "plugin.import",
        req.name,
        {"skills": len(imported_skills), "mcp_servers": len(imported_mcps), "scope": req.scope},
    )
    return {"name": req.name, "skills": imported_skills, "mcp_servers": imported_mcps}


# ---------------------------------------------------------------------------
# Admin: Settings & MCP Servers
# ---------------------------------------------------------------------------
@app.get("/api/admin/settings")
async def admin_list_settings(
    _user: dict[str, Any] = Depends(require_permission("settings.view")),
) -> dict[str, Any]:
    return {"settings": db.list_settings(include_secrets=False)}


@app.put("/api/admin/settings")
async def admin_update_settings(
    req: SettingsUpdateRequest,
    user: dict[str, Any] = Depends(require_permission("settings.manage")),
) -> dict[str, Any]:
    db.update_settings(req.updates, actor=user["username"])
    if req.reload_runtime:
        await runtime.reload()
    return {"settings": db.list_settings(include_secrets=False), "status": runtime.status_dict()}


@app.get("/api/admin/mcp-servers")
async def admin_list_mcp_servers(
    user: dict[str, Any] = Depends(require_permission("mcp.servers.view")),
) -> dict[str, Any]:
    return _list_scoped_mcp_servers_impl(user, include_all_if_admin=True)


@app.post("/api/admin/mcp-servers", status_code=status.HTTP_201_CREATED)
async def admin_create_mcp_server(
    req: MCPServerPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _create_mcp_server_impl(req, user)


@app.put("/api/admin/mcp-servers/{server_id}")
async def admin_update_mcp_server(
    server_id: str,
    req: MCPServerPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _update_mcp_server_impl(server_id, req, user)


@app.patch("/api/admin/mcp-servers/{server_id}/toggle")
async def admin_toggle_mcp_server(
    server_id: str,
    req: MCPServerTogglePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await _toggle_mcp_server_impl(server_id, req, user)


@app.delete("/api/admin/mcp-servers/{server_id}")
async def admin_delete_mcp_server(
    server_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    return await _delete_mcp_server_impl(server_id, user)


@app.post("/api/admin/mcp-servers/reload")
async def admin_reload_mcp_servers(
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not _can_manage_all_mcps(user):
        raise HTTPException(status_code=403, detail="Requires mcp.servers.manage_all to reload all MCP servers.")
    await runtime.reload()
    db.log_audit(user["username"], "mcp_server.reload", "all", {})
    return runtime.status_dict(user=user, include_all=True)


# ---------------------------------------------------------------------------
# Admin: IAM (Users, Roles, Permissions, Groups, SSO, Audit Log)
# ---------------------------------------------------------------------------
@app.get("/api/admin/users")
async def admin_list_users(_user: dict[str, Any] = Depends(require_permission("users.view"))) -> dict[str, Any]:
    return {"users": db.list_users()}


@app.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
async def admin_create_user(
    req: UserCreatePayload, user: dict[str, Any] = Depends(require_permission("users.manage"))
) -> dict[str, Any]:
    try:
        created = db.create_user(req.model_dump(), actor=user["username"])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"user": created}


@app.put("/api/admin/users/{user_id}")
async def admin_update_user(
    user_id: str,
    req: UserUpdatePayload,
    user: dict[str, Any] = Depends(require_permission("users.manage")),
) -> dict[str, Any]:
    updated = db.update_user(user_id, req.model_dump(exclude_none=True), actor=user["username"])
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": updated}


@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(
    user_id: str, user: dict[str, Any] = Depends(require_permission("users.manage"))
) -> dict[str, bool]:
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete your own active account.")
    return {"deleted": db.delete_user(user_id, actor=user["username"])}


@app.get("/api/admin/permissions")
async def admin_list_permissions(
    _user: dict[str, Any] = Depends(require_permission("users.view")),
) -> dict[str, Any]:
    return {"permissions": db.list_permissions()}


@app.post("/api/admin/permissions", status_code=status.HTTP_201_CREATED)
async def admin_create_permission(
    req: PermissionPayload,
    user: dict[str, Any] = Depends(require_permission("roles.manage")),
) -> dict[str, Any]:
    try:
        return {"permission": db.upsert_permission(req.model_dump(), actor=user["username"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/admin/permissions/{permission_id}")
async def admin_update_permission(
    permission_id: str,
    req: PermissionPayload,
    user: dict[str, Any] = Depends(require_permission("roles.manage")),
) -> dict[str, Any]:
    try:
        return {"permission": db.upsert_permission(req.model_dump(), actor=user["username"], permission_id=permission_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/admin/permissions/{permission_id}")
async def admin_delete_permission(
    permission_id: str,
    user: dict[str, Any] = Depends(require_permission("roles.manage")),
) -> dict[str, bool]:
    deleted = db.delete_permission(permission_id, actor=user["username"])
    if not deleted:
        raise HTTPException(status_code=400, detail="Built-in system permissions cannot be deleted.")
    return {"deleted": True}


@app.get("/api/admin/roles")
async def admin_list_roles(_user: dict[str, Any] = Depends(require_permission("users.view"))) -> dict[str, Any]:
    return {"roles": db.list_roles()}


@app.post("/api/admin/roles", status_code=status.HTTP_201_CREATED)
async def admin_create_role(
    req: RolePayload, user: dict[str, Any] = Depends(require_permission("roles.manage"))
) -> dict[str, Any]:
    try:
        return {"role": db.upsert_role(req.model_dump(), actor=user["username"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/admin/roles/{role_id}")
async def admin_update_role(
    role_id: str,
    req: RolePayload,
    user: dict[str, Any] = Depends(require_permission("roles.manage")),
) -> dict[str, Any]:
    try:
        return {"role": db.upsert_role(req.model_dump(), actor=user["username"], role_id=role_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/admin/roles/{role_id}")
async def admin_delete_role(
    role_id: str, user: dict[str, Any] = Depends(require_permission("roles.manage"))
) -> dict[str, bool]:
    deleted = db.delete_role(role_id, actor=user["username"])
    if not deleted:
        raise HTTPException(status_code=400, detail="System roles cannot be deleted.")
    return {"deleted": True}


@app.get("/api/admin/groups")
async def admin_list_groups(_user: dict[str, Any] = Depends(require_permission("users.view"))) -> dict[str, Any]:
    return {"groups": db.list_groups()}


@app.post("/api/admin/groups", status_code=status.HTTP_201_CREATED)
async def admin_create_group(
    req: GroupPayload, user: dict[str, Any] = Depends(require_permission("groups.manage"))
) -> dict[str, Any]:
    try:
        return {"group": db.upsert_group(req.model_dump(), actor=user["username"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/admin/groups/{group_id}")
async def admin_update_group(
    group_id: str,
    req: GroupPayload,
    user: dict[str, Any] = Depends(require_permission("groups.manage")),
) -> dict[str, Any]:
    try:
        return {"group": db.upsert_group(req.model_dump(), actor=user["username"], group_id=group_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/admin/groups/{group_id}")
async def admin_delete_group(
    group_id: str, user: dict[str, Any] = Depends(require_permission("groups.manage"))
) -> dict[str, bool]:
    return {"deleted": db.delete_group(group_id, actor=user["username"])}


@app.get("/api/admin/sso-providers")
async def admin_list_sso_providers(
    _user: dict[str, Any] = Depends(require_permission("sso.manage")),
) -> dict[str, Any]:
    return {"providers": db.list_sso_providers(mask_secrets=True)}


@app.post("/api/admin/sso-providers", status_code=status.HTTP_201_CREATED)
async def admin_create_sso_provider(
    req: SSOProviderPayload, user: dict[str, Any] = Depends(require_permission("sso.manage"))
) -> dict[str, Any]:
    return {"provider": db.upsert_sso_provider(req.model_dump(), actor=user["username"])}


@app.put("/api/admin/sso-providers/{provider_id}")
async def admin_update_sso_provider(
    provider_id: str,
    req: SSOProviderPayload,
    user: dict[str, Any] = Depends(require_permission("sso.manage")),
) -> dict[str, Any]:
    return {
        "provider": db.upsert_sso_provider(
            req.model_dump(), actor=user["username"], provider_id=provider_id
        )
    }


@app.delete("/api/admin/sso-providers/{provider_id}")
async def admin_delete_sso_provider(
    provider_id: str, user: dict[str, Any] = Depends(require_permission("sso.manage"))
) -> dict[str, bool]:
    return {"deleted": db.delete_sso_provider(provider_id, actor=user["username"])}


@app.get("/api/admin/audit-logs")
async def admin_audit_logs(
    limit: int = 100, _user: dict[str, Any] = Depends(require_permission("audit.view"))
) -> dict[str, Any]:
    return {"logs": db.list_audit_logs(limit=max(1, min(500, limit)))}


# Mount MCP SDK 2.x Streamable HTTP server at root fallback so /mcp works without 307 redirects.
app.mount("/", mcp_http_app)
