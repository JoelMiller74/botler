"""Redis-backed (with in-memory TTL fallback) state & cache layer for stateless Botler replicas."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

try:
    import redis
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - local dev/test without redis package
    redis = None  # type: ignore[assignment]
    RedisError = Exception  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

_RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class BotlerCache:
    """Shared Redis cache/state store for OIDC state, OAuth2 tokens, and distributed session locks.

    Falls back transparently to a thread-safe in-memory TTL store when REDIS_URL is unset.
    """

    def __init__(self, redis_url: str = "", *, client: Any = None) -> None:
        self.redis_url = (redis_url or "").strip()
        self._mem: dict[str, tuple[str, float]] = {}
        self._mem_lock = threading.Lock()
        self._client: Any = None

        if client is not None:
            self._client = client
            self.backend = "redis"
        elif self.redis_url:
            if redis is None:
                raise RuntimeError(
                    "REDIS_URL is configured, but the 'redis' package is not installed."
                )
            self._client = redis.Redis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=3.0,
                socket_timeout=3.0,
                health_check_interval=30,
            )
            self.backend = "redis"
        else:
            self.backend = "memory"

    def _prune_mem_unlocked(self, now: float) -> None:
        expired = [k for k, (_, exp) in self._mem.items() if exp <= now]
        for k in expired:
            self._mem.pop(k, None)

    def get_json(self, key: str) -> Any | None:
        if self._client is not None:
            try:
                raw = self._client.get(key)
                return json.loads(raw) if raw is not None else None
            except (RedisError, json.JSONDecodeError) as exc:
                logger.warning("Redis get_json failed for %s: %s", key, exc)
                return None

        now = time.monotonic()
        with self._mem_lock:
            item = self._mem.get(key)
            if not item:
                return None
            raw, exp = item
            if exp <= now:
                self._mem.pop(key, None)
                return None
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return None

    def set_json(self, key: str, value: Any, *, ttl: int) -> None:
        ttl_sec = max(1, int(ttl))
        raw = json.dumps(value)
        if self._client is not None:
            try:
                self._client.set(key, raw, ex=ttl_sec)
                return
            except RedisError as exc:
                logger.warning("Redis set_json failed for %s: %s", key, exc)
                return

        now = time.monotonic()
        with self._mem_lock:
            self._prune_mem_unlocked(now)
            self._mem[key] = (raw, now + ttl_sec)

    def pop_json(self, key: str) -> Any | None:
        if self._client is not None:
            try:
                if hasattr(self._client, "getdel"):
                    raw = self._client.getdel(key)
                else:
                    pipe = self._client.pipeline()
                    pipe.get(key)
                    pipe.delete(key)
                    raw = pipe.execute()[0]
                return json.loads(raw) if raw is not None else None
            except (RedisError, json.JSONDecodeError) as exc:
                logger.warning("Redis pop_json failed for %s: %s", key, exc)
                return None

        now = time.monotonic()
        with self._mem_lock:
            item = self._mem.pop(key, None)
            if not item:
                return None
            raw, exp = item
            if exp <= now:
                return None
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return None

    def delete(self, key: str) -> None:
        if self._client is not None:
            try:
                self._client.delete(key)
                return
            except RedisError as exc:
                logger.warning("Redis delete failed for %s: %s", key, exc)
                return

        with self._mem_lock:
            self._mem.pop(key, None)

    def _try_acquire_lock(self, key: str, token: str, ttl: int) -> bool:
        if self._client is not None:
            try:
                return bool(self._client.set(key, token, nx=True, ex=max(1, int(ttl))))
            except RedisError as exc:
                logger.warning("Redis lock acquire failed for %s: %s", key, exc)
                return True  # fail-open so chat remains available if Redis blips

        now = time.monotonic()
        with self._mem_lock:
            existing = self._mem.get(key)
            if existing and existing[1] > now:
                return False
            self._mem[key] = (token, now + max(1, int(ttl)))
            return True

    def _release_lock(self, key: str, token: str) -> None:
        if self._client is not None:
            try:
                self._client.eval(_RELEASE_LOCK_LUA, 1, key, token)
                return
            except RedisError as exc:
                logger.warning("Redis lock release failed for %s: %s", key, exc)
                return

        with self._mem_lock:
            existing = self._mem.get(key)
            if existing and existing[0] == token:
                self._mem.pop(key, None)

    @asynccontextmanager
    async def distributed_lock(
        self,
        key: str,
        *,
        ttl: int = 120,
        wait_timeout: float = 15.0,
    ) -> AsyncIterator[bool]:
        """Acquire a short-lived distributed lock across Botler workers."""
        token = secrets.token_hex(16)
        deadline = time.monotonic() + max(0.1, float(wait_timeout))
        acquired = False
        while time.monotonic() < deadline:
            if self._try_acquire_lock(key, token, ttl):
                acquired = True
                break
            await asyncio.sleep(0.05)
        try:
            yield acquired
        finally:
            if acquired:
                self._release_lock(key, token)

    def ping(self) -> bool:
        if self._client is not None:
            try:
                return bool(self._client.ping())
            except RedisError:
                return False
        return True

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error closing Redis client: %s", exc)
            self._client = None
