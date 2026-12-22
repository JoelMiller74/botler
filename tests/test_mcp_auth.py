"""Unit and integration tests for remote HTTP MCP server authentication in Botler."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import httpx2

from botler.agent_runtime import (
    OAuth2ClientCredentialsTokenManager,
    _build_static_mcp_headers,
    _create_oauth2_httpx2_client,
)
from botler.config import BootstrapSettings
from botler.db import BotlerDB


class TestMCPAuthDB(unittest.TestCase):
    """Verify encrypted storage, masking, preservation on edit, and backward compatibility."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.bootstrap = BootstrapSettings(
            BOTLER_DATA_DIR=str(self.data_dir),
            MCP_SERVERS_CONFIG=str(self.data_dir / "nonexistent_seed.json"),
            BOTLER_SESSION_SECRET="test-session-secret-for-mcp-auth-tests",
            BOTLER_ADMIN_PASSWORD="test-admin-password-123",
        )
        self.db = BotlerDB(self.bootstrap.db_path)
        self.db.init_and_seed(self.bootstrap)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _raw_db_row(self, server_id: str) -> sqlite3.Row:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
            assert row is not None
            return row

    def test_bearer_encryption_masking_and_preservation(self) -> None:
        secret_token = "tok_superSecretBearerToken987654321"
        created = self.db.upsert_mcp_server(
            {
                "name": "github-mcp",
                "url": "https://api.githubcopilot.com/mcp/",
                "auth_type": "bearer",
                "auth_config": {"token": secret_token},
            },
            actor="admin",
        )

        # Public view must never leak the raw secret
        self.assertEqual(created["auth_type"], "bearer")
        self.assertEqual(created["auth_summary"], "Bearer Token")
        self.assertTrue(created["has_auth_secret"])
        self.assertNotIn("token", created["auth_config"])
        self.assertTrue(created["auth_config"]["has_token"])
        self.assertEqual(created["auth_config"]["token_preview"], "tok_••••4321")

        # Raw SQLite row must store ciphertext, not plaintext
        raw = self._raw_db_row(created["id"])
        self.assertTrue(raw["auth_config_enc"].startswith("fernet:"))
        self.assertNotIn(secret_token, raw["auth_config_enc"])

        # Internal secret view decrypts the exact token
        internal = self.db.get_mcp_server(created["id"], include_secret=True)
        assert internal is not None
        self.assertEqual(internal["auth_config"]["token"], secret_token)

        # Updating description with blank token preserves existing secret
        updated = self.db.upsert_mcp_server(
            {
                "name": "github-mcp",
                "url": "https://api.githubcopilot.com/mcp/",
                "description": "Updated description",
                "auth_type": "bearer",
                "auth_config": {"token": ""},
            },
            actor="admin",
            server_id=created["id"],
        )
        self.assertEqual(updated["description"], "Updated description")
        internal_after = self.db.get_mcp_server(created["id"], include_secret=True)
        assert internal_after is not None
        self.assertEqual(internal_after["auth_config"]["token"], secret_token)

        # Switching to none clears stored secret
        cleared = self.db.upsert_mcp_server(
            {
                "name": "github-mcp",
                "url": "https://api.githubcopilot.com/mcp/",
                "auth_type": "none",
                "auth_config": {},
            },
            actor="admin",
            server_id=created["id"],
        )
        self.assertEqual(cleared["auth_type"], "none")
        self.assertFalse(cleared["has_auth_secret"])
        self.assertEqual(self._raw_db_row(created["id"])["auth_config_enc"], "")

    def test_api_key_auth(self) -> None:
        srv = self.db.upsert_mcp_server(
            {
                "name": "tavily-mcp",
                "url": "https://mcp.tavily.com/mcp",
                "auth_type": "api_key",
                "auth_config": {
                    "header_name": "X-Custom-Key",
                    "key_prefix": "ApiKey ",
                    "api_key": "tvly-1234567890abcdef",
                },
            },
            actor="admin",
        )
        self.assertEqual(srv["auth_type"], "api_key")
        self.assertEqual(srv["auth_summary"], "API Key (X-Custom-Key)")
        self.assertEqual(srv["auth_config"]["header_name"], "X-Custom-Key")
        self.assertEqual(srv["auth_config"]["key_prefix"], "ApiKey ")
        self.assertTrue(srv["auth_config"]["has_api_key"])
        self.assertNotIn("api_key", srv["auth_config"])

        internal = self.db.get_mcp_server(srv["id"], include_secret=True)
        assert internal is not None
        headers = _build_static_mcp_headers(internal["auth_type"], internal["auth_config"])
        self.assertEqual(headers, {"X-Custom-Key": "ApiKey tvly-1234567890abcdef"})

    def test_basic_auth(self) -> None:
        srv = self.db.upsert_mcp_server(
            {
                "name": "basic-mcp",
                "url": "https://basic.example.com/mcp",
                "auth_type": "basic",
                "auth_config": {"username": "svc-botler", "password": "s3cr3t!password"},
            },
            actor="admin",
        )
        self.assertEqual(srv["auth_summary"], "Basic Auth (svc-botler)")
        self.assertNotIn("password", srv["auth_config"])
        self.assertTrue(srv["auth_config"]["has_password"])

        internal = self.db.get_mcp_server(srv["id"], include_secret=True)
        assert internal is not None
        headers = _build_static_mcp_headers(internal["auth_type"], internal["auth_config"])
        expected = base64.b64encode(b"svc-botler:s3cr3t!password").decode("ascii")
        self.assertEqual(headers, {"Authorization": f"Basic {expected}"})

    def test_custom_headers_and_partial_update_preservation(self) -> None:
        srv = self.db.upsert_mcp_server(
            {
                "name": "cf-access-mcp",
                "url": "https://protected.example.com/mcp",
                "auth_type": "custom_headers",
                "auth_config": {
                    "headers": [
                        {"name": "CF-Access-Client-Id", "value": "client-id-123456"},
                        {"name": "CF-Access-Client-Secret", "value": "client-secret-abcdef"},
                    ]
                },
            },
            actor="admin",
        )
        self.assertEqual(srv["auth_summary"], "Custom Headers (2)")
        self.assertEqual(len(srv["auth_config"]["headers"]), 2)
        self.assertEqual(srv["headers"], {})

        # Update: preserve Client-Id (blank value), rotate Client-Secret, add X-Tenant
        self.db.upsert_mcp_server(
            {
                "name": "cf-access-mcp",
                "url": "https://protected.example.com/mcp",
                "auth_type": "custom_headers",
                "auth_config": {
                    "headers": [
                        {"name": "CF-Access-Client-Id", "value": ""},
                        {"name": "CF-Access-Client-Secret", "value": "rotated-secret-9999"},
                        {"name": "X-Tenant", "value": "homelab"},
                    ]
                },
            },
            actor="admin",
            server_id=srv["id"],
        )
        internal = self.db.get_mcp_server(srv["id"], include_secret=True)
        assert internal is not None
        headers = _build_static_mcp_headers(internal["auth_type"], internal["auth_config"])
        self.assertEqual(
            headers,
            {
                "CF-Access-Client-Id": "client-id-123456",
                "CF-Access-Client-Secret": "rotated-secret-9999",
                "X-Tenant": "homelab",
            },
        )

    def test_oauth2_client_credentials_storage_and_validation(self) -> None:
        srv = self.db.upsert_mcp_server(
            {
                "name": "oauth-mcp",
                "url": "https://mcp.enterprise.example/mcp",
                "auth_type": "oauth2_client_credentials",
                "auth_config": {
                    "token_url": "https://auth.enterprise.example/oauth/token",
                    "client_id": "botler-client",
                    "client_secret": "super-oauth-secret-1234",
                    "scopes": "mcp:read mcp:write",
                    "audience": "https://mcp.enterprise.example",
                    "token_auth_method": "client_secret_basic",
                },
            },
            actor="admin",
        )
        self.assertEqual(srv["auth_summary"], "OAuth 2.0 (Client Credentials)")
        self.assertNotIn("client_secret", srv["auth_config"])
        self.assertTrue(srv["auth_config"]["has_client_secret"])
        self.assertEqual(srv["auth_config"]["token_auth_method"], "client_secret_basic")

        # Invalid token URL should raise ValueError
        with self.assertRaises(ValueError):
            self.db.upsert_mcp_server(
                {
                    "name": "bad-oauth",
                    "url": "https://mcp.example.com/mcp",
                    "auth_type": "oauth2_client_credentials",
                    "auth_config": {
                        "token_url": "ftp://invalid",
                        "client_id": "cid",
                        "client_secret": "csec",
                    },
                },
                actor="admin",
            )

    def test_legacy_plaintext_headers_json_fallback(self) -> None:
        # Simulate an older DB row that had headers_json populated before auth_type existed
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO mcp_servers
                (id, name, url, description, enabled, request_timeout, headers_json, auth_type, auth_config_enc, created_at, updated_at)
                VALUES ('legacy-1', 'legacy-srv', 'https://legacy.example.com/mcp', '', 1, 30, ?, 'none', '', '2026-01-01', '2026-01-01')
                """,
                (json.dumps({"X-Legacy-Token": "legacy-secret-1234"}),),
            )
        public = self.db.get_mcp_server("legacy-1", include_secret=False)
        assert public is not None
        self.assertEqual(public["auth_type"], "custom_headers")
        self.assertEqual(public["headers"], {})
        self.assertEqual(public["auth_config"]["headers"][0]["name"], "X-Legacy-Token")

        internal = self.db.get_mcp_server("legacy-1", include_secret=True)
        assert internal is not None
        headers = _build_static_mcp_headers(internal["auth_type"], internal["auth_config"])
        self.assertEqual(headers, {"X-Legacy-Token": "legacy-secret-1234"})


class TestOAuth2ClientCredentialsRuntime(unittest.IsolatedAsyncioTestCase):
    """Verify OAuth2 token fetching, caching, origin scoping, and 401 refresh."""

    async def test_token_fetch_cache_and_401_retry_and_origin_scope(self) -> None:
        token_calls = 0

        async def mock_post(url: str, data: dict, auth=None, headers=None):
            nonlocal token_calls
            token_calls += 1
            self.assertEqual(url, "https://auth.example.com/oauth/token")
            self.assertEqual(data["grant_type"], "client_credentials")
            self.assertEqual(data["scope"], "mcp:read")
            self.assertEqual(data["audience"], "https://mcp.example.com")
            self.assertEqual(data["resource"], "https://mcp.example.com")
            resp = MagicMock(spec=httpx.Response)
            resp.status_code = 200
            resp.json.return_value = {
                "access_token": f"access-token-{token_calls}",
                "expires_in": 3600,
            }
            return resp

        mock_client = AsyncMock()
        mock_client.post.side_effect = mock_post
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None

        manager = OAuth2ClientCredentialsTokenManager(
            token_url="https://auth.example.com/oauth/token",
            client_id="cid",
            client_secret="csec",
            scopes="mcp:read",
            audience="https://mcp.example.com",
        )

        with patch("botler.agent_runtime.httpx.AsyncClient", return_value=mock_client):
            t1 = await manager.get_token()
            t2 = await manager.get_token()
            self.assertEqual(t1, "access-token-1")
            self.assertEqual(t2, "access-token-1")
            self.assertEqual(token_calls, 1)

            # Verify httpx2.Auth attaches bearer on matching origin, retries on 401, strips on foreign origin
            client = _create_oauth2_httpx2_client("https://mcp.example.com/mcp", manager, 15.0)
            try:
                auth_obj = client.auth
                assert auth_obj is not None

                # Same-origin request + 401 triggers token refresh
                req = httpx2.Request("POST", "https://mcp.example.com/mcp")
                flow = auth_obj.async_auth_flow(req)
                first_req = await anext(flow)
                self.assertEqual(first_req.headers["Authorization"], "Bearer access-token-1")

                resp_401 = httpx2.Response(401, request=first_req, content=b"expired")
                retry_req = await flow.asend(resp_401)
                self.assertEqual(retry_req.headers["Authorization"], "Bearer access-token-2")
                self.assertEqual(token_calls, 2)

                # Cross-origin redirect must strip Authorization header
                foreign_req = httpx2.Request(
                    "GET",
                    "https://evil.other.example/steal",
                    headers={"Authorization": "Bearer access-token-2"},
                )
                foreign_flow = auth_obj.async_auth_flow(foreign_req)
                sent_foreign = await anext(foreign_flow)
                self.assertNotIn("Authorization", sent_foreign.headers)
            finally:
                await client.aclose()


if __name__ == "__main__":
    unittest.main()
