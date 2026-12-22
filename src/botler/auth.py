"""Authentication, signed session cookies, RBAC enforcement, and OIDC/Proxy SSO."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Callable
from urllib.parse import urlencode

import httpx
from fastapi import Depends, HTTPException, Request, Response, status

from .cache import BotlerCache
from .config import BootstrapSettings
from .db import BotlerDB, verify_password

SESSION_COOKIE = "botler_session"


class AuthManager:
    """Manages session signing, local auth, trusted proxy SSO, and OIDC SSO flows."""

    def __init__(
        self,
        db: BotlerDB,
        bootstrap: BootstrapSettings,
        cache: BotlerCache | None = None,
    ) -> None:
        self.db = db
        self.bootstrap = bootstrap
        self.cache = cache or BotlerCache()

    def _secret(self) -> bytes:
        return self.db.get_setting("session_secret", "fallback-secret").encode("utf-8")

    def create_session_token(self, user_id: str) -> str:
        ttl_hours = self.db.get_setting_int("session_ttl_hours", 24)
        payload = {"uid": user_id, "exp": int(time.time()) + ttl_hours * 3600}
        raw = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
        sig = hmac.new(self._secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{raw}.{sig}"

    def verify_session_token(self, token: str) -> str | None:
        if not token or "." not in token:
            return None
        try:
            raw, sig = token.rsplit(".", 1)
            expected = hmac.new(self._secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected):
                return None
            payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")))
            if payload.get("exp", 0) < int(time.time()):
                return None
            return str(payload["uid"])
        except Exception:  # noqa: BLE001
            return None

    def set_session_cookie(self, response: Response, user_id: str, secure: bool = False) -> str:
        token = self.create_session_token(user_id)
        ttl_seconds = self.db.get_setting_int("session_ttl_hours", 24) * 3600
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            secure=secure,
            max_age=ttl_seconds,
            path="/",
        )
        return token

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(key=SESSION_COOKIE, path="/")

    def authenticate_local(self, identifier: str, password: str) -> dict[str, Any] | None:
        found = self.db.get_user_by_username_or_email(identifier)
        if not found:
            return None
        user, pw_hash = found
        if not user["is_active"]:
            return None
        if not verify_password(password, pw_hash):
            return None
        self.db.touch_last_login(user["id"])
        self.db.log_audit(user["username"], "auth.local_login", user["username"], {})
        return user

    def resolve_request_user(self, request: Request) -> dict[str, Any] | None:
        """Resolve authenticated user from cookie, Bearer token, Proxy SSO headers, or open_lan mode."""
        # 1. Signed cookie
        cookie_token = request.cookies.get(SESSION_COOKIE)
        if cookie_token:
            uid = self.verify_session_token(cookie_token)
            if uid:
                user = self.db.get_user_by_id(uid)
                if user and user["is_active"]:
                    return user

        # 2. Authorization Bearer token (user session token or static AGENT_API_KEY)
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            bearer = auth_header.removeprefix("Bearer ").strip()
            uid = self.verify_session_token(bearer)
            if uid:
                user = self.db.get_user_by_id(uid)
                if user and user["is_active"]:
                    return user
            static_key = self.bootstrap.agent_api_key.strip()
            if static_key and secrets.compare_digest(bearer, static_key):
                return self.db.get_first_admin_user()

        # 3. Trusted Reverse Proxy SSO headers (Authentik / Authelia / Cloudflare Access)
        if self.db.get_setting_bool("trusted_proxy_headers", False):
            proxy_email = (
                request.headers.get("cf-access-authenticated-user-email")
                or request.headers.get("remote-email")
                or request.headers.get("x-forwarded-email")
                or ""
            ).strip()
            proxy_user = (
                request.headers.get("remote-user")
                or request.headers.get("x-forwarded-user")
                or (proxy_email.split("@")[0] if proxy_email else "")
            ).strip()
            if proxy_user:
                proxy_name = request.headers.get("remote-name") or proxy_user
                raw_groups = (
                    request.headers.get("remote-groups")
                    or request.headers.get("x-forwarded-groups")
                    or ""
                )
                groups = [g.strip() for g in raw_groups.split(",") if g.strip()]
                return self.db.provision_sso_user(
                    username=proxy_user,
                    email=proxy_email or f"{proxy_user}@sso.local",
                    display_name=proxy_name,
                    provider_name="proxy-sso",
                    subject=proxy_email or proxy_user,
                    external_groups=groups,
                )

        # 4. Optional open_lan mode for frictionless internal lab usage
        if self.db.get_setting("auth_mode", "local") == "open_lan":
            return self.db.get_first_admin_user()

        return None

    async def build_oidc_authorize_url(self, provider_id: str, redirect_uri: str) -> str:
        """Discover OIDC authorization endpoint and return login URL."""
        provider = self.db.get_sso_provider(provider_id)
        if not provider or not provider["enabled"]:
            raise HTTPException(status_code=404, detail="SSO provider not found or disabled.")
        issuer = provider["issuer_url"].rstrip("/")
        async with httpx.AsyncClient(timeout=10.0) as client:
            disc = await client.get(f"{issuer}/.well-known/openid-configuration")
            disc.raise_for_status()
            meta = disc.json()
        state = secrets.token_urlsafe(24)
        self.cache.set_json(
            f"botler:oidc:{state}",
            {"provider_id": provider_id, "exp": time.time() + 600},
            ttl=600,
        )
        params = {
            "client_id": provider["client_id"],
            "response_type": "code",
            "scope": provider["scopes"],
            "redirect_uri": redirect_uri,
            "state": state,
        }
        return f"{meta['authorization_endpoint']}?{urlencode(params)}"

    async def handle_oidc_callback(
        self, provider_id: str, code: str, state: str, redirect_uri: str
    ) -> dict[str, Any]:
        """Exchange OIDC authorization code for userinfo and provision/sync user."""
        saved = self.cache.pop_json(f"botler:oidc:{state}")
        if (
            not isinstance(saved, dict)
            or saved.get("provider_id") != provider_id
            or float(saved.get("exp", 0)) < time.time()
        ):
            raise HTTPException(status_code=400, detail="Invalid or expired SSO state.")

        provider = self.db.get_sso_provider(provider_id)
        if not provider or not provider["enabled"]:
            raise HTTPException(status_code=404, detail="SSO provider not found or disabled.")

        issuer = provider["issuer_url"].rstrip("/")
        async with httpx.AsyncClient(timeout=15.0) as client:
            meta = (await client.get(f"{issuer}/.well-known/openid-configuration")).json()
            token_resp = await client.post(
                meta["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": provider["client_id"],
                    "client_secret": provider["client_secret"],
                },
            )
            token_resp.raise_for_status()
            tokens = token_resp.json()
            userinfo_resp = await client.get(
                meta["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            userinfo_resp.raise_for_status()
            claims = userinfo_resp.json()

        email = claims.get("email") or f"{claims['sub']}@{provider['name']}.sso"
        username = claims.get("preferred_username") or email.split("@")[0]
        display_name = claims.get("name") or username
        group_claim = provider.get("group_claim") or "groups"
        raw_groups = claims.get(group_claim, [])
        external_groups = raw_groups if isinstance(raw_groups, list) else [str(raw_groups)]

        return self.db.provision_sso_user(
            username=username,
            email=email,
            display_name=display_name,
            provider_name=provider["name"],
            subject=str(claims.get("sub", email)),
            external_groups=external_groups,
            default_role_id=provider.get("default_role_id"),
        )


def make_auth_dependencies(auth: AuthManager) -> tuple[Callable[..., Any], Callable[[str], Callable[..., Any]]]:
    """Create FastAPI current-user and RBAC permission-checking dependencies."""

    def get_current_user(request: Request) -> dict[str, Any]:
        user = auth.resolve_request_user(request)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        return user

    def require_permission(permission_code: str) -> Callable[..., dict[str, Any]]:
        def _checker(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
            if permission_code not in user.get("permissions", []):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Missing required permission: {permission_code}",
                )
            return user

        return _checker

    return get_current_user, require_permission
