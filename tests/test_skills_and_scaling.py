"""Unit tests for Stage 6: Scoped Botler Skills, Plugin Bundles, and Multi-Worker Redis Reload Sync."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("BOTLER_DATA_DIR", tempfile.mkdtemp(prefix="botler_s6_test_"))

from fastapi import HTTPException

from botler import app as botler_app
from botler.agent_runtime import BotlerRuntime, _active_chat_user
from botler.cache import BotlerCache
from botler.config import BootstrapSettings
from botler.db import BotlerDB


class TestSkillsPluginsAndScaling(unittest.IsolatedAsyncioTestCase):
    """Verify Skills RBAC, /slug + auto_apply prompt injection, plugin import, and multi-worker sync."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.bootstrap = BootstrapSettings(
            BOTLER_DATA_DIR=str(self.data_dir),
            MCP_SERVERS_CONFIG=str(self.data_dir / "none.json"),
            BOTLER_SESSION_SECRET="stage6-test-secret",
            BOTLER_ADMIN_PASSWORD="stage6-admin-password",
        )
        self.db = BotlerDB(self.bootstrap.db_path)
        self.db.init_and_seed(self.bootstrap)
        self.admin = self.db.get_first_admin_user()
        assert self.admin is not None

        roles = {r["name"]: r["id"] for r in self.db.list_roles()}
        groups = {g["name"]: g["id"] for g in self.db.list_groups()}
        self.admin_gid = groups["Administrators"]
        self.users_gid = groups["Users"]

        self.alice = self.db.create_user(
            {
                "username": "alice",
                "email": "alice@example.com",
                "password": "alice-password-123",
                "role_ids": [roles["Viewer"]],
                "group_ids": [self.users_gid],
            },
            actor="admin",
        )
        self.bob = self.db.create_user(
            {
                "username": "bob",
                "email": "bob@example.com",
                "password": "bob-password-123",
                "role_ids": [roles["Viewer"]],
                "group_ids": [self.users_gid],
            },
            actor="admin",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_skills_scoping_slash_invocation_and_tools(self) -> None:
        self.db.upsert_skill(
            {
                "slug": "homelab-health",
                "name": "Homelab Health",
                "description": "Audit cluster health",
                "instructions": "Check Proxmox and Komodo status.",
                "allowed_mcp_servers": ["proxmox", "komodo"],
                "scope": "group",
                "owner_group_id": self.admin_gid,
            },
            actor="admin",
        )
        self.db.upsert_skill(
            {
                "slug": "concise-style",
                "name": "Concise Style",
                "description": "Always reply concisely",
                "instructions": "Keep every answer under 5 bullet points.",
                "scope": "user",
                "owner_user_id": self.alice["id"],
                "auto_apply": True,
            },
            actor="alice",
        )
        self.db.upsert_skill(
            {
                "slug": "alice-notes",
                "name": "Alice Notes",
                "description": "Format notes for Alice",
                "instructions": "Format output as Obsidian markdown.",
                "scope": "user",
                "owner_user_id": self.alice["id"],
            },
            actor="alice",
        )

        runtime = BotlerRuntime(self.db, cache=BotlerCache())
        list_fn, load_fn = runtime._build_skill_tools()

        # Alice sees only her own skills (never Admin group's homelab-health)
        tok = _active_chat_user.set(self.alice)
        try:
            listed = json.loads(list_fn())
            self.assertEqual({s["slug"] for s in listed}, {"concise-style", "alice-notes"})

            loaded = json.loads(load_fn("alice-notes"))
            self.assertIn("Obsidian", loaded["instructions"])

            denied = json.loads(load_fn("homelab-health"))
            self.assertIn("error", denied)
        finally:
            _active_chat_user.reset(tok)

        # /slug slash invocation + auto_apply injection for Alice
        prompt = runtime._augment_with_memory("/alice-notes summarize today", self.alice)
        self.assertIn("[Active Skill: Alice Notes (/alice-notes)]", prompt)
        self.assertIn("[Always-On Skill: Concise Style]", prompt)
        self.assertNotIn("homelab-health", prompt)

        # Bob sees none of Alice's or Admin's skills
        bob_prompt = runtime._augment_with_memory("/alice-notes hijack", self.bob)
        self.assertNotIn("Obsidian", bob_prompt)
        self.assertNotIn("Concise Style", bob_prompt)

    async def test_plugin_bundle_import_and_rbac(self) -> None:
        orig_db, orig_rt = botler_app.db, botler_app.runtime
        fake_rt = BotlerRuntime(self.db, cache=BotlerCache())
        fake_rt.reload = AsyncMock(return_value=[])  # type: ignore[method-assign]
        botler_app.db = self.db
        botler_app.runtime = fake_rt
        try:
            # Alice cannot import a global plugin bundle
            with self.assertRaises(HTTPException) as ctx:
                await botler_app.api_import_plugin_bundle(
                    botler_app.PluginBundlePayload(
                        name="Unauthorized Global",
                        scope="global",
                        skills=[
                            botler_app.SkillPayload(
                                slug="global-try",
                                name="Global Try",
                                instructions="Test",
                            )
                        ],
                    ),
                    user=self.alice,
                )
            self.assertEqual(ctx.exception.status_code, 403)

            # Alice CAN import a personal plugin bundle (skill + personal MCP server)
            res = await botler_app.api_import_plugin_bundle(
                botler_app.PluginBundlePayload(
                    name="Alice Toolkit",
                    scope="user",
                    skills=[
                        botler_app.SkillPayload(
                            slug="my-audit",
                            name="My Audit",
                            instructions="Run my audit.",
                        )
                    ],
                    mcp_servers=[
                        botler_app.MCPServerPayload(
                            name="alice-bridge-tool",
                            url="https://bridge.example.com/mcp/echo",
                            auth_type="bearer",
                            auth_config={"token": "tok_alice_bridge_123456"},
                        )
                    ],
                ),
                user=self.alice,
            )
            self.assertEqual(len(res["skills"]), 1)
            self.assertEqual(len(res["mcp_servers"]), 1)
            self.assertEqual(res["skills"][0]["scope"], "user")
            self.assertEqual(res["mcp_servers"][0]["scope"], "user")
        finally:
            botler_app.db = orig_db
            botler_app.runtime = orig_rt

    async def test_multi_worker_redis_runtime_version_sync(self) -> None:
        shared_cache = BotlerCache()
        worker1 = BotlerRuntime(self.db, cache=shared_cache)
        worker2 = BotlerRuntime(self.db, cache=shared_cache)

        worker1._stop_unlocked = AsyncMock()  # type: ignore[method-assign]
        worker1._start_unlocked = AsyncMock()  # type: ignore[method-assign]
        worker2._stop_unlocked = AsyncMock()  # type: ignore[method-assign]
        worker2._start_unlocked = AsyncMock()  # type: ignore[method-assign]

        await worker1.start()
        await worker2.start()
        self.assertEqual(worker1._runtime_version, worker2._runtime_version)

        # Worker 1 reloads (e.g. admin edited an MCP server) -> bumps shared Redis version
        await worker1.reload(broadcast=True)
        self.assertNotEqual(worker1._runtime_version, worker2._runtime_version)

        # Worker 2 detects staleness and reloads automatically
        reloaded = await worker2.sync_if_stale()
        self.assertTrue(reloaded)
        self.assertEqual(worker2._runtime_version, worker1._runtime_version)

        # Second check on Worker 2 is a no-op
        self.assertFalse(await worker2.sync_if_stale())


if __name__ == "__main__":
    unittest.main()
