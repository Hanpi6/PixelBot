"""网站防护：来源 IP 判断、IP 黑名单、登录防暴力破解、请求频率限制与访问记录。"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time
from collections import deque
from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import delete, func, or_, select

import app.database as db
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.database.models_auth import AuditLog
from app.database.models_web import AccessLog, IpBlock
from app.services import audit

logger = structlog.get_logger("web_guard")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


# ============================================================
# 来源 IP
# ============================================================


def parse_ip(raw: Any) -> IPAddress | None:
    try:
        ip = ipaddress.ip_address(str(raw or "").strip())
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def parse_networks(raw: str) -> list[IPNetwork]:
    """解析逗号 / 空格 / 换行分隔的 IP 或网段；格式错误抛 ValueError。"""
    out: list[IPNetwork] = []
    for part in re.split(r"[\s,，;；]+", str(raw or "")):
        if not part:
            continue
        try:
            out.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise ValueError(f"「{part}」不是有效的 IP 或网段") from None
    return out


def in_networks(ip: IPAddress | None, nets: list[IPNetwork]) -> bool:
    return ip is not None and any(ip.version == n.version and ip in n for n in nets)


def _trusted_proxies() -> list[IPNetwork]:
    try:
        return parse_networks(settings.trusted_proxies)
    except ValueError:
        return parse_networks("127.0.0.1,::1")


def from_trusted_proxy(peer: str | None) -> bool:
    return in_networks(parse_ip(peer), _trusted_proxies())


UNKNOWN_IP = "0.0.0.0"  # 经过代理但拿不到真实 IP：不享受本机特权


def client_ip(peer: str | None, forwarded_for: str = "") -> str:
    """真实来源 IP。

    只有直接连接方是可信反向代理时才看 X-Forwarded-For，并且从右往左取第一个不可信地址：
    左边的内容由访客自己填写，不能相信。
    """
    ip = parse_ip(peer)
    if ip is None:
        return str(peer or "")[:45]
    trusted = _trusted_proxies()
    if forwarded_for and in_networks(ip, trusted):
        for part in reversed(forwarded_for.split(",")):
            candidate = parse_ip(part)
            if candidate is None:
                break
            ip = candidate
            if not in_networks(candidate, trusted):
                break
        if ip.is_loopback:  # 真正的本机访问不会带这个头，多半是伪造或代理配置有误
            return UNKNOWN_IP
    return str(ip)


def is_local(ip: str) -> bool:
    """服务器本机（包括 SSH 隧道）。"""
    parsed = parse_ip(ip)
    return parsed is not None and parsed.is_loopback


def ip_key(ip: str) -> str:
    """计数用的来源标识：IPv6 按 /64 归并，否则攻击者可以不断更换后缀。"""
    parsed = parse_ip(ip)
    if parsed is not None and parsed.version == 6:
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return str(parsed or ip)


def admin_ip_allowed(ip: str) -> bool:
    """管理员 IP 白名单；未设置时不限制，服务器本机始终允许（防止把自己锁在外面）。"""
    if is_local(ip):
        return True
    try:
        nets = parse_networks(settings.admin_ip_allowlist)
    except ValueError:
        return False
    return not nets or in_networks(parse_ip(ip), nets)


_OS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Macintosh", "Mac"), ("Linux", "Linux"))
_BROWSERS = (
    (r"MicroMessenger/(\d+)", "微信"),
    (r"\bQQ/(\d+)", "QQ"),
    (r"QQBrowser/(\d+)", "QQ 浏览器"),
    (r"Edg(?:e|A|iOS)?/(\d+)", "Edge"),
    (r"OPR/(\d+)", "Opera"),
    (r"(?:Firefox|FxiOS)/(\d+)", "Firefox"),
    (r"(?:Chrome|CriOS)/(\d+)", "Chrome"),
    (r"Version/(\d+)[\d.]* .*Safari/", "Safari"),
)


def describe_device(ua: str) -> str:
    """把 User-Agent 简化成「Chrome 131，Windows」。"""
    if not ua:
        return "未知设备"
    system = next((label for key, label in _OS if key in ua), "")
    for pattern, label in _BROWSERS:
        if m := re.search(pattern, ua):
            return f"{label} {m.group(1)}" + (f"，{system}" if system else "")
    tool = re.match(r"[\w.-]{1,24}", ua)
    return system or (f"程序 {tool.group(0)}" if tool else "未知设备")


# ============================================================
# 频率限制（单进程内存计数）
# ============================================================


class RateLimiter:
    """滑动窗口：window 秒内最多 limit 次。"""

    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep = 0.0

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if now - self._last_sweep > self.window:
            self._last_sweep = now
            self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window}
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


request_limiter = RateLimiter(240, 60)  # 每个 IP 每分钟的接口请求
_note_limiter = RateLimiter(1, 60)  # 被拦截的请求每个 IP 每分钟只记一条，避免刷爆数据库


# ============================================================
# IP 黑名单
# ============================================================

_BLOCK_TTL = 5.0
_blocks: list[tuple[IPNetwork, Any]] = []
_blocks_loaded: float | None = None


def invalidate_blocks() -> None:
    global _blocks_loaded
    _blocks_loaded = None


async def _load_blocks() -> list[tuple[IPNetwork, Any]]:
    global _blocks, _blocks_loaded
    now = time.monotonic()
    if _blocks_loaded is None or now - _blocks_loaded > _BLOCK_TTL:
        try:
            async with db.async_session_factory() as session:
                rows = (await session.execute(select(IpBlock.network, IpBlock.expires_at))).all()
            _blocks = [(ipaddress.ip_network(n), exp) for n, exp in rows]
            _blocks_loaded = now
        except Exception as e:  # noqa: BLE001
            logger.warning("ip_blocks_load_failed", error=repr(e))  # 沿用上一次的名单
    return _blocks


async def is_blocked(ip: str) -> bool:
    if is_local(ip):
        return False
    parsed = parse_ip(ip)
    blocks = await _load_blocks()
    now = utcnow()
    return any(
        in_networks(parsed, [net]) and (expires is None or expires > now) for net, expires in blocks
    )


def display_network(network: str) -> str:
    """单个 IP 不显示 /32、/128。"""
    return network.removesuffix("/32") if "." in network else network.removesuffix("/128")


async def list_blocks() -> list[dict[str, Any]]:
    now = utcnow()
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(IpBlock).order_by(IpBlock.id.desc()))).scalars().all()
    return [
        {
            "id": r.id,
            "network": display_network(r.network),
            "reason": r.reason,
            "source": r.source,
            "created_by": r.created_by,
            "created_at": r.created_at,
            "expires_at": r.expires_at,
            "active": r.expires_at is None or r.expires_at > now,
        }
        for r in rows
    ]


async def add_block(
    raw: str,
    *,
    reason: str = "",
    hours: int | None = None,
    created_by: str = "",
    source: str = "manual",
    own_ip: str = "",
) -> dict[str, Any]:
    nets = parse_networks(raw)
    if len(nets) != 1:
        raise ValueError("请填写一个 IP 或网段，例如 203.0.113.7 或 203.0.113.0/24")
    net = nets[0]
    if net.prefixlen < (16 if net.version == 4 else 32):
        raise ValueError("范围太大，会误伤大量访客。IPv4 网段最大 /16，IPv6 最大 /32")
    if net.is_loopback or any(net.version == t.version and net.overlaps(t) for t in _trusted_proxies()):
        raise ValueError("不能封禁服务器本机或反向代理，否则所有人都无法访问")
    if in_networks(parse_ip(own_ip), [net]):
        raise ValueError("这个范围包含你现在使用的 IP")
    now = utcnow()
    expires = now + timedelta(hours=hours) if hours else None
    async with db.async_session_factory() as session:
        row = (await session.execute(select(IpBlock).where(IpBlock.network == str(net)))).scalars().first()
        if row is None:
            row = IpBlock(network=str(net), created_at=now)
            session.add(row)
        row.reason, row.source, row.created_by = reason[:255], source, created_by[:64]
        row.expires_at = expires
        await session.commit()
        block_id = row.id
    invalidate_blocks()
    return {"id": block_id, "network": display_network(str(net)), "expires_at": expires}


async def remove_block(block_id: int) -> str | None:
    async with db.async_session_factory() as session:
        row = await session.get(IpBlock, block_id)
        if row is None:
            return None
        network = row.network
        await session.delete(row)
        await session.commit()
    invalidate_blocks()
    return display_network(network)


# ============================================================
# 登录防暴力破解（依据操作记录计数，重启服务不会清零）
# ============================================================

LOGIN_OK = "auth.login"
LOGIN_FAIL = "auth.login_failed"


async def _recent_failures(since) -> list[tuple[Any, str, str]]:
    async with db.async_session_factory() as session:
        rows = await session.execute(
            select(AuditLog.created_at, AuditLog.username, AuditLog.ip)
            .where(AuditLog.action == LOGIN_FAIL, AuditLog.created_at >= since)
            .order_by(AuditLog.id.desc())
            .limit(2000)
        )
        return [(t, str(u).lower(), str(i)) for t, u, i in rows.all()]


async def _last_success(username: str, ip: str):
    async with db.async_session_factory() as session:
        return (
            await session.execute(
                select(func.max(AuditLog.created_at)).where(
                    AuditLog.action == LOGIN_OK, func.lower(AuditLog.username) == username, AuditLog.ip == ip
                )
            )
        ).scalar()


async def login_lock_seconds(username: str, ip: str) -> int:
    """还要等多少秒才能再试；0 表示可以登录。

    - 同一 IP 对同一账号连续失败 N 次：锁定
    - 同一 IP 累计失败 4N 次（换着账号试）：锁定该 IP
    - 同一账号从各处累计失败 4N 次（分布式破解）：只允许近 30 天成功登录过的 IP，
      这样别人无法靠故意输错密码把账号主人锁在外面
    """
    name, now = username.lower(), utcnow()
    window = timedelta(minutes=settings.login_lock_minutes)
    limit = max(1, settings.login_max_fails)
    fails = await _recent_failures(now - window)
    if not fails:
        return 0
    ok_at = await _last_success(name, ip)
    key = ip_key(ip)

    def left(times: list[Any], threshold: int) -> int:
        return max(1, int((times[0] + window - now).total_seconds())) if len(times) >= threshold else 0

    pair = [t for t, u, i in fails if u == name and i == ip and (ok_at is None or t > ok_at)]
    if wait := left(pair, limit):
        return wait
    if is_local(ip):
        return 0
    if wait := left([t for t, _, i in fails if ip_key(i) == key], limit * 4):
        return wait
    known = ok_at is not None and now - ok_at < timedelta(days=30)
    return 0 if known else left([t for t, u, _ in fails if u == name], limit * 4)


async def after_login_failure(ip: str) -> bool:
    """24 小时内失败过多的 IP 自动加入黑名单 24 小时。返回是否已封禁。"""
    threshold = settings.login_auto_ban_fails
    if threshold <= 0 or is_local(ip) or parse_ip(ip) is None:
        return False
    key = ip_key(ip)
    fails = [1 for _, _, i in await _recent_failures(utcnow() - timedelta(hours=24)) if ip_key(i) == key]
    if len(fails) < threshold:
        return False
    try:
        await add_block(key, reason=f"24 小时内登录失败 {len(fails)} 次", hours=24, created_by="系统", source="auto")
    except ValueError:
        return False
    await audit.write("ip_block.auto", key, f"24 小时内登录失败 {len(fails)} 次，封禁 24 小时", username="系统", actor="system")
    return True


# ============================================================
# 访问记录（先放内存，批量写入，减少对数据库的占用）
# ============================================================

_buffer: list[dict[str, Any]] = []
_BUFFER_MAX = 5000
_flush_lock = asyncio.Lock()


def record_access(**row: Any) -> None:
    if len(_buffer) < _BUFFER_MAX:
        _buffer.append(row)


def should_note(ip: str) -> bool:
    return _note_limiter.allow(ip_key(ip))


async def flush_access_logs() -> int:
    async with _flush_lock:
        if not _buffer:
            return 0
        rows, _buffer[:] = list(_buffer), []
        try:
            async with db.async_session_factory() as session:
                session.add_all([AccessLog(**r) for r in rows])
                await session.commit()
        except Exception as e:  # noqa: BLE001
            logger.warning("access_log_flush_failed", rows=len(rows), error=repr(e))
            return 0
        return len(rows)


async def flush_loop(interval: float = 3.0) -> None:
    while True:
        await asyncio.sleep(interval)
        await flush_access_logs()


async def search_access(
    *,
    actor: str = "",
    q: str = "",
    ip: str = "",
    problem: bool = False,
    before_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    stmt = select(AccessLog).order_by(AccessLog.id.desc()).limit(limit)
    if actor:
        stmt = stmt.where(AccessLog.actor == actor)
    if ip:
        stmt = stmt.where(AccessLog.ip == ip)
    if problem:
        stmt = stmt.where(AccessLog.status >= 400)
    if q:
        stmt = stmt.where(
            or_(*(c.contains(q, autoescape=True) for c in (AccessLog.username, AccessLog.ip, AccessLog.path, AccessLog.device)))
        )
    if before_id:
        stmt = stmt.where(AccessLog.id < before_id)
    async with db.async_session_factory() as session:
        rows = (await session.execute(stmt)).scalars().all()
    cols = [c.name for c in AccessLog.__table__.columns]
    return [{c: getattr(r, c) for c in cols} for r in rows]


async def access_summary(hours: int = 24) -> dict[str, int]:
    since = utcnow() - timedelta(hours=hours)
    async with db.async_session_factory() as session:
        total, ips, denied = (
            await session.execute(
                select(
                    func.count(AccessLog.id),
                    func.count(func.distinct(AccessLog.ip)),
                    func.count(AccessLog.id).filter(AccessLog.status.in_((401, 403, 429))),
                ).where(AccessLog.created_at >= since)
            )
        ).one()
        users = (
            await session.execute(
                select(func.count(func.distinct(AccessLog.account_id))).where(
                    AccessLog.created_at >= since, AccessLog.actor == "user"
                )
            )
        ).scalar()
        fails = (
            await session.execute(
                select(func.count(AuditLog.id)).where(AuditLog.created_at >= since, AuditLog.action == LOGIN_FAIL)
            )
        ).scalar()
    return {"requests": int(total), "ips": int(ips), "denied": int(denied), "users": int(users or 0), "login_failed": int(fails or 0)}


async def purge_expired_blocks() -> int:
    async with db.async_session_factory() as session:
        res = await session.execute(delete(IpBlock).where(IpBlock.expires_at < utcnow() - timedelta(days=7)))
        await session.commit()
    return int(res.rowcount or 0)
