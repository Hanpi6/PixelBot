"""在 http://127.0.0.1:8080 启动一个装好假资料的网站，按 Ctrl+C 结束。不碰 data/qqbot.db，也不会发 QQ 消息。

    python scripts/dev/site.py

账号 owner（超级管理员）、helper（管理员）、viewer（只读），密码都是 local-ui-test，只存在于临时数据库。
概览里的机器人状态是模拟的，集市、玩家查询等需要密钥的页面会显示读不到。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

from _env import PASSWORD, ROOT, setup

setup("site")

from app import database as db  # noqa: E402
from app.api.dependencies import ensure_initial_admin  # noqa: E402
from app.core.timeutil import utcnow  # noqa: E402
from app.database import init_db, models, models_auth, models_business, models_ops, models_registry  # noqa: E402
from app.services import accounts, bot_requests, task_control  # noqa: E402


def table(name: str):
    return next(getattr(m, name) for m in (models_business, models, models_auth, models_ops, models_registry) if hasattr(m, name))


COMMANDS = [dict(at=(utcnow() - timedelta(minutes=i)).isoformat(), command=c, delay=d, total=round(a + b + e + s, 2), data=a, icons=b, draw=e, send=s, site=w, site_seconds=n) for i, (c, a, b, e, s, w, n, d) in enumerate([
    ("/bazaar", 5.31, 0.42, 0.61, 1.2, "hypixel", 4.98, 1), ("/sb", 1.02, 5.0, 0.55, 0.9, "item_icons", 6.0, 0), ("/help", 0.01, 0, 0.3, 0.44, "", 0, 0)])]  # fmt: skip


class NeroNet(BaseHTTPRequestHandler):
    """假的 NeroNet 状态接口。"""

    def do_GET(self):  # noqa: N802
        body = json.dumps({"ready": True, "nativeConnected": True, "accountBound": True, "networkState": "online", "version": "1.4"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


async def fill() -> None:
    now = utcnow()

    def ago(**kw):
        return now - timedelta(**kw)

    await init_db()
    await ensure_initial_admin()
    await accounts.create_account("helper", PASSWORD, "admin", True)
    await accounts.create_account("viewer", PASSWORD, "readonly", True)
    rule, sub, target, event, note, command, run = map(
        table, ("MonitorRule", "Subscription", "SubscriptionTarget", "UpdateEvent", "NotificationLog", "CustomCommand", "TaskRunLog")
    )
    async with db.async_session_factory() as s:
        for qq, name, admin, white, banned, memo in [
            ("10001", "steve", True, True, False, "群主"),
            ("10002", "小麦", True, False, False, ""),
            ("10003", "<b>坏名字</b><img src=x onerror=alert(1)>", False, False, False, "测试转义"),
            ("10004", "", False, False, True, "刷屏"),
        ]:
            s.add(table("QQUser")(qq_id=qq, nickname=name, is_admin=admin, is_whitelisted=white, is_banned=banned, note=memo, last_active_at=ago(minutes=int(qq[-1]) * 37)))
        for gid, name, white, black, features in [
            ("700001", "天空岛互助群", True, False, "all"),
            ("700002", "集市倒爷交流", False, False, "query,market,monitor"),
            ("700003", "广告群", False, True, ""),
        ]:
            s.add(table("GroupConfig")(group_id=gid, group_name=name, is_whitelisted=white, is_blacklisted=black, features_enabled=features, last_active_at=ago(hours=int(gid[-1]) * 5)))
        s.add(table("PlayerBinding")(qq_id="10001", minecraft_uuid="a" * 32, minecraft_name="steve", is_default=True))
        s.add_all([
            rule(id=1, monitor_type="bazaar", item_id="ENCHANTED_DIAMOND_BLOCK", item_name="Enchanted Diamond Block", condition="below", threshold=205000, extra_filters='{"metric":"buy_price"}', last_value=211300, last_status="ok", last_checked_at=ago(minutes=4)),
            rule(id=2, monitor_type="ah", item_id="HYPERION", item_name="Hyperion", condition="range", threshold=7.5e8, threshold_max=8.2e8, last_value=8.1e8, last_status="triggered", last_checked_at=ago(minutes=9), note="等降价"),
            rule(id=3, monitor_type="bazaar", item_id="BOOSTER_COOKIE", condition="above", threshold=1.2e7, extra_filters='{"metric":"sell_price"}', last_status="error", last_error="Hypixel 返回 HTTP 502", last_checked_at=ago(minutes=30)),
            table("MonitorTarget")(rule_id=1, target_type="group", target_id="700002"),
            table("MonitorTarget")(rule_id=2, target_type="private", target_id="10001"),
            table("MonitorEvent")(rule_id=1, checked_at=ago(minutes=4), value=211300, status="ok", message=""),
            sub(id=1, source="hypixel", ref_id="", ref_name="", events="release,alpha", last_checked_at=ago(minutes=12)),
            sub(id=2, source="modrinth", ref_id="AANobbMI", ref_name="Sodium", events="new_version,changelog", last_checked_at=ago(minutes=20)),
            sub(id=3, source="github", ref_id="hannibal002/SkyHanni", ref_name="hannibal002/SkyHanni", events="release", last_error="GitHub API 403 rate limit exceeded", last_checked_at=ago(hours=1)),
            sub(id=4, source="minecraft", ref_id="", events="release,snapshot", is_paused=True),
            sub(id=5, source="forge", ref_id="ab" * 16, ref_name="Steve", events="done", last_checked_at=ago(minutes=20)),
            target(subscription_id=5, target_type="group", target_id="700001"),
            target(subscription_id=1, target_type="group", target_id="700001"),
            target(subscription_id=1, target_type="private", target_id="10001"),
            target(subscription_id=2, target_type="group", target_id="700001"),
            event(source="hypixel", ref_id="", event_key="k1", category="release", title="SkyBlock 0.24", summary="", url="https://hypixel.net/threads/1", published_at=ago(days=2), created_at=ago(days=2)),
            event(source="modrinth", ref_id="AANobbMI", event_key="k2", category="new_version", title="Sodium 0.8.2", summary="", url="javascript:alert(1)", published_at=ago(hours=7), created_at=ago(hours=7)),
            *[note(event_id=f"e{i}", target_type="group", target_id="700001", content=f"🔔 Hypixel SkyBlock 更新\n第 {i} 条测试内容", status="sent", sent_at=ago(hours=i + 1), created_at=ago(hours=i + 1)) for i in range(60)],
            note(event_id="f1", target_type="private", target_id="10001", content="Hyperion 价格提醒\n当前 810M", status="failed", error="NeroNet 未连接", created_at=ago(minutes=9)),
            command(trigger="查", kind="alias", target="/sb {args}", description="查玩家", use_count=42, is_enabled=True),
            command(trigger="群规", kind="reply", target="欢迎 {args}，请先看群公告。", require_admin=True, use_count=3, is_enabled=True),
            run(job_id="monitor_check", started_at=ago(minutes=2), finished_at=ago(minutes=2), status="ok", summary='{"checked":3}'),
            run(job_id="ah_recent", started_at=ago(minutes=6), status="error", error="TimeoutError()"),
        ])
        s.add_all([table("BotRequest")(created_at=ago(minutes=i * 47), **r) for i, r in enumerate([
            dict(kind="friend", qq="123456701", nickname="小明", comment="想查询自己的地牢数据", flag="a"),
            dict(kind="invite", qq="10002", nickname="小麦", group_id="700009", group_name="SkyBlock 新手互助与市场交流群", flag="b", error=bot_requests.DISABLED),
            dict(kind="join", qq="123456702", nickname="Steve", group_id="700001", group_name="天空岛互助群", comment="问题：从哪里知道本群？答案：朋友介绍", flag="c"),
            dict(kind="friend", qq="123456703", status="expected", handled_by="QQ:10001"),
            dict(kind="friend", qq="123456704", nickname="Alex", status="approved", handled_by="auto", handled_at=now),
            dict(kind="invite", qq="123456705", nickname="路人", group_id="700010", group_name="广告", status="rejected", handled_by="owner", handled_at=ago(hours=3)),
            dict(kind="friend", qq="10004", status="ignored"),
        ], 1)])
        await s.commit()
    await task_control.set_runtime("requests", {"ready": True})


async def requests() -> None:
    """代替机器人执行「申请」页提交的操作。"""
    async def api(action, **_):
        return [{"user_id": 10001}] if action == "get_friend_list" else []

    bot_requests.set_api(api)
    while True:
        for r in await task_control.pending_requests():
            try:
                await task_control.finish_request(r["id"], result=await bot_requests.run(r["payload"], r["requested_by"]) if r["kind"] == "request" else "ok")
            except ValueError as e:
                await task_control.finish_request(r["id"], error=str(e))
        await asyncio.sleep(1)


async def heartbeat() -> None:
    """模拟机器人的状态上报。"""
    start = utcnow() - timedelta(hours=31)
    names = [("ipc_requests", "处理后台提交的操作", False, 5), ("monitor_check", "检查价格监控", False, 60), ("notification_retry", "发送通知和失败重试", False, 30), ("ah_recent", "采样拍卖行成交", True, 300)]
    while True:
        now = utcnow()
        jobs = [dict(id=i, description=d, paused=p, interval_seconds=n, next_run_time=(now + timedelta(seconds=n / 3)).isoformat()) for i, d, p, n in names]
        traffic = dict(day=f"{now:%Y-%m-%d}", total_mb=184.6, by_api={"hypixel_ah": dict(requests=288, mb=121.4, bytes=1), "mojang": dict(requests=31, mb=0.1, bytes=1)})
        await task_control.set_runtime("status", dict(ts=now.isoformat(), pid=4321, self_id="123456700", platforms={"qq": "123456700"}, started_at=start.isoformat(), app_env="production", systemd=True, jobs=jobs, traffic=traffic, commands=COMMANDS))
        await asyncio.sleep(10)


async def main() -> None:
    await fill()
    try:
        threading.Thread(target=HTTPServer(("127.0.0.1", 5100), NeroNet).serve_forever, daemon=True).start()
    except OSError:
        print("5100 端口有别的程序，概览的 NeroNet 状态以它为准")
    web = subprocess.Popen([sys.executable, "-m", "app.api"], cwd=ROOT)
    print(f"http://127.0.0.1:8080/login  账号 owner / helper / viewer，密码 {PASSWORD}，按 Ctrl+C 结束", flush=True)
    beat = asyncio.gather(heartbeat(), requests())
    try:
        while web.poll() is None:
            await asyncio.sleep(0.5)
    finally:
        beat.cancel()
        web.terminate()


try:
    asyncio.run(main())
except KeyboardInterrupt:
    pass
