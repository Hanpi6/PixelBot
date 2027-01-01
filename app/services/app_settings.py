"""运行时配置覆盖服务（Web 后台可管理 API Key / 开关 / 访问策略）。

- 配置默认来自 .env / Settings；Web 修改写入 system_settings 表作为覆盖值
- Bot 进程每 60 秒 refresh_from_db 应用到内存 settings；Web 修改立即写入并应用（Bot ≤60s 生效）
- 敏感项（type=secret）接口只返回掩码与“已配置”状态，不回传明文，也不写日志
- 部分调度间隔类配置需重启服务后重新注册任务才生效（restart=True 标注）
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

import structlog

import app.database as db
from app.core import safety, wording
from app.core.config.settings import settings
from app.core.timeutil import ZONES, utcnow
from app.renderer import theme
from app.services import item_aliases
from app.database.models_auth import SystemSetting
from sqlalchemy import delete, select

logger = structlog.get_logger("app_settings")

EXPERIMENTAL = "实验性功能"  # 这一类在后台有单独的页面，不列在「设置」里

# key -> 元数据；attr 指 Settings 上的字段名
SETTING_DEFS: dict[str, dict[str, Any]] = {
    "reply_as_card": {
        "label": "用图片卡片回复查询",
        "category": "回复",
        "type": "bool",
        "attr": "reply_as_card",
        "help": "关闭后查询结果都用文字回复。开启时，玩家在指令最后加「文字」也能得到文字版",
    },
    "bot_timezone": {
        "label": "时区",
        "category": "回复",
        "type": "choice",
        "choices": list(ZONES),
        "choice_labels": {k: f"{k}　{v}" if v else k for k, v in ZONES.items()},
        "attr": "bot_timezone",
        "help": "机器人回复、卡片、推送、每日统计和网站显示的时间都使用这个时区。不会自动切换夏令时",
    },
    "card_font": {
        "label": "卡片字体",
        "category": "回复",
        "type": "choice",
        "choices": [c["value"] for c in theme.choices()],
        "choice_labels": {c["value"]: c["label"] for c in theme.choices()},
        "attr": "card_font",
        "help": "在「卡片外观」里可以边选边看效果",
    },
    "card_compress": {
        "label": "压缩卡片图片",
        "category": "回复",
        "type": "bool",
        "attr": "card_compress",
        "help": "图片大小约为原来的三分之一，文字一样清楚，颜色会略少。适合按流量计费的服务器",
    },
    "card_item_icons": {
        "label": "卡片显示物品图标",
        "category": "回复",
        "type": "bool",
        "attr": "card_item_icons",
        "help": "图标从 SkyCofl 和 Mojang 下载，每个物品只下载一次，保存在服务器上。关闭后用文字方块代替",
    },
    "card_words": {
        "label": "名称",
        "category": "回复",
        "type": "words",
        "attr": "card_words",
        "help": "机器人回复里的各种名称，例如把「矿粉」改成「Powder」",
    },
    "item_aliases": {
        "label": "物品别名",
        "category": "回复",
        "type": "aliases",
        "attr": "item_aliases",
        "help": "查询集市和拍卖行时可以使用的叫法，例如用 juice 查询 Sludge Juice",
    },
    "sensitive_enabled": {
        "label": "屏蔽敏感内容",
        "category": "回复",
        "type": "bool",
        "attr": "sensitive_enabled",
        "help": "机器人发出的文字、卡片和推送在发送前审查，命中「敏感内容」清单的部分只保留首尾，其余换成 *",
    },
    "sensitive_words": {
        "label": "敏感内容清单",
        "category": "回复",
        "type": "sensitive",
        "attr": "sensitive_words",
        "help": "审查用的清单，每行一个词；没有填写时不屏蔽",
    },
    "hypixel_api_key": {
        "label": "Hypixel API Key",
        "category": "API 密钥",
        "type": "secret",
        "attr": "hypixel_api_key",
        "help": "Hypixel 官方 Developer Dashboard 申请；查询玩家、存档、拍卖行和新闻时使用",
    },
    "hypixel_guild_keys": {
        "label": "公会 API Key",
        "category": "API 密钥",
        "type": "secret",
        "attr": "hypixel_guild_keys",
        "multiple": True,
        "help": "/guild 玩家名 nw（公会总资产）使用，每个公会一个，可以添加多个。由公会会长在 Hypixel Developer Dashboard 建立 Guild 密钥，只能查询该公会的成员",
    },
    "skycrypt_api_key": {
        "label": "SkyCrypt API Key",
        "category": "API 密钥",
        "type": "secret",
        "attr": "skycrypt_api_key",
        "help": "选填，Hypixel 查询失败时的备用来源。在 https://sky.shiiyu.moe/dashboard 用 Discord 登录后申请，密钥以 skycrypt_ 开头",
    },
    "skycrypt_api_enabled": {
        "label": "使用 SkyCrypt 备用数据",
        "category": "API 密钥",
        "type": "bool",
        "attr": "skycrypt_api_enabled",
        "help": "Hypixel 查询失败时改用 SkyCrypt 的缓存数据，也用于 /skycrypt 指令。需要先设置密钥",
    },
    "github_token": {
        "label": "GitHub Personal Access Token",
        "category": "API 密钥",
        "type": "secret",
        "attr": "github_token",
        "help": "选填。不设置时每小时只能请求 60 次，GitHub 订阅容易失败；设置后是 5000 次",
    },
    "modrinth_user_agent": {
        "label": "Modrinth User-Agent",
        "category": "API 密钥",
        "type": "str",
        "attr": "modrinth_user_agent",
        "help": "Modrinth 要求请求时说明来源，建议写项目名和联系方式",
    },
    "elite_contact": {
        "label": "Elite 联系方式",
        "category": "API 密钥",
        "type": "str",
        "attr": "elite_contact",
        "help": "填写真实的邮箱或网址后，/fc 会用 Elite SkyBlock 补上缺少的竞赛作物和当季作物，联系方式会随请求发给 Elite。留空时不使用。条款见 https://eliteskyblock.com/apiterms",
    },
    "skyhelper_prices_enabled": {
        "label": "启用 SkyHelper 价格表",
        "category": "价格与 Networth",
        "type": "bool",
        "attr": "skyhelper_prices_enabled",
        "help": "用于计算总资产。关闭后改用集市、拍卖行和 NPC 的价格",
    },
    "coflnet_enabled": {
        "label": "启用 SkyCofl 拍卖行查询",
        "category": "价格与 Networth",
        "type": "bool",
        "attr": "coflnet_enabled",
        "help": "/ahs、/ahtrend 和拍卖行监控直接查全服最低价，免费且不需要密钥。关闭或不可用时改查官方拍卖行的前几页，每页约 1.3 MB",
    },
    "networth_include_museum": {
        "label": "Networth 计入博物馆",
        "category": "价格与 Networth",
        "type": "bool",
        "attr": "networth_include_museum",
        "help": "总资产包含捐给博物馆的物品。每个玩家每天约多用 600 KB 流量",
    },
    "bazaar_history_interval": {
        "label": "集市价格记录间隔",
        "category": "流量与调度",
        "type": "int",
        "attr": "bazaar_history_interval",
        "min": 0,
        "max": 86400,
        "restart": True,
        "unit": "秒", "help": "多久记录一次集市价格，用于涨跌幅。0 表示不记录，每次约 0.5 MB",
    },
    "bazaar_history_keep_days": {
        "label": "集市价格保留天数",
        "category": "流量与调度",
        "type": "int",
        "attr": "bazaar_history_keep_days",
        "min": 0,
        "max": 3650,
        "unit": "天", "help": "0 表示永久保留。每天大约新增 4 到 5 万行，更早的记录会自动清理",
    },
    "player_history_keep_days": {
        "label": "玩家历史保留天数",
        "category": "流量与调度",
        "type": "int",
        "attr": "player_history_keep_days",
        "min": 0,
        "max": 3650,
        "unit": "天", "help": "0 表示永久保留。查询玩家时记下的等级、钱包和总资产，更早的会自动永久删除，不影响查询",
    },
    "ah_ended_poll_interval": {
        "label": "拍卖行成交记录间隔",
        "category": "流量与调度",
        "type": "int",
        "attr": "ah_ended_poll_interval",
        "min": 0,
        "max": 86400,
        "restart": True,
        "unit": "秒", "help": "0 表示不记录，比较省流量",
    },
    "ah_index_refresh_interval": {
        "label": "拍卖行全量刷新间隔",
        "category": "流量与调度",
        "type": "int",
        "attr": "ah_index_refresh_interval",
        "min": 0,
        "max": 604800,
        "restart": True,
        "unit": "秒", "help": "0 表示关闭。每次约 60 MB",
    },
    "traffic_budget_mb_per_day": {
        "label": "每日流量上限",
        "category": "流量与调度",
        "type": "int",
        "attr": "traffic_budget_mb_per_day",
        "min": 0,
        "max": 100000,
        "unit": "MB/天", "help": "0 表示不限制。超过后当天的后台检查会暂停，手动查询不受影响",
    },
    "updates_check_interval": {
        "label": "订阅检查频率",
        "category": "流量与调度",
        "type": "int",
        "attr": "updates_check_interval",
        "min": 60,
        "max": 86400,
        "restart": True,
        "unit": "秒", "help": "多久看一次哪些订阅该检查了",
    },
    "updates_default_check_interval": {
        "label": "新订阅的检查间隔",
        "category": "流量与调度",
        "type": "int",
        "attr": "updates_default_check_interval",
        "min": 600,
        "max": 604800,
        "unit": "秒", "help": "新建订阅时的默认值，每个订阅可以单独修改",
    },
    # 实验性功能：可能违反 Hypixel 规定，必须默认关闭。用法和风险写在后台 experimental.js
    "player_watch_enabled": {
        "label": "玩家上下线推送",
        "category": EXPERIMENTAL,
        "type": "bool",
        "attr": "player_watch_enabled",
        "help": "定时查询指定玩家是否在线，上线或下线时通知。可能违反 Hypixel 规定，密钥有被停用的风险",
    },
    "player_watch_interval": {
        "label": "玩家上下线检查间隔",
        "category": EXPERIMENTAL,
        "type": "int",
        "attr": "player_watch_interval",
        "min": 60,
        "max": 86400,
        "unit": "秒",
        "help": "每名玩家多久查询一次。间隔越短通知越及时，密钥被停用的风险也越高",
    },
    "forge_watch_enabled": {
        "label": "锻造监控",
        "category": EXPERIMENTAL,
        "type": "bool",
        "attr": "forge_watch_enabled",
        "help": "定时读取指定玩家的存档，锻造完成时通知。可能违反 Hypixel 规定，密钥有被停用的风险",
    },
    "forge_watch_interval": {
        "label": "锻造监控查询间隔",
        "category": EXPERIMENTAL,
        "type": "int",
        "attr": "forge_watch_interval",
        "min": 600,
        "max": 86400,
        "unit": "秒",
        "help": "每名玩家多久读取一次存档。完成时间由上次读取的结果算出，不需要很短",
    },
    "forge_merge_minutes": {
        "label": "锻造推送合并时间",
        "category": "流量与调度",
        "type": "int",
        "attr": "forge_merge_minutes",
        "min": 0,
        "max": 120,
        "unit": "分钟",
        "help": "从最早完成的一件算起，这段时间内完成的物品合成一条推送，在最后一件完成时发出。用于 /forgenotify 和锻造监控。0 表示只合并同时完成的",
    },
    "updates_min_check_interval": {
        "label": "订阅最短检查间隔",
        "category": "流量与调度",
        "type": "int",
        "attr": "updates_min_check_interval",
        "min": 300,
        "max": 86400,
        "unit": "秒", "help": "订阅的检查间隔不能比这个更短",
    },
    "group_access_mode": {
        "label": "群聊回复模式",
        "category": "访问控制",
        "type": "choice",
        "choices": ["open", "whitelist"],
        "attr": "group_access_mode",
        "help": "仅白名单：只回复「群聊」里加入白名单的群，也只推送到这些群；机器人管理员在哪个群都能用指令。黑名单始终有效",
    },
    "blacklist_notify": {
        "label": "黑名单提醒",
        "category": "访问控制",
        "type": "bool",
        "attr": "blacklist_notify",
        "help": "黑名单里的 QQ 想用指令时，私聊告诉超级管理员。同一个人每 10 分钟最多提醒一次。机器人不会回复他",
    },
    "private_access_mode": {
        "label": "私聊回复模式",
        "category": "访问控制",
        "type": "choice",
        "choices": ["open", "whitelist"],
        "attr": "private_access_mode",
        "help": "仅白名单：只回复「QQ 用户」里加入白名单的人，机器人管理员不受限制。黑名单始终有效",
    },
    "friend_daily_limit": {
        "label": "每天自动同意的好友申请",
        "category": "访问控制",
        "type": "int",
        "attr": "friend_daily_limit",
        "min": 0,
        "max": 500,
        "unit": "个",
        "help": "超过的由超级管理员处理，见「申请」页。0 表示全部由超级管理员处理。黑名单里的人始终不处理",
    },
    "mayor_notify_enabled": {
        "label": "新市长当选推送",
        "category": "市长与选举",
        "type": "bool",
        "attr": "mayor_notify_enabled",
        "help": "新市长当选时通知「市长选举」里启用的群和 QQ。关闭后也不再检查选举",
    },
    "mayor_poll_interval": {
        "label": "选举检查间隔",
        "category": "市长与选举",
        "type": "int",
        "attr": "mayor_poll_interval",
        "min": 0,
        "max": 86400,
        "restart": True,
        "unit": "秒",
        "help": "0 表示不检查，也就不会推送。每次约 3 KB",
    },
    "web_register_enabled": {
        "label": "开放注册",
        "category": "网站",
        "type": "bool",
        "attr": "web_register_enabled",
        "help": "关闭后不能注册新账号，已有账号不受影响",
    },
    "web_register_per_ip": {
        "label": "每个 IP 每天可注册",
        "category": "网站",
        "type": "int",
        "attr": "web_register_per_ip",
        "min": 1,
        "max": 100,
        "unit": "个",
        "help": "防止批量注册。学校、公司等多人共用一个 IP 时可以调高",
    },
    "web_max_monitors": {
        "label": "每个用户的监控上限",
        "category": "网站",
        "type": "int",
        "attr": "web_max_monitors",
        "min": 0,
        "max": 200,
        "unit": "个",
        "help": "只限制在网站上添加，不影响 QQ 指令",
    },
    "web_max_subscriptions": {
        "label": "每个用户的订阅上限",
        "category": "网站",
        "type": "int",
        "attr": "web_max_subscriptions",
        "min": 0,
        "max": 100,
        "unit": "个",
        "help": "多人订阅同一个项目时只会检查一次",
    },
    "login_max_fails": {
        "label": "登录失败锁定次数",
        "category": "登录安全",
        "type": "int",
        "attr": "login_max_fails",
        "min": 3,
        "max": 20,
        "unit": "次",
        "help": "连续输错这么多次密码后暂时锁定，管理员和普通用户都适用",
    },
    "login_lock_minutes": {
        "label": "锁定时间",
        "category": "登录安全",
        "type": "int",
        "attr": "login_lock_minutes",
        "min": 1,
        "max": 1440,
        "unit": "分钟",
        "help": "锁定期间即使密码正确也不能登录",
    },
    "login_auto_ban_fails": {
        "label": "自动封禁 IP",
        "category": "登录安全",
        "type": "int",
        "attr": "login_auto_ban_fails",
        "min": 0,
        "max": 1000,
        "unit": "次",
        "help": "同一 IP 在 24 小时内登录失败这么多次，自动封禁 24 小时。0 表示不自动封禁",
    },
    "admin_ip_allowlist": {
        "label": "管理员允许的 IP",
        "category": "登录安全",
        "type": "str",
        "attr": "admin_ip_allowlist",
        "help": "填写后，管理员账号只能从这些 IP 登录和使用，多个用逗号分隔，可以填网段。留空不限制。通过 SSH 隧道访问始终允许",
    },
    "access_log_keep_days": {
        "label": "访问记录保留天数",
        "category": "登录安全",
        "type": "int",
        "attr": "access_log_keep_days",
        "min": 1,
        "max": 365,
        "unit": "天",
        "help": "更早的访问记录会自动删除",
    },
    "audit_log_keep_days": {
        "label": "操作记录保留天数",
        "category": "登录安全",
        "type": "int",
        "attr": "audit_log_keep_days",
        "min": 30,
        "max": 3650,
        "unit": "天",
        "help": "更早的操作记录会自动删除",
    },
    "log_level": {
        "label": "日志等级",
        "category": "系统",
        "type": "choice",
        "choices": ["DEBUG", "INFO", "WARNING", "ERROR"],
        "attr": "log_level",
        "help": "排查问题时可以临时改成「调试」，之后记得改回「正常」",
    },
}

_BASELINE: dict[str, Any] = {}
_overrides: dict[str, str] = {}


def _ensure_baseline() -> None:
    for key, d in SETTING_DEFS.items():
        attr = d["attr"]
        if attr not in _BASELINE:
            _BASELINE[key] = getattr(settings, attr, d.get("default"))


def _coerce(key: str, raw: Any) -> Any:
    d = SETTING_DEFS[key]
    typ = d["type"]
    if typ == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
        raise ValueError("布尔值格式应为 true/false")
    if typ == "int":
        try:
            val = int(float(str(raw).strip()))
        except (TypeError, ValueError):
            raise ValueError("应为整数") from None
        lo, hi = d.get("min"), d.get("max")
        if lo is not None and val < lo:
            raise ValueError(f"不能小于 {lo}")
        if hi is not None and val > hi:
            raise ValueError(f"不能大于 {hi}")
        return val
    if typ == "words":
        return "\n".join(f"{old}={new}" for old, new in wording.tidy(wording.parse(raw)).items())
    if typ == "aliases":
        return item_aliases.dump(item_aliases.parse(raw))
    if typ == "sensitive":
        return safety.pack(raw)
    if typ == "choice":
        s = str(raw).strip()
        if s not in d.get("choices", []):
            raise ValueError(f"只能为：{', '.join(d.get('choices', []))}")
        return s
    # str / secret
    s = str(raw).strip() if raw is not None else ""
    if typ == "secret":
        return s
    if key == "elite_contact" and (not s.isascii() or not s.isprintable()):
        raise ValueError("联系方式只能使用英文、数字和符号，例如邮箱或网址")
    if key == "modrinth_user_agent" and not s:
        raise ValueError("User-Agent 不能为空")
    if key == "admin_ip_allowlist":
        from app.services.web_guard import parse_networks

        return ", ".join(str(n) for n in parse_networks(s))
    return s


def _apply_one(key: str, raw_value: str) -> None:
    d = SETTING_DEFS[key]
    val = _coerce(key, raw_value)
    setattr(settings, d["attr"], val)


async def refresh_from_db() -> dict[str, Any]:
    """从 system_settings 读取覆盖并应用到当前进程的 settings 对象。"""
    global _overrides
    _ensure_baseline()
    try:
        async with db.async_session_factory() as session:
            rows = (await session.execute(select(SystemSetting))).scalars().all()
            data = {r.key: r.value for r in rows if r.key in SETTING_DEFS}
    except Exception as e:  # noqa: BLE001
        logger.warning("settings_refresh_failed", error=repr(e))
        return {"ok": False, "error": repr(e)}
    # 先恢复基线，再应用覆盖（避免删除覆盖后残留旧值）
    for key, d in SETTING_DEFS.items():
        setattr(settings, d["attr"], _BASELINE.get(key))
    for key, raw in data.items():
        try:
            _apply_one(key, raw)
        except Exception as e:  # noqa: BLE001
            logger.warning("settings_override_invalid", key=key, error=repr(e))
    _overrides = data
    try:
        from app.core.logging.setup import set_log_level

        set_log_level(str(getattr(settings, "log_level", "INFO") or "INFO"))
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "applied": len(data)}


async def get_overrides() -> set[str]:
    try:
        async with db.async_session_factory() as session:
            rows = (await session.execute(select(SystemSetting.key))).all()
            return {r[0] for r in rows if r[0] in SETTING_DEFS}
    except Exception:  # noqa: BLE001
        return set(_overrides.keys())


def get_current(key: str) -> Any:
    d = SETTING_DEFS.get(key)
    if not d:
        return None
    return getattr(settings, d["attr"], _BASELINE.get(key))


def split_keys(text: str) -> list[str]:
    """可以填写多个的密钥（multiple）用空白或逗号分开保存，重复的只留一个。"""
    return list(dict.fromkeys(k for k in re.split(r"[\s,，;；]+", text or "") if k))


def _key_id(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()[:12]


def _mask(v: Any) -> str:
    s = str(v or "")
    if not s:
        return ""
    return "••••••"


async def list_settings_masked() -> list[dict[str, Any]]:
    """返回设置列表，附带默认值便于界面展示。密钥一律隐藏。"""
    _ensure_baseline()
    override_keys = await get_overrides()
    out: list[dict[str, Any]] = []
    for key, d in SETTING_DEFS.items():
        cur = get_current(key)
        typ = d["type"]
        item: dict[str, Any] = {
            "key": key,
            "label": d["label"],
            "category": d["category"],
            "type": typ,
            "help": d.get("help") or "",
            "restart": bool(d.get("restart")),
            "override": key in override_keys,
            "has_override": key in override_keys,
            "choices": d.get("choices"),
            "choice_labels": d.get("choice_labels") or {},
            "min": d.get("min"),
            "max": d.get("max"),
            "unit": d.get("unit") or "",
            "default": None,
        }
        if typ == "secret":
            item["configured"] = bool(cur)
            item["default_configured"] = bool(_BASELINE.get(key))
            if d.get("multiple"):  # 只给最后 4 位，用来分辨是哪一个
                item["keys"] = [{"id": _key_id(k), "tail": k[-4:] if len(k) >= 16 else ""} for k in split_keys(cur)]
            item["value"] = _mask(cur)
            item["masked"] = True
        else:
            item["value"] = cur
            item["masked"] = False
            item["default"] = _BASELINE.get(key)
        out.append(item)
    return out


async def set_setting(key: str, value: Any, username: str = "web") -> dict[str, Any]:
    """写入覆盖值并应用到当前进程。secret 留空/掩码表示不修改。"""
    if key not in SETTING_DEFS:
        raise ValueError(f"未知配置项：{key}")
    d = SETTING_DEFS[key]
    typ = d["type"]
    if typ == "secret":
        sval = str(value or "").strip()
        if not sval or sval.startswith("••"):
            return {"ok": True, "unchanged": True, "key": key}
        if d.get("multiple"):  # 加在原有的后面
            sval = " ".join(split_keys(f"{get_current(key) or ''} {sval}"))
        val = _coerce(key, sval)
        raw = str(val)
    else:
        val = _coerce(key, value)
        raw = "true" if val is True else "false" if val is False else str(val)
    return await _store(key, raw, val, username)


async def remove_key(key: str, key_id: str, username: str = "web") -> dict[str, Any]:
    """删除 multiple 设置里的一个密钥；没有剩下时恢复默认。"""
    if not SETTING_DEFS.get(key, {}).get("multiple"):
        raise ValueError(f"不能逐个删除：{key}")
    now = split_keys(get_current(key))
    left = [k for k in now if _key_id(k) != key_id]
    if len(left) == len(now):
        raise ValueError("密钥不存在，请刷新页面")
    return await _store(key, " ".join(left), " ".join(left), username) if left else await reset_setting(key, username)


async def _store(key: str, raw: str, val: Any, username: str) -> dict[str, Any]:
    d = SETTING_DEFS[key]
    typ = d["type"]
    now = utcnow()
    async with db.async_session_factory() as session:
        row = await session.get(SystemSetting, key)
        if row is None:
            session.add(SystemSetting(key=key, value=raw, updated_at=now))
        else:
            row.value = raw
            row.updated_at = now
        await session.commit()
    _overrides[key] = raw
    setattr(settings, d["attr"], val)
    if key == "log_level":
        try:
            from app.core.logging.setup import set_log_level

            set_log_level(str(val))
        except Exception:  # noqa: BLE001
            pass
    logger.info("setting_updated", key=key, by=username, restart=bool(d.get("restart")), value="***" if typ == "secret" else raw)
    return {
        "ok": True,
        "key": key,
        "restart_required": bool(d.get("restart")),
        "value": _mask(val) if typ == "secret" else val,
    }


async def reset_setting(key: str, username: str = "web") -> dict[str, Any]:
    if key not in SETTING_DEFS:
        raise ValueError(f"未知配置项：{key}")
    _ensure_baseline()
    async with db.async_session_factory() as session:
        await session.execute(delete(SystemSetting).where(SystemSetting.key == key))
        await session.commit()
    _overrides.pop(key, None)
    d = SETTING_DEFS[key]
    setattr(settings, d["attr"], _BASELINE.get(key))
    if key == "log_level":
        try:
            from app.core.logging.setup import set_log_level

            set_log_level(str(_BASELINE.get(key) or "INFO"))
        except Exception:  # noqa: BLE001
            pass
    logger.info("setting_reset", key=key, by=username)
    return {"ok": True, "key": key, "value": "••••••" if d["type"] == "secret" else get_current(key)}
