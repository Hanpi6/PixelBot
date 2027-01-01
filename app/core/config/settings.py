"""统一配置系统。

基于 pydantic-settings，从环境变量 / .env 文件加载配置，
启动时校验必填项，敏感配置集中管理。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（本文件位于 app/core/config/settings.py）
BASE_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """全局配置。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------- 基础 ----------
    app_name: str = "qqbot"
    app_env: str = "development"  # production / development
    app_host: str = "127.0.0.1"
    app_port: int = 8080
    log_level: str = "INFO"

    # ---------- 数据库 ----------
    database_url: str = "sqlite+aiosqlite:///./data/qqbot.db"

    superusers: str = ""  # 超级管理员的编号（QQ 号或其他平台的编号），JSON 数组或逗号分隔

    # ---------- 平台（修改后要重启机器人） ----------
    qq_enabled: bool = True  # 用 NoneBot2 连接 OneBot v11，地址和密码由 NoneBot2 从 .env 读取
    discord_token: str = ""  # 填写后启用 Discord
    discord_proxy: str = ""  # 例如 http://127.0.0.1:7890，服务器不能直接连接 Discord 时使用
    bridge_token: str = ""  # 填写后启用通用接口，AstrBot 等框架用它接入
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 8090

    # ---------- Hypixel ----------
    hypixel_api_key: str = ""
    hypixel_guild_keys: str = ""  # 公会密钥，/guild … nw 用；几个公会的用空格或逗号分开
    hypixel_api_base: str = "https://api.hypixel.net"

    # ---------- GitHub ----------
    github_token: str = ""
    github_api_base: str = "https://api.github.com"

    # ---------- Mojang ----------
    mojang_api_base: str = "https://api.mojang.com"
    mojang_session_base: str = "https://sessionserver.mojang.com"

    # ---------- Modrinth ----------
    modrinth_api_base: str = "https://api.modrinth.com"
    modrinth_user_agent: str = "qqbot/1.0 (personal use)"
    elite_contact: str = ""

    # ---------- Web 后台 ----------
    web_admin_user: str = "admin"
    web_admin_password: str = ""
    # 反向代理（Nginx/Caddy）所在的 IP；只有来自这些地址的请求才读取 X-Forwarded-For
    trusted_proxies: str = "127.0.0.1,::1"

    # ---------- 对外网站（可在 Web 后台修改） ----------
    web_register_enabled: bool = True
    web_register_per_ip: int = 3  # 每个 IP 每天最多注册的账号数
    web_max_monitors: int = 10  # 每个用户的监控数量上限
    web_max_subscriptions: int = 10
    # ---------- 登录安全（可在 Web 后台修改） ----------
    login_max_fails: int = 5  # 连续失败多少次后锁定
    login_lock_minutes: int = 15
    login_auto_ban_fails: int = 30  # 24 小时内失败多少次自动封禁 IP；0=不自动封禁
    admin_ip_allowlist: str = ""  # 管理员只能从这些 IP 登录；空=不限制，服务器本机始终允许
    access_log_keep_days: int = 30
    audit_log_keep_days: int = 180

    # ---------- 缓存 / 限流 ----------
    hypixel_rate_limit_per_min: int = 120

    # ---------- 流量控制（按量计费，默认保守） ----------
    traffic_budget_mb_per_day: int = 0  # 每日后台流量预算(MB)，0=仅统计不限制
    profile_cache_ttl: int = 600  # 玩家 profiles 持久缓存(秒)
    museum_cache_ttl: int = 86400  # 博物馆数据缓存(秒)，响应约 600KB
    garden_cache_ttl: int = 3600  # 花园数据缓存(秒)，响应约 3KB
    items_cache_ttl: int = 604800  # 物品数据库同步间隔(秒)，响应约 2MB
    bazaar_cache_ttl: int = 300  # Bazaar 全量数据缓存(秒)，响应约 500KB
    bazaar_history_interval: int = 3600  # Bazaar 价格历史定时采样间隔(秒)，0=关闭
    bazaar_history_min_gap: int = 600  # 两次采样最小间隔(秒)
    bazaar_history_keep_days: int = 0  # Bazaar 价格历史保留天数，0=永久保留
    player_history_keep_days: int = 90  # 玩家快照和总资产历史保留天数，0=永久保留
    ah_page_cache_ttl: int = 900  # AH 单页缓存(秒)，每页约 1.3MB
    reply_as_card: bool = True  # 查询结果用图片卡片回复；关闭后全部用文字
    bot_timezone: str = "UTC+8"  # 显示时间用的时区，可选的写法见 app/core/timeutil.py 的 ZONES
    card_font: str = "default"  # 卡片字体，见 app/renderer/fonts/*.json
    card_compress: bool = False  # 压缩卡片图片，流量约为三分之一
    sensitive_enabled: bool = True  # 发送前审查敏感内容，见 app/core/safety.py
    sensitive_words: str = ""  # 敏感内容清单，每行一个词，只在后台填写，不设默认值
    card_words: str = ""  # 名称替换，每行一个「原来的名称=新名称」，见 app/core/wording.py
    item_aliases: str = ""  # 物品别名，每行一个「物品名=别名1、别名2」，见 app/services/item_aliases.py
    card_item_icons: bool = True  # 卡片显示物品图标，来源见 app/renderer/assets.py
    blacklist_notify: bool = True  # 黑名单里的 QQ 想用指令时，私聊提醒超级管理员
    friend_daily_limit: int = 0  # 每天自动同意几个好友申请，超过的由超级管理员处理；0 表示全部由他处理
    coflnet_enabled: bool = True  # /ahs、/ahtrend、AH 监控优先用 SkyCofl 公开 API（免费、无需 Key）
    ah_max_pages_per_query: int = 2  # 单次 AH 搜索最多拉取页数
    ah_monitor_max_pages: int = 1  # AH 监控单次最多拉取页数
    ah_history_min_gap: int = 1800  # 同一物品价格历史最小记录间隔(秒)
    monitor_tick_seconds: int = 60  # 监控调度轮询间隔(秒)
    bazaar_monitor_min_interval: int = 900  # Bazaar 监控最小检查间隔(秒)
    snapshot_min_interval: int = 300  # 玩家快照最小保存间隔(秒)
    bazaar_fee_rate: float = 0.0125  # Bazaar 卖出手续费率
    # AH 价格数据维护（按量计费可全部设为 0 关闭，仅靠手动 /ahs、/ahrefresh）
    ah_ended_poll_interval: int = 0  # 最近结束拍卖轮询(秒)，每次约 130KB；默认关闭（省流量）
    ah_index_refresh_interval: int = 0  # 全量 AH BIN 索引刷新间隔(秒)；默认关闭（可设 86400 启用）
    ah_index_refresh_pages: int = 60  # 全量刷新页数上限（接口 totalPages 自动截断）
    # SkyHelper 公开市场价格表（pricesV2.json，约 780KB，1.4 万+ 键，含宠物/附魔/宝石/重铸等）
    skyhelper_prices_enabled: bool = True
    skyhelper_prices_url: str = "https://gh-proxy.com/https://raw.githubusercontent.com/SkyHelperBot/Prices/main/pricesV2.json"
    skyhelper_prices_fallback_url: str = "https://raw.githubusercontent.com/SkyHelperBot/Prices/main/pricesV2.json"
    skyhelper_prices_ttl: int = 21600
    networth_include_museum: bool = True  # 计入博物馆捐献物品（博物馆 24h 缓存）

    # ---------- SkyCrypt API（v3，api.shiiyu.moe，补足/兜底；需 API Key） ----------
    skycrypt_api_enabled: bool = True  # 总开关（未配置 key 时不会发起请求）
    skycrypt_api_key: str = ""  # 在 sky.shiiyu.moe Dashboard 申请（skycrypt_ 开头）
    skycrypt_api_base: str = "https://api.shiiyu.moe"
    skycrypt_cache_ttl: int = 1800  # 响应本地缓存（秒，策略要求 ≥300s 且不留存 >30 天）

    # ---------- 市长选举 / 特殊市长（Phase 11） ----------
    mayor_notify_enabled: bool = True  # 选举结果主动推送总开关（群订阅 / 后台目标）
    mayor_poll_interval: int = 600  # 选举状态轮询间隔（秒；0=关闭轮询；需重启 Bot 生效）
    mayor_cache_ttl: int = 120  # 选举 API 响应缓存（秒）


    # ---------- 访问控制（Web 后台可修改并同步到 Bot） ----------
    group_access_mode: str = "open"  # open=所有群可用 / whitelist=仅白名单群（管理员豁免）
    private_access_mode: str = "open"  # open=所有私聊可用 / whitelist=仅白名单 QQ（管理员豁免）

    # ---------- Phase 8 更新订阅 ----------
    updates_check_interval: int = 300  # 订阅调度轮询间隔(秒)
    updates_default_check_interval: int = 1800  # 单个订阅默认检查间隔(秒)
    updates_min_check_interval: int = 600  # 单个订阅最小检查间隔(秒)
    player_watch_enabled: bool = False  # 实验性功能，可能违反 Hypixel 规定，默认关闭
    player_watch_interval: int = 1800  # 玩家上下线检查间隔(秒)
    forge_watch_enabled: bool = False  # 实验性功能，同上
    forge_watch_interval: int = 3600  # 后台锻造监控的查询间隔(秒)
    forge_merge_minutes: int = 1  # 锻造完成时间相差几分钟以内合成一条推送
    updates_cache_ttl: int = 300  # 同一数据源短期内存缓存(秒)，避免多订阅重复拉取
    updates_baseline_events: int = 3  # 新增订阅时保留的基线历史条数（不推送旧消息）
    hypixel_status_url: str = "https://status.hypixel.net/api/v2/summary.json"
    mc_patch_notes_url: str = "https://launchercontent.mojang.com/v2/javaPatchNotes.json"
    mc_patch_content_base: str = "https://launchercontent.mojang.com/v2"
    github_api_version: str = "2022-11-28"

    # ---------- 派生属性 ----------
    @property
    def superuser_set(self) -> set[str]:
        """超级管理员 QQ 号集合（兼容 JSON 数组和逗号分隔）。"""
        raw = self.superusers.strip()
        if not raw:
            return set()
        if raw.startswith("["):
            try:
                return {str(x) for x in json.loads(raw)}
            except json.JSONDecodeError:
                return set()
        return {s.strip() for s in raw.split(",") if s.strip()}

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """获取全局配置单例。"""
    return Settings()


settings = get_settings()
