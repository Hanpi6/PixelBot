"""Phase 1 基础设施测试。"""

from __future__ import annotations

import pytest


def test_settings_loads_defaults():
    from app.core.config.settings import get_settings

    s = get_settings()
    assert s.app_name == "qqbot"
    assert s.database_url.startswith("sqlite")
    assert s.is_production is False


def test_cache_ttl():
    from app.core.cache import TTLCache

    c = TTLCache(maxsize=3, default_ttl=60)
    c.set("a", 1)
    assert c.get("a") == 1
    c.delete("a")
    assert c.get("a") is None


def test_cache_evict():
    from app.core.cache import TTLCache

    c = TTLCache(maxsize=2, default_ttl=60)
    c.set("a", 1)
    c.set("b", 2)
    c.set("c", 3)
    # 最旧的 a 被淘汰
    assert c.get("a") is None
    assert c.get("b") == 2
    assert c.get("c") == 3


def test_password_hash():
    from app.core.security import hash_password, verify_password

    h = hash_password("secret123")
    assert verify_password("secret123", h)
    assert not verify_password("wrong", h)


def test_role_permission():
    from app.core.security import check_permission
    from app.database.models_auth import UserRole

    assert check_permission(UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value)
    assert not check_permission(UserRole.SUPER_ADMIN.value, UserRole.READONLY.value)
    assert not check_permission(UserRole.ADMIN.value, UserRole.READONLY.value)


def test_rate_limiter():
    import asyncio

    from app.core.http_client import RateLimiter

    async def _run():
        limiter = RateLimiter(rate=1000.0, burst=5)
        # burst 内应立即通过
        for _ in range(5):
            await limiter.acquire()

    asyncio.run(_run())


@pytest.mark.asyncio
async def test_http_client_manager_lifecycle():
    from app.core.http_client import http_manager

    await http_manager.start()
    assert http_manager.client is not None
    await http_manager.close()


@pytest.mark.asyncio
async def test_db_init():
    from app.database import Base
    import app.database.models_registry  # noqa: F401

    tables = list(Base.metadata.tables.keys())
    assert "admin_users" in tables
    assert "monitor_rules" in tables
    assert "subscriptions" in tables
    assert "notification_logs" in tables
