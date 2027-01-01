"""默认输出模板：SkyBlock 存档的其他内容、Fire Sale 和 Bingo。

多数查询的变量结构相同（groups），共用 _SHEET 这一份文字模板，见 app/services/skyblock/extras.py。
"""

from __future__ import annotations

from app.services.output_system import samples as ex
from app.services.output_system.defaults_skyblock import _HEAD, SB_VARS, usage
from app.services.output_system.schema import D, V

_SHEET = (
    "{{ player }} 的{{ title }}\n"
    + _HEAD
    + """
{% for g in groups %}
{% if g.title %}{{ g.title }}{% if g.value %}：{{ g.value }}{% endif %}{% if g.note %}（{{ g.note }}）{% endif %}
{% endif %}{% for r in g['rows'] %}· {{ r.name }}{% if r.value %}：{{ r.value }}{% endif %}{% if r.sub %}（{{ r.sub|replace('\n', '，') }}）{% endif %}
{% endfor %}{% else %}
{{ empty|default('', true) or '暂无资料：玩家尚未解锁，或未开放 API。' }}
{% endfor %}{% if foot %}
{{ foot }}{% endif %}"""
)


def _sheet(key: str, command: str, what: str, description: str) -> list[dict]:
    data = ex.EXTRAS[key]
    return [
        D(f"{key}.usage", f"/{command} 用法", "skyblock", command, "没有绑定、也没有写玩家名时的提示。", usage(command, what)),
        D(
            f"{key}.result", f"/{command} {data['title']}", "skyblock", command, description, _SHEET,
            [
                *SB_VARS, V("title", "标题", data["title"]), V("foot", "末尾的说明，没有时为空", data["foot"]),
                *([V("empty", "没有内容时的说明，读不到资料时为空", data["empty"])] if "empty" in data else []),
                V("groups", "分组 [{title, note, value, style, rows: [{name, value, sub, tone, icon}]}]", data["groups"]),
            ],
        ),
    ]  # fmt: skip


def _vars(data: dict, names: dict[str, str]) -> list[dict]:
    return [V(k, names.get(k, k), v) for k, v in data.items()]


def _box(key: str, command: str, what: str, unit: str, closed: str) -> list[dict]:
    return [
        D(f"{key}.usage", f"/{command} 用法", "skyblock", key, "没有绑定、也没有写玩家名时的提示。", usage(command, what)),
        D(
            f"{key}.result", f"/{command} {what}", "skyblock", key, f"{what}里的物品，以及每{unit}使用了几格。",
            "{{ player }} 的" + what + "\n" + _HEAD + "\n{% if not readable %}" + closed + "{% else %}已解锁 {{ unlocked }}/{{ max }} " + unit + """

第 {{ number }} """ + unit + "{% if name %}（{{ name }}）{% endif %}：{% if not found %}尚未解锁或未放入。{% else %}{% for x in items|select %}{{ x.name }}{% if x.count > 1 %} ×{{ x.count }}{% endif %}{% if not loop.last %}、{% endif %}{% else %}空{% endfor %}{% endif %}{% if next %}\n\n下一" + unit + "：{{ next }}{% endif %}{% endif %}",
            [*SB_VARS, *_vars(ex.STORAGE[key], {
                "readable": "有没有读到资料", "number": f"现在看的是第几{unit}", "found": "有没有这一" + unit, "items": "每一格的物品 [{name, icon, rarity, count, stars}]，空格子为空", "name": "名称", "icon": "图标",
                "boxes": f"每{unit}使用的格数 [{{no, name, used, size}}]", "view": "查看其中一件物品的指令名", "after": "下一个编号，没有时为空", "unlocked": "已解锁的数量", "max": "最多可以解锁的数量", "next": "下一个的指令，没有时为空",
            })],
        ),
    ]  # fmt: skip


_TEST = """{% if sent %}已发送推送测试至WHERE
未收到时，请先添加机器人为好友{% else %}推送测试发送失败{% endif %}"""
_FORGE = [{"slot": "1", "name": "Refined Titanium", "time": "2026-12-29 21:40:12"}, {"slot": "2", "name": "Gemstone Mixture", "time": "2026-12-29 21:46:30"}]

DEFS = [
    *_sheet("sbextras", "sbextras", "其他资料", "实验桌、竖琴、地牢日志、战斗记录、个人银行等级、死亡次数和去过的地方。"),
    *_sheet("autopet", "autopet", "自动换宠规则", "每条自动换宠规则的宠物、条件和例外。"),
    *_sheet("cf", "cf", "巧克力工厂", "巧克力工厂的产量、目标、员工、升级和兔子图鉴。"),
    *_sheet("gtc", "gtc", "冰川尸体", "四种尸体的数量、里程碑和化石。"),
    *_sheet("eh", "eh", "活动记录", "Spooky Festival、Mythological Ritual、Season of Jerry、末影龙和竞速的累计记录。"),
    *_sheet("ahh", "ahh", "拍卖累计", "拍卖行的累计收入、支出、成交和稀有度。"),
    *_sheet("forge", "forge", "锻造", "正在锻造的物品和剩余时间。"),
    D(
        "forge.push", "锻造完成推送", "skyblock", "forgenotify", "/forgenotify 和后台锻造监控的推送内容。在群内由 /forgenotify 触发时，最后会自动 @ 本人。",
        """⚒ {{ player }} 的锻造已完成{% if count > 1 %}（{{ count }} 件）{% endif %}
{% for i in items %}· 第 {{ i.slot }} 格　{{ i.name }}，{{ i.time }}
{% endfor %}""",
        [V("player", "玩家的真实 ID", "Steve"), V("count", "这次完成几件", 2), V("items", "完成的物品 [{slot 第几格, name 名称, time 完成时间}]", _FORGE)],
    ),
    D(
        "forge.confirm", "锻造推送开启确认", "skyblock", "forgenotify", "/forgenotify 在群内使用，或 /forgemonitor 开启监控之后，私聊发给接收人的确认。",
        """✅ {% if monitor %}已开始监控 {{ player }} 的锻造，每次完成时在此私聊通知{% else %}已设置 {{ player }} 的锻造推送，完成时在此私聊通知
{% for i in items %}· 第 {{ i.slot }} 格　{{ i.name }}，{{ i.time }}
{% endfor %}{% endif %}""",
        [V("player", "玩家的真实 ID", "Steve"), V("monitor", "是不是持续监控", False), V("items", "等待完成的物品 [{slot, name, time 完成时间}]", _FORGE)],
    ),
    D("forgenotify.usage", "/forgenotify 用法", "skyblock", "forgenotify", "没有绑定，或写了其他玩家时的提示。", "锻造提醒仅可用于自己绑定的账号。\n· 绑定账号：/bind 游戏ID\n· 设置提醒：/forgenotify\n· 指定存档：/forgenotify 存档名\n· 推送测试：/forgenotify test\n· 取消推送：/forgenotify off"),
    D("forgenotify.off", "/forgenotify 已取消", "skyblock", "forgenotify", "发送 /forgenotify off 之后的回复。", "✅ 已取消尚未发出的锻造推送"),
    D("forgenotify.test", "/forgenotify 推送测试", "skyblock", "forgenotify", "发送 /forgenotify test 之后的回复。", _TEST.replace("WHERE", "{% if group %}本群和私聊{% else %}私聊{% endif %}"), [V("sent", "有没有发出", True), V("group", "是否也推送到群", True)]),
    D(
        "forgemonitor.result", "/forgemonitor 结果", "skyblock", "forgemonitor", "超级管理员开启、取消、查看或测试锻造监控之后的回复。",
        """{% if state == 'list' %}⚒ 锻造监控
{% if not enabled %}
⚠️ 此功能未启用，不会检查和通知。可由超级管理员在后台「实验性功能」中开启。
{% endif %}{% for p in players %}
{{ p.name }}：{{ p.target }}{% else %}
暂无监控的玩家。{% endfor %}

开启：/forgemonitor 玩家名
取消：/forgemonitor 玩家名 off
推送测试：/forgemonitor test 玩家名{% elif state == 'unbound' %}{{ player }} 未绑定 QQ，无法推送。请对方先发送 /bind 绑定账号{% elif state == 'added' %}✅ 已开始监控 {{ player }} 的锻造
完成时私聊推送给 {{ target }}{% if not reached %}
私聊未送达：请对方先私聊向机器人发送任意内容（无需添加好友），再用推送测试确认{% endif %}
推送测试：/forgemonitor test {{ player }}{% elif state == 'exists' %}已在监控 {{ player }} 的锻造，私聊推送给 {{ target }}{% elif state == 'removed' %}✅ 已取消监控 {{ player }} 的锻造{% elif state == 'not_found' %}没有监控 {{ player }} 的锻造{% else %}""" + _TEST.replace("WHERE", " {{ target }} 的私聊") + """{% endif %}{% if warning %}
首次读取失败，稍后自动重试{% endif %}""",
        [
            V("state", "list 列表、added 已开启、exists 已存在、removed 已取消、not_found 没有监控、unbound 未绑定 QQ、test 推送测试", "added"), V("player", "玩家的真实 ID", "Steve"), V("target", "推送给谁；在群内不显示完整的 QQ 号", "QQ 123456789"),
            V("enabled", "后台是否开启了锻造监控", True), V("players", "列表：[{name, target}]", [{"name": "Steve", "target": "QQ 123456789"}]), V("sent", "测试有没有发出", True), V("warning", "第一次读取有没有失败", False), V("reached", "私聊确认有没有送达", True),
        ],
    ),
    D(
        "forgenotify.result", "/forgenotify 结果", "skyblock", "forgenotify", "已安排的推送；没有正在锻造的物品时也用这一条。",
        """{% if pushes %}⚒ 已为 {{ player }} 设置 {{ pushes|length }} 条锻造推送
{% for p in pushes %}
{{ p.time }} 推送{% for i in p['items'] %}
· 第 {{ i.slot }} 格　{{ i.name }}，{{ i.time }}{% endfor %}
{% endfor %}
推送位置：{% if group %}本群{% if private and reached %}和私聊{% endif %}{% else %}私聊{% endif %}
{% if not reached %}私聊未送达：请先私聊向机器人发送任意内容（无需添加好友），再重新发送 /forgenotify
{% endif %}{% else %}{{ player }} 没有正在锻造的物品，未设置推送
{% endif %}{% if done %}已完成：{% for i in done %}{{ i.name }}{% if not loop.last %}、{% endif %}{% endfor %}
{% endif %}{% if unknown %}无法计算完成时间，不会推送：{% for i in unknown %}{{ i.name }}{% if not loop.last %}、{% endif %}{% endfor %}
{% endif %}{% if pushes %}{% if note %}{{ note }}
{% endif %}仅按本次查询的结果推送，不会持续监控；放入新物品后请重新发送
测试能否收到：/forgenotify test{% endif %}""",
        [
            V("player", "玩家的真实 ID", "Steve"), V("pushes", "每条推送 [{time 推送时间, items: [{slot, name, time 完成时间}]}]", [{"time": "2026-12-29 21:46:30", "items": _FORGE}]), V("count", "共几件", 2),
            V("done", "已经完成的物品 [{slot, name}]", [{"slot": "3", "name": "Mole 宠物"}]), V("unknown", "没有收录锻造时间的物品 [{slot, name}]", []), V("group", "是否推送到群", True), V("private", "是否推送到私聊", True),
            V("reached", "私聊确认有没有送达", True), V("note", "完成时间计入了哪些加成", "完成时间已计入：Quick Forge 缩短 30%"),
        ],
    ),
    *_sheet("contest", "contest", "农业竞赛成绩", "奖牌、个人最佳和最近的竞赛。"),
    *_sheet("rift", "rift", "Rift 进度", "Motes、Timecharm、Enigma Souls 等。"),
    *_sheet("safari", "safari", "Critter Safari 进度", "每个区域的捕获数量、里程碑和图鉴。"),
    D("trophy.usage", "/trophy 用法", "skyblock", "trophy", "没有绑定、也没有写玩家名时的提示。", usage("trophy", "奖杯鱼")),
    D(
        "trophy.result", "/trophy 奖杯鱼和奖杯蛙", "skyblock", "trophy", "每种奖杯鱼的四种品质数量，和奖杯蛙的最高品质。",
        "{{ player }} 的奖杯鱼\n" + _HEAD + """
共捕获 {{ total|comma }} 条{% if rank %}，Trophy Fisher 段位 {{ rank }}{% endif %}{% if last %}
最近一次：{{ last }}{% endif %}

奖杯鱼（铜 / 银 / 金 / 钻石）
{% for f in fish %}· {{ f.name }}：{{ f.counts.bronze }} / {{ f.counts.silver }} / {{ f.counts.gold }} / {{ f.counts.diamond }}
{% endfor %}
奖杯蛙（最高品质）
{% for f in frogs %}· {{ f.name }}：{{ f.best_name or '未获得' }}
{% endfor %}""",
        [*SB_VARS, *_vars(ex.EXTRAS["trophy"], {
            "fish": "奖杯鱼 [{name, rarity, best, best_name, icon, total, counts: {bronze, silver, gold, diamond}}]", "frogs": "奖杯蛙 [{name, best, best_name, icon}]，存档没有数量", "total": "累计捕获", "last": "最近一次捕获",
            "fish_done": "每种品质已获得几种奖杯鱼", "frogs_done": "每种品质已获得几种奖杯蛙", "frogs_known": "存档里有没有奖杯蛙的记录", "sums": "每种品质的数量合计", "rank": "Trophy Fisher 段位", "fished": "钓鱼统计 {total, treasure, creatures, outstanding, large}",
        })],
    ),
    D("abiphone.usage", "/abiphone 用法", "skyblock", "abiphone", "没有绑定、也没有写玩家名时的提示。", usage("abiphone", " Abiphone 联系人")),
    D(
        "abiphone.result", "/abiphone 联系人", "skyblock", "abiphone", "全部联系人的岛屿和是否已添加。",
        "{{ player }} 的 Abiphone 联系人\n" + _HEAD + """
已添加：{{ added }}/{{ total }}

未添加
{% for c in contacts if c.added == false %}· {{ c.name }}（{{ c.place }}）{% if c.need %}：{{ c.need }}{% endif %}
{% else %}无
{% endfor %}
已添加
{% for c in contacts if c.added %}{{ c.name }}{% if not loop.last %}、{% endif %}{% endfor %}{% for c in contacts if c.added is none %}{% if loop.first %}

无法确认
{% endif %}{{ c.name }}{% if not loop.last %}、{% endif %}{% endfor %}""",
        [*SB_VARS, *_vars(ex.EXTRAS["abiphone"], {"contacts": "联系人 [{name, icon, place, need, added}]，added 为空表示无法确认", "added": "已添加数量", "total": "联系人总数", "unlocked": "有没有 Abiphone 资料", "calls": "来电次数", "snake": "贪吃蛇最高分，没有时为空"})],
    ),
    D("inventory.usage", "/inventory 用法", "skyblock", "inventory", "没有绑定、也没有写玩家名时的提示。", usage("inventory", "物品栏")),
    D(
        "inventory.result", "/inventory 物品栏", "skyblock", "inventory", "力量石、魔法力量、已解锁的背包和末影箱、盔甲、装备、当前宠物和物品栏。",
        "{{ player }} 的物品栏\n" + _HEAD + """
{% if not readable %}无法读取物品栏：玩家未开放物品栏 API。{% else %}力量石：{{ power.name if power else '未选择' }}
魔法力量：{{ magical_power|comma if magical_power is not none else '无法读取' }}
已解锁的背包：{{ backpacks.unlocked }}/{{ backpacks.max }}
已解锁的末影箱：{% if ender %}{{ ender.pages }}/{{ ender.max }} 页{% else %}无法读取{% endif %}

{% for x in armor + equipment %}{{ x.slot }}：{{ x['item'].name if x['item'] else '无' }}
{% endfor %}
当前宠物：{% if pet %}{{ pet.name }} Lv{{ pet.level }}（{{ pet.tier_name }}）
携带：{{ pet.held_item or '无' }}
经验：{{ '%.1f'|format(pet.progress or 0) }}%{% if pet.xp_to_next %}，还需 {{ pet.xp_to_next|comma }} 经验升级{% endif %}
当前经验 / 满级所需经验：{{ (pet.xp or 0)|num }} / {{ pet.xp_max|num }}
使用过的宠物糖果：{{ pet.candy }}/10{% else %}无{% endif %}

物品：{% for x in (hotbar + items)|select %}{{ x.name }}{% if x.count > 1 %} ×{{ x.count }}{% endif %}{% if not loop.last %}、{% endif %}{% else %}无{% endfor %}{% endif %}""",
        [*SB_VARS, *_vars(ex.STORAGE["inventory"], {
            "readable": "有没有读到物品栏", "power": "选择的力量石 {name, icon}，没有时为空", "magical_power": "魔法力量，读不到时为空", "backpacks": "背包栏位 {unlocked, max, used}", "ender": "末影箱 {pages, max, slots}，读不到时为空",
            "armor": "盔甲，由头到脚 [{slot, item: {name, icon, rarity, count, stars}}]，没有穿时 item 为空", "equipment": "装备，字段同 armor", "pet": "当前宠物，字段同 /pet，没有时为空", "hotbar": "快捷栏 9 格，空格子为空", "items": "其余 27 格，空格子为空", "cmd": "指令名 {enderchest, backpack, invview}",
        })],
    ),
    *_box("enderchest", "ec", "末影箱", "页", "无法读取末影箱：玩家未开放物品栏 API。"),
    *_box("backpack", "bp", "背包", "个", "没有背包资料：未放入背包，或玩家未开放物品栏 API。"),
    D(
        "itemview.usage", "/invview、/ecview、/bpview 用法", "skyblock", "invview", "没有写序号，或没有可以查看的查询结果。",
        """{% if expired %}没有可以查看的结果，请先发送 /{{ source }}。
{% endif %}用法：/{{ view }} 序号
{% if kind == 'inv' %}物品栏由左上至右下为 1–27，快捷栏为 a–i{% else %}由左上至右下为 1–45{% endif %}

也可以引用 /{{ source }} 的查询结果发送。结果保留 1 小时。""",
        [V("source", "查询指令名", "inventory"), V("view", "查看指令名", "invview"), V("kind", "inv / ec / bp", "inv"), V("expired", "序号正确，但没有可以查看的结果", True)],
    ),
    D("itemview.empty", "/invview 空格子", "skyblock", "invview", "这一格没有物品。", "{{ player }} 的{{ place }}：无物品。", [V("player", "玩家的真实 ID", "Steve"), V("place", "位置", "物品栏 15")]),
    D(
        "itemview.result", "/invview 物品说明", "skyblock", "invview", "一件物品在游戏内的说明。",
        "{% for line in lore %}{{ line|plain }}\n{% endfor %}\n{{ player }}，{{ place }}",
        _vars(ex.ITEM, {"name": "名称", "lore": "名称和说明原文，每行一项，带 § 颜色代码；plain 去掉颜色代码", "icon": "图标", "rarity": "稀有度", "count": "数量", "stars": "星级", "player": "玩家的真实 ID", "place": "位置"}),
    ),
    D("coopbank.usage", "合作银行记录用法", "skyblock", "coop", "没有绑定、也没有写玩家名时的提示。", usage("coopbankhistory", "合作银行记录")),
    D(
        "coopbank.result", "合作银行记录", "skyblock", "coop", "合作银行最近的存取记录。",
        "{{ player }} 的合作银行\n" + _HEAD + """
余额：{{ balance|num if balance is not none else '查询失败' }}
{% for r in records %}
{{ r.time }}　{{ r.name }}　{{ '+' if r.deposit else '-' }}{{ r.amount|num }}{% else %}
暂无记录，或玩家未开放银行 API。{% endfor %}{% if next %}

下一页：{{ next }}{% endif %}""",
        [*SB_VARS, *_vars(ex.EXTRAS["coopbank"], {"balance": "合作银行余额，查询失败时为空", "records": "记录 [{time, name, deposit, amount}]", "count": "记录总数", "page": "页码", "pages": "总页数", "deposits": "存入合计", "withdrawals": "取出合计", "next": "下一页的指令，没有时为空"})],
    ),
    D(
        "firesale.result", "/firesale 限时商店", "skyblock", "firesale", "正在进行和已公布的 Fire Sale。",
        """🔥 Fire Sale
{% for s in sales %}
· {{ s.name }}（{{ s.wait_text }}）
  {{ s.price|comma }} Gems，限量 {{ s.amount|comma }}
  {{ s.start_text }} 至 {{ s.end_text }}{% else %}
目前没有已公布的 Fire Sale。{% endfor %}

时区 {{ zone }}""",
        _vars(ex.FIRESALE, {"sales": "商品 [{name, icon, amount, price, state, wait_text, start_text, end_text}]，state 是 ongoing / upcoming / ended", "zone": "时区"}),
    ),
    D(
        "bingo.result", "/bingo 本期 Bingo", "skyblock", "bingo", "本期 Bingo 的目标、社区进度和玩家的完成情况。",
        """🎲 {{ name }} Bingo{% if player %}：{{ player }}{% endif %}
{{ start_text }} 至 {{ end_text }}（{{ state }}）{% if asked %}
{% if joined %}已完成 {{ completed }}/{{ personal|length }}，积分 {{ points or 0 }}{% else %}本期未参加{% endif %}{% endif %}

个人目标
{% for g in personal %}{{ '✅' if g.done else '·' }} {{ g.name }}：{{ g.about }}
{% endfor %}
社区目标
{% for g in community %}· {{ g.name }}：{{ g.tier }}/{{ g.tiers }}，{{ g.progress|num }} / {{ g.goal|num }}
{% endfor %}""",
        _vars(ex.BINGO, {
            "name": "这一期的名称", "number": "第几期", "modifier": "特殊规则", "start_text": "开始时间", "end_text": "结束时间", "state": "剩余时间或已结束", "ongoing": "是否正在进行", "personal": "个人目标 [{name, about, done}]",
            "community": "社区目标 [{name, about, tier, tiers, progress, goal, pct}]", "completed": "已完成的个人目标", "points": "本期积分", "joined": "玩家有没有参加", "asked": "有没有查询玩家", "past": "参加过几期", "past_points": "累计积分", "player": "玩家的真实 ID，没有查询玩家时为空",
        }),
    ),
]  # fmt: skip
