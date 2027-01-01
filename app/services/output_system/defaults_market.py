"""默认输出模板：市场行情（Bazaar / Flip / AH / 趋势）与价格监控。"""

from __future__ import annotations

from app.services.output_system import samples as ex
from app.services.output_system.schema import D, V

MONITOR_HELP = """📡 价格监控：物品达到设定价格时发送通知

添加
/monitor add bazaar ENCHANTED_DIAMOND below 1100
　集市的附魔钻石低于 1100 时通知
/monitor add ah HYPERION below 600000000
　拍卖行的 Hyperion 低于 6 亿时通知
（低于写 below，高于写 above）

管理
/monitor list　查看自己的监控和编号
/monitor pause 编号　暂停
/monitor resume 编号　恢复
/monitor del 编号　删除

详细用法：/help monitor
也可在网站上添加。"""

RULE_VARS = [
    V("id", "规则 ID", 12),
    V("type", "监控类型 bazaar / ah", "bazaar"),
    V("item_id", "物品 ID / 查询名", "ENCHANTED_DIAMOND"),
    V("condition_text", "条件描述（如 < 1.10K）", "< 1.10K"),
    V("detail", "指标或筛选说明", "指标 卖价"),
    V("interval", "检查间隔（秒）", 900),
    V("cooldown", "冷却（秒）", 1800),
    V("last_value_text", "最近值文本（无则 —）", "1.05K"),
    V("last_status", "最近状态", "triggered"),
    V("trigger_count", "累计触发次数", 3),
    V("paused", "是否暂停", False),
    V("flags_text", "附加标记（如 ⏸ 已暂停）", ""),
    V("last_checked_at", "最近检查时间（可空）", "2026-12-23 23:40:26"),
    V("last_error", "最近错误（可空）", ""),
    V("targets_text", "推送目标文本，如 group:123", "group:123456789"),
    V("has_targets", "是否有推送目标", True),
]

DEFS = [
    D(
        "bazaar.usage",
        "/bazaar 用法",
        "market",
        "bazaar",
        "没有写物品名时的提示。",
        """请指定物品（英文名，可只填写一部分）
例如：/bz Enchanted Diamond
     /bz chimera 30d（最近 30 天）

时长支持 1h、7d、1m（月）、1y，默认 7 天""",
    ),
    D(
        "bazaar.not_found",
        "/bazaar 找不到",
        "market",
        "bazaar",
        "集市里没有这个物品时的提示。other 是拍卖行里可能对得上的物品。",
        """集市中没有「{{ query }}」。{% if other %}
{{ other }} 不在集市出售，可查询拍卖行：/{{ ah }} {{ other }}{% else %}
请检查物品名（使用英文名）。{% endif %}""",
        [V("query", "搜索的内容", "god potion"), V("other", "物品库里最像的物品（可空）", "God Potion"), V("ah", "拍卖行指令名", "ah")],
    ),
    D(
        "bazaar.list",
        "/bazaar 多个结果",
        "market",
        "bazaar",
        "名字对得上的物品不止一个时，全部列出来。",
        """📊 集市共有 {{ total }} 个「{{ query }}」（{{ page }}/{{ pages }} 页）
{% for r in rows %}
{{ r.index }}. {{ r.item_name }}
   买 {{ r.buy_price|num }}，卖 {{ r.sell_price|num }}{% if r.avg_7d is not none %}，7 日均价 {{ r.avg_7d|num }}{% endif %}，一周成交 {{ r.weekly_volume|num(1) }}
{% endfor %}{% if next %}
下一页：{{ next }}{% endif %}""",
        [
            V("query", "搜索的内容", "wither"), V("total", "一共几个", 3), V("page", "第几页", 1), V("pages", "一共几页", 1), V("count", "列出几个", 3), V("next", "下一页要发的指令（可空）", ""),
            V("rows", "这一页的物品 [{index, item_name, product_id, rarity, buy_price, sell_price, avg_7d, weekly_volume}]", ex.PRODUCTS),
        ],
    ),
    D(
        "bazaar.result",
        "/bazaar 集市价格",
        "market",
        "bazaar",
        "集市里一个物品的买卖价、均价、成交量和走势。",
        """📊 {{ name }}（集市）

立即买入价：{{ buy_price|num if buy_price else "无卖单" }}
立即卖出价：{{ sell_price|num if sell_price else "无买单" }}{% if spread is not none %}
差价：{{ spread|num }}（{{ spread_pct|pct }}）{% endif %}{% if low_buy_day %}
24 小时最低买入 {{ low_buy_day|num }}，最高卖出 {{ high_sell_day|num }}{% endif %}{% if npc_price %}
NPC 收购价：{{ npc_price|num }}{% endif %}{% if flip_profit_per_unit is not none %}
挂单单件利润：{{ flip_profit_per_unit|num }}（{{ flip_profit_margin_pct|pct }}，已扣除手续费）{% endif %}{% if avg is not none %}

最近 {{ span }}
均价：{{ avg|num }}（买 {{ avg_buy|num }}，卖 {{ avg_sell|num }}）
最高 {{ high|num }}，最低 {{ low|num }}{% if buy_volume is not none and sell_volume is not none %}
买入 {{ buy_volume|num }} 个，卖出 {{ sell_volume|num }} 个{% endif %}{% endif %}{% if similar %}

名称相近的物品：{% for r in similar %}
{{ r.item_name }}：买 {{ r.buy_price|num }}，卖 {{ r.sell_price|num }}{% endfor %}{% if similar_more %}
全部结果：{{ similar_more }}{% endif %}{% endif %}{% if last_updated %}

更新于 {{ last_updated }}{% endif %}""",
        [
            V("name", "商品名", "Enchanted Diamond"),
            V("id", "商品 ID", "ENCHANTED_DIAMOND"),
            V("rarity", "稀有度（可空）", "uncommon"),
            V("buy_price", "立即买入价（最低卖单）", 1310),
            V("sell_price", "立即卖出价（最高买单）", 1240),
            V("npc_price", "NPC 收购价（可空）", 1280),
            V("spread", "盘口价差（可空）", 70),
            V("spread_pct", "价差百分比数值", 5.34),
            V("fee_rate_pct", "手续费率百分比数值", 1.25),
            V("fee_per_unit", "单件手续费数值", 16),
            V("flip_profit_per_unit", "挂单 Flip 单件利润", 35.5),
            V("flip_profit_margin_pct", "Flip 利润率百分比数值", 2.95),
            V("instant_profit_per_unit", "即时往返盈亏", -56.5),
            V("span", "下面这些统计的时间范围，例如 7 天", "7 天"),
            V("asked_span", "指令里要求的时间范围", "7 天"),
            V("span_complete", "记录有没有要求的那么久", True),
            V("avg", "这段时间的均价，买入价和卖出价的中间（可空）", 1258),
            V("avg_buy", "买入均价", 1302),
            V("avg_sell", "卖出均价", 1214),
            V("high", "最高买入价", 1362),
            V("low", "最低卖出价", 1168),
            V("buy_volume", "这段时间的买入量（可空）", 1234567),
            V("sell_volume", "这段时间的卖出量（可空）", 2345678),
            V("buy_moving_week", "周成交（买单侧）", 1234567),
            V("sell_moving_week", "周成交（卖单侧）", 2345678),
            V("buy_orders", "卖单（待售）的订单数，官方字段 buyOrders", 120),
            V("sell_orders", "买单（求购）的订单数，官方字段 sellOrders", 80),
            V("ask_total", "卖单里一共几个（可空）", 1_640_000), V("bid_total", "买单里一共几个（可空）", 6_530_000),
            V("ask_value", "最便宜的 15 档卖单总价（可空）", 19_800_000), V("bid_value", "出价最高的 15 档买单总价（可空）", 14_900_000),
            V("low_buy_day", "24 小时最低买入价（可空）", 1262), V("high_sell_day", "24 小时最高卖出价（可空）", 1262),
            V("buy_change_day", "买入价和 24 小时前相差多少（可空）", 12), V("sell_change_day", "卖出价和 24 小时前相差多少（可空）", -11),
            V("ask_depth", "前 15 档卖单深度", 15000),
            V("bid_depth", "前 15 档买单深度", 12000),
            V("last_updated", "数据更新时间（可空）", "2026-12-23 23:30:26"),
            V("chart", "走势图用的数据，从旧到新 {times(毫秒), buy, sell, avg, buy_week, sell_week, asks(卖单数量), bids(买单数量)}", ex.PRICES),
            V("days", "每天或每月的均价 [{day, buy, sell}]", ex.PRICE_DAYS),
            V("smooth", "均价线用多久平均", "1 天平均"),
            V("source", "走势的来源", "SkyCofl"),
            V("similar", "名称相近的物品物品，最多 10 个，内容和 bazaar.list 的 rows 相同", []),
            V("similar_total", "名称相近的物品一共几个", 0),
            V("similar_more", "看全部要发的指令（可空）", ""),
        ],
    ),
    D(
        "flip.usage",
        "/flip 用法",
        "market",
        "flip",
        "本金写错时的提示。",
        """本金必须是数字，例如：/flip 50m 或 /flip 50000000
本金可省略；翻页发送 /flip p2""",
    ),
    D(
        "flip.empty",
        "/flip 没有结果",
        "market",
        "flip",
        "没有合适的物品时的提示。",
        "当前没有符合条件的物品（已排除成交量过低的物品）。",
    ),
    D(
        "flip.result",
        "/flip 集市倒卖",
        "market",
        "flip",
        "适合挂单倒卖的物品，每页 20 个。",
        """📈 倒卖推荐（{{ page }}/{{ pages }} 页，已扣除手续费）{% if page < pages %}
下一页：/{{ cmd }} p{{ page + 1 }}{% endif %}
价格时间 {{ price_time }}
{% for f in flips %}
{{ f.index }}. {{ f.item_name }}：买 {{ f.sell_price|num }}，卖 {{ f.buy_price|num }}，单件利润 {{ f.order_book_profit_per_unit|num }}
   均价 1 日 {{ f.sell_1d|num }}/{{ f.buy_1d|num }}，7 日 {{ f.sell_7d|num }}/{{ f.buy_7d|num }}
   成交 1 日约 {{ f.buy_volume_1d|num(1) }}/{{ f.sell_volume_1d|num(1) }}，7 日 {{ f.buy_volume_7d|num(1) }}/{{ f.sell_volume_7d|num(1) }}{% if f.has_budget %}
   本金每日可交易 {{ f.budget_qty|comma }} 个，预计利润 {{ f.budget_profit|num }}{% endif %}
{% endfor %}""",
        [
            V("flips", "这一页的物品 [{index, item_name, product_id, sell_price(挂单买入), buy_price(挂单卖出), order_book_profit_per_unit, flip_profit_margin_pct, sell_1d, buy_1d, sell_7d, buy_7d, buy_volume_1d, sell_volume_1d, buy_volume_7d, sell_volume_7d, has_budget, budget_qty, budget_profit}]", ex.FLIPS),
            V("page", "第几页", 1),
            V("pages", "一共几页，每页 20 个，最多 10 页", 10),
            V("total", "一共几个物品，最多 200", 200),
            V("budget", "本金，没有写时为空", None),
            V("price_time", "价格取得时间", "2026-12-27 13:35:12"),
            V("since", "平均价从什么时候开始算", "2026-12-20 13:00:26"),
            V("cmd", "指令名", "flip"),
        ],
    ),
    D(
        "bztop.usage",
        "/bztop 用法",
        "market",
        "bztop",
        "写错排行类型时的提示。",
        """可用排行：
/bztop 成交
/bztop 涨
/bztop 跌""",
    ),
    D(
        "bztop.no_history",
        "/bztop 历史不足",
        "market",
        "bztop",
        "价格记录不足。",
        "涨跌排行需要先积累 24 小时的价格记录，请稍后再试。",
        [V("interval_min", "Bazaar 历史采样间隔（分钟）", 60)],
    ),
    D(
        "bztop.volume",
        "/bztop 成交排行",
        "market",
        "bztop",
        "一周成交量最高的物品。",
        """📊 集市一周成交排行（{{ page }}/{{ pages }} 页）
{% for r in rows %}
{{ r.index }}. {{ r.item_name }}
   成交 {{ r.weekly_volume|num }}，买 {{ r.buy_price|num }}，卖 {{ r.sell_price|num }}
{% endfor %}{% if next %}
下一页：{{ next }}{% endif %}""",
        [
            V("page", "第几页", 1), V("pages", "一共几页", 10), V("count", "列出几个", 200), V("next", "下一页要发的指令（可空）", "/bztop 成交 p2"),
            V("rows", "这一页的物品，内容和 bazaar.list 的 rows 相同", ex.PRODUCTS),
        ],
    ),
    D(
        "bztop.movers",
        "/bztop 涨跌排行",
        "market",
        "bztop",
        "24 小时涨幅或跌幅最大的物品。",
        """📊 集市 24 小时{{ label }}排行（{{ page }}/{{ pages }} 页）
{% for r in rows %}
{{ r.index }}. {{ r.item_name }}  {{ r.sign }}{{ r.change_pct|pct }}
   {{ r.previous|num }} → {{ r.current|num }}
{% endfor %}{% if next %}
下一页：{{ next }}{% endif %}""",
        [
            V("label", "涨幅 / 跌幅", "涨幅"),
            V("ref_time", "对比时间", "2026-12-23 00:00:26"),
            V("page", "第几页", 1), V("pages", "一共几页", 10), V("count", "列出几个", 200), V("next", "下一页要发的指令（可空）", "/bztop 涨 p2"),
            V("rows", "这一页的物品 [{index, item_name, product_id, rarity, change_pct, sign, previous, current}]", [
                {"index": 1, "item_name": "Enchanted Diamond", "product_id": "ENCHANTED_DIAMOND", "rarity": "uncommon", "change_pct": 12.34, "sign": "+", "previous": 1140, "current": 1280}
            ]),
        ],
    ),
    D(
        "ah.usage",
        "/ahs 用法",
        "market",
        "ahs",
        "没有写物品名时的提示。",
        """请指定物品。
例如：/ahs Hyperion

可附加筛选条件：
min=1000000　最低价
max=5000000　最高价
star=5　　　 星级
reforge=heroic　重铸
例如：/ahs Hyperion star=5 max=900000000
一页 20 个，翻页请在末尾加 p2""",
        [V("max_pages", "官方扫描的默认页数（设置 ah_max_pages_per_query）", 2)],
    ),
    D(
        "ah.no_query",
        "/ahs 缺物品名",
        "market",
        "ahs",
        "只写了条件、没有写物品名时的提示。",
        "缺少物品名，例如：/ahs Hyperion star=5",
    ),
    D(
        "ah.no_result",
        "/ahs 没有结果",
        "market",
        "ahs",
        "没有在售，也没有近期成交。",
        """未找到在售的「{{ query }}」。
请检查物品名（使用英文名），或减少筛选条件后重试。""",
        [V("query", "搜索的物品", "Hyperion"), V("scope_text", "查询范围和数据来源", "全服在售，数据来自 SkyCofl"), V("scanned", "官方扫描页数（SkyCofl 查询时为 0）", 0), V("total", "官方总页数（SkyCofl 查询时为 0）", 0)],
    ),
    D(
        "ah.ended",
        "/ahs 近期成交",
        "market",
        "ahs",
        "没有在售时，用最近的成交价作参考。",
        """🏷 「{{ query }}」暂无在售，最近成交价：
{% for it in rows %}
{{ loop.index }}. {{ it.item_name }}{{ it.tags_text }}
   {{ it.price|num }}，{{ it.ended_at }} 成交
{% endfor %}""",
        [
            V("query", "搜索的物品", "Hyperion"), V("scope_text", "查询范围和数据来源", "全服在售，数据来自 SkyCofl"),
            V("scanned", "官方扫描页数（SkyCofl 查询时为 0）", 0),
            V("total", "官方总页数（SkyCofl 查询时为 0）", 0),
            V("name", "物品名", "Hyperion"), V("icon", "物品 ID", "HYPERION"), V("rarity", "稀有度（可空）", "legendary"),
            V("rows", "近期结束拍卖 [{item_name, tags_text, price, kind, ended_at}]", [
                {"item_name": "Hyperion", "icon": "HYPERION", "tier": "MYTHIC", "tags_text": "", "price": 510000000, "kind": "BIN", "ended_at": "2026-12-23 22:10:26"}
            ]),
        ],
    ),
    D(
        "ah.result",
        "/ahs 拍卖行最低价",
        "market",
        "ahs",
        "在售的一口价，按价格升序，一页 20 个。",
        """🏷 {{ name }} 最低价（{{ page }}/{{ pages }} 页，共 {{ listed }} 个在售）
{% for it in rows %}
{{ it.index }}. {{ it.item_name }}{{ it.tags_text }}
   {{ it.price|num }}{% if it.amount > 1 %}（一组 {{ it.amount }} 个）{% endif %}{% if it.same > 1 %}，{{ it.same }} 个同价{% endif %}，剩余 {{ it.remaining }}{% if it.seller %}，卖家 {{ it.seller }}{% endif %}
{% endfor %}
查看物品：/{{ inspect }} 编号{% if next %}
下一页：{{ next }}{% endif %}
{{ scope_text }}""",
        [
            V("query", "搜索的物品", "Hyperion"),
            V("scope_text", "查询范围和数据来源", "全服在售，数据来自 SkyCofl"),
            V("scanned", "官方扫描页数（SkyCofl 查询时为 0）", 0),
            V("total", "官方总页数（SkyCofl 查询时为 0）", 0),
            V("partial_label", "结果范围：部分结果 / 全部页", "全部页"),
            V("rows", "这一页的结果 [{index, item_name, icon, tier, tags_text, price, amount(一组几个), same(几个同名同价), remaining, seller(可空), auction}]", [
                {"index": 1, "same": 1, "amount": 1, "seller": "M0n0eye", "auction": "", "item_name": "Heroic Hyperion ✪✪✪✪✪", "icon": "HYPERION", "tier": "MYTHIC", "tags_text": "", "price": 1506000000, "remaining": "2小时10分36秒"},
                {"index": 2, "same": 3, "amount": 1, "seller": "M0n0eye", "auction": "", "item_name": "Hyperion", "icon": "HYPERION", "tier": "LEGENDARY", "tags_text": "", "price": 1518000000, "remaining": "1天4小时17分36秒"},
            ]),
            V("name", "物品名", "Hyperion"), V("icon", "物品 ID", "HYPERION"), V("rarity", "稀有度（可空）", "legendary"),
            V("page", "第几页", 1), V("pages", "一共几页", 2), V("next", "下一页要发的指令（可空）", "/ahs hyperion p2"), V("inspect", "查看单件物品的指令名", "inspect"),
            V("count", "列出几个（最多 200）", 32), V("listed", "全服一共在卖几个", 32),
            V("last_updated", "AH 数据时间（可空）", "2026-12-23 23:20:26"),
        ],
    ),
    D(
        "ahrefresh.result",
        "/ahrefresh 结果",
        "market",
        "ahrefresh",
        "管理员显式刷新 AH 价格索引后的结果。",
        """✅ AH 价格索引已刷新：扫描 {{ pages_scanned }}/{{ total_pages }} 页，本地索引现含 {{ index_items }} 个物品键。
本次流量约 {{ estimated_mb }}MB（压缩后估算）。""",
        [
            V("pages_scanned", "扫描页数", 5),
            V("total_pages", "总页数", 40),
            V("index_items", "索引物品键数量", 1320),
            V("estimated_mb", "估算流量（MB）", 6.5),
        ],
    ),
    D("ahrefresh.failed", "/ahrefresh 失败", "market", "ahrefresh", "刷新 AH 索引失败时的提示。", "⚠️ 刷新失败：{{ message }}", [V("message", "错误原因", "请求超时")]),
    D("ah.player_usage", "/ah 用法", "market", "ah", "没有绑定、也没有写玩家名时的提示。", """请指定玩家，或先发送 /bind 绑定游戏 ID。
例如：/ah Steve

搜索物品请使用 /{{ ahs }} 物品名""", [V("ahs", "搜索物品的指令名", "ahs")]),
    D("ah.search_hint", "/ah 写了物品名", "market", "ah", "写了多个词，多半是想搜索物品。", """/ah 用于查看玩家上架的物品。
搜索物品请发送：/{{ ahs }} {{ query }}""", [V("ahs", "搜索物品的指令名", "ahs"), V("query", "写的内容", "god potion")]),
    D("ah.player_not_found", "/ah 没有这个玩家", "market", "ah", "玩家不存在时的提示。", """玩家不存在：{{ player }}
搜索物品请使用 /{{ ahs }} 物品名""", [V("ahs", "搜索物品的指令名", "ahs"), V("player", "写的玩家名", "Hyperiom")]),
    D("ah.player_empty", "/ah 没有上架", "market", "ah", "玩家没有上架物品时的提示。", """{{ player }} 暂无上架的物品。
搜索物品请使用 /{{ ahs }} 物品名""", [V("ahs", "搜索物品的指令名", "ahs"), V("player", "玩家", "Steve")]),
    D(
        "ah.player", "/ah 玩家上架的物品", "market", "ah", "玩家正在卖的物品，按剩余时间升序。",
        """🏷 {{ player }} 的拍卖行（{{ page }}/{{ pages }} 页）
在售 {{ count }} 件，总价 {{ total_price|num }}{% if sold %}
已售出未领取 {{ sold }} 件，共 {{ sold_price|num }}{% endif %}{% if expired %}
已到期未领取 {{ expired }} 件{% endif %}
{% for it in rows %}
{{ it.index }}. {{ it.item_name }}
   {{ it.price|num }}（{{ '一口价' if it.bin else '竞价' }}），剩余 {{ it.remaining }}
{% endfor %}{% if rows %}
查看物品：/{{ inspect }} 编号{% endif %}{% if next %}
下一页：{{ next }}{% endif %}""",
        [
            V("player", "玩家", "Steve"), V("count", "在售几件", 3), V("total_price", "在售总价", 555_864_898),
            V("sold", "已售出、还没有领取的数量（来源是 SkyCofl 时读不到，为 0）", 1), V("sold_price", "已售出的总价", 15_974_995), V("expired", "到期、还没有领取的数量", 0),
            V("rows", "这一页在售的物品 [{index, item_name, icon, tier, tags_text, price, bin, bids(出价次数), has_bid, remaining}]", [
                {"index": 1, "item_name": "Shadow Fury", "icon": "SHADOW_FURY", "tier": "LEGENDARY", "tags_text": "", "price": 16_000_000, "bin": False, "bids": 21, "has_bid": True, "remaining": "2小时40分36秒"},
                {"index": 2, "item_name": "Heroic Hyperion ✪✪✪✪✪", "icon": "HYPERION", "tier": "LEGENDARY", "tags_text": "", "price": 498_989_898, "bin": True, "bids": 0, "has_bid": False, "remaining": "1天22小时17分36秒"},
                {"index": 3, "item_name": "Speed Relic", "icon": "SPEED_RELIC", "tier": "EPIC", "tags_text": "", "price": 40_875_000, "bin": True, "bids": 0, "has_bid": False, "remaining": "1天23小时17分36秒"},
            ]),
            V("page", "第几页", 1), V("pages", "一共几页", 1), V("next", "下一页要发的指令（可空）", ""), V("inspect", "查看单件物品的指令名", "inspect"), V("source", "数据来源：Hypixel 或 SkyCofl", "Hypixel"),
        ],
    ),
    D("inspect.usage", "/inspect 用法", "market", "inspect", "没有写编号，或没有可以查看的列表。", """请先发送 /{{ ahs }} 物品名 或 /{{ ah }} 玩家名，再发送 /{{ inspect }} 编号。
例如：/{{ inspect }} 1

也可以引用任意一张列表，发送 /{{ inspect }} 编号。列表保留 1 小时。""", [V("ah", "指令名", "ah"), V("ahs", "指令名", "ahs"), V("inspect", "指令名", "inspect")]),
    D("inspect.bad_index", "/inspect 编号不对", "market", "inspect", "编号超出列表。", "编号超出范围，请输入 1 到 {{ count }}。", [V("count", "列表有几项", 20)]),
    D("inspect.not_found", "/inspect 没有结果", "market", "inspect", "拍卖不存在。", "未找到该拍卖，可能已被移除，请重新搜索。"),
    D(
        "inspect.result", "/inspect 物品详情", "market", "inspect", "一件拍卖行物品的说明、价格和卖家。",
        """🔎 {{ item_name }}
{{ '一口价' if bin else '竞价' }}：{{ price|num }}{% if count > 1 %}（{{ count }} 个）{% endif %}{% if not bin %}
起拍价：{{ starting|num }}，{{ bid_count }} 次出价{% endif %}{% if remaining %}
剩余 {{ remaining }}{% else %}
{{ '已售出' if status == 'sold' else '已到期' }}{% endif %}{% if seller %}
卖家：{{ seller }}{% endif %}{% if enchantments %}
附魔：{{ enchantments|join('、') }}{% endif %}
上架：{{ start_at }}
结束：{{ end_at }}
{% for b in bids %}
{{ b.at }}　{{ b.bidder }}：{{ b.amount|num }}{% endfor %}

游戏内查看：/viewauction {{ auction }}""",
        [
            V("item_name", "物品名", "Shadow Fury"), V("item_id", "物品 ID", "SHADOW_FURY"), V("rarity", "稀有度（可空）", "legendary"), V("bin", "是不是一口价", False),
            V("status", "active 在售、sold 已售出、expired 已到期", "active"), V("count", "数量", 1), V("price", "现在的价格", 16_000_000), V("starting", "起拍价或一口价", 500_000),
            V("bid_count", "出价次数", 21), V("lore", "物品说明，带 § 颜色（没有密钥时是空的）", ex.LORE), V("enchantments", "附魔 [名字和等级]", ["Ultimate Wise V", "Sharpness V"]),
            V("seller", "卖家（可空）", "Steve"), V("remaining", "剩余时间（可空）", "2小时40分36秒"), V("start_at", "上架时间", "2026-12-18 13:26:26"), V("end_at", "结束时间", "2026-12-28 13:26:26"),
            V("created_at", "物品创建时间（可空）", "2026-11-02 20:11:26"), V("item_uuid", "物品 UUID（可空）", "060247be-8c68-428c-b20a-5ba68b55ee72"), V("auction", "拍卖 UUID", "283b28d255ea423082923646634201dd"),
            V("bids", "最近 5 次出价 [{bidder, amount, at}]", [{"bidder": "XiaoMai", "amount": 16_000_000, "at": "2026-12-28 09:12:26"}, {"bidder": "M0n0eye", "amount": 12_500_000, "at": "2026-12-28 03:24:26"}]),
        ],
    ),
    D(
        "ahtrend.usage",
        "/ahtrend 用法",
        "market",
        "ahtrend",
        "没有写物品名时的提示。",
        """请指定物品。
例如：/ahtrend Hyperion
     /ahtrend Hyperion 1m（最近一个月）""",
    ),
    D(
        "ahtrend.no_data",
        "/ahtrend 没有数据",
        "market",
        "ahtrend",
        "没有这个物品的价格记录。",
        "未找到「{{ item_id }}」的价格记录，请检查物品名（使用英文名）。",
        [V("item_id", "物品 ID", "HYPERION")],
    ),
    D(
        "ahtrend.result",
        "/ahtrend 价格走势",
        "market",
        "ahtrend",
        "拍卖行价格走势。",
        """📈 {{ item_name }} 最近 {{ span }} 价格走势

当前：{{ latest|num }}{% if change_pct is not none %}（{{ '%+.1f'|format(change_pct) }}%）{% endif %}{% if lowest_bin %}
在售最低价：{{ lowest_bin|num }}{% endif %}
最低：{{ min|num }}
最高：{{ max|num }}
平均：{{ avg|num }}
{% if anomaly %}
⚠️ 当前价格与平均价差距较大，请谨慎
{% endif %}
{{ scope_text }}""",
        [
            V("item_id", "物品 ID", "HYPERION"),
            V("item_name", "物品名", "Hyperion"),
            V("scope_text", "时间范围和数据来源", "每 3 小时的最低成交价，数据来自 SkyCofl"),
            V("points", "价格，从旧到新，画走势图用", ex.SALES["points"]),
            V("times", "每个价格的时间（毫秒）", ex.SALES["times"]),
            V("points_avg", "均价线", ex.SALES["avg"]),
            V("volumes", "成交数量 [(时间毫秒, 数量)]，包含已去掉的异常低价", ex.SALES["volumes"]),
            V("days", "每天或每月的统计 [{day, min, avg, volume}]", ex.SALES["days"]),
            V("lowest_bin", "现在在售的最低价（可空）", 512000000),
            V("change_day_pct", "和 24 小时前相比的百分比（可空）", 1.8),
            V("smooth", "均价线用多久平均", "1 天平均"),
            V("span", "时间范围", "7 天"),
            V("rarity", "稀有度（可空）", "legendary"),
            V("price_label", "最新价格的含义", "最近 3 小时的最低成交价"),
            V("samples", "样本数（成交笔数或扫描次数）", 710),
            V("latest", "最新价格", 506000000),
            V("min", "区间最小", 480000000),
            V("max", "区间最大", 540000000),
            V("avg", "区间均值", 510000000),
            V("change_pct", "首末变化百分比（可空）", -2.5),
            V("anomaly", "是否检测到异常", False),
            V("first_at", "首条记录时间", "2026-12-20 10:00:26"),
            V("last_at", "最新记录时间", "2026-12-23 23:00:26"),
        ],
    ),
    # ---------------- 价格监控 ----------------
    D("monitor.help", "/monitor 帮助", "market", "monitor", "监控指令无参数或未知子命令时的帮助文本。", MONITOR_HELP),
    D(
        "monitor.usage_add",
        "/monitor add 参数不足",
        "market",
        "monitor",
        "添加监控参数不足时的提示。",
        "参数不完整。格式：\n/monitor add bazaar ENCHANTED_DIAMOND below 1100\n表示集市的附魔钻石低于 1100 时发送通知。\n监控拍卖行时，将 bazaar 换成 ah。",
    ),
    D(
        "monitor.usage_target",
        "/monitor target 用法",
        "market",
        "monitor",
        "target 子命令参数不足时的提示。",
        "格式：\n/monitor target add 规则编号 group 群号\n/monitor target add 规则编号 private QQ号\n将 add 换成 del 即可取消通知。",
    ),
    D(
        "monitor.list_empty",
        "/monitor list 空",
        "market",
        "monitor",
        "当前没有监控规则时的提示。",
        "暂无监控。发送 /monitor 查看添加方法。",
    ),
    D(
        "monitor.list",
        "/monitor list 结果",
        "market",
        "monitor",
        "监控规则列表（默认显示前 10 条；每条由 monitor.rule 模板渲染）。",
        """📡 我的监控（共 {{ count }} 条{% if count > shown %}，显示前 {{ shown }} 条{% endif %}）

{{ rules_text }}""",
        [V("count", "规则总数", 2), V("shown", "本次显示条数", 1), V("rules_text", "由 monitor.rule 模板逐条渲染后以换行拼接的文本", "📡 示例规则")],
    ),
    D("monitor.add_param_error", "/monitor add 参数错误", "market", "monitor", "解析阈值/间隔/筛选参数失败时的提示。", "⚠️ 格式错误：{{ message }}\n发送 /monitor 查看示例", [V("message", "参数错误说明", "range 条件需要 <阈值> <阈值2>")]),
    D("monitor.add_failed", "/monitor add 创建失败", "market", "monitor", "创建规则校验失败时的提示。", "⚠️ 添加失败：{{ message }}", [V("message", "失败原因", "检查间隔不能小于 60 秒")]),
    D("monitor.bad_type", "/monitor add 类型非法", "market", "monitor", "监控类型不是 bazaar/ah 时的提示。", "⚠️ 第一项应为 bazaar（集市）或 ah（拍卖行）"),
    D("monitor.usage_rule", "/monitor 规则子命令用法", "market", "monitor", "pause/resume/del/check/history 缺少规则 ID 时的提示。", "缺少规则编号，例如：/monitor {{ sub }} 1\n编号可通过 /monitor list 查看", [V("sub", "子命令", "pause")]),
    D("monitor.bad_rule_id", "/monitor 规则ID非法", "market", "monitor", "规则 ID 不是数字时的提示。", "⚠️ 规则编号必须是数字，可通过 /monitor list 查看"),
    D("monitor.bad_target_type", "/monitor 目标类型非法", "market", "monitor", "推送目标类型非法时的提示。", "⚠️ 此处应为 private（私聊）或 group（群）"),
    D(
        "monitor.rule",
        "监控规则条目",
        "market",
        "monitor",
        "单条监控规则的展示格式（被 monitor.list 逐条调用）。",
        """#{{ id }} {{ item_id }}（{{ '集市' if type == 'bazaar' else '拍卖行' }}）{% if paused %} 已暂停{% endif %}
　条件：{{ detail }} {{ condition_text }}
　当前：{{ last_value_text }}{% if trigger_count %}，已提醒 {{ trigger_count }} 次{% endif %}{% if last_error %}
　⚠️ 上次检查失败{% endif %}{% if not has_targets %}
　⚠️ 未设置通知目标{% endif %}""",
        RULE_VARS,
    ),
    D(
        "monitor.add_ok",
        "创建监控成功",
        "market",
        "monitor",
        "成功创建监控规则后的反馈。",
        """✅ 已添加监控 #{{ id }}
{{ item }}（{{ '集市' if type == 'bazaar' else '拍卖行' }}）{{ condition_text }} 时通知这里""",
        [
            V("id", "新规则 ID", 13),
            V("type", "监控类型", "bazaar"),
            V("item", "物品 ID/名", "ENCHANTED_DIAMOND"),
            V("condition_text", "条件描述", "< 1.10K"),
            V("targets_text", "推送目标（、分隔）", "group:123456789"),
            V("note", "额外说明（流量/间隔提示）", ""),
        ],
    ),
    D("monitor.not_found", "规则不存在", "market", "monitor", "找不到监控规则时的提示。", "未找到编号为 {{ id }} 的监控", [V("id", "规则 ID", 99)]),
    D(
        "monitor.no_permission",
        "无权操作规则",
        "market",
        "monitor",
        "非创建者/管理员操作监控规则时的提示。",
        "⛔ 仅创建者和管理员可以操作",
    ),
    D("monitor.paused", "规则已暂停", "market", "monitor", "暂停规则反馈。", "⏸ 监控 #{{ id }} 已暂停", [V("id", "规则 ID", 12)]),
    D("monitor.resumed", "规则已恢复", "market", "monitor", "恢复规则反馈。", "✅ 监控 #{{ id }} 已恢复", [V("id", "规则 ID", 12)]),
    D("monitor.deleted", "规则已删除", "market", "monitor", "删除规则反馈。", "✅ 监控 #{{ id }} 已删除", [V("id", "规则 ID", 12)]),
    D("monitor.target_added", "已添加推送目标", "market", "monitor", "target add 成功提示。", "✅ 已添加通知目标"),
    D("monitor.target_denied", "不能添加这个推送目标", "market", "monitor", "普通用户 target add 别的群或别人的 QQ 时提示。", "⛔ 只能通知自己，或发送指令时所在的群"),
    D("monitor.full", "监控数量已满", "market", "monitor", "普通用户的监控达到数量上限时提示，和网站使用同一个上限。", "每人最多添加 {{ max }} 个监控，可通过 /monitor del 编号 删除不需要的", [V("max", "上限", 10)]),
    D("monitor.target_exists", "推送目标已存在", "market", "monitor", "target add 已存在时提示。", "该通知目标已存在"),
    D("monitor.target_removed", "已移除推送目标", "market", "monitor", "target del 成功提示。", "✅ 已移除通知目标"),
    D("monitor.target_missing", "推送目标不存在", "market", "monitor", "target del 未找到时提示。", "未找到这个通知目标"),
    D(
        "monitor.check_result",
        "手动检查结果",
        "market",
        "monitor",
        "手动 /monitor check 的结果反馈。",
        """监控 #{{ id }}
当前价格：{{ value_text }}
{{ status_text }}""",
        [
            V("id", "规则 ID", 12),
            V("value_text", "当前值文本", "1.05K"),
            V("status_text", "状态说明", "🚨 已触发并推送 1 个目标"),
            V("message", "附加错误/提示（可空）", ""),
        ],
    ),
    D("monitor.history_empty", "无检查历史", "market", "monitor", "规则暂无检查记录时的提示。", "监控 #{{ id }} 暂无检查记录", [V("id", "规则 ID", 12)]),
    D(
        "monitor.history_line",
        "检查历史条目",
        "market",
        "monitor",
        "单条检查历史格式（被 monitor.history 逐条调用）。",
        "· {{ checked_at }}　{{ value_text }}{% if notified_text == '是' %}　已提醒{% endif %}",
        [
            V("flag", "触发标记：🚨 或 ·", "🚨"),
            V("checked_at", "检查时间", "2026-12-23 23:40:26"),
            V("value_text", "检查值文本", "1.05K"),
            V("status", "状态", "triggered"),
            V("notified_text", "是否推送：是 / 否", "是"),
        ],
    ),
    D(
        "monitor.history",
        "检查历史列表",
        "market",
        "monitor",
        "规则最近检查历史（每条由 monitor.history_line 渲染）。",
        """📜 监控 #{{ id }} 最近的检查
{{ lines }}""",
        [V("id", "规则 ID", 12), V("lines", "由 monitor.history_line 拼接的文本", "🚨 2026-12-23 23:40:26 值=1.05K 状态=triggered 推送=是")],
    ),
    D(
        "monitor.bazaar_push",
        "Bazaar 监控触发推送",
        "market",
        "monitor",
        "Bazaar 监控条件触发后经通知中心推送的文本。",
        """📈 {{ item_label }} 到价了
{{ metric_label }}：{{ value_text }}（设定 {{ condition_text }}）""",
        [
            V("id", "规则 ID", 12),
            V("item_label", "商品显示名", "Enchanted Diamond"),
            V("item_id", "商品 ID", "ENCHANTED_DIAMOND"),
            V("metric_label", "指标中文名", "卖价"),
            V("value_text", "触发时的值文本", "1.05K"),
            V("condition_text", "条件描述", "< 1.10K"),
            V("time_text", "触发时间", "2026-12-23 23:45:26"),
        ],
    ),
    D(
        "monitor.ah_push",
        "AH 监控触发推送",
        "market",
        "monitor",
        "AH 监控条件触发后经通知中心推送的文本。",
        """🏷 {{ item_label }} 到价了
最低价：{{ value_text }}（设定 {{ condition_text }}）""",
        [
            V("id", "规则 ID", 12),
            V("item_label", "物品显示名", "Hyperion"),
            V("value_text", "触发时的值文本", "500M"),
            V("condition_text", "条件描述", "< 600M"),
            V("time_text", "触发时间", "2026-12-23 23:45:26"),
        ],
    ),
]
