"""默认输出模板：SkyBlock / SkyCrypt / 总资产。

每个查询结果都有对应的图片卡片（app/renderer/cards.py，用同一个 key 和同一份变量）。
这里的文字用于：后台关闭卡片、用户在指令后面加「文字」、或卡片生成失败。
"""

from __future__ import annotations

from app.services.output_system import samples as ex
from app.services.output_system.schema import D, V

HEAD_VARS = [
    V("player", "玩家的真实 ID", "Steve"),
    V("profile_name", "存档名", "Pomegranate"),
    V("mode", "存档模式：普通 / 铁人 / 孤岛 / Bingo", "普通"),
]
SB_VARS = [
    *HEAD_VARS,
    V("sb_level", "SkyBlock 等级，没有时为空", 564),
    V("sb_progress", "升到下一级的进度（百分比），没有时为空", 43),
    V("emblem", "ID 后面的徽章 {symbol, color, name}，没有时为空", ex.EMBLEM),
    V("data_time", "数据时间", "2026-12-27 13:40:26"),
]
_HEAD = "存档：{{ profile_name }}（{{ mode }}）"


def usage(name: str, what: str, extra: str = "") -> str:
    """没有绑定、也没有写玩家名时的提示。"""
    return (
        f"请指定要查询{what}的玩家。\n"
        f"· 查询玩家：/{name} 玩家名\n"
        f"· 查询自己：先发送 /bind 游戏ID，再发送 /{name}{extra}"
    )


NETWORTH_VARS = [
    *SB_VARS,
    V("networth", "总资产，不含装饰品（含现金、银行）", 46088565997),
    V("networth_cosmetic", "总资产，含装饰品（皮肤、染料、符文等）", 50240000000),
    V("networth_unbound", "非灵魂绑定的资产，不含装饰品", 42480000000),
    V("closed", "是否没有开放物品栏 API，这时结果不完整", False),
    V("coin_purse", "现金", 382830000),
    V("bank_balance", "合作银行，查询失败时为空", 3420000000),
    V("personal_bank", "个人银行", 1030000000),
    V("essence", "精粹的价值", 93910000),
    V("groups", "各分类 [{name, total, count, more, top}]，top 是这一类最值钱的几件", ex.GROUPS),
    V("items", "最值钱的 40 件 [{index, name, count, stars, soulbound, rarity, pet_level, held_item, total}]", ex.ITEMS),
    V("item_count", "能估价的物品种数", 1240),
    V("unpriced", "没有价格的物品（最多 10 种）[{name, count, reason}]", [{"name": "Unknown Item", "count": 2, "reason": "没有价格来源"}]),
    V("unpriced_count", "没有价格的物品种数", 1),
    V("price_time", "集市价格时间", "2026-12-27 13:35:26"),
    V("cmd", "相关指令现在的名字", {"networth": "nw"}),
]

GARDEN_NAMES = {
    "available": "是否解锁花园", "level": "花园等级", "level_max": "最高等级", "xp": "花园经验", "xp_left": "到下一级还需多少，满级为 0", "pct": "升级进度", "plots": "已解锁的地块", "plots_max": "地块总数", "barn_skins": "谷仓皮肤数量", "commissions": "进行中的委托", "copper": "铜币，查询失败时为空",
    "crops": "全部作物 [{name, icon, count, milestone, milestone_max, left, pct, upgrade, upgrade_max}]", "crop_total": "收获总数", "milestones": "作物里程碑合计", "milestones_max": "作物里程碑上限", "copper_left": "作物全部升满还需多少铜币", "visits": "访客到访次数", "completed": "完成的委托", "visitors": "接待过的访客种类",
    "visitors_max": "访客种类总数", "analyzed": "已分析的温室作物", "discovered": "已发现的温室作物", "mutations": "温室作物总数", "larva": "食用的 Wriggling Larva", "upgrades": "花园升级 [{name, level, max}]", "composter": "堆肥机升级 [{name, level, max}]", "compost": "堆肥数量", "organic": "有机物", "fuel": "燃料",
    "chips": "芯片 {items: [{name, what, level, max, rarity, next, left, spent}], spent, left, maxed}",
}  # fmt: skip

DEFS = [
    D("sb.usage", "/sb 用法", "skyblock", "sb", "没有绑定游戏 ID、也没有写玩家名时的提示。", usage("sb", "存档")),
    D(
        "sb.result",
        "/sb 存档总览",
        "skyblock",
        "sb",
        "总资产、技能、地牢、Slayer 和即将升级的项目。",
        """⛏ {{ player }} 的 SkyBlock
"""
        + _HEAD
        + """
等级：{{ sb_level if sb_level is not none else '未知' }}{% if networth is not none %}
总资产：{{ networth|num }}（含装饰品 {{ networth_cosmetic|num }}）{% if closed %}
未开放物品栏 API，总资产不完整{% endif %}{% endif %}
现金：{{ purse|num }}，银行：{{ bank|num }}

技能平均：{{ skill_average if skill_average is not none else '未知' }}
地牢：{{ catacombs if catacombs is not none else '未解锁' }}{% if class_average is not none %}，职业平均 {{ class_average }}{% endif %}{% if slayers %}
Slayer：{% for s in slayers %}{{ s.name.split(' ')[0] }} {{ s.level if s.level is not none else '?' }}{% if not loop.last %}、{% endif %}{% endfor %}{% endif %}
魔法力量：{{ magical_power if magical_power is not none else '未知' }}
{% if soulflow is not none %}Soulflow：{{ soulflow|comma }}
{% endif %}{% if cookie is not none %}Booster Cookie：{{ '生效中' if cookie else '未生效' }}
{% endif %}博物馆等级：{% if museum %}{{ museum.level }}（已捐赠 {{ museum.donated }} 件）{% else %}查询失败{% endif %}{% if crimson %}
绯红岛：{{ crimson.faction }}，声望 法师 {{ (crimson.mages or 0)|comma }}、野蛮人 {{ (crimson.barbarians or 0)|comma }}{% endif %}{% if pet %}
出战宠物：{{ pet.name }} Lv{{ pet.level }}{% endif %}
{% if next_up %}
即将升级
{% for i in next_up %}· {{ i.name.split(' ')[0] }} {{ i.level }} → {{ i.next }}：{{ i.progress|round|int }}%，还需 {{ i.left|num }}
{% endfor %}{% endif %}
详细查询：/{{ cmd.skill }}  /{{ cmd.dungeon }}  /{{ cmd.slayer }}  /{{ cmd.pet }}  /{{ cmd.networth }}""",
        [
            *SB_VARS,
            V("networth", "总资产，不含装饰品；算不出来时为空", 46088565997),
            V("networth_cosmetic", "总资产，含装饰品", 50240000000),
            V("networth_unbound", "非灵魂绑定的资产", 42480000000),
            V("closed", "是否没有开放物品栏 API，这时总资产不完整", False),
            V("purse", "现金，查询失败时为空", 382830000),
            V("bank", "合作银行，查询失败时为空", 3420000000),
            V("personal_bank", "个人银行，查询失败时为空", 1030000000),
            V("skill_average", "技能平均等级（不含符文和社交）", 53.6),
            V("skills", "技能，按等级从高到低 [{name, level, cap, progress, maxed}]", ex.SKILLS),
            V("catacombs", "地牢等级，未解锁为空", 50),
            V("class_average", "职业平均等级", 48.45),
            V("runs", "地牢通关总次数", 3106),
            V("secrets", "秘密，查询失败时为空", 46838),
            V("secrets_per_run", "平均每次秘密", 15.08),
            V("top_floor", "打过的最高楼层 {name, count}", {"name": "M7", "count": 2266}),
            V("slayers", "Slayer [{name, level, max_level, progress, maxed, xp, kills, tiers}]", ex.SLAYERS),
            V("slayer_xp", "Slayer 总经验", 4446389),
            V("magical_power", "魔法力量，查询失败时为空", 2207),
            V("selected_power", "选择的力量石", "Bloody"),
            V("fairy_souls", "仙女之魂数量，查询失败时为空", 253),
            V("soulflow", "Soulflow 数量，没有时为空", 161450),
            V("cookie", "Booster Cookie 是否生效，没有资料时为空", True),
            V("hotm", "山心等级，查询失败时为空", 10),
            V("hotf", "树心等级，查询失败时为空", 6),
            V("minions", "合成过的 Minion 数量", 612),
            V("bestiary_milestone", "图鉴里程碑", 38),
            V("kuudra", "打过的最高 Kuudra 难度 {name, count}", {"name": "地狱", "count": 184}),
            V("museum", "博物馆 {level(等级), donated(已捐赠件数)}，查询失败时为空", {"level": 17, "donated": 402, "xp": 1754}),
            V("crimson", "绯红岛 {faction(阵营), mages, mages_title, barbarians, barbarians_title(声望和称号), dojo(道馆总分)}，没去过时为空", {"faction": "法师", "mages": 12450, "mages_title": "英雄 Hero", "barbarians": 3120, "barbarians_title": "信任 Trusted", "dojo": 6320}),
            V("next_up", "最接近升级的项目 [{name, level, next, left, progress}]", ex.NEXT_UP),
            V("gear", "身上的盔甲和装备 [{name, icon, rarity}]", ex.GEAR),
            V("pet", "出战的宠物，没有时为空 {name, level, tier_name, held_item}", ex.PETS[0]),
            V("pet_count", "宠物数量", 82),
            V("pet_score", "宠物分数", 320),
            V("other_profiles", "其他存档的名字", ["Mango", "Coconut"]),
            V("cmd", "相关指令现在的名字（后台改名后会跟着变）", {"skill": "skill", "dungeon": "dungeon", "slayer": "slayer", "pet": "pet", "networth": "nw"}),
        ],
    ),
    D("skill.usage", "/skill 用法", "skyblock", "skill", "没有绑定、也没有写玩家名时的提示。", usage("skill", "技能")),
    D(
        "skill.result",
        "/skill 技能等级",
        "skyblock",
        "skill",
        "每个技能的等级和进度。",
        """📊 {{ player }} 的技能
"""
        + _HEAD
        + """
平均等级：{{ average if average is not none else '未知' }}

{% if skills %}{% for s in skills %}· {{ s.name }}：{{ s.level }}{% if s.maxed %} 满级{% else %}/{{ s.cap }}（{{ (s.progress or 0)|round|int }}%）{% endif %}
{% endfor %}{% else %}暂无技能数据，可能未在游戏内开放 API。{% endif %}""",
        [
            *SB_VARS,
            V("average", "平均等级（不含符文和社交）", 53.6),
            V("maxed_count", "满级的技能数量", sum(i["maxed"] for i in ex.SKILLS)),
            V("total_xp", "全部技能的总经验", sum(i["xp"] for i in ex.SKILLS)),
            V("skills", "技能，按等级从高到低 [{name, level, cap, progress, maxed, xp, xp_to_next, guessed(等级上限有一部分读不到，按经验计算)}]", ex.SKILLS),
        ],
    ),
    D("dungeon.usage", "/dungeon 用法", "skyblock", "dungeon", "没有绑定、也没有写玩家名时的提示。", usage("dungeon", "地牢")),
    D(
        "dungeon.result",
        "/dungeon 地牢",
        "skyblock",
        "dungeon",
        "地牢和职业等级（含溢出）、RTCA、各楼层记录。",
        """🏰 {{ player }} 的地牢
"""
        + _HEAD
        + """
{% if catacombs is none %}尚未解锁地牢。{% else %}{% set c = catacombs_detail %}等级：{{ c.level }}{% if c.maxed %}（溢出 {{ c.overflow_level }} 级，{{ c.current_xp|num }}/{{ c.need_xp|num(0) }}）{% else %}（下一级 {{ (c.progress or 0)|round|int }}%）{% endif %}
职业平均：{{ class_average if class_average is not none else '未知' }}{% if class_average_overflow %}（含溢出 {{ class_average_overflow }}）{% endif %}
通关：{{ runs|comma }} 次{% if secrets is not none %}
秘密：{{ secrets|comma }} 个{% if secrets_per_run %}，平均每次 {{ secrets_per_run }} 个{% endif %}{% endif %}{% if recent %}
{% if recent.source == 'runs' %}最近 24 小时：{{ recent.total }} 场{% if recent.floors %}（{% for f in recent.floors %}{{ f.name }} {{ f.runs }} 场{% if not loop.last %}、{% endif %}{% endfor %}）{% endif %}{% else %}今天：{{ recent.total }} 场（每天 {{ recent.reset }} 重置）{% endif %}{% endif %}
{% if classes %}
职业
{% for c in classes %}· {{ c.name }}：{{ c.level }}{% if c.maxed %}（溢出 {{ c.overflow_level }} 级）{% endif %}{% if c.selected %}，当前使用{% endif %}
{% endfor %}{% endif %}{% if rtca %}{% if rtca.cata %}
地牢到 {{ rtca.target }} 级还需 {{ rtca.cata.left|num }} 经验
{% for p in rtca.cata.runs %}· 仅打 {{ p.floor }}：{{ p.total|comma }} 场，每场约 {{ p.xp_per_run|num(1) }}
{% endfor %}{% endif %}
职业平均到 {{ rtca.target }} 级所需场次（RTCA）
{% for p in rtca.plans %}· {{ p.floor }}：{% if p.total is not none %}{{ p.total|comma }} 场{% else %}场次过多{% endif %}，每场 {{ p.xp_per_run|num(0) }} 经验
{% endfor %}加成：{% for b in rtca.boosts if b.bonus %}{{ b.name }} +{{ (b.bonus * 100)|round(1) }}%{% if not loop.last %}、{% endif %}{% else %}无{% endfor %}{% if rtca.closed %}
未开放物品栏 API，Hecatomb、护符和戒指的加成未计入{% endif %}
{% endif %}{% for title, list in [('普通楼层', floors), ('大师楼层', master_floors)] if list %}
{{ title }}
{% for f in list %}· {{ f.name }}：{{ f.completions|comma }} 次{% if f.fastest_s_plus or f.fastest %}，最快{% if f.fastest_s_plus %} S+ {{ f.fastest_s_plus }}{% else %} {{ f.fastest }}{% endif %}{% endif %}
{% endfor %}{% endfor %}{% endif %}""",
        [
            *SB_VARS,
            V("catacombs", "地牢等级（最高 50），未解锁为空", 50),
            V("catacombs_detail", "地牢等级明细 {level, progress, maxed, current_xp, need_xp, overflow_level, overflow_xp}", ex.CATACOMBS),
            V("class_average", "职业平均等级，每个职业最高算 50", 48.45),
            V("class_average_overflow", "职业平均等级，含溢出等级；没有满级职业时为空", 48.61),
            V("runs", "通关总次数", 3106),
            V("secrets", "秘密数量，查询失败时为空", 46838),
            V("secrets_per_run", "平均每次秘密", 15.08),
            V("top_floor", "打过的最高楼层 {name, count}", {"name": "M7", "count": 2266}),
            V("classes", "职业 [{name, level, progress, maxed, selected, overflow_level}]", ex.CLASSES),
            V("rtca", "到 50 级还要打几把 {target, plans(职业平均，打 M7), boosts, cata(地牢，已满级时为空)}，算不出来时为空", ex.RTCA),
            V("recent", "最近的场次 {source(runs 是最近 24 小时，daily 是查不到记录时改用的今日场次), total, floors: [{name, runs}], last(最近一场的时间), today(今日场次), reset(今日场次每天几点重置)}，没有资料时为空", ex.RECENT),
            V("floors", "普通楼层 [{name, completions, best_score, fastest, fastest_s, fastest_s_plus}]", ex.FLOORS),
            V("master_floors", "大师楼层，字段相同", ex.MASTER),
        ],
    ),
    D(
        "etc.usage", "/etc 用法", "skyblock", "etc", "没有写等级，或没有绑定也没有写玩家名时的提示。",
        "请填写目标地牢等级（1 到 500），例如：\n· 查询自己：/etc 50\n· 查询玩家：/etc Steve 50\n· 额外 30% 经验加成：/etc Steve 50 30\n查询自己需先绑定：/bind 游戏ID",
    ),
    D(
        "etc.result", "/etc 地牢目标等级", "skyblock", "etc", "到指定地牢等级还需多少经验，每一层各要打几场。",
        """{{ player }} 的地牢目标等级
""" + _HEAD + """
当前 {{ level }} 级（{{ progress }}%），目标 {{ target }} 级
{% if left %}还需 {{ left|round|int|comma }} 经验

仅打一层所需场次
{% for f in to_floors %}· {{ f.name }}：{{ f.total|comma }} 场，每场约 {{ f.xp_per_run|num(1) }}
{% endfor %}
加成：{% for b in boosts if b.bonus %}{{ b.name }} +{{ (b.bonus * 100)|round(1) }}%{% if not loop.last %}、{% endif %}{% else %}无{% endfor %}{% if closed %}
未开放物品栏 API，Hecatomb、护符和戒指的加成未计入{% endif %}
按每场 S+ 计算，未计入每日前 5 场的 40% 加成{% if not mayor_known %}；市长资料读取失败，未计入市长加成{% endif %}{% else %}已达到目标等级{% endif %}""",
        [
            *SB_VARS, V("target", "目标等级", 50), V("level", "当前等级，含溢出等级", 47), V("progress", "当前等级的进度百分比", 64.2), V("xp", "当前地牢经验", ex.ETC["xp"]), V("goal", "目标等级的累计经验", ex.ETC["goal"]), V("left", "还需多少经验，已达到时为 0", ex.ETC["left"]),
            V("boosts", "计入的加成 [{name, level, max, bonus}]，手动填写的也在里面", ex.ETC["boosts"]), V("closed", "是否没有开放物品栏 API，这时加成不完整", False), V("to_floors", "每一层 [{name, completions 已通关, xp_per_run 每场经验, total 所需场次, days 每天只打前 5 场要几天}]", ex.ETC["to_floors"]), V("mayor_known", "有没有读到市长资料", True),
        ],
    ),
    D("exp.usage", "/exp 用法", "skyblock", "exp", "没有绑定、也没有写玩家名时的提示。", usage("exp", "的 SkyBlock 经验进度")),
    D(
        "exp.result",
        "/exp 经验进度",
        "skyblock",
        "exp",
        "SkyBlock 等级，以及各类别进度 XP。",
        """⭐ {{ player }} 的 SkyBlock 经验
"""
        + _HEAD
        + """
等级：{{ level }}（{{ total|comma }} XP，下一级还需 {{ to_next }}）

各类别
{% for c in categories %}· {{ c.name }}：{{ c.earned|comma }}/{{ c.max|comma }}（{{ c.pct }}%）
{% endfor %}
剩余经验最多的项目
{% for t in most_left %}· {{ t.name }}：还有 {{ t.left|comma }}，{{ t.how }}
{% endfor %}
查看单个类别：/{{ cmd.exp }} {{ categories[0].name }}
获取方法：/{{ cmd.expguide }}""",
        [
            *SB_VARS,
            V("level", "SkyBlock 等级", ex.EXP["level"]),
            V("total", "总经验", ex.EXP["total"]),
            V("to_next", "到下一级还需多少", ex.EXP["to_next"]),
            V("max", "目前全部能拿到的经验", ex.EXP["max"]),
            V("rest", "总经验里算不出属于哪一项的部分", ex.EXP["rest"]),
            V("categories", "类别 [{key, name, en, icon, earned, max, pct, unknown(查询失败的项目数)}]", ex.EXP["categories"]),
            V("most_left", "剩下最多的项目 [{name, how, category, earned, max, left}]", ex.EXP["most_left"]),
            V("cmd", "指令名 {exp, expguide}", ex.EXP["cmd"]),
        ],
    ),
    D(
        "exp.category",
        "/exp 某一类的明细",
        "skyblock",
        "exp",
        "一个类别里每一项拿到多少、怎么拿。",
        """⭐ {{ player }}：{{ category.name }}
"""
        + _HEAD
        + """
已获得：{{ category.earned|comma }}/{{ category.max|comma }}（{{ category.pct }}%）

{% for t in category.tasks %}· {{ t.name }}：{% if t.earned is none %}无数据{% else %}{{ '至少 ' if t.least else '约 ' if t.about }}{{ t.earned|comma }}{% endif %}/{{ t.max|comma }}
　{{ t.how }}
{% endfor %}""",
        [
            *SB_VARS,
            V("level", "SkyBlock 等级", ex.EXP["level"]),
            V("total", "总经验", ex.EXP["total"]),
            V("category", "这一类 {name, en, earned, max, pct, unknown, tasks: [{name, how, earned(查询失败时为空), max, about(约数), least(仅部分数据)}]}", ex.EXP["category"]),
            V("categories", "全部类别，字段同 /exp", ex.EXP["categories"]),
            V("cmd", "指令名 {exp, expguide}", ex.EXP["cmd"]),
        ],
    ),
    D("expguide.usage", "/expguide 用法", "skyblock", "expguide", "没有绑定、也没有写玩家名时的提示。", usage("expguide", "升级建议")),
    D(
        "expguide.result",
        "/expguide 经验来源",
        "skyblock",
        "expguide",
        "这个玩家还没拿到的 SkyBlock 经验，逐条列出具体来源；能用金币换的由便宜到贵。",
        """📖 {{ player }} 的经验来源（{{ page }}/{{ pages }} 页）
"""
        + _HEAD
        + """
等级：{{ level }}（下一级还需 {{ to_next }} XP）{% if buy_xp %}
全部购买：{{ cost|num }} 金币，可获得 {{ buy_xp|comma }} XP{% endif %}
{% for g in groups %}
【{{ g.title }}】{% if g.spent is not none %}累计 {{ g.spent|num }}{% endif %}{% for r in g.rows %}
· {{ r.name }}{% if r.cost is not none %}：{{ r.cost|num }}（{{ r.task_name }}，+{{ r.xp }} XP）{% else %}（+{{ r.xp|comma }} XP）{{ r.how }}{% endif %}{% endfor %}
{% endfor %}{% if not groups %}
{{ '没有可列出的来源。' if ready else '价格查询失败，请稍后再试。' }}{% endif %}{% if next %}
下一页：{{ next }}{% endif %}""",
        [
            *SB_VARS,
            V("level", "SkyBlock 等级", ex.GUIDE["level"]),
            V("total", "总经验", ex.GUIDE["total"]),
            V("to_next", "到下一级还需多少", ex.GUIDE["to_next"]),
            V("page", "第几页", ex.GUIDE["page"]),
            V("pages", "一共几页", ex.GUIDE["pages"]),
            V("count", "一共几条", ex.GUIDE["count"]),
            V("only", "空：能用金币换的；play：要自行完成的；其他：类别", ex.GUIDE["only"]),
            V("category", "只看一个类别时的名称", ex.GUIDE["category"]),
            V("cost", "全部购买需要的金币", ex.GUIDE["cost"]),
            V("buy_xp", "全部购买可获得的经验", ex.GUIDE["buy_xp"]),
            V("play_xp", "列出的自行完成的经验合计", ex.GUIDE["play_xp"]),
            V("groups", "这一页的来源 [{title, spent(买到这一级累计多少金币，可空), rows: [{name, task_name, xp, cost(不能购买时为空), how, icon, rarity}]}]", ex.GUIDE["groups"]),
            V("ready", "价格资料有没有读到", True),
            V("failed", "查询失败的资料名称", ex.GUIDE["failed"]),
            V("next", "下一页要发的指令（可空）", ex.GUIDE["next"]),
            V("cmd", "指令名 {exp, expguide}", ex.GUIDE["cmd"]),
        ],
    ),
    D("missing.usage", "/missing 用法", "skyblock", "missing", "没有绑定、也没有写玩家名时的提示。", usage("missing", "缺少护符")),
    D(
        "missing.result",
        "/missing 缺少的护符",
        "skyblock",
        "missing",
        "护符袋的推荐提升路线，每一步写花费和增加的魔法力量；指定分组时列出该组的护符。",
        """📿 {{ player }} 的{{ '缺少的护符' if only else '护符提升路线' }}{% if readable %}（{{ page }}/{{ pages }} 页）{% endif %}
"""
        + _HEAD
        + """{% if not readable %}
无法读取护符袋：玩家未开放背包 API。{% elif not ready %}
价格查询失败，请稍后再试。{% elif not only %}
魔法力量：{{ power|comma }} → {{ (power + gain)|comma }}（+{{ gain }}）
花费：{{ cost|num }}，平均每点 {{ per|num }}
护符袋：{{ slots.used }}/{{ slots.size }} 格，Jacobus 扩容 {{ slots.bought }}/{{ slots.max }} 次
{% for s in steps %}
{{ s.index }}. {{ s.name }}（+{{ s.gain }}）{% if s.cost %}：{{ s.cost|num }}{% endif %}
　{% if s.slots %}扩容 {{ s.slots }} 格，{% endif %}{{ s.text }}{% endfor %}{% if not steps %}
没有可提升的护符。{% endif %}{% if next %}

下一页：{{ next }}{% endif %}{% else %}
缺少：{{ missing }}/{{ total }} 种　可升级：{{ upgradable }} 种
购买和升级：{{ cost|num }}，+{{ gain }} 魔法力量{% if r3k.price %}
R3K：{{ r3k.count }} 个 × {{ r3k.price|num }} = {{ r3k.cost|num }}，+{{ r3k.gain }} 魔法力量{% endif %}
{% for g in groups %}
【{{ g.title }}】{{ g.count }} 项{% if g.cost %}，共 {{ g.cost|num }}{% endif %}{% for r in g.rows %}
· {{ r.name }}{% if r.cost is not none %}：{{ r.cost|num }}{% endif %}（+{{ r.gain }}）{{ r.text }}{% endfor %}
{% endfor %}{% if not groups %}
没有可列出的护符。{% endif %}{% if next %}
下一页：{{ next }}{% endif %}{% endif %}""",
        [
            *SB_VARS,
            V("readable", "护符袋有没有读到", True),
            V("only", "空：推荐路线；all：全部护符；hard、mid、easy、r3k：只看一组", ""),
            V("page", "第几页", ex.MISSING["page"]),
            V("pages", "一共几页", ex.MISSING["pages"]),
            V("count", "一共几步，或一共几项", ex.MISSING["count"]),
            V("total", "护符一共几种（同一系列算一种）", ex.MISSING["total"]),
            V("missing", "缺少几种", ex.MISSING["missing"]),
            V("power", "护符袋目前的魔法力量", ex.MISSING["power"]),
            V("slots", "护符袋 {used 已用, size 一共几格, bought 已扩容次数, max 最多扩容次数}", ex.MISSING["slots"]),
            V("cost", "总花费；分组时不含 R3K 一项", ex.MISSING["cost"]),
            V("gain", "可增加的魔法力量", ex.MISSING["gain"]),
            V("per", "路线：花金币的步骤平均每点魔法力量多少金币", ex.MISSING["per"]),
            V("steps", "路线：这一页的步骤 [{index 第几步, id, name, rarity, text 说明, slots 需要扩容几格, cost(自行完成时为空), per 每点花费, gain, sum 累计增加}]", ex.MISSING["steps"]),
            V("unpriced", "路线：没有价格、未列入的几种", ex.MISSING["unpriced"]),
            V("locked", "路线：未达到使用条件、未列入的几种", ex.MISSING["locked"]),
            V("upgradable", "分组：已有但还能升级的几种", ex.MISSING_ALL["upgradable"]),
            V("r3k", "分组：R3K {price 单价, count 可使用的护符数, cost 总价, gain 魔法力量}", ex.MISSING_ALL["r3k"]),
            V("groups", "分组：这一页的护符 [{key, title, count(整组几项), cost(整组花费), rows: [{id, name, rarity, gain, cost(不能购买时为空), how, from, other, r3k, need, text(说明)}]}]", ex.MISSING_ALL["groups"]),
            V("sold", "成交价有没有更新过", True),
            V("ready", "价格资料有没有读到", True),
            V("next", "下一页要发的指令（可空）", ex.MISSING["next"]),
            V("cmd", "指令名", "missing"),
        ],
    ),
    *(
        x
        for kind, title in (("hotm", "山心"), ("hotf", "树心"))
        for x in (
            D(f"{kind}.usage", f"/{kind} 用法", "skyblock", kind, "没有绑定、也没有写玩家名时的提示。", usage(kind, title)),
            D(
                f"{kind}.result",
                f"/{kind} {title}",
                "skyblock",
                kind,
                f"{title}的等级、天赋树、每个天赋的效果和剩余{'矿粉' if kind == 'hotm' else '低语'}。",
                """🌳 {{ player }} 的{{ name }}
"""
                + _HEAD
                + """
{% if not nodes %}暂无资料：尚未解锁，或玩家未开放 API。{% else %}等级：{{ tier }}/{{ tier_max }}{% if xp_left %}（再 {{ xp_left|comma }} 经验升级）{% endif %}
天赋：已解锁 {{ unlocked }}/{{ nodes|length }}，满级 {{ maxed }}
使用中的能力：{{ ability or '无' }}
{% for p in powders %}{{ p.name }}：剩余 {{ p.left|comma }}，累计 {{ p.total|comma }}
{% endfor %}{% for n in nodes if n.level %}
· {{ n.name }} {{ n.level }}/{{ n.max }}：{{ n.effect }}{% endfor %}{% if crystals is defined and crystals %}

水晶
{% for x in crystals %}· {{ x.name }}：{{ x.state }}，累计 {{ x.found }}
{% endfor %}{% endif %}{% if gifts is defined and gifts %}

Tree Gift
{% for g in gifts %}· {{ g.name }}：{{ g.count|comma }}（里程碑 {{ g.tier }}/{{ g.tiers }}）
{% endfor %}{% endif %}{% endif %}""",
                [
                    *SB_VARS,
                    *(V(k, d, ex.TREES[kind][k]) for k, d in (
                        ("name", "名称"), ("en", "英文名"), ("kind", "hotm 或 hotf"), ("icon", "图标"), ("tier", "等级"), ("tier_max", "最高等级"), ("xp", "累计经验"), ("xp_left", "到下一级还需多少，满级为 0"), ("pct", "升级进度"),
                        ("slot", "使用中的是第几套天赋"), ("tokens", "已用代币"), ("powders", "矿粉 [{name, total, spent, left, icon}]"), ("nodes", "全部天赋 [{name, x, y, level, max, effect, next_cost, powder, to_max, ability, selected, on}]"),
                        ("unlocked", "已解锁几个"), ("maxed", "满级几个"), ("ability", "使用中的能力"), ("page", "1 天赋树，2 全部效果"), ("cmd", "指令名"),
                        *([("crystals", "水晶 [{name, icon, state, found, placed, nucleus}]")] if kind == "hotm" else [("gifts", "Tree Gift [{name, icon, count, tier, tiers, next, best}]")]),
                    )),
                ],
            ),
        )
    ),
    D(
        "calendar.result",
        "/calendar 本月日历",
        "skyblock",
        "calendar",
        "SkyBlock 当月每一天的现实时间、活动、农业竞赛和 Dark Auction。",
        """📅 第 {{ year }} 年 {{ month_name }}（今天 {{ day }} 日 {{ clock }}）
本月：{{ start_text }} 至 {{ end_text }}（{{ zone }}），剩余 {{ left_text }}
{% for e in events %}
· {{ e.name }}：{{ e.start_text }} 至 {{ e.end_text }}{% endfor %}
{% for d in days %}{% if d.contest or d.auction %}
{{ d.day }} 日 {{ d.date }} {{ d.time }} {% if d.contest %}农业竞赛{% if d.crops %}：{% for x in d.crops %}{{ x.name }}{% if not loop.last %}、{% endif %}{% endfor %}{% if d.predicted %}（预测）{% endif %}{% elif not d.contest_over %}：作物未公布{% endif %}{% else %}Dark Auction{% endif %}{% endif %}{% endfor %}{% if link %}
部分作物资料来自 Elite SkyBlock：{{ link }}{% endif %}""",
        [V(k, d, ex.CALENDAR[k]) for k, d in (
            ("year", "SkyBlock 年"), ("month_name", "月份"), ("day", "几号"), ("clock", "游戏时间"), ("start_text", "本月开始"), ("end_text", "本月结束"), ("left_text", "本月还剩多久"), ("zone", "时区"),
            ("days", "每一天 [{day, date, time, state, contest, auction, events, crops(竞赛作物 [{name, icon, hot}]), predicted, contest_over}]"), ("link", "用到 Elite SkyBlock 的资料时要附上的链接"), ("events", "本月的活动，字段同 /events"), ("cmd", "指令名 {events, fc}"),
        )],
    ),
    D(
        "events.result",
        "/events 全年活动",
        "skyblock",
        "events",
        "这一个 SkyBlock 年的全部活动和现实时间。",
        """🎉 SkyBlock 第 {{ year }} 年的活动
现在是 {{ date_text }}
{{ start_text }} 至 {{ end_text }}（{{ zone }}），剩余 {{ left_text }}
{% for title, rows in (('进行中', ongoing), ('即将开始', upcoming), ('已结束', ended)) if rows %}
【{{ title }}】{% for e in rows %}
· {{ e.name }}{% if e.kind %}（{{ e.kind }}）{% endif %}：{{ e.start_text }} 至 {{ e.end_text }}{% endfor %}
{% endfor %}""",
        [V(k, d, ex.EVENTS[k]) for k, d in (
            ("year", "SkyBlock 年"), ("date_text", "现在的月份、日期和游戏时间"), ("start_text", "今年开始"), ("end_text", "今年结束"), ("left_text", "今年还剩多久"), ("pct", "今年过了百分之几"), ("zone", "时区"), ("mayor_known", "市长有没有查到"),
            ("events", "全部活动 [{name, kind, about, state, sb_text, start_text, end_text, wait_text, icon}]"), ("ongoing", "进行中"), ("upcoming", "即将开始"), ("ended", "已结束"), ("cmd", "指令名 {events, fc}"),
        )],
    ),
    D("fc.usage", "/fc 用法", "skyblock", "fc", "参数不对时的提示。", "/fc　未来 20 场农业竞赛\n/fc p2　下一页，最多 100 场"),
    D("fc.season", "/fc 当季 设置结果", "skyblock", "fc", "管理员填写当季作物后的回复。", "本月当季作物：{{ crops|join('、') or '无' }}\n有效至 {{ until }}", [V("crops", "作物", ["Wheat", "Melon"]), V("until", "到什么时候为止", "2026-12-29 02:35:00")]),
    D("fc.season_usage", "/fc 当季 用法", "skyblock", "fc", "管理员填写的作物认不出时的提示。", "无法识别：{{ word }}\n用法：/fc 当季 Wheat Carrot Melon Cactus\n游戏内可在 Feast Chef Ted 处查看当季作物", [V("word", "认不出的内容", "abc")]),
    D(
        "fc.result",
        "/fc 农业竞赛",
        "skyblock",
        "fc",
        "接下来的农业竞赛：现实时间和三种作物。",
        """🌾 未来的农业竞赛（{{ page }}/{{ pages }} 页，{{ zone }}）
{% for r in contests %}
{{ r.index }}. {{ r.start_text }}　{% for c in r.crops %}{{ c.name }}{% if c.hot %}（当季）{% endif %}{% if not loop.last %}、{% endif %}{% else %}作物未公布{% endfor %}{% if r.predicted %}（预测）{% endif %}{% if r.ongoing %}（进行中）{% endif %}{% endfor %}{% if next %}

下一页：{{ next }}{% endif %}{% if link %}

资料来自 Elite SkyBlock：{{ link }}{% endif %}""",
        [V(k, d, ex.CONTESTS[k]) for k, d in (
            ("page", "第几页"), ("pages", "一共几页"), ("count", "最多几场"), ("zone", "时区"), ("contests", "竞赛 [{index, start_text, end_text, sb_text, wait_text, ongoing, predicted(预测), crops: [{name, icon, hot(当季)}]}]"),
            ("unknown", "这一页有几场作物未公布"), ("season", "这一页出现的当季作物"), ("next", "下一页要发的指令（可空）"), ("link", "用到 Elite SkyBlock 的资料时的网站链接（可空）"),
        )],
    ),
    D("slayer.usage", "/slayer 用法", "skyblock", "slayer", "没有绑定、也没有写玩家名时的提示。", usage("slayer", " Slayer")),
    D(
        "slayer.result",
        "/slayer Slayer",
        "skyblock",
        "slayer",
        "各个 Boss 的等级、每个难度的击杀数，以及等级提供的加成。",
        """⚔ {{ player }} 的 Slayer
"""
        + _HEAD
        + """
总经验：{{ total_xp|int|comma }}

{% if slayers %}{% for s in slayers %}{{ s.name }}：{% if s.level is not none %}{{ s.level }}/{{ s.max_level }} 级{% endif %}{% if s.maxed %}，已满级{% elif s.xp_to_next %}，还需 {{ s.xp_to_next|comma }}{% endif %}
  经验 {{ s.xp|int|comma }}，{% for t in s.tiers %}T{{ t.tier }} {{ t.kills|comma }}{% if not loop.last %} · {% endif %}{% endfor %}
{% endfor %}{% if bonuses %}
永久加成：{% for b in bonuses %}{{ b.name }} +{{ b.value }}{% if not loop.last %}、{% endif %}{% endfor %}{% endif %}{% else %}暂无 Slayer 记录。{% endif %}""",
        [
            *SB_VARS,
            V("total_xp", "Slayer 总经验", sum(i["xp"] for i in ex.SLAYERS)),
            V("total_kills", "击杀 Boss 总数", sum(i["kills"] for i in ex.SLAYERS)),
            V("slayers", "各 Boss [{name, level, max_level, progress, maxed, xp, xp_to_next, kills, tiers}]，tiers 是每个难度的击杀 [{tier, kills}]", ex.SLAYERS),
            V("bonuses", "目前等级提供的永久加成 [{name, value}]", ex.BONUSES),
        ],
    ),
    D("pet.usage", "/pet 用法", "skyblock", "pet", "没有绑定、也没有写玩家名时的提示。", usage("pet", "宠物")),
    D(
        "pet.result",
        "/pet 宠物",
        "skyblock",
        "pet",
        "等级最高的 40 只宠物，还有缺少的宠物和可以升级的稀有度。",
        """🐾 {{ player }} 的宠物
"""
        + _HEAD
        + """
共 {{ pet_count }} 只{% if pet_score is not none %}，宠物分数 {{ pet_score }}{% endif %}，共使用 {{ candy_total }} 颗宠物糖果{% if active %}
出战：{{ active.name }} Lv{{ active.level }}（{{ active.tier_name }}）{% endif %}

{% if pets %}{% for p in pets %}· {{ p.name }} Lv{{ p.level }}（{{ p.tier_name }}）{% if p.held_item %}，携带 {{ p.held_item }}{% endif %}{% if p.candy %}，糖果 {{ p.candy }}/10{% endif %}
{% endfor %}{% if more %}还有 {{ more }} 只未列出
{% endif %}{% if upgrades %}
可以升级稀有度：{% for u in upgrades %}{{ u.name }}（{{ u.from_name }} → {{ u.to_name }}）{% if not loop.last %}、{% endif %}{% endfor %}
{% endif %}{% if missing %}
缺少的宠物：{% for m in missing %}{{ m.name }}{% if not loop.last %}、{% endif %}{% endfor %}{% endif %}{% else %}暂无宠物。{% endif %}""",
        [
            *SB_VARS,
            V("active", "出战的宠物，没有时为空", ex.PETS[0]),
            V("pets", "等级最高的 40 只 [{name, level, max_level, tier_name, held_item, active, xp, xp_to_next, candy(使用过几颗糖果)}]", ex.PETS),
            V("candy_total", "全部宠物使用过的糖果", 47),
            V("candy_pets", "使用过糖果的宠物数量", 6),
            V("pet_count", "宠物总数", 85),
            V("more", "没有列出的数量", 45),
            V("missing", "缺少的宠物 [{name, tier, tier_name(最高的稀有度)}]", ex.PETS_MISSING),
            V("upgrades", "有但还能换更高稀有度的宠物 [{name, from, from_name, to, to_name}]", ex.PET_UPGRADES),
            V("pet_score", "宠物分数", 320),
        ],
    ),
    D("collection.usage", "/collection 用法", "skyblock", "collection", "没有绑定、也没有写玩家名时的提示。", usage("collection", "收集进度")),
    D(
        "collection.result",
        "/collection 收集进度",
        "skyblock",
        "collection",
        "收集、Minion、怪物图鉴、Kuudra。",
        """📦 {{ player }} 的收集进度
"""
        + _HEAD
        + """

Minion：{% if minion_crafted is none %}未知{% else %}{{ minion_types }} 种，共合成 {{ minion_crafted }} 次{% endif %}
怪物图鉴：{% if bestiary_kills is none %}未知{% else %}击杀 {{ bestiary_kills|comma }}{% endif %}{% if bestiary_milestone is not none %}，里程碑 {{ bestiary_milestone }}{% endif %}{% if kuudra %}
Kuudra：{% for k in kuudra %}{{ k.name }} {{ k.count }} 次{% if not loop.last %}、{% endif %}{% endfor %}{% endif %}
Rift：{{ '已解锁' if rift else '未解锁' }}
{% if collections %}
收集最多的物品（共 {{ collection_count }} 种）
{% for c in collections %}· {{ c.name }}：{{ c.count|comma }}
{% endfor %}{% else %}
收集：未知，可能未在游戏内开放 API{% endif %}""",
        [
            *SB_VARS,
            V("collections", "数量最多的 8 种 [{name, count}]", [
                {"name": "Cobblestone", "count": 12450000}, {"name": "Wheat", "count": 8123456}, {"name": "Mithril Ore", "count": 5400000},
                {"name": "Gemstone Collection", "count": 3120000}, {"name": "Ender Pearl", "count": 940000},
            ]),
            V("collection_count", "收集种类数", 72),
            V("minion_crafted", "合成过的 Minion 等级数，读不到时为空", 412),
            V("minion_types", "Minion 种类，读不到时为空", 48),
            V("bestiary_kills", "怪物图鉴总击杀，读不到时为空", 320345),
            V("bestiary_milestone", "怪物图鉴里程碑，查询失败时为空", 30),
            V("kuudra", "Kuudra 各难度次数 [{name, count}]", [{"name": "基础", "count": 42}, {"name": "炽热", "count": 20}, {"name": "地狱", "count": 6}]),
            V("rift", "是否解锁 Rift", True),
            V("copper", "花园铜币，查询失败时为空", 12345),
        ],
    ),
    D("sbmuseum.usage", "/museum 用法", "skyblock", "museum", "没有绑定、也没有写玩家名时的提示。", usage("museum", "博物馆")),
    D(
        "museum.result",
        "/museum 博物馆",
        "skyblock",
        "museum",
        "博物馆捐赠情况。",
        """🏛 {{ player }} 的博物馆
"""
        + _HEAD
        + """
{% if available %}价值：{{ value|num }}
已捐赠：{{ donated_groups }} 组，共 {{ donated_items }} 件
鉴定：{{ '已完成' if appraisal else '未完成' }}{% else %}{{ reason }}{% endif %}""",
        [
            *SB_VARS,
            V("available", "有没有博物馆数据", True),
            V("reason", "没有数据时的原因", ""),
            V("value", "博物馆价值", 800000000),
            V("donated_groups", "捐赠的物品组数", 120),
            V("donated_items", "捐赠的物品件数", 450),
            V("appraisal", "是否完成鉴定", True),
        ],
    ),
    D("sbgarden.usage", "/garden 用法", "skyblock", "garden", "没有绑定、也没有写玩家名时的提示。", usage("garden", "花园")),
    D(
        "garden.result",
        "/garden 花园",
        "skyblock",
        "garden",
        "花园等级、全部作物、芯片、升级和堆肥机。",
        """🌱 {{ player }} 的花园
"""
        + _HEAD
        + """
{% if available %}等级：{{ level }}/{{ level_max }}{% if xp_left %}，还需 {{ xp_left|comma }} 经验{% endif %}
地块：{{ plots }}/{{ plots_max }}，铜币：{{ (copper or 0)|comma }}
访客：{{ visitors }}/{{ visitors_max }} 种，完成委托 {{ completed|comma }}

作物（里程碑，升级）
{% for c in crops %}· {{ c.name }}：{{ c.count|comma }}（{{ c.milestone }}/{{ c.milestone_max }}，{{ c.upgrade }}/{{ c.upgrade_max }}）
{% endfor %}
芯片（满级还需的 Sowdust）
{% for i in chips['items'] %}· {{ i.name }}：{{ i.level }}/{{ i.max }}{% if i.left %}，{{ i.left|num }}{% endif %}
{% endfor %}合计还需 {{ chips.left|num }}

花园升级
{% for u in upgrades %}· {{ u.name }}：{{ u.level }}/{{ u.max }}
{% endfor %}
堆肥机
{% for u in composter %}· {{ u.name }}：{{ u.level }}/{{ u.max }}
{% endfor %}{% else %}尚未解锁花园。{% endif %}""",
        [
            *SB_VARS,
            *(V(k, GARDEN_NAMES.get(k, k), v) for k, v in ex.EXTRAS["garden"].items()),
        ],
    ),
    D("skycrypt.usage", "/skycrypt 用法", "skyblock", "skycrypt", "没有绑定、也没有写玩家名时的提示。", usage("skycrypt", " SkyCrypt 数据")),
    D(
        "skycrypt.disabled",
        "/skycrypt 未启用",
        "skyblock",
        "skycrypt",
        "未配置 SkyCrypt API Key 或功能关闭时的提示。",
        "⚠️ 尚未启用 SkyCrypt，请联系管理员在后台「设置」里填写密钥。",
    ),
    D(
        "skycrypt.result",
        "/skycrypt 结果（含备用查询）",
        "skyblock",
        "skycrypt",
        "SkyCrypt 的缓存数据。Hypixel 查询失败时也会自动使用，这时 fallback_reason 不为空。",
        """{% if fallback_reason %}⚠️ Hypixel 查询失败，下面是 SkyCrypt 的缓存数据，可能不是最新的。
原因：{{ fallback_reason }}

{% endif %}🔮 {{ name }} 的 SkyBlock（SkyCrypt）
存档：{{ profile_name }}
等级：{{ skyblock_level }}{% if skill_average is not none %}
技能平均：{{ skill_average }}{% endif %}{% if dungeoneering is not none %}
地牢：{{ dungeoneering }}{% if class_average is not none %}，职业平均 {{ class_average }}{% endif %}{% endif %}{% if slayers_xp is not none %}
Slayer 经验：{{ slayers_xp|num(1) }}{% endif %}{% if purse is not none or bank is not none %}

现金：{{ purse|num }}
银行：{{ bank|num }}{% endif %}{% if networth_normal is not none or networth_non_cosmetic is not none %}
总资产：{{ networth_normal|num }}{% if nw_types %}
{% for t in nw_types[:6] %}· {{ t.name }}：{{ t.total|num }}
{% endfor %}{% endif %}{% endif %}{% if networth_detail_error or networth_error %}
⚠️ 总资产明细读取失败{% endif %}{% if site_url %}
{{ site_url }}{% endif %}{% if attribution %}
数据来源：{{ attribution }}{% endif %}""",
        [
            V("fallback_reason", "Hypixel 失败原因（普通查询为空）", ""),
            V("name", "玩家名", "Steve"),
            V("rank", "玩家称号（可为空）", "MVP+"),
            V("profile_name", "Profile 名称", "Pomegranate"),
            V("game_mode", "游戏模式", "normal"),
            V("skyblock_level", "SkyBlock Level 文本", 562),
            V("skill_average", "技能平均（可空）", 48.2),
            V("slayers_xp", "Slayer 总 XP（可空）", 12345678),
            V("slayers", "Slayer 文本（如 Zombie:8、Spider:7）", "Zombie:8、Spider:7"),
            V("dungeoneering", "地牢等级（可空）", 50),
            V("class_average", "职业平均（可空）", 42.5),
            V("purse", "Purse 数值（可空）", 123456789),
            V("bank", "Bank 数值（可空）", 25000000),
            V("networth_normal", "SkyCrypt 估价（含外观）", 48000000000),
            V("networth_non_cosmetic", "SkyCrypt 估价（不含外观）", 47500000000),
            V("nw_types", "资产分布 [{name, total}]", [{"name": "armor", "total": 20000000000}, {"name": "inventory", "total": 15000000000}]),
            V("networth_detail_error", "Networth 明细接口错误（可空）", ""),
            V("networth_error", "Networth 获取失败错误（可空）", ""),
            V("site_url", "SkyCrypt 玩家页面 URL", "https://sky.shiiyu.moe/stats/Steve"),
            V("attribution", "数据归属声明", "Data from SkyCrypt（https://sky.shiiyu.moe）"),
        ],
    ),
    D(
        "networth.usage",
        "/networth 用法",
        "skyblock",
        "networth",
        "没有绑定、也没有写玩家名时的提示。",
        usage("nw", "总资产", "\n末尾加 p2 可查看更多物品"),
    ),
    D(
        "networth.result",
        "/networth 总资产",
        "skyblock",
        "networth",
        "总资产（含和不含装饰品、非灵魂绑定），以及每一类价值最高的物品。",
        """💰 {{ player }} 的总资产
"""
        + _HEAD
        + """

总资产：{{ networth|num }}（不含装饰品）{% if closed %}
未开放物品栏 API，结果不完整{% endif %}
含装饰品：{{ networth_cosmetic|num }}
非灵魂绑定：{{ networth_unbound|num }}
现金 {{ coin_purse|num }}，合作银行 {{ bank_balance|num }}{% if personal_bank %}，个人银行 {{ personal_bank|num }}{% endif %}

{% if groups %}{% for g in groups %}
{{ g.name }}：{{ g.total|num }}{% if g.name == '装饰品' %}（不计入总资产）{% endif %}
{% for it in g.top[:3] %}· {{ it.name }}{% if it.pet_level %} Lv{{ it.pet_level }}{% endif %}{% if it.count > 1 %} ×{{ it.count }}{% endif %}：{{ it.total|num }}
{% endfor %}{% endfor %}{% else %}
没有可估价的物品，可能未在游戏内开放 API。
{% endif %}
/{{ cmd.networth }} {{ player }} p2 查看更多物品""",
        NETWORTH_VARS,
    ),
    D(
        "networth.more",
        "/networth p2 更多物品",
        "skyblock",
        "networth",
        "按价值排列的前 40 件物品，以及没有估价的物品。",
        """💰 {{ player }} 的总资产（第 2 页）
"""
        + _HEAD
        + """

{% for it in items %}{{ it.index }}. {{ it.name }}{% if it.pet_level %} Lv{{ it.pet_level }}{% endif %}{% if it.count > 1 %} ×{{ it.count }}{% endif %}：{{ it.total|num }}
{% endfor %}{% if unpriced %}
无价格，未计入总资产（{{ unpriced_count }} 件）
{% for u in unpriced %}· {{ u.name }}{% if u.count and u.count > 1 %} ×{{ u.count }}{% endif %}
{% endfor %}{% endif %}""",
        NETWORTH_VARS,
    ),
    D("coop.usage", "/coop 用法", "skyblock", "coop", "没有绑定、也没有写玩家名时的提示。", usage("coop", "合作存档总资产")),
    D(
        "coop.result",
        "/coop 合作存档总资产",
        "skyblock",
        "coop",
        "现有成员加起来的总资产，已经退出的不算。",
        """🤝 {{ player }} 的合作存档
"""
        + _HEAD
        + """

总资产：{{ coop_total|num }}（不含装饰品）
含装饰品：{{ coop_cosmetic|num }}
非灵魂绑定：{{ coop_unbound|num }}
合作银行：{{ bank|num }}，共享物品：{{ shared_total|num }}

成员
{% for m in members %}{{ m.index }}. {% if m.rank_text %}{{ m.rank_text }} {% endif %}{{ m.name }}{% if m.seen %}（{{ m.seen }}）{% endif %}：{{ m.total|num }}（{{ m.share_pct|round(1) }}%）{% if m.closed or not m.available %} 未开放物品栏 API，数据不完整{% endif %}
{% endfor %}{% if community is defined and community['items'] %}
社区商店升级：{% for i in community['items'] %}{{ i.name }} {{ i.level }}{% if not loop.last %}、{% endif %}{% endfor %}{% endif %}""",
        [
            *HEAD_VARS,
            V("community", "社区商店升级 {items: [{name, level}], now}", ex.EXTRAS["community"]),
            V("coop_total", "合作存档总资产，不含装饰品", 63900000000),
            V("coop_cosmetic", "合作存档总资产，含装饰品", 69200000000),
            V("coop_unbound", "合作存档非灵魂绑定的资产", 59100000000),
            V("members_total", "成员合计", 59140000000),
            V("shared_total", "共享物品（重复的只算一次）", 1340000000),
            V("bank", "合作银行，读不到时为空", 3420000000),
            V("members", "成员 [{index, name, rank_text, seen, online, sb_level, total, cosmetic, unbound, share_pct, coin_purse, available, closed(没有开放物品栏 API)}]", ex.MEMBERS),
            V("price_time", "集市价格时间", "2026-12-27 13:35:26"),
        ],
    ),
    D("coophistory.usage", "/coophistory 用法", "skyblock", "coophistory", "没有绑定、也没有写玩家名时的提示。", usage("coophistory", "历史合作成员")),
    D(
        "coophistory.result",
        "/coophistory 历史合作成员",
        "skyblock",
        "coophistory",
        "已经退出这个合作存档的人，最近退出的在前面。",
        """🕘 {{ player }} 历史合作成员
"""
        + _HEAD
        + """
{% for m in members %}
{{ m.index }}. {% if m.rank_text %}{{ m.rank_text }} {% endif %}{{ m.name }}：{{ m.left }}{% if m.sb_level is not none %}，等级 {{ m.sb_level }}{% endif %}{% if m.available %}，留下 {{ m.total|num }}{% endif %}{% else %}
该存档暂无退出的成员。{% endfor %}

现有成员：/{{ cmd.coop }}""",
        [
            *HEAD_VARS,
            V("members", "以前的成员 [{index, name, rank_text, left(什么时候退出), sb_level, total(留在存档里的资产), coin_purse, available}]", ex.MEMBERS_LEFT),
            V("price_time", "集市价格时间", "2026-12-27 13:35:26"),
            V("cmd", "指令名 {coop}", {"coop": "coop"}),
        ],
    ),
]
