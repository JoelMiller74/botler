"""Unit and runtime isolation tests for Stage 1: Multi-User Scoped MCP Servers & RBAC."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

os.environ.setdefault("BOTLER_DATA_DIR", tempfile.mkdtemp(prefix="botler_test_"))

from fastapi import HTTPException

from botler import app as botler_app
from botler.agent_runtime import (
    BotlerRuntime,
    ConnectedMCPServer,
    MCPServerStatus,
    _active_chat_user,
)
from botler.config import BootstrapSettings
from botler.db import BotlerDB


class TestMCPScopingAndIsolation(unittest.IsolatedAsyncioTestCase):
    """Verify DB visibility, runtime tool isolation, and RBAC enforcement for scoped MCP servers."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.bootstrap = BootstrapSettings(
            BOTLER_DATA_DIR=str(self.data_dir),
            MCP_SERVERS_CONFIG=str(self.data_dir / "nonexistent_seed.json"),
            BOTLER_SESSION_SECRET="test-session-secret-for-scoping-tests",
            BOTLER_ADMIN_PASSWORD="test-admin-password-123",
        )
        self.db = BotlerDB(self.bootstrap.db_path)
        self.db.init_and_seed(self.bootstrap)

        self.admin = self.db.get_first_admin_user()
        assert self.admin is not None

        roles_by_name = {r["name"]: r["id"] for r in self.db.list_roles()}
        groups_by_name = {g["name"]: g["id"] for g in self.db.list_groups()}
        self.admin_group_id = groups_by_name["Administrators"]
        self.users_group_id = groups_by_name["Users"]

        self.alice = self.db.create_user(
            {
                "username": "alice",
                "email": "alice@example.com",
                "password": "alice-password-123",
                "role_ids": [roles_by_name["Viewer"]],
                "group_ids": [self.users_group_id],
            },
            actor="admin",
        )
        self.bob = self.db.create_user(
            {
                "username": "bob",
                "email": "bob@example.com",
                "password": "bob-password-123",
                "role_ids": [roles_by_name["Viewer"]],
                "group_ids": [self.users_group_id],
            },
            actor="admin",
        )

        # Create 4 servers across all scopes
        self.srv_global = self.db.upsert_mcp_server(
            {
                "name": "global-docs",
                "url": "https://docs.example.com/mcp",
                "scope": "global",
            },
            actor="admin",
        )
        self.srv_admin_grp = self.db.upsert_mcp_server(
            {
                "name": "proxmox-admin",
                "url": "https://internal-admin.example.com/mcp",
                "scope": "group",
                "owner_group_id": self.admin_group_id,
                "auth_type": "bearer",
                "auth_config": {"token": "admin-proxmox-token-9999"},
            },
            actor="admin",
        )
        self.srv_alice = self.db.upsert_mcp_server(
            {
                "name": "alice-github",
                "url": "https://api.githubcopilot.com/mcp/",
                "scope": "user",
                "owner_user_id": self.alice["id"],
                "auth_type": "bearer",
                "auth_config": {"token": "tok_alice_secret_token_1234"},
            },
            actor="alice",
        )
        self.srv_bob = self.db.upsert_mcp_server(
            {
                "name": "bob-linear",
                "url": "https://mcp.linear.app/mcp",
                "scope": "user",
                "owner_user_id": self.bob["id"],
                "auth_type": "bearer",
                "auth_config": {"token": "lin_bob_secret_token_5678"},
            },
            actor="bob",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_db_visibility_by_user_and_group(self) -> None:
        alice_groups = [g["id"] for g in self.alice["groups"]]
        alice_visible = self.db.list_mcp_servers(
            user_id=self.alice["id"],
            group_ids=alice_groups,
            include_all=False,
        )
        alice_names = {s["name"] for s in alice_visible}
        self.assertEqual(alice_names, {"global-docs", "alice-github"})

        # can_edit must be True only for Alice's own server
        can_edit_map = {s["name"]: s["can_edit"] for s in alice_visible}
        self.assertFalse(can_edit_map["global-docs"])
        self.assertTrue(can_edit_map["alice-github"])

        # Admin sees everything with include_all=True, and sees global + admin group with include_all=False
        admin_groups = [g["id"] for g in self.admin["groups"]]
        admin_scoped = self.db.list_mcp_servers(
            user_id=self.admin["id"],
            group_ids=admin_groups,
            include_all=False,
        )
        self.assertEqual({s["name"] for s in admin_scoped}, {"global-docs", "proxmox-admin"})

        admin_all = self.db.list_mcp_servers(include_all=True)
        self.assertEqual(
            {s["name"] for s in admin_all},
            {"global-docs", "proxmox-admin", "alice-github", "bob-linear"},
        )

    async def test_runtime_discovery_tools_and_prompt_isolation(self) -> None:
        runtime = BotlerRuntime(self.db)

        def _fake_connected(srv: dict, tool_name: str) -> ConnectedMCPServer:
            st = MCPServerStatus(
                id=srv["id"],
                name=srv["name"],
                url=srv["url"],
                description=srv.get("description", ""),
                enabled=True,
                scope=srv["scope"],
                owner_user_id=srv.get("owner_user_id"),
                owner_group_id=srv.get("owner_group_id"),
                connected=True,
                tool_count=1,
                total_tool_count=1,
            )
            fake_func = MagicMock()
            fake_func.name = tool_name
            fake_func.description = f"Tool {tool_name}"
            fake_func.additional_properties = {"mcp_remote_name": tool_name}
            fake_func.parameters.return_value = {"type": "object", "properties": {}}

            fake_tool = AsyncMock()
            fake_tool.call_tool.return_value = f"called:{srv['name']}:{tool_name}"

            return ConnectedMCPServer(
                status=st,
                tool=fake_tool,
                functions=[fake_func],
                all_functions=[fake_func],
            )

        entries = [
            _fake_connected(self.srv_global, "search_docs"),
            _fake_connected(self.srv_admin_grp, "reboot_vm"),
            _fake_connected(self.srv_alice, "list_prs"),
            _fake_connected(self.srv_bob, "list_issues"),
        ]
        runtime._server_statuses = [e.status for e in entries]
        runtime._connected_servers = {e.status.name: e for e in entries}

        list_fn, search_fn, call_fn = runtime._build_mcp_discovery_tools()

        # Act as Alice
        tok = _active_chat_user.set(self.alice)
        try:
            listed = json.loads(list_fn())
            self.assertEqual({s["name"] for s in listed}, {"global-docs", "alice-github"})

            # Alice can call her own server
            ok_res = await call_fn(server="alice-github", tool_name="list_prs")
            self.assertEqual(ok_res, "called:alice-github:list_prs")

            # Alice CANNOT search or call Admin-group proxmox or Bob's server
            denied_search = json.loads(search_fn(server="proxmox-admin"))
            self.assertIn("error", denied_search)
            self.assertNotIn("proxmox-admin", denied_search["available_servers"])
            self.assertNotIn("bob-linear", denied_search["available_servers"])

            denied_call = json.loads(await call_fn(server="proxmox-admin", tool_name="reboot_vm"))
            self.assertIn("error", denied_call)

            denied_bob = json.loads(await call_fn(server="bob-linear", tool_name="list_issues"))
            self.assertIn("error", denied_bob)
        finally:
            _active_chat_user.reset(tok)

        # Prompt augmentation must not leak unauthorized servers
        alice_prompt = runtime._augment_with_memory("hello", self.alice)
        self.assertIn("global-docs", alice_prompt)
        self.assertIn("alice-github", alice_prompt)
        self.assertNotIn("proxmox-admin", alice_prompt)
        self.assertNotIn("bob-linear", alice_prompt)

        # status_dict(user=alice) must filter servers
        alice_status = runtime.status_dict(user=self.alice)
        self.assertEqual({s["name"] for s in alice_status["mcp_servers"]}, {"global-docs", "alice-github"})

    async def test_api_rbac_guards_for_personal_and_group_servers(self) -> None:
        orig_db = botler_app.db
        orig_runtime = botler_app.runtime
        fake_runtime = BotlerRuntime(self.db)
        fake_runtime.reload = AsyncMock(return_value=[])  # type: ignore[method-assign]
        botler_app.db = self.db
        botler_app.runtime = fake_runtime
        try:
            # Alice cannot create a global or group MCP server
            with self.assertRaises(HTTPException) as ctx:
                await botler_app.api_create_mcp_server(
                    botler_app.MCPServerPayload(
                        name="unauthorized-global",
                        url="https://example.com/mcp",
                        scope="global",
                    ),
                    user=self.alice,
                )
            self.assertEqual(ctx.exception.status_code, 403)

            # Alice CAN create her own personal MCP server
            created = await botler_app.api_create_mcp_server(
                botler_app.MCPServerPayload(
                    name="alice-notion",
                    url="https://mcp.notion.com/mcp",
                    scope="user",
                    auth_type="bearer",
                    auth_config={"token": "ntn_alice_1234567890"},
                ),
                user=self.alice,
            )
            created_id = created["server"]["id"]
            self.assertEqual(created["server"]["scope"], "user")
            self.assertTrue(created["server"]["can_edit"])

            # Bob gets 403 trying to view, update, toggle, or delete Alice's server
            for coro in [
                botler_app.api_get_mcp_server_details(created_id, user=self.bob),
                botler_app.api_update_mcp_server(
                    created_id,
                    botler_app.MCPServerPayload(name="hijack", url="https://evil.example/mcp", scope="user"),
                    user=self.bob,
                ),
                botler_app.api_toggle_mcp_server(
                    created_id,
                    botler_app.MCPServerTogglePayload(enabled=False),
                    user=self.bob,
                ),
                botler_app.api_delete_mcp_server(created_id, user=self.bob),
            ]:
                with self.assertRaises(HTTPException) as err_ctx:
                    await coro
                self.assertEqual(err_ctx.exception.status_code, 403)

            # Alice CAN delete her own server
            del_res = await botler_app.api_delete_mcp_server(created_id, user=self.alice)
            self.assertTrue(del_res["deleted"])
        finally:
            botler_app.db = orig_db
            botler_app.runtime = orig_runtime


if __name__ == "__main__":
    unittest.main()
