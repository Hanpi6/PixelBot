"""默认输出模板：更新订阅 / 通知 / 运行状态 / QQ 管理指令 / 自定义指令管理。"""

from __future__ import annotations

from app.services.output_system import samples as ex
from app.services.output_system.schema import D, V

SUB_HELP = """📰 更新订阅：有新内容时自动推送

添加（推送到当前群或私聊）
/sub add hypixel　SkyBlock 更新
/sub add version　SkyBlock 版本号
/sub add status　Hypixel 故障和维护
/sub add firesale　Fire Sale
/sub add minecraft　Minecraft 更新
/sub add modrinth 项目名　Modrinth 项目
/sub add github 作者/仓库　GitHub 仓库
/sub add player 玩家名　玩家上下线

管理
/sub list　查看订阅和编号
/sub pause 编号　暂停
/sub resume 编号　恢复
/sub del 编号　删除

详细用法：/help sub
在后台「更新订阅」中也可以操作。"""

UPDATES_HELP = """🔔 查看最新更新
/updates hypixel　SkyBlock 更新
/updates version　SkyBlock 当前版本号
/updates mc　Minecraft 更新
/updates status　Hypixel 故障和维护
/updates modrinth 项目名　例如 sodium
/updates github 作者/仓库

默认显示 3 条，在末尾加数字可以改，最多 5 条。"""

ADMIN_HELP = """🛠 管理机器人
/qqadmin status　运行情况
/qqadmin api　密钥和今天的流量
/qqadmin tasks　定时任务
/qqadmin notify　最近的通知
/qqadmin group 群号 show　查看群设置
/qqadmin ban add QQ号　加入黑名单
/qqadmin bind list　查看玩家绑定
/qqadmin refresh bazaar　刷新集市价格

详细用法：/help qqadmin
完整的管理功能请使用网站后台。"""

CUSTOM_HELP = """🧩 自定义指令
/customcmd list　查看全部
/customcmd add alias 查 /sb {args}　发「查 Steve」等于「/sb Steve」
/customcmd add reply 群规 请先看群公告　发「群规」自动回复这句话
/customcmd del 触发词　删除
/customcmd disable 触发词　停用
/customcmd enable 触发词　启用

修改后约 10 秒生效。"""

DEFS = [
    # ---------------- /updates ----------------
    D("updates.help", "/updates 帮助", "updates", "updates", "/updates 无参数时的用法说明。", UPDATES_HELP),
    D(
        "updates.list",
        "/updates 列表结果",
        "updates",
        "updates",
        "公开更新查询（Hypixel / Minecraft / Statuspage / Modrinth / GitHub）的统一列表模板。",
        """{{ icon }} {{ label }}
{% for it in items %}
· {{ it.title }}
  {{ it.tag }}{% if it.date %}，{{ it.date }}{% endif %}{% if it.meta %}，{{ it.meta }}{% endif %}
  {{ it.url }}
{% endfor %}""",
        [
            V("icon", "图标 emoji", "📰"),
            V("label", "来源标题", "Hypixel SkyBlock 官方更新"),
            V("count", "显示条数", 3),
            V("note", "标题后的补充说明", "（官方 API 仅提供标题/日期/链接，无正文；Alpha 无公开独立接口）"),
            V("items", "条目列表 [{tag, title, date, meta, summary, url}]，summary 已裁剪", [
                {"tag": "正式", "title": "SkyBlock 0.24 Update", "date": "2026-12-20", "meta": "", "summary": "摘要文本…", "url": "https://hypixel.net/threads/example"}
            ]),
        ],
        extra_sample={"items": [{"tag": "正式", "title": "SkyBlock 0.24 Update", "date": "2026-12-20", "meta": "", "summary": "摘要文本…", "url": "https://hypixel.net/threads/example"}]},
    ),
    D("updates.status_ok", "/updates status 正常", "updates", "updates", "Hypixel 状态正常时提示。", "✅ Hypixel 服务器正常，没有故障或维护公告", [V("label", "来源标题", "Hypixel 服务器状态")]),
    D("updates.no_data", "/updates 无数据", "updates", "updates", "来源暂无数据时提示。", "{{ label }} 暂无数据。", [V("label", "来源标题", "Minecraft Java 版更新")]),
    D("updates.usage_modrinth", "/updates modrinth 用法", "updates", "updates", "缺少 Modrinth 项目参数时提示。", "请指定项目例如：/updates modrinth sodium"),
    D("updates.usage_github", "/updates github 用法", "updates", "updates", "缺少 GitHub 仓库参数时提示。", "请指定仓库例如：/updates github CaffeineMC/sodium"),
    D("updates.no_github_releases", "/updates github 无 Release", "updates", "updates", "仓库没有公开 Release 时提示。", "{{ ref }} 暂无发布版本", [V("ref", "仓库引用", "owner/repo")]),

    # ---------------- 推送 ----------------
    D(
        "update.push",
        "更新推送",
        "updates",
        "sub",
        "订阅的内容有更新时，推送到群或私聊的消息。",
        """{{ icon }} {{ title }}
{{ kind }}{% if date %}，{{ date }}{% endif %}{% if note %}
{{ note }}{% endif %}{% if url %}
{{ url }}{% endif %}""",
        [
            V("icon", "图标", "📰"),
            V("title", "标题", "SkyBlock 0.24 Update"),
            V("kind", "内容类型，例如 SkyBlock 更新、Minecraft 快照", "SkyBlock 更新"),
            V("date", "发布日期，没有时为空", "12-20"),
            V("note", "一句补充：支持的版本、公告的第一句等，没有时为空", ""),
            V("url", "原文链接", "https://hypixel.net/threads/example"),
            V("source", "来源：hypixel / skyblock_version / hypixel_status / firesale / minecraft / modrinth / github", "hypixel"),
            V("name", "订阅的项目名", "SkyBlock 官方更新"),
        ],
    ),

    D(
        "player.push",
        "玩家上下线推送",
        "updates",
        "watch",
        "监控的玩家登录或退出 Hypixel 时推送的消息。",
        """{% if online %}🟢 {{ name }} 已上线{% if game %}，正在玩 {{ game }}{% endif %}{% else %}⚪ {{ name }} 已下线{% if duration %}，本次在线 {{ duration }}{% endif %}{% endif %}{% if time %}
{{ time }}{% endif %}""",
        [V("name", "玩家名", "Steve"), V("online", "是否为上线", True), V("game", "上线时所在的游戏，可空", "SkyBlock"), V("duration", "本次在线时长，只有下线时有", ""), V("time", "登录或退出时间", "2026-12-28 21:40:12")],
    ),

    # ---------------- /watch ----------------
    D(
        "watch.list",
        "/watch 列表",
        "updates",
        "watch",
        "此处监控的玩家和当前状态。",
        """👀 玩家上下线推送
{% if not enabled %}
⚠️ 此功能未启用，不会检查和通知。可由超级管理员在后台「实验性功能」中开启。
{% endif %}{% for p in players %}
{{ p.name }}：{{ p.state }}{% else %}
暂无监控的玩家。{% endfor %}

添加：/watch 玩家名
取消：/watch 玩家名 off""",
        [V("enabled", "后台是否开启了上下线检查", True), V("players", "玩家：name / state", [{"name": "Steve", "state": "在线，2026-12-28 21:40:12 登录"}, {"name": "XiaoMai", "state": "离线，2026-12-28 20:03:55 退出"}])],
    ),
    D("watch.added", "/watch 已添加", "updates", "watch", "添加成功。", "✅ 已开始监控 {{ name }}，上线和下线时会在此处通知", [V("name", "玩家名", "Steve")]),
    D("watch.failed", "/watch 无法添加", "updates", "watch", "未启用、玩家未公开在线状态或人数已满。", "⚠️ 无法监控：{{ message }}", [V("message", "原因", "该玩家未公开在线状态，无法监控")]),
    D("watch.exists", "/watch 已存在", "updates", "watch", "此处已经在监控这名玩家。", "此处已在监控 {{ name }}", [V("name", "玩家名", "Steve")]),
    D("watch.removed", "/watch 已取消", "updates", "watch", "取消成功。", "✅ 已取消监控 {{ name }}", [V("name", "玩家名", "Steve")]),
    D("watch.not_found", "/watch 未监控", "updates", "watch", "要取消的玩家不在列表里。", "此处没有监控 {{ name }}", [V("name", "玩家名", "Steve")]),
    D("watch.denied", "/watch 无权限", "updates", "watch", "群里只有群主和管理员可以修改。", "仅群主和管理员可以在群内修改监控的玩家，私聊机器人可为自己添加"),
    D("watch.full", "/watch 已满", "updates", "watch", "同一个群或私聊监控的玩家太多。", "此处最多监控 {{ max }} 名玩家", [V("max", "上限", 10)]),

    # ---------------- /sub ----------------
    D("sub.help", "/sub 帮助", "updates", "sub", "/sub 无参数时的完整用法说明。", SUB_HELP),
    D("sub.empty", "/sub list 空", "updates", "sub", "当前没有订阅时的提示。", "暂无订阅。发送 /sub 查看添加方法。"),
    D("sub.list", "/sub list 结果", "updates", "sub", "订阅列表（每条由 sub.item 模板渲染）。", "📋 订阅\n\n{{ lines }}", [V("lines", "由 sub.item 拼接的文本", "📋 示例订阅")]),
    D(
        "sub.item",
        "订阅条目",
        "updates",
        "sub",
        "单条订阅的展示格式（被 sub.list 逐条调用）。",
        """#{{ id }} {{ ref_name }}{% if flags %} 已暂停{% endif %}
　推送：{{ events }}
　推送目标：{{ targets_text }}{% if last_error %}
　⚠️ 上次检查失败{% endif %}""",
        [V(k, d, s) for k, d, s in [
            ("id", "订阅 ID", 3),
            ("source", "来源", "hypixel"),
            ("ref_name", "项目/来源名称", "Hypixel SkyBlock 官方更新"),
            ("ref_id", "引用 ID", ""),
            ("flags", "状态标记（如 ⏸暂停）", ""),
            ("events", "事件过滤", "release,alpha"),
            ("interval", "检查间隔（秒）", 1800),
            ("targets_text", "推送目标文本（无则“无（不推送）”）", "group:123456789"),
            ("last_checked_at", "最近检查时间", "2026-12-23 23:30:26"),
            ("last_event_at", "最近事件时间", "2026-12-20 08:00:26"),
            ("owner_qq", "创建者 QQ", "123456789"),
            ("last_error", "最近错误（可空）", ""),
        ]],
    ),
    D(
        "sub.sources",
        "/sub sources 来源列表",
        "updates",
        "sub",
        "可用订阅来源与事件/说明。",
        """📚 可订阅的内容
{% for s in sources %}
{{ s.source }}：{{ s.label }}
　events 可选值：{{ s.events_text }}
{% endfor %}""",
        [V("sources", "来源列表 [{source, label, events_text, default_text, note}]", [
            {"source": "hypixel", "label": "Hypixel SkyBlock 官方更新", "events_text": "release, alpha", "default_text": "release, alpha", "note": "来源 Hypixel 官方 /v2/skyblock/news"}
        ])],
    ),
    D(
        "sub.add_ok",
        "/sub add 成功",
        "updates",
        "sub",
        "成功添加订阅后的反馈（含基线抓取说明与订阅详情）。",
        """✅ 已订阅 {{ ref_name }}（编号 {{ id }}）
有新内容时会推送到这里{{ note }}""",
        [
            V("id", "订阅 ID", 3),
            V("ref_name", "项目/来源名称", "Hypixel SkyBlock 官方更新"),
            V("events", "事件过滤", "release,alpha"),
            V("interval", "检查间隔（秒）", 1800),
            V("note", "基线说明（可为空）", "\n基线：抓取 5 条，记录历史 5 条（不推旧消息）"),
            V("item_text", "由 sub.item 渲染的订阅详情", "#3 [hypixel] ..."),
        ],
    ),
    D("sub.usage_add", "/sub add 用法", "updates", "sub", "/sub add 参数不足时的用法。", "缺少订阅来源，例如：/sub add hypixel\n发送 /sub 查看全部用法"),
    D("sub.need_ref", "/sub add 缺项目参数", "updates", "sub", "来源需要项目/仓库参数时提示。", "缺少项目名，例如：/sub add {{ source }} {{ 'CaffeineMC/sodium' if source == 'github' else 'sodium' }}", [V("source", "来源 key", "modrinth")]),
    D("sub.usage_target", "/sub target 用法", "updates", "sub", "/sub target 参数不足时的用法。", "格式：\n/sub target add 订阅编号 group 群号\n/sub target add 订阅编号 private QQ号\n将 add 换成 del 即可取消推送。"),
    D("sub.usage_del", "/sub del 用法", "updates", "sub", "/sub del 缺少 ID 时的用法。", "缺少订阅编号，例如：/sub del 3\n编号可通过 /sub list 查看"),
    D("sub.usage_state", "/sub pause/resume 用法", "updates", "sub", "/sub pause/resume 缺少 ID 时的用法。", "缺少订阅编号，例如：/sub {{ action }} 3\n编号可通过 /sub list 查看", [V("action", "子命令", "pause")]),
    D("sub.usage_events", "/sub events 用法", "updates", "sub", "/sub events 缺少 ID 时的用法。", "格式：/sub events 3 release,alpha\n可用内容请发送 /sub sources 查看"),
    D("sub.usage_interval", "/sub interval 用法", "updates", "sub", "/sub interval 缺少参数时的用法。", "格式：/sub interval 3 1800\n表示每 1800 秒检查一次"),
    D("sub.usage_check", "/sub check 用法", "updates", "sub", "/sub check 缺少 ID 时的用法。", "缺少订阅编号，例如：/sub check 3\n编号可通过 /sub list 查看"),
    D("sub.usage_history", "/sub history 用法", "updates", "sub", "/sub history 缺少 ID 时的用法。", "缺少订阅编号，例如：/sub history 3\n编号可通过 /sub list 查看"),
    D("sub.usage_log", "/sub log 用法", "updates", "sub", "/sub log 缺少 ID 时的用法。", "缺少订阅编号，例如：/sub log 3\n编号可通过 /sub list 查看"),
    D("sub.usage_resend", "/sub resend 用法", "updates", "sub", "/sub resend 缺少事件 ID 时的用法。", "缺少更新编号，例如：/sub resend 101\n编号可通过 /sub history 订阅编号 查看"),
    D("sub.not_found", "/sub 订阅不存在", "updates", "sub", "找不到订阅时的提示。", "未找到编号为 {{ id }} 的订阅", [V("id", "订阅 ID", 99)]),
    D("sub.deleted", "/sub 删除成功", "updates", "sub", "删除订阅后的反馈。", "✅ 已删除订阅 #{{ id }}", [V("id", "订阅 ID", 3)]),
    D("sub.paused", "/sub 暂停成功", "updates", "sub", "暂停订阅后的反馈。", "✅ 订阅 #{{ id }} 已暂停", [V("id", "订阅 ID", 3)]),
    D("sub.resumed", "/sub 恢复成功", "updates", "sub", "恢复订阅后的反馈。", "✅ 订阅 #{{ id }} 已恢复", [V("id", "订阅 ID", 3)]),
    D("sub.events_set", "/sub events 成功", "updates", "sub", "设置事件过滤后的反馈。", "✅ 订阅 #{{ id }} 推送内容已更新：{{ events }}", [V("id", "订阅 ID", 3), V("events", "事件列表", "release,alpha")]),
    D("sub.interval_set", "/sub interval 成功", "updates", "sub", "设置检查间隔后的反馈。", "✅ 订阅 #{{ id }} 检查间隔已更新：每 {{ (interval / 60)|round|int }} 分钟检查一次", [V("id", "订阅 ID", 3), V("interval", "间隔秒数", 3600)]),
    D("sub.target_updated", "/sub target 成功", "updates", "sub", "修改推送目标后的反馈。", "✅ 订阅 #{{ id }} 推送目标已更新：{{ targets_text }}", [V("id", "订阅 ID", 3), V("targets_text", "目标文本（无则“无”）", "group:123456789")]),
    D("sub.check_failed", "/sub check 失败", "updates", "sub", "手动检查订阅失败时的反馈。", "⚠️ 检查失败：{{ error }}", [V("id", "订阅 ID", 3), V("error", "错误", "请求超时")]),
    D(
        "sub.check_ok",
        "/sub check 成功",
        "updates",
        "sub",
        "手动检查订阅完成后的统计反馈。",
        "✅ 检查完成，{% if new_events %}发现 {{ new_events }} 条新内容，推送了 {{ notified }} 次{% else %}没有新内容{% endif %}",
        [
            V("id", "订阅 ID", 3),
            V("fetched", "抓取条数", 5),
            V("new_events", "新事件条数", 1),
            V("matched_events", "匹配过滤条数", 1),
            V("notified", "推送次数", 1),
            V("duration_ms", "耗时毫秒", 420),
        ],
    ),
    D(
        "sub.history",
        "/sub history 结果",
        "updates",
        "sub",
        "订阅历史事件列表（每条由 sub.event_item 渲染；无历史时 lines 为“暂无历史事件”）。",
        """📜 {{ ref_name }} 最近的更新

{{ lines }}""",
        [V("id", "订阅 ID", 3), V("ref_name", "项目/来源名称", "Hypixel SkyBlock 官方更新"), V("count", "事件条数", 1), V("lines", "事件文本", "#101 [hypixel/release] 标题")],
    ),
    D(
        "sub.event_item",
        "历史事件条目",
        "updates",
        "sub",
        "单条历史事件的展示格式（被 sub.history 逐条调用）。",
        """#{{ id }} {{ title }}{% if published_at %}（{{ published_at }}）{% endif %}{% if url %}
　{{ url }}{% endif %}""",
        [V(k, d, s) for k, d, s in [
            ("id", "事件 ID", 101),
            ("source", "来源", "hypixel"),
            ("category", "分类", "release"),
            ("title", "标题", "SkyBlock 0.24 Update"),
            ("published_at", "发布时间", "2026-12-20 08:00:26"),
            ("summary", "摘要（已裁剪）", "摘要文本"),
            ("url", "链接", "https://hypixel.net/threads/example"),
        ]],
    ),
    D(
        "sub.log",
        "/sub log 抓取日志",
        "updates",
        "sub",
        "订阅抓取日志列表（每条由 sub.log_item 渲染）。",
        """🧾 订阅 #{{ id }} 的检查记录
{{ lines }}""",
        [V("id", "订阅 ID", 3), V("lines", "日志行文本", "· 2026-12-23 23:30:26 [ok] 抓取 5 / 新 1 / 420ms")],
    ),
    D("sub.log_empty", "/sub log 空", "updates", "sub", "订阅暂无抓取日志提示。", "订阅 #{{ id }} 暂无检查记录", [V("id", "订阅 ID", 3)]),
    D(
        "sub.log_item",
        "抓取日志条目",
        "updates",
        "sub",
        "单条抓取日志格式（被 sub.log 逐条调用）。",
        "· {{ checked_at }}　{% if error %}失败：{{ error }}{% else %}获取 {{ fetched_count }} 条，新增 {{ new_events }} 条{% endif %}",
        [V(k, d, s) for k, d, s in [
            ("checked_at", "检查时间", "2026-12-23 23:30:26"),
            ("status", "状态", "ok"),
            ("fetched_count", "抓取条数", 5),
            ("new_events", "新事件数", 1),
            ("duration_ms", "耗时毫秒", 420),
            ("error", "错误（可空）", ""),
        ]],
    ),
    D("sub.resend_failed", "/sub resend 失败", "updates", "sub", "重推事件失败提示。", "⚠️ 推送失败：{{ error }}", [V("error", "错误原因", "事件不存在")]),
    D("sub.resend_ok", "/sub resend 成功", "updates", "sub", "重推事件结果。", "✅ 已重新推送到 {{ sent }} 个目标", [V("eid", "事件 ID", 101), V("sent", "成功目标数", 1), V("targets", "目标总数", 1)]),
    D("sub.unknown", "未知子命令", "updates", "sub", "未知 /sub 子命令时的提示。", "未知子命令。\n{{ help }}", [V("help", "帮助文本", SUB_HELP)]),

    # ---------------- /notify ----------------
    D("notify.usage", "/notify 用法", "updates", "notify", "/notify 参数不足时的用法提示。", "发送 /notify test 可在此发送测试推送"),
    D("notify.push", "/notify 测试推送内容", "updates", "notify", "测试推送的消息正文。", "🔔 测试推送\n{{ text }}", [V("text", "测试文本", "这是一条测试推送，通知通道正常。")]),
    D("notify.sent", "/notify 发送成功", "updates", "notify", "测试推送发送成功提示。", "✅ 测试推送已发送"),
    D("notify.failed", "/notify 发送失败", "updates", "notify", "测试推送发送失败提示。", "⚠️ 发送失败，请检查 NeroNet 和 QQ 是否在线"),

    # ---------------- /adminstatus ----------------
    D(
        "adminstatus.result",
        "/adminstatus 运行状态",
        "updates",
        "adminstatus",
        "管理员查看运行状态：任务/订阅/监控/通知统计/流量与最近任务时间。",
        """🖥 运行状态
· 调度任务：{{ job_count }} 个 · 订阅 {{ sub_count }}（活跃 {{ sub_active }}） · 监控规则 {{ rule_count }}
· 通知（最近 200 条）：sent {{ sent }} / failed {{ failed }} / pending {{ pending }} · 更新事件历史 {{ events }} 条
· 今日流量：{{ traffic_mb }} MB
{{ jobs_text }}""",
        [
            V("job_count", "调度任务数", 8),
            V("sub_count", "订阅总数", 3),
            V("sub_active", "活跃订阅数", 2),
            V("rule_count", "监控规则数", 4),
            V("sent", "已发送通知数", 120),
            V("failed", "失败通知数", 2),
            V("pending", "待发送通知数", 1),
            V("events", "更新事件历史条数", 88),
            V("traffic_mb", "今日流量 MB", 12.3),
            V("jobs_text", "最近任务行文本（每条以两个空格开头）", "  · monitor_tick：价格监控到期检查 · 下次 2026-12-24 00:30:26"),
        ],
    ),

    # ---------------- /qqadmin ----------------
    D("qqadmin.help", "/qqadmin 帮助", "updates", "qqadmin", "/qqadmin 无参数或未知子命令时的帮助文本。", ADMIN_HELP),
    D(
        "qqadmin.status",
        "/qqadmin status 概览",
        "updates",
        "qqadmin",
        "QQ 端管理概览。",
        """🛠 QQBot 管理概览
· 订阅 {{ sub_count }}（活跃 {{ sub_active }}）· 监控规则 {{ rule_count }} · 调度任务 {{ job_count }}
· 通知（最近 200）：sent {{ sent }} / failed {{ failed }} / pending {{ pending }}
· 今日流量：{{ traffic_mb }} MB · 更新事件历史 {{ events }} 条
· API 配置：Hypixel {{ hypixel_icon }} · GitHub Token {{ github_icon }} · SkyCrypt {{ skycrypt_text }}
· 管理：/qqadmin tasks|notify|api|group|bind|refresh 或 Web 后台""",
        [
            V("sub_count", "订阅总数", 3),
            V("sub_active", "活跃订阅数", 2),
            V("rule_count", "监控规则数", 4),
            V("job_count", "调度任务数", 8),
            V("sent", "已发送通知数", 120),
            V("failed", "失败数", 2),
            V("pending", "待发送数", 1),
            V("traffic_mb", "今日流量 MB", 12.3),
            V("events", "更新事件历史条数", 88),
            V("hypixel_icon", "Hypixel Key 状态图标", "✅"),
            V("github_icon", "GitHub Token 状态图标", "—"),
            V("skycrypt_text", "SkyCrypt 状态文本", "未配置"),
        ],
    ),
    D(
        "qqadmin.api",
        "/qqadmin api 配置状态",
        "updates",
        "qqadmin",
        "API Key 配置状态（不显示密钥）与今日流量明细。",
        """🔑 API 配置状态（不显示密钥）
· Hypixel API Key：{{ hypixel_status }}
· GitHub Token：{{ github_status }}
· Modrinth User-Agent：{{ modrinth_ua }}
· SkyCrypt：{{ skycrypt_text }}（API {{ skycrypt_base }}）
· 今日流量：{{ traffic_mb }} MB{{ traffic_text }}""",
        [
            V("hypixel_status", "Hypixel Key 状态", "已配置"),
            V("github_status", "GitHub Token 状态", "未配置（共享限额 60/h）"),
            V("modrinth_ua", "Modrinth User-Agent", "qqbot/1.0 (personal use)"),
            V("skycrypt_text", "SkyCrypt 状态", "未配置 Key"),
            V("skycrypt_base", "SkyCrypt API 根地址", "https://api.shiiyu.moe"),
            V("traffic_mb", "今日流量 MB", 12.3),
            V("traffic_text", "流量明细行（每行以换行+两个空格+短横开头）", "\n  - hypixel: 12 次 / 1.2 MB"),
        ],
    ),
    D(
        "qqadmin.tasks",
        "/qqadmin tasks 任务列表",
        "updates",
        "qqadmin",
        "调度任务列表与下次运行时间（每条由 qqadmin.task_item 渲染）。",
        "⏱ 调度任务：\n{{ lines }}",
        [V("lines", "任务行文本", "· monitor_tick（60s，运行）价格监控到期检查 · 下次 2026-12-24 00:30:26")],
    ),
    D("qqadmin.tasks_empty", "/qqadmin tasks 空", "updates", "qqadmin", "无调度任务时提示。", "暂无调度任务（Bot 可能未启动）。"),
    D(
        "qqadmin.task_item",
        "调度任务行",
        "updates",
        "qqadmin",
        "单个调度任务的展示行（被 qqadmin.tasks 逐条调用）。",
        "· {{ id }}（{{ interval }}s，{{ status }}）{{ description }} · 下次 {{ next_run_time }}",
        [V(k, d, s) for k, d, s in [
            ("id", "任务 ID", "monitor_tick"),
            ("interval", "间隔秒数（可为 ?）", 60),
            ("status", "运行 / ⏸暂停", "运行"),
            ("description", "任务说明", "价格监控到期检查"),
            ("next_run_time", "下次运行时间，没有时为 —", "2026-12-24 00:30:26"),
        ]],
    ),
    D(
        "qqadmin.notify",
        "/qqadmin notify 通知记录",
        "updates",
        "qqadmin",
        "最近通知记录列表（每条由 qqadmin.notify_item 渲染）。",
        "🔔 最近通知记录（{{ count }} 条）：\n{{ lines }}",
        [V("count", "条数", 1), V("lines", "通知记录行文本", "· #1 [sent] group:123456789 2026-12-23 23:45:26")],
    ),
    D("qqadmin.notify_empty", "/qqadmin notify 空", "updates", "qqadmin", "暂无通知记录提示。", "暂无通知记录。"),
    D(
        "qqadmin.notify_item",
        "通知记录行",
        "updates",
        "qqadmin",
        "单条通知记录格式（被 qqadmin.notify 逐条调用）。",
        "· #{{ id }} [{{ status }}] {{ target_type }}:{{ target_id }} {{ time }}{% if error %} · {{ error }}{% endif %}",
        [V(k, d, s) for k, d, s in [
            ("id", "记录 ID", 1),
            ("status", "状态", "sent"),
            ("target_type", "目标类型", "group"),
            ("target_id", "目标 ID", "123456789"),
            ("time", "时间", "2026-12-23 23:45:26"),
            ("error", "错误（可空）", ""),
        ]],
    ),
    D("qqadmin.group_none", "群无配置", "updates", "qqadmin", "查看未配置群时的提示。", "群 {{ gid }} 暂无配置（默认允许/全部功能）。", [V("gid", "群号", "123456789")]),
    D(
        "qqadmin.group_show",
        "群配置查看",
        "updates",
        "qqadmin",
        "查看指定群配置的输出。",
        """群 {{ gid }}（{{ name }}）
白名单：{{ '是' if whitelisted else '否' }} · 黑名单：{{ '是' if blacklisted else '否' }}
功能开关：{{ features or '空=全部' }} · 备注：{{ note or '—' }}""",
        [
            V("gid", "群号", "123456789"),
            V("name", "群名称（空显示 未命名）", "测试群"),
            V("whitelisted", "是否白名单", False),
            V("blacklisted", "是否黑名单", False),
            V("features", "功能开关（空=全部）", "query,skyblock"),
            V("note", "备注", ""),
        ],
    ),
    D("qqadmin.group_white", "设置群白名单", "updates", "qqadmin", "设置群白名单后的反馈。", "✅ 群 {{ gid }} 白名单：{{ state }}", [V("gid", "群号", "123456789"), V("state", "开 / 关", "开")]),
    D("qqadmin.group_black", "设置群黑名单", "updates", "qqadmin", "设置群黑名单后的反馈。", "✅ 群 {{ gid }} 黑名单：{{ state }}", [V("gid", "群号", "123456789"), V("state", "开 / 关", "关")]),
    D("qqadmin.ban_usage", "黑名单用法", "updates", "qqadmin", "/qqadmin ban 写错时的提示。", """用法：
/qqadmin ban list　查看黑名单
/qqadmin ban add QQ号　加入黑名单
/qqadmin ban del QQ号　移出黑名单
/qqadmin ban notify on 或 off　开关私聊提醒"""),
    D("qqadmin.ban_list", "黑名单列表", "updates", "qqadmin", "/qqadmin ban list 的结果。", """QQ 黑名单（{{ users|length }} 人）{% for u in users %}
· {{ u.qq_id }}{% if u.nickname %} {{ u.nickname }}{% endif %}{% if u.note %}（{{ u.note }}）{% endif %}{% else %}
暂无记录。{% endfor %}
私聊提醒：{{ '开' if notify else '关' }}""", [V("users", "黑名单里的人 [{qq_id, nickname, note}]", [{"qq_id": "123456789", "nickname": "小明", "note": "刷屏"}]), V("notify", "有没有开私聊提醒", True)]),
    D("qqadmin.ban_done", "修改黑名单", "updates", "qqadmin", "加入或移出黑名单之后的回复。", "{% if changed %}✅ 已将 {{ qq }} {{ '加入' if banned else '移出' }}黑名单{% else %}{{ qq }} 已经{{ '在' if banned else '不在' }}黑名单里{% endif %}", [V("qq", "QQ 号", "123456789"), V("banned", "现在是不是在黑名单", True), V("changed", "有没有改变", True)]),
    D("qqadmin.ban_notify", "开关黑名单提醒", "updates", "qqadmin", "/qqadmin ban notify 之后的回复。", "✅ 黑名单私聊提醒已{{ '开启' if on else '关闭' }}", [V("on", "现在有没有开启", True)]),
    D("qqadmin.ban_notice", "黑名单私聊提醒", "updates", "qqadmin", "黑名单里的人想用指令时，私聊发给超级管理员。对他本人不发送任何消息。", """🚫 黑名单里的 {{ name }}（{{ qq }}）尝试使用机器人
位置：{{ where }}
内容：{{ text }}{% if note %}
备注：{{ note }}{% endif %}
未作回复。关闭提醒：/qqadmin ban notify off""", [V("name", "昵称，没有时是 QQ 号", "小明"), V("qq", "QQ 号", "123456789"), V("where", "私聊，或者哪个群", "群 SkyBlock 交流（987654321）"), V("text", "他发的内容，最多 100 个字", "/sb steve"), V("note", "后台写的备注", "刷屏")]),
    D("qqadmin.group_features", "设置群功能开关", "updates", "qqadmin", "设置群功能开关后的反馈。", "✅ 群 {{ gid }} 功能开关：{{ features }}", [V("gid", "群号", "123456789"), V("features", "功能列表或 all", "query,skyblock")]),
    D("qqadmin.group_features_clear", "清空群功能开关", "updates", "qqadmin", "清空群功能开关后的反馈。", "✅ 群 {{ gid }} 已清空功能开关（=全部功能）", [V("gid", "群号", "123456789")]),
    D("qqadmin.group_white_usage", "白名单用法", "updates", "qqadmin", "white 参数非法提示。", "用法：/qqadmin group <群号> white on|off"),
    D("qqadmin.group_black_usage", "黑名单用法", "updates", "qqadmin", "black 参数非法提示。", "用法：/qqadmin group <群号> black on|off"),
    D("qqadmin.group_features_usage", "功能开关用法", "updates", "qqadmin", "features 参数缺失提示。", "用法：/qqadmin group <群号> features all|<逗号列表>|clear"),
    D("qqadmin.group_bad_features", "未知功能开关", "updates", "qqadmin", "功能列表中包含未知 key 时的提示。", "未知功能开关：{{ bad }}（可用：{{ valid }}）", [V("bad", "非法项", "foo"), V("valid", "可用项", "all, query, skyblock")]),
    D("qqadmin.group_unknown", "未知 group 子命令", "updates", "qqadmin", "未知 group 子命令提示。", "未知 group 子命令。用法：show|white on|off|black on|off|features <列表>"),
    D("qqadmin.group_usage", "group 用法", "updates", "qqadmin", "缺少群号或子命令时的用法提示。", "用法：/qqadmin group <群号> show|white on|off|black on|off|features all|列表|clear"),
    D("qqadmin.bind_none", "无玩家绑定", "updates", "qqadmin", "暂无玩家绑定提示。", "暂无玩家绑定。"),
    D(
        "qqadmin.bind_list",
        "玩家绑定列表",
        "updates",
        "qqadmin",
        "玩家绑定列表（每条由 qqadmin.bind_item 渲染）。",
        "👤 玩家绑定：\n{{ lines }}",
        [V("lines", "绑定行文本", "#1 QQ 123456789 → steve（8f3a1c52…） ★默认")],
    ),
    D(
        "qqadmin.bind_item",
        "玩家绑定条目",
        "updates",
        "qqadmin",
        "单条玩家绑定格式（被 qqadmin.bind_list 逐条调用）。",
        "#{{ id }} QQ {{ qq_id }} → {{ name }}（{{ uuid }}）{{ default_mark }}",
        [V(k, d, s) for k, d, s in [
            ("id", "绑定 ID", 1),
            ("qq_id", "QQ 号", "123456789"),
            ("name", "Minecraft 玩家名", "steve"),
            ("uuid", "Minecraft UUID", "8f3a1c526d0e4b7a9c412e5f7a90b6d8"),
            ("default_mark", "默认标记（★默认 或空）", " ★默认"),
        ]],
    ),
    D("qqadmin.bind_added", "添加绑定成功", "updates", "qqadmin", "添加玩家绑定成功提示。", "✅ 已添加绑定：{{ item }}", [V("item", "绑定条目文本", "#1 QQ 123456789 → steve")]),
    D("qqadmin.bind_deleted", "删除绑定成功", "updates", "qqadmin", "删除玩家绑定成功提示。", "✅ 已删除绑定：{{ item }}", [V("item", "绑定条目文本", "#1 QQ 123456789 → steve")]),
    D("qqadmin.bind_not_found", "绑定不存在", "updates", "qqadmin", "删除不存在的绑定提示。", "未找到绑定 #{{ id }}", [V("id", "绑定 ID", 99)]),
    D("qqadmin.bind_usage", "bind 用法", "updates", "qqadmin", "bind 子命令参数不足时的用法。", "用法：/qqadmin bind list [QQ] | add <QQ> <MC名或UUID> [default] | del <ID>"),
    D("qqadmin.bind_usage_add", "bind add 用法", "updates", "qqadmin", "bind add 参数不足时的用法。", "用法：/qqadmin bind add <QQ> <MC名或UUID> [default]"),
    D("qqadmin.bind_usage_del", "bind del 用法", "updates", "qqadmin", "bind del 参数非法时的用法。", "用法：/qqadmin bind del <绑定ID>"),
    D("qqadmin.bind_bad_qq", "bind QQ 非法", "updates", "qqadmin", "QQ 号非数字提示。", "⚠️ QQ 号必须是数字。"),
    D("qqadmin.bind_resolve_failed", "bind 解析失败", "updates", "qqadmin", "无法解析 Minecraft 玩家时提示。", "⚠️ 无法解析 Minecraft 玩家：{{ error }}", [V("error", "错误原因", "玩家不存在")]),
    D("qqadmin.bind_unknown", "未知 bind 子命令", "updates", "qqadmin", "未知 bind 子命令提示。", "未知 bind 子命令。用法：bind list|add|del"),
    D(
        "qqadmin.refresh_bazaar",
        "刷新 Bazaar 成功",
        "updates",
        "qqadmin",
        "立即刷新 Bazaar 全量数据后的反馈。",
        "✅ Bazaar 已刷新并清空旧缓存：{{ count }} 个商品（约 500KB）",
        [V("count", "商品数量", 1200)],
    ),
    D(
        "qqadmin.refresh_ah",
        "刷新 AH 索引成功",
        "updates",
        "qqadmin",
        "立即刷新 AH 价格索引后的反馈。",
        "✅ AH 价格索引已刷新：{{ pages }} 页，结果 {{ res }}",
        [V("pages", "页数", 2), V("res", "结果摘要", "{'pages_scanned': 2, 'index_items': 120}")],
    ),
    D(
        "qqadmin.refresh_prices",
        "刷新 SkyHelper 价格表成功",
        "updates",
        "qqadmin",
        "立即重新拉取 SkyHelper 价格表后的反馈。",
        "✅ SkyHelper 价格表已重新拉取：{{ count }} 个价格键",
        [V("count", "价格键数量", 2171)],
    ),
    D("qqadmin.refresh_unknown", "未知刷新目标", "updates", "qqadmin", "未知 refresh 目标提示。", "未知刷新目标：支持 bazaar / ah [页数] / prices"),
    D("qqadmin.refresh_failed", "刷新失败", "updates", "qqadmin", "刷新失败提示。", "⚠️ 刷新失败：{{ error }}", [V("error", "错误", "连接超时")]),
    D("qqadmin.refresh_usage", "refresh 用法", "updates", "qqadmin", "refresh 参数不足提示。", "用法：/qqadmin refresh bazaar|ah [页数]|prices"),
    D("qqadmin.budget_exceeded", "流量预算用尽", "updates", "qqadmin", "今日后台流量预算超限时跳过刷新提示。", "⚠️ 今日后台流量预算已用尽，跳过定时/主动刷新（可在 Web 后台调整预算或明日再试）。"),

    # ---------------- /latest ----------------
    D("latest.usage", "/latest 用法", "updates", "latest", "/latest 参数不对时。", "查看已订阅模组的最新版本：/latest mod"),
    D("latest.empty", "/latest 没有订阅", "updates", "latest", "没有订阅 GitHub 或 Modrinth 项目时。", "{{ '本群' if group else '你' }}没有订阅 GitHub 或 Modrinth 项目。", [V("group", "是不是在群里", True)]),
    D(
        "latest.mod", "已订阅模组的最新版本", "updates", "latest", "/latest mod 的结果。",
        """模组最新版本{% for p in rows %}

{{ p.name }}（{{ 'GitHub' if p.source == 'github' else 'Modrinth' }}）{% for label, v in [('正式版', p.release), ('测试版', p.beta)] %}{% if v %}
{{ label }} {{ v.version }}，{{ v.date }}{% if v.games %}
适用 {{ v.games|join('、') if v.games|length < 4 else v.games[0] ~ ' 至 ' ~ v.games[-1] }}{% if v.loaders %}，{{ v.loaders|join('、') }}{% endif %}{% endif %}
{{ v.url }}{% endif %}{% endfor %}{% if not p.release and not p.beta %}
{{ '查询失败' if p.failed else '暂无发布版本' }}{% elif p.failed %}
查询失败，以上为最近一次检查的结果{% endif %}{% endfor %}{% if next %}

下一页：{{ next }}{% endif %}""",
        [
            V("rows", "项目列表 [{name, source, release, beta, failed}]，release 和 beta 是 {version, date, url, games, loaders} 或空", ex.LATEST_MODS),
            V("page", "页码", 1), V("pages", "总页数", 1), V("count", "项目数量", 4), V("next", "下一页的指令（可空）", ""),
        ],
    ),

    # ---------------- /alias ----------------
    D("alias.usage", "/alias 用法", "updates", "alias", "/alias 参数不对时。", "添加：/alias 物品名 = 别名1、别名2\n删除：/alias 别名 off\n查看全部：/alias\n\n例如：/alias Sludge Juice = juice、sj"),
    D(
        "alias.list", "物品别名列表", "updates", "alias", "/alias 不写参数时。",
        "{% if items %}物品别名{% for i in items %}\n{{ i.name }}：{{ i.aliases|join('、') }}{% endfor %}{% else %}暂无物品别名。{% endif %}\n\n添加：/alias 物品名 = 别名1、别名2\n删除：/alias 别名 off",
        [V("items", "物品列表 [{name, aliases}]", [{"name": "Sludge Juice", "aliases": ["juice", "sj"]}])],
    ),
    D(
        "alias.done", "物品别名已修改", "updates", "alias", "添加或删除别名之后。removed 是删除的别名，添加时为空。",
        "✅ 已{{ '删除「' ~ removed ~ '」' if removed else '保存' }}\n{{ name }} 的别名：{{ aliases|join('、') or '无' }}",
        [V("name", "物品名", "Sludge Juice"), V("aliases", "现在的全部别名", ["juice", "sj"]), V("removed", "删除的别名（可空）", "")],
    ),
    D("alias.unknown", "没有这个别名", "updates", "alias", "删除不存在的别名时。", "没有「{{ alias }}」这个别名。", [V("alias", "别名", "juice")]),
    D(
        "alias.not_found", "别名对应的物品不确定", "updates", "alias", "找不到物品，或有多个相近的物品时。",
        "{% if similar %}「{{ query }}」不能确定是哪个物品，请写完整名称：{% for s in similar %}\n{{ s }}{% endfor %}{% else %}没有找到物品「{{ query }}」，请使用英文名。{% endif %}",
        [V("query", "填写的物品名", "juice"), V("similar", "相近的物品名（可空）", ["Sludge Juice", "Melon Juice"])],
    ),

    # ---------------- /customcmd ----------------
    D("customcmd.help", "/customcmd 帮助", "updates", "customcmd", "/customcmd 无参数或未知子命令时的帮助文本。", CUSTOM_HELP),
    D("customcmd.list_empty", "/customcmd list 空", "updates", "customcmd", "暂无自定义指令提示。", "暂无自定义指令。"),
    D("customcmd.list", "/customcmd list 结果", "updates", "customcmd", "自定义指令列表（每条由 customcmd.item 渲染）。", "{{ lines }}", [V("lines", "列表行文本", "#1 查 [缩写→/sb {args}] · 使用 3 次")]),
    D(
        "customcmd.item",
        "自定义指令条目",
        "updates",
        "customcmd",
        "单条自定义指令格式（被 customcmd.list 逐条调用，也用于保存成功反馈）。",
        "#{{ id }} {{ trigger }}{{ flag }} [{{ kind_text }}]{% if extra %}（{{ extra }}）{% endif %} · 使用 {{ use_count }} 次{% if description %} · {{ description }}{% endif %}",
        [V(k, d, s) for k, d, s in [
            ("id", "ID", 1),
            ("trigger", "触发词", "查"),
            ("flag", "禁用标记（⏸禁用 或空）", ""),
            ("kind_text", "类型描述（缩写→目标 / 回复）", "缩写→/sb {args}"),
            ("extra", "附加限制（如 功能=query，仅管理员）", ""),
            ("use_count", "使用次数", 3),
            ("description", "说明", ""),
        ]],
    ),
    D("customcmd.saved", "保存自定义指令成功", "updates", "customcmd", "保存自定义指令后的反馈。", "✅ 已保存自定义指令：\n{{ item }}", [V("item", "条目文本", "#1 查 [缩写→/sb {args}]")]),
    D("customcmd.deleted", "删除自定义指令成功", "updates", "customcmd", "删除自定义指令后的反馈。", "✅ 已删除 「{{ trigger }}」", [V("trigger", "触发词", "查")]),
    D("customcmd.state_changed", "启用/禁用自定义指令", "updates", "customcmd", "切换启用状态后的反馈。", "✅ 「{{ trigger }}」已{{ state }}", [V("trigger", "触发词", "查"), V("state", "启用 / 禁用", "启用")]),
    D("customcmd.not_found", "自定义指令不存在", "updates", "customcmd", "找不到自定义指令时的提示。", "未找到自定义指令：{{ ref }}", [V("ref", "触发词或 ID", "查")]),
    D("customcmd.usage_del", "del 用法", "updates", "customcmd", "删除指令参数不足提示。", "用法：/customcmd del <触发词或ID>"),
    D("customcmd.usage_state", "enable/disable 用法", "updates", "customcmd", "启用/禁用参数不足提示。", "用法：/customcmd enable|disable <触发词或ID>"),
    D("customcmd.usage_add", "add 用法", "updates", "customcmd", "添加指令参数不足提示。", "用法：/customcmd add alias <触发词> <目标指令，如 /sb {args}>\n      /customcmd add reply <触发词> <回复文本>"),
    D("customcmd.unknown", "未知子命令", "updates", "customcmd", "未知 customcmd 子命令时的提示。", "未知子命令。发送 /customcmd 查看帮助。"),
    D("custom.alias_admin_only", "缩写仅管理员", "updates", "custom", "自定义缩写限制仅管理员时普通用户触发的提示。", "⛔ 该自定义缩写仅管理员可用。"),
    D("custom.reply_admin_only", "回复仅管理员", "updates", "custom", "自定义回复限制仅管理员时普通用户触发的提示。", "⛔ 该自定义指令仅管理员可用。"),
    D("custom.reply_empty", "回复内容为空", "updates", "custom", "自定义回复渲染结果为空时的占位提示。", "（自定义指令内容为空）"),
    D("customcmd.empty_target", "目标为空", "updates", "customcmd", "添加指令时目标内容为空提示。", "目标内容不能为空。"),
]
