"""Unit tests for Stage 2: PostgreSQL SQL dialect adapter, Redis cache layer, stateless workers, and migration."""

from __future__ import annotations

import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from botler.agent_runtime import BotlerRuntime, OAuth2ClientCredentialsTokenManager
from botler.auth import AuthManager
from botler.cache import BotlerCache
from botler.config import BootstrapSettings
from botler.db import BotlerDB, _PGConnAdapter, _split_sql_script, _translate_sql_for_postgres


class TestPostgresSQLAdapter(unittest.TestCase):
    """Verify SQLite -> PostgreSQL SQL translation and adapter execution."""

    def test_placeholder_and_literal_translation(self) -> None:
        sql = "SELECT * FROM memories WHERE key LIKE '%?%' AND scope = ? AND owner_user_id = ?"
        pg_sql, override = _translate_sql_for_postgres(sql)
        self.assertIsNone(override)
        self.assertEqual(
            pg_sql,
            "SELECT * FROM memories WHERE key LIKE '%%?%%' AND scope = %s AND owner_user_id = %s",
        )

    def test_insert_or_ignore_translation(self) -> None:
        sql = "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?, ?);"
        pg_sql, override = _translate_sql_for_postgres(sql)
        self.assertIsNone(override)
        self.assertEqual(
            pg_sql,
            "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;",
        )

    def test_pragma_table_info_translation(self) -> None:
        pg_sql, override = _translate_sql_for_postgres("PRAGMA table_info(mcp_servers)")
        self.assertIn("information_schema.columns", pg_sql)
        self.assertEqual(override, ("mcp_servers",))

    def test_split_sql_script_respects_quotes(self) -> None:
        script = "CREATE TABLE a (x TEXT DEFAULT 'a;b'); CREATE TABLE b (y INTEGER);"
        stmts = _split_sql_script(script)
        self.assertEqual(len(stmts), 2)
        self.assertIn("'a;b'", stmts[0])
        self.assertIn("CREATE TABLE b", stmts[1])

    def test_pg_conn_adapter_delegates_translated_queries(self) -> None:
        raw_conn = MagicMock()
        adapter = _PGConnAdapter(raw_conn)
        adapter.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", ("k", "v"))
        raw_conn.execute.assert_called_once_with(
            "INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            ("k", "v"),
        )

    def test_resolved_database_url_encodes_special_password_chars(self) -> None:
        cfg = BootstrapSettings(
            BOTLER_PG_HOST="postgres",
            BOTLER_PG_PORT=5432,
            BOTLER_PG_DB="botler",
            BOTLER_PG_USER="botler",
            BOTLER_PG_PASSWORD="p@ss:w/rd#1?",
        )
        self.assertEqual(
            cfg.resolved_database_url,
            "postgresql://botler:p%40ss%3Aw%2Frd%231%3F@postgres:5432/botler",
        )

    def test_ddl_foreign_keys_defined_after_referenced_tables(self) -> None:
        import inspect
        import re

        src = inspect.getsource(BotlerDB.init_and_seed)
        created: set[str] = set()
        for match in re.finditer(
            r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*?)\);",
            src,
            re.IGNORECASE | re.DOTALL,
        ):
            table = match.group(1)
            body = match.group(2)
            for ref in re.findall(r"REFERENCES\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", body, re.IGNORECASE):
                self.assertIn(
                    ref,
                    created | {table},
                    f"Table '{table}' references '{ref}' before '{ref}' is created (fails on PostgreSQL).",
                )
            created.add(table)
        self.assertIn("mcp_servers", created)


class TestBotlerCacheAndStatelessFlows(unittest.IsolatedAsyncioTestCase):
    """Verify BotlerCache (memory + mocked Redis), cross-worker OIDC, OAuth2 token cache, and session rehydration."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.bootstrap = BootstrapSettings(
            BOTLER_DATA_DIR=str(self.data_dir),
            MCP_SERVERS_CONFIG=str(self.data_dir / "nonexistent_seed.json"),
            BOTLER_SESSION_SECRET="stage2-test-session-secret",
            BOTLER_ADMIN_PASSWORD="stage2-admin-password",
        )
        self.db = BotlerDB(self.bootstrap.db_path)
        self.db.init_and_seed(self.bootstrap)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_memory_cache_and_distributed_lock(self) -> None:
        cache = BotlerCache()
        self.assertEqual(cache.backend, "memory")
        self.assertTrue(cache.ping())

        cache.set_json("k1", {"a": 1}, ttl=60)
        self.assertEqual(cache.get_json("k1"), {"a": 1})
        self.assertEqual(cache.pop_json("k1"), {"a": 1})
        self.assertIsNone(cache.get_json("k1"))

        async with cache.distributed_lock("lock:test", ttl=5, wait_timeout=1.0) as acquired:
            self.assertTrue(acquired)
            # Second concurrent attempt with short wait must fail while held
            async with cache.distributed_lock("lock:test", ttl=5, wait_timeout=0.12) as second:
                self.assertFalse(second)

        # Released after context exit
        async with cache.distributed_lock("lock:test", ttl=5, wait_timeout=0.5) as third:
            self.assertTrue(third)

    def test_mocked_redis_backend(self) -> None:
        store: dict[str, str] = {}
        fake_redis = MagicMock()
        fake_redis.set.side_effect = lambda k, v, ex=None, nx=False: (
            False if (nx and k in store) else (store.__setitem__(k, v) or True)
        )
        fake_redis.get.side_effect = lambda k: store.get(k)
        fake_redis.getdel.side_effect = lambda k: store.pop(k, None)
        fake_redis.delete.side_effect = lambda k: store.pop(k, None)
        fake_redis.ping.return_value = True

        cache = BotlerCache(client=fake_redis)
        self.assertEqual(cache.backend, "redis")
        self.assertTrue(cache.ping())

        cache.set_json("botler:test", {"ok": True}, ttl=30)
        self.assertEqual(cache.get_json("botler:test"), {"ok": True})
        self.assertEqual(cache.pop_json("botler:test"), {"ok": True})
        self.assertIsNone(cache.get_json("botler:test"))

    async def test_oidc_state_shared_across_workers(self) -> None:
        shared_cache = BotlerCache()
        sso = self.db.upsert_sso_provider(
            {
                "name": "authentik",
                "provider_type": "oidc",
                "issuer_url": "https://sso.example.com/application/o/botler",
                "client_id": "cid",
                "client_secret": "csec",
                "enabled": True,
            },
            actor="admin",
        )

        worker1_auth = AuthManager(self.db, self.bootstrap, cache=shared_cache)
        worker2_auth = AuthManager(self.db, self.bootstrap, cache=shared_cache)

        mock_client = AsyncMock()
        disc_resp = MagicMock()
        disc_resp.json.return_value = {
            "authorization_endpoint": "https://sso.example.com/authorize",
            "token_endpoint": "https://sso.example.com/token",
            "userinfo_endpoint": "https://sso.example.com/userinfo",
        }
        token_resp = MagicMock()
        token_resp.json.return_value = {"access_token": "tok-123"}
        userinfo_resp = MagicMock()
        userinfo_resp.json.return_value = {
            "sub": "sub-alice",
            "email": "alice@example.com",
            "preferred_username": "alice",
            "name": "Alice",
            "groups": ["botler-users"],
        }
        mock_client.get.side_effect = [disc_resp, disc_resp, userinfo_resp]
        mock_client.post.return_value = token_resp
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None

        with patch("botler.auth.httpx.AsyncClient", return_value=mock_client):
            url = await worker1_auth.build_oidc_authorize_url(sso["id"], "https://botler.example/cb")
            state = url.split("state=")[1].split("&")[0]
            user = await worker2_auth.handle_oidc_callback(sso["id"], "code-1", state, "https://botler.example/cb")
            self.assertEqual(user["username"], "alice")

    async def test_oauth2_token_cache_shared_across_workers(self) -> None:
        shared_cache = BotlerCache()
        calls = 0

        async def mock_post(*args, **kwargs):
            nonlocal calls
            calls += 1
            resp = MagicMock(spec=httpx.Response)
            resp.status_code = 200
            resp.json.return_value = {"access_token": f"shared-tok-{calls}", "expires_in": 3600}
            return resp

        mock_client = AsyncMock()
        mock_client.post.side_effect = mock_post
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None

        mgr1 = OAuth2ClientCredentialsTokenManager(
            token_url="https://auth.example.com/token",
            client_id="cid",
            client_secret="csec",
            cache=shared_cache,
            cache_key="botler:oauth2:test",
        )
        mgr2 = OAuth2ClientCredentialsTokenManager(
            token_url="https://auth.example.com/token",
            client_id="cid",
            client_secret="csec",
            cache=shared_cache,
            cache_key="botler:oauth2:test",
        )

        with patch("botler.agent_runtime.httpx.AsyncClient", return_value=mock_client):
            self.assertEqual(await mgr1.get_token(), "shared-tok-1")
            # Second worker reads from shared cache without hitting token endpoint
            self.assertEqual(await mgr2.get_token(), "shared-tok-1")
            self.assertEqual(calls, 1)

            # Invalidation clears shared cache
            mgr2.invalidate()
            self.assertEqual(await mgr1.get_token(), "shared-tok-2")
            self.assertEqual(calls, 2)

    def test_cold_worker_session_history_rehydration(self) -> None:
        admin = self.db.get_first_admin_user()
        assert admin is not None
        self.db.ensure_session("sess-42", admin["id"], "Test chat", "qwen3:8b")
        self.db.append_message("sess-42", "user", "My favorite color is blue.")
        self.db.append_message("sess-42", "assistant", "Got it, your favorite color is blue.")

        runtime = BotlerRuntime(self.db, cache=BotlerCache())
        fake_agent = MagicMock()
        fake_agent.create_session.return_value = MagicMock()
        entry, prior = runtime._get_or_create_session("sess-42", agent=fake_agent)
        self.assertIsNotNone(entry)
        self.assertEqual(len(prior), 2)

        prompt = runtime._augment_with_memory("What is my favorite color?", admin, prior_messages=prior)
        self.assertIn("[Recent Conversation History]", prompt)
        self.assertIn("My favorite color is blue.", prompt)

        # Subsequent call on same worker does not re-inject prior history
        _, prior2 = runtime._get_or_create_session("sess-42", agent=fake_agent)
        self.assertEqual(prior2, [])


if __name__ == "__main__":
    unittest.main()
