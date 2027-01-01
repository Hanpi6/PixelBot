"""Phase 8 单元测试：更新订阅（去重、基线、事件过滤、变化检测、重推、日志、工具函数）。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.core.timeutil import utcnow
from app.services.updates.common import (
    UpdateItem,
    parse_human_date,
    parse_iso,
    strip_html,
)
from app.services.updates.minecraft import classify_version


def _item(source: str, ref_id: str, key: str, cat: str, title: str, minutes_ago: int = 0, **kw) -> UpdateItem:
    return UpdateItem(
        source=source,
        ref_id=ref_id,
        event_key=key,
        category=cat,
        title=title,
        summary=kw.pop("summary", f"摘要 {title}"),
        raw_content=kw.pop("raw_content", f"raw {title}"),
        url=kw.pop("url", f"https://example.com/{key}"),
        published_at=kw.pop("published_at", utcnow() - timedelta(minutes=minutes_ago)),
        details=kw.pop("details", {}),
    )


def test_common_time_html_and_version_classification():
    assert parse_human_date("8th December 2026") == datetime(2026, 12, 8)
    assert parse_human_date("27th October 2026").month == 10
    assert parse_iso("2026-12-21T11:54:26.258-05:00").isoformat() == "2026-12-21T16:54:26.258000"
    assert "hello\n- world" in strip_html("<p>hello</p><ul><li>world</li></ul><script>x</script>")
    assert classify_version("26-4-1-pre1", "snapshot") == "pre-release"
    assert classify_version("26-4-1-rc1", "snapshot") == "rc"
    assert classify_version("26.4.1", "release") == "release"
    assert classify_version("26.4-snapshot-1", "snapshot") == "snapshot"


def test_validation_helpers():
    from app.services.subscriptions import normalize_source, normalize_targets, parse_events

    assert normalize_source("sb") == "hypixel"
    assert normalize_source("mc") == "minecraft"
    with pytest.raises(ValueError) as e:
        normalize_source("alpha")
    assert "Alpha" in str(e.value)
    assert normalize_source("version") == "skyblock_version"
    assert parse_events("modrinth", "new_version,changelog") == ["new_version", "changelog"]
    with pytest.raises(ValueError):
        parse_events("github", "snapshot")
    assert normalize_targets([("private", "123"), {"target_type": "group", "target_id": "456"}]) == [
        ("private", "123"),
        ("group", "456"),
    ]
    with pytest.raises(ValueError):
        normalize_targets([("private", "abc")])


async def test_baseline_then_new_event_notifies_once_and_resend(temp_db, monkeypatch):
    from app.services import subscriptions as subs
    from app.services.notifications import notifier

    state = {"items": []}

    async def fake_fetch(sub, force, limit=10):
        return list(state["items"])

    monkeypatch.setattr(subs, "_fetch_events", fake_fetch)
    sent: list[tuple[str, str, str]] = []

    async def fake_sender(target_id, content):
        sent.append((target_id, content, target_id))
        return True

    notifier.register_sender("private", fake_sender)

    state["items"] = [
        _item("hypixel", "skyblock_news", "news:1", "release", "SkyBlock v0.28", 10),
        _item("hypixel", "skyblock_news", "news:2", "release", "SkyBlock v0.27.3", 20),
        _item("hypixel", "skyblock_news", "news:3", "release", "SkyBlock v0.27.2", 30),
        _item("hypixel", "skyblock_news", "news:old", "release", "旧消息", 40),
    ]
    sub = await subs.add_subscription("hypixel", owner_qq="1", targets=[("private", "10001")])
    assert sub["id"] == 1
    # 基线记录当前抓取到的全部条目（防止其余旧条目下次被误判为新事件），且不推送
    assert sub["baseline"]["stored"] == 4
    assert sent == []
    evs = await subs.history_events(subscription_id=1, limit=10)
    assert len(evs) == 4

    # 新事件到达（Alpha 也被订阅默认包含）
    state["items"] = [
        _item("hypixel", "skyblock_news", "news:4", "release", "SkyBlock v0.29", 0),
        _item("hypixel", "skyblock_news", "news:alpha", "alpha", "Alpha 测试更新", 1),
        *state["items"][:3],
    ]
    res = await subs.check_subscription(1, force=True)
    assert res["ok"] and res["new_events"] == 2 and res["notified"] == 2
    assert len(sent) == 2
    assert "SkyBlock v0.29" in sent[1][1]  # 旧→新顺序：alpha 先、release 后
    assert "Alpha 测试更新" in sent[0][1]

    # 重复检查：无新事件，通知去重不再发送
    res2 = await subs.check_subscription(1, force=True)
    assert res2["new_events"] == 0 and res2["notified"] == 0
    assert len(sent) == 2

    # 手重推历史事件（force 重置去重）
    ev = next(e for e in await subs.history_events(subscription_id=1, limit=10) if "v0.29" in e["title"])
    rr = await subs.resend_event(ev["id"])
    assert rr["ok"] and rr["sent"] == 1
    assert len(sent) == 3

    logs = await subs.fetch_logs(subscription_id=1)
    assert any(r["status"] == "baseline" for r in logs) and any(r["status"] == "ok" for r in logs)


async def test_event_filter_and_targets_and_pause(temp_db, monkeypatch):
    from app.services import subscriptions as subs
    from app.services.notifications import notifier

    async def fake_fetch(sub, force, limit=10):
        return state["items"]

    state: dict = {"items": []}
    monkeypatch.setattr(subs, "_fetch_events", fake_fetch)
    sent: list[str] = []

    async def fake_sender(target_id, content):
        sent.append(content)
        return True

    notifier.register_sender("group", fake_sender)
    state["items"] = [_item("hypixel", "skyblock_news", "b1", "release", "基线", 30)]
    sub = await subs.add_subscription(
        "hypixel", owner_qq="1", targets=[("group", "20002")], events="release"
    )
    sid = sub["id"]
    assert (await subs.add_target(sid, "group", "30003")) == [
        {"target_type": "group", "target_id": "20002"},
        {"target_type": "group", "target_id": "30003"},
    ]
    state["items"] = [
        _item("hypixel", "skyblock_news", "a1", "alpha", "Alpha 条目", 1),
        _item("hypixel", "skyblock_news", "r1", "release", "正式条目", 0),
    ]
    res = await subs.check_subscription(sid, force=True)
    # alpha 不匹配 release 过滤：写入历史但不推送；release 推送到 2 个目标
    assert res["new_events"] == 2 and res["matched_events"] == 1 and res["notified"] == 2
    assert all("正式条目" in x for x in sent) and len(sent) == 2

    # 暂停后不推送
    await subs.pause_subscription(sid, True)
    state["items"] = [_item("hypixel", "skyblock_news", "r2", "release", "暂停期间条目", 0)]
    res2 = await subs.check_subscription(sid, force=True)
    assert res2["new_events"] == 1 and res2["notified"] == 0

    targets = await subs.remove_target(sid, "group", "30003")
    assert targets == [{"target_type": "group", "target_id": "20002"}]
    with pytest.raises(ValueError):
        await subs.update_subscription(sid, interval=1)
    updated = await subs.update_subscription(sid, events="release,alpha", interval=900)
    assert updated is not None and updated["interval"] == 900 and updated["events"] == "release,alpha"


async def test_modrinth_changelog_change_detection(temp_db, monkeypatch):
    from app.services import subscriptions as subs
    from app.services.notifications import notifier
    from app.services.updates import modrinth as mr_svc

    async def fake_project(ref):
        return {
            "id": "PID1",
            "slug": "sodium",
            "title": "Sodium",
            "project_type": "mod",
            "loaders": ["fabric"],
            "game_versions": ["1.21"],
        }

    monkeypatch.setattr(mr_svc, "resolve_project", fake_project)
    state: dict = {"items": []}

    async def fake_fetch(sub, force, limit=10):
        return state["items"]

    monkeypatch.setattr(subs, "_fetch_events", fake_fetch)
    sent: list[str] = []

    async def fake_sender(target_id, content):
        sent.append(content)
        return True

    notifier.register_sender("private", fake_sender)
    base_details = {
        "version_id": "V1",
        "version_number": "1.0.0",
        "version_type": "release",
        "game_versions": ["1.21"],
        "loaders": ["fabric"],
        "changelog": "first changelog",
        "files": [{"filename": "a.jar"}],
    }
    state["items"] = [
        _item("modrinth", "PID1", "v:V1:fp1", "new_version", "Sodium 1.0.0", 10, details=dict(base_details))
    ]
    sub = await subs.add_subscription(
        "modrinth", "PID1", owner_qq="1", targets=[("private", "10001")],
        events="new_version,changelog,tags",
    )
    # baseline 直接把 PID1 记为项目 id，不校验 ref_id 的真实性（_fetch_events 已 mock）
    assert sub["ref_id"] == "PID1"
    assert sent == []

    # 同版本号但 changelog 被修改（新指纹 → 新 event_key）
    changed = dict(base_details, changelog="updated changelog text", files=[{"filename": "a.jar"}])
    state["items"] = [
        _item("modrinth", "PID1", "v:V1:fp2", "new_version", "Sodium 1.0.0", 9, details=changed)
    ]
    res = await subs.check_subscription(sub["id"], force=True)
    assert res["new_events"] == 1 and res["notified"] == 1
    assert "更新日志变更" in sent[0]
    evs = await subs.history_events(subscription_id=sub["id"], limit=5)
    assert any(e["category"] == "changelog" for e in evs)


async def test_crud_duplicate_delete_and_stats(temp_db, monkeypatch):
    from app.services import subscriptions as subs

    async def fake_fetch(sub, force, limit=10):
        return [_item(sub.source, sub.ref_id, "k1", "release", "t", 0)]

    monkeypatch.setattr(subs, "_fetch_events", fake_fetch)
    s = await subs.add_subscription("minecraft", owner_qq="1", targets=[])
    assert s["source"] == "minecraft" and s["ref_id"] == "java"
    assert s["targets"] == []
    with pytest.raises(ValueError):
        await subs.add_subscription("minecraft", owner_qq="1", targets=[])
    st = await subs.stats()
    assert st["subscriptions"] == 1 and st["events"] >= 1
    assert await subs.delete_subscription(s["id"]) is True
    assert await subs.get_subscription(s["id"]) is None


async def test_source_ref_parsing_and_templates(temp_db):
    from app.services.notifications.templates import render_update
    from app.services.updates import github as gh_svc
    from app.services.updates import modrinth as mr_svc

    assert mr_svc.parse_ref("https://modrinth.com/mod/sodium?foo=1") == "sodium"
    assert mr_svc.parse_ref("https://modrinth.com/resourcepack/foo") == "foo"
    assert mr_svc.parse_ref("AANobbMI") == "AANobbMI"
    with pytest.raises(ValueError):
        mr_svc.parse_ref("https://example.com/x")
    assert gh_svc.parse_ref("https://github.com/owner/repo.git") == ("owner", "repo")
    assert gh_svc.parse_ref("owner/repo") == ("owner", "repo")
    with pytest.raises(ValueError):
        gh_svc.parse_ref("not-a-repo")

    msg = await render_update(
        {
            "source": "minecraft",
            "category": "release",
            "title": "Minecraft: Java Edition 26.4.1",
            "summary": "中文摘要",
            "raw_content": "<p>body</p>",
            "url": "https://example.com/x",
        },
        "Java",
    )
    assert msg.splitlines() == ["⛏ Minecraft: Java Edition 26.4.1", "Minecraft 正式版", "https://example.com/x"]
