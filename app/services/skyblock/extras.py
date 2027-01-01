"""存档里其他内容的查询：每个函数把原始存档整理成一张卡片和一份文字用的变量。

多数查询共用同一种结构（groups），卡片由 cards._sheet 画，文字由同一个模板输出：
    groups = [{title, note, value, style, cols, half, rows: [{name, value, sub, tone, icon, pct, rarity}]}]
style：stats 数据格、rows 列表、bars 进度条、chips 小标签。名称和数值在 app/gamedata/extras.json。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import timedelta
from typing import Any

from app.core.numbers import to_int
from app.core.timeutil import fmt_time, from_ms, now_ms
from app.gamedata import load
from app.services.skyblock import leveling as lv
from app.services.skyblock import trees
from app.services.skyblock.format import fmt_num, pretty_id

TIERS = ("bronze", "silver", "gold", "diamond")
MEDALS = {"bronze": "铜", "silver": "银", "gold": "金", "platinum": "铂金", "diamond": "钻石"}
_ROMAN = ("I", "II", "III", "IV", "V")
_HOUR = 3_600_000


def at(node: Any, path: str) -> Any:
    """按「a.b.c」取值，中间没有时返回 None。"""
    for key in path.split("."):
        node = node.get(key) if isinstance(node, dict) else None
    return node


def _data(name: str) -> dict[str, Any]:
    return load("extras")[name]


def count(v: Any) -> str:
    return "—" if v is None else f"{to_int(v):,}"


def _row(name: str, value: Any, sub: str = "", **more: Any) -> dict[str, Any]:
    return {"name": name, "value": value if isinstance(value, str) else count(value), "sub": sub, **more}


def _group(title: str, rows: list[dict[str, Any]], style: str = "stats", cols: int = 4, **more: Any) -> dict[str, Any]:
    return {"title": title, "note": "", "value": "", "half": False, "style": style, "cols": cols, "rows": rows, **more}


def _some(*groups: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [g for g in groups if g and g["rows"]]


def when(ms: Any, empty: str = "—") -> str:
    return fmt_time(from_ms(to_int(ms))) if to_int(ms) else empty


def span(ms: float) -> str:
    """时长：3 天 4 小时、25 分 10 秒。"""
    left = timedelta(milliseconds=max(0, ms))
    parts = [(left.days, "天"), (left.seconds // 3600, "小时"), (left.seconds // 60 % 60, "分"), (left.seconds % 60, "秒")]
    shown = [f"{n} {unit}" for n, unit in parts if n]
    return " ".join(shown[:2]) or "0 秒"


def _seconds(ms: Any) -> str:
    return "—" if not to_int(ms) else f"{to_int(ms) // 60000}:{to_int(ms) % 60000 / 1000:06.3f}" if to_int(ms) >= 60000 else f"{to_int(ms) / 1000:.3f} 秒"


def area(key: Any) -> str:
    return load("game")["areas"].get(str(key), pretty_id(key))


def _done(have: int, total: int) -> str | None:
    return "gold" if have >= total else None


# ---------- /sbe ----------
def _mobs(kills: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    """击杀或死亡最多的怪物。同一种怪物的不同等级合并计算。"""
    total: Counter[str] = Counter()
    for key, n in kills.items():
        if key != "total":
            total[re.sub(r"_\d+$", "", key)] += to_int(n)
    return [_row(pretty_id(k), n) for k, n in total.most_common(limit) if n]


def _experiments(data: dict[str, Any]) -> list[dict[str, Any]]:
    about, out = _data("experiments"), []
    for key, name in about["games"].items():
        game = data.get(key) or {}
        rows = [
            _row(stake, f"最佳 {count(game.get(f'best_score_{i}'))}" if game.get(f"best_score_{i}") is not None else "—", f"完成 {count(game.get(f'claims_{i}'))} 次")
            for i, stake in about["stakes"][key].items() if game.get(f"claims_{i}") or game.get(f"best_score_{i}")
        ]  # fmt: skip
        out.append(_group(f"实验桌 {name}", rows, "stats", 3, note=f"最近完成 {when(game['last_claimed'])}" if to_int(game.get("last_claimed")) else ""))
    return out


def extras_ctx(member: dict[str, Any]) -> dict[str, Any]:
    stats, player = member.get("player_stats") or {}, member.get("player_data") or {}
    bank, lair = at(member, "profile.personal_bank_upgrade"), at(member, "nether_island_player_data.matriarch") or {}
    level = min(3, to_int(bank))
    read = set(at(member, "dungeons.dungeon_journal.unlocked_journals") or [])
    journals = _data("journals")["list"]
    left = [name for key, name in journals if key not in read]
    songs, harp = _data("harp")["list"], at(member, "foraging.songs.harp") or {}
    best = {key: float(harp.get(f"song_{key}_best_completion") or 0) for key, _ in songs}
    modes, zones = player.get("visited_modes") or [], player.get("visited_zones") or []
    kills, deaths = stats.get("kills") or {}, stats.get("deaths") or {}
    groups = _some(
        _group("", [
            _row("个人银行等级", _ROMAN[level], _data("personal_bank")["list"][level], tone="gold" if level == 3 else None),
            _row("死亡次数", player.get("death_count")),
            _row("Heavy Pearl", f"{to_int(lair.get('pearls_collected'))}/3" if lair else "—", f"上次 {when(lair.get('last_attempt'))}" if lair.get("last_attempt") else "Matriarch 上次获得"),
            _row("Metaphysical Serum", f"{to_int(at(member, 'experimentation.serums_drank'))}/3" if member.get("experimentation") else "—", "已饮用"),
        ], cols=2),
        _group("战斗记录", [
            _row("击杀", kills.get("total")), _row("被击败", deaths.get("total")),
            _row("最高伤害", fmt_num(stats.get("highest_damage")) if stats.get("highest_damage") else "—"), _row("最高暴击伤害", fmt_num(stats.get("highest_critical_damage")) if stats.get("highest_critical_damage") else "—", tone="gold"),
        ]),
        _group("击杀最多", _mobs(kills, 10), "rows", 1, half=True),
        _group("死亡原因", _mobs(deaths, 10), "rows", 1, half=True),
        *_experiments(member.get("experimentation") or {}),
        _group("竖琴", [
            _row(name, f"{best[key] * 100:.0f}%", f"完成 {count(harp.get(f'song_{key}_completions') or 0)} 次，完美 {count(harp.get(f'song_{key}_perfect_completions') or 0)} 次", tone="gold" if best[key] >= 1 else None)
            for key, name in songs
        ], "rows", 2, value=f"{sum(v >= 1 for v in best.values())}/{len(songs)}", note="Melody's Harp 最佳完成度") if harp else None,
        _group("地牢日志", [_row(name, "未读", tone="muted") for name in left] or [_row("全部日志", "已读完", tone="gold")], "chips", value=f"{len(journals) - len(left)}/{len(journals)}") if read else None,
        _group("去过的地方", [_row(area(m), "") for m in modes], "chips", value=f"{len(modes)} 个岛屿", note=f"{len(zones)} 个区域"),
    )  # fmt: skip
    return {"title": "其他资料", "groups": groups, "foot": ""}


# ---------- /autopet ----------
def _condition(rule: dict[str, Any], names: dict[str, str]) -> str:
    data = {k: area(v) if k == "island" else pretty_id(v) for k, v in (rule.get("data") or {}).items()}
    if text := names.get(str(rule.get("id"))):
        extra = "" if "{" in text else "，".join(dict.fromkeys(data.values()))
        return re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", text.format_map({"pet": "", "island": "", **data})) + (f"（{extra}）" if extra else "")
    return pretty_id(rule.get("id")) + (f"（{'，'.join(dict.fromkeys(data.values()))}）" if data else "")


def autopet_ctx(member: dict[str, Any]) -> dict[str, Any]:
    data, names = at(member, "pets_data.autopet") or {}, _data("autopet")
    owned = {pretty_id(p.get("type")): p for p in at(member, "pets_data.pets") or []}
    rows = []
    for rule in data.get("rules") or []:
        shown = re.match(r"(?:\[Lvl (\d+)\] )?(.+)", re.sub(r"§.", "", str(rule.get("name") or "")).strip())
        level, pet = (shown[1], shown[2].strip(" ✦")) if shown else ("", "")
        mine = owned.get(pet) or {}
        unless = "；".join(_condition(e, names["unless"]) for e in rule.get("exceptions") or [])
        rows.append(_row(
            pet or "未知宠物", "已停用" if rule.get("disabled") else "启用", f"条件：{_condition(rule, names['when'])}" + (f"\n例外：{unless}" if unless else ""),
            tone="muted" if rule.get("disabled") else "xp", icon=f"PET_{mine.get('type') or pet.upper().replace(' ', '_')}", rarity=str(mine.get("tier") or "").lower(), tag=f"Lv{level}" if level else "",
        ))  # fmt: skip
    groups = _some(_group("规则", rows, "rows", 1, numbered=True, note="从上到下依次判断", value=f"{len(rows)}/{data['rules_limit']}" if data.get("rules_limit") else str(len(rows))))
    return {"title": "自动换宠规则", "groups": groups, "foot": ""}


# ---------- /coopbankhistory ----------
BANK_PAGE = 25


def bank_ctx(profile: dict[str, Any], page: int = 1) -> dict[str, Any]:
    """合作银行最近的存取记录，新的在前面。Hypixel 最多提供 50 条。"""
    bank = profile.get("banking") or {}
    every = sorted(bank.get("transactions") or [], key=lambda t: -to_int(t.get("timestamp")))
    pages = max(1, -(-len(every) // BANK_PAGE))
    page = min(page, pages)
    rows = [
        {"time": when(t.get("timestamp")), "name": re.sub(r"§.", "", str(t.get("initiator_name") or "未知")), "deposit": t.get("action") == "DEPOSIT", "amount": float(t.get("amount") or 0)}
        for t in every[(page - 1) * BANK_PAGE : page * BANK_PAGE]
    ]
    moved = lambda kind: sum(float(t.get("amount") or 0) for t in every if t.get("action") == kind)  # noqa: E731
    return {"balance": bank.get("balance"), "records": rows, "count": len(every), "page": page, "pages": pages, "deposits": moved("DEPOSIT"), "withdrawals": moved("WITHDRAW")}


# ---------- /trophy ----------
def trophy_ctx(member: dict[str, Any]) -> dict[str, Any]:
    """奖杯鱼每种品质的数量；奖杯蛙在存档里只有「获得过的品质」，没有数量。"""
    caught, tasks = member.get("trophy_fish") or {}, set(at(member, "leveling.completed_tasks") or [])
    fish = []
    for key, name, rarity in _data("trophy_fish")["list"]:
        counts = {t: to_int(caught.get(f"{key}_{t}")) for t in TIERS}
        best = next((t for t in reversed(TIERS) if counts[t] or f"TROPHY_{key.upper()}_{t.upper()}" in tasks), "")
        fish.append({"name": name, "rarity": rarity, "best": best, "best_name": MEDALS.get(best, ""), "icon": f"{key.upper()}_{(best or 'bronze').upper()}", "total": to_int(caught.get(key)), "counts": counts})
    frogs = []
    for key, name in _data("trophy_frogs")["list"]:
        best = next((t for t in reversed(TIERS) if f"TROPHY_{key}_{t.upper()}" in tasks), "")
        frogs.append({"name": name, "rarity": "", "best": best, "best_name": MEDALS.get(best, ""), "icon": f"{key}_{(best or 'bronze').upper()}", "total": None, "counts": None})
    last, _, tier = str(caught.get("last_caught") or "").partition("/")
    names = {k: n for k, n, _ in _data("trophy_fish")["list"]}
    done = lambda items, tier: sum(TIERS.index(i["best"]) >= TIERS.index(tier) for i in items if i["best"])  # noqa: E731
    ranks = caught.get("rewards") or []
    fished = at(member, "player_stats.items_fished") or {}
    return {
        "fish": fish, "frogs": frogs, "total": to_int(caught.get("total_caught")), "last": f"{names.get(last, pretty_id(last))}（{MEDALS.get(tier, tier)}）" if last else "",
        "fish_done": {t: done(fish, t) for t in TIERS}, "frogs_done": {t: done(frogs, t) for t in TIERS}, "frogs_known": any(f["best"] for f in frogs),
        "sums": {t: sum(f["counts"][t] for f in fish) for t in TIERS}, "rank": MEDALS.get(TIERS[min(4, max(ranks)) - 1], "") if ranks else "",
        "fished": {"total": fished.get("total"), "treasure": at(member, "player_data.fishing_treasure_caught"), "creatures": at(member, "player_stats.sea_creature_kills"), "outstanding": fished.get("outstanding"), "large": fished.get("large_treasure")},
    }  # fmt: skip


# ---------- /abiphone ----------
def abiphone_ctx(member: dict[str, Any]) -> dict[str, Any]:
    phone = at(member, "nether_island_player_data.abiphone") or {}
    active = list(phone.get("active_contacts") or [])
    table, out = load("contacts")["contacts"], []
    for name, (key, icon, island, need) in table.items():
        out.append({"name": name, "icon": icon, "place": area(island) if island else "—", "need": need, "added": (key in active) if key else None})
    known = {v[0] for v in table.values() if v[0]}
    out += [{"name": pretty_id(k), "icon": None, "place": "—", "need": "", "added": True} for k in active if k not in known]
    out.sort(key=lambda c: c["name"].lower())
    calls = sum(to_int(c.get("incoming_calls_count")) for c in (phone.get("contact_data") or {}).values() if isinstance(c, dict))
    return {
        "contacts": out, "added": len(active), "total": len(out), "unlocked": bool(phone), "calls": calls,
        "snake": at(phone, "games.snake_best_score"),
    }  # fmt: skip


# ---------- /cf ----------
def _cps(easter: dict[str, Any], rabbits: dict[str, int]) -> dict[str, float]:
    """每秒产量：员工和兔子的基础产量 ×（1 + 各项倍率）。Time Tower 只在启用时计算。"""
    f = _data("factory")
    values, special = f["rabbit_values"], f["special_values"]
    flat = mult = 0.0
    for rarity, names in f["rabbits"].items():
        for name in names:
            if name in rabbits:
                add, times = special.get(name) or values.get(rarity) or (0, 0)
                flat, mult = flat + add, mult + times
    base = sum(to_int(at(easter, f"employees.{key}")) * each for key, _, each in f["employees"]) + flat
    level = max(1, min(len(f["multiplier"]), to_int(easter.get("chocolate_level")) or 1))
    mult += f["multiplier"][level - 1] + 0.01 * to_int(easter.get("chocolate_multiplier_upgrades"))
    tower = easter.get("time_tower") or {}
    boost = 0.1 * to_int(tower.get("level"))
    active = now_ms() - to_int(tower.get("activation_time")) < _HOUR
    return {"base": base, "multiplier": 1 + mult + (boost if active else 0), "cps": base * (1 + mult + (boost if active else 0)), "active": active, "boost": boost}


def factory_ctx(member: dict[str, Any]) -> dict[str, Any]:
    easter, f = at(member, "events.easter") or {}, _data("factory")
    if not easter:
        return {"title": "巧克力工厂", "groups": [], "foot": ""}
    raw = easter.get("rabbits") or {}
    rabbits = {k: to_int(v) for k, v in raw.items() if isinstance(v, int | float) and k != "faction_level"}
    level = max(1, min(6, to_int(easter.get("chocolate_level")) or 1))
    since, total = float(easter.get("chocolate_since_prestige") or 0), float(easter.get("total_chocolate") or 0)
    made, tower, shop = _cps(easter, rabbits), easter.get("time_tower") or {}, easter.get("shop") or {}
    cap, need = f["storage"][level - 1], f["prestige"][level] if level < 6 else 0
    each = {r: sum(n in rabbits for n in names) for r, names in f["rabbits"].items()}
    unique, every = sum(each.values()), sum(len(n) for n in f["rabbits"].values())
    barn, held = 2 * to_int(easter.get("rabbit_barn_capacity_level")) + 18, sum(1 for _ in rabbits)
    nxt = next((m for m in f["milestones"] if m > total), None)
    passed = sum(m <= total for m in f["milestones"])
    chocolate, seconds = float(easter.get("chocolate") or 0), lambda left: span(left / made["cps"] * 1000) if made["cps"] else "—"
    goals = [_row("仓库容量", f"{chocolate / cap * 100:.1f}%", f"{fmt_num(chocolate)} / {fmt_num(cap, 0)}" + (f"，约 {seconds(cap - chocolate)}后满" if chocolate < cap else "，已满"), pct=chocolate / cap * 100)]
    if need:
        goals.append(_row(f"升到 {_level_name(level + 1)}", f"{min(100, since / need * 100):.1f}%", f"{fmt_num(since)} / {fmt_num(need, 0)}" + (f"，约 {seconds(need - since)}" if since < need else "，可以升级"), pct=since / need * 100))
    if nxt:
        goals.append(_row(f"第 {passed + 1} 个累计里程碑", f"{total / nxt * 100:.1f}%", f"{fmt_num(total)} / {fmt_num(nxt, 0)}，约 {seconds(nxt - total)}", pct=total / nxt * 100))
    limit = f["employee_cap"][level - 1]
    ups = [(name, to_int(at(easter, path)), most) for path, name, most in f["upgrades"]]
    charge = min(3, to_int(tower.get("charges")))
    hours = 7 if "einstein" in rabbits else 8
    ready = to_int(tower.get("last_charge_time"))
    groups = _some(
        _group("", [
            _row("巧克力", fmt_num(chocolate), count(chocolate), tone="gold"), _row("每秒产量", f"约 {fmt_num(made['cps'])}", f"基础 {fmt_num(made['base'])} × {made['multiplier']:.2f}", tone="xp"),
            _row("历史总量", fmt_num(total)), _row("本次升级后", fmt_num(since)), _row("工厂等级", _level_name(level), "已满级" if level == 6 else ""), _row("Supreme Chocolate Bar", easter.get("supreme_chocolate_bars") or 0),
        ], cols=3),
        _group("目标", goals, "bars", 1),
        _group("员工", [_row(name, f"{to_int(at(easter, f'employees.{key}'))}", f"每级 +{each_cps} CPS", icon=f"NPC_{key.upper()}", pct=to_int(at(easter, f"employees.{key}")) / limit * 100, tone=_done(to_int(at(easter, f"employees.{key}")), limit)) for key, name, each_cps in f["employees"]], "bars", 2, note=f"本级工厂基础上限 {limit}"),
        _group("升级", [_row(name, f"{n}/{most}", pct=n / most * 100, tone=_done(n, most)) for name, n, most in ups], "bars", 2),
        _group("Time Tower", [
            _row("充能", f"{charge}/3", f"每 {hours} 小时恢复 1 次" if charge < 3 else "已充满", tone=_done(charge, 3)), _row("启用时倍率", f"+{made['boost']:.1f}x"),
            _row("状态", "启用中" if made["active"] else "未启用", f"上次启用 {when(tower.get('activation_time'))}" if tower.get("activation_time") else "", tone="xp" if made["active"] else None),
        ], cols=3, note=f"上次恢复 {when(ready)}" if ready else ""),
        _group("兔子图鉴", [_row(pretty_id(r), f"{each[r]}/{len(names)}", pct=each[r] / len(names) * 100, tone=_done(each[r], len(names)), color=r) for r, names in f["rabbits"].items()], "bars", 2, value=f"{unique}/{every}", note=f"谷仓容量 {held}/{barn}，重复 {sum(max(0, n - 1) for n in rabbits.values()):,} 只"),
        _group("商店和猎手", [
            _row("商店累计花费", fmt_num(shop["chocolate_spent"]) if shop.get("chocolate_spent") else "—"), _row("Cocoa Fortune 升级", shop.get("cocoa_fortune_upgrades") or 0),
            _row("Hitmen 位置", at(easter, "rabbit_hitmen.rabbit_hitmen_slots") or 0), _row("Hitmen 待领取的蛋", at(easter, "rabbit_hitmen.missed_uncollected_eggs") or 0),
            _row("Refined Dark Cacao Truffle", easter.get("refined_dark_cacao_truffles") or 0), _row("找到的彩蛋位置", sum(len(v) for v in (raw.get("collected_locations") or {}).values() if isinstance(v, list))),
        ], cols=3),
    )  # fmt: skip
    seen = when(easter.get("last_viewed_chocolate_factory"), "")
    return {"title": "巧克力工厂", "groups": groups, "foot": "\n".join(x for x in (f"巧克力数量为玩家上次打开工厂时的数值（{seen}）" if seen else "", "产量按员工、兔子和升级推算，未计入 Cookie、宠物等临时加成") if x)}


def _level_name(level: int) -> str:
    return ("I", "II", "III", "IV", "V", "VI")[level - 1]


# ---------- /gtc ----------
def _milestones(task: str) -> list[dict[str, Any]]:
    """sbxp.json 里这一项的里程碑。"""
    for category in load("sbxp")["categories"]:
        for t in category["tasks"]:
            if t["key"] == task:
                return t["from"]
    return []


def corpses_ctx(member: dict[str, Any]) -> dict[str, Any]:
    data = member.get("glacite_player_data") or {}
    looted, donated = data.get("corpses_looted") or {}, set(data.get("fossils_donated") or [])
    total, trips = sum(to_int(v) for v in looted.values()), to_int(data.get("mineshafts_entered"))
    kinds = _data("corpses")["list"]
    steps = _milestones("corpses")[0]["need"]
    at_step = next((i for i, need in enumerate(steps) if any(to_int(looted.get(k)) < n for k, n in need.items())), len(steps))
    goal = steps[at_step] if at_step < len(steps) else None
    fossils = _data("fossils")["list"]
    groups = _some(
        _group("", [_row("已搜刮尸体", total, tone="gold"), _row("进入矿道", trips), _row("平均每次矿道", f"{total / trips:.2f} 具" if trips else "—"), _row("Fossil Dust", count(round(float(data.get("fossil_dust") or 0))))]),
        _group("尸体种类", [_row(name, looted.get(key) or 0, f"{key_name}，占 {to_int(looted.get(key)) / total * 100:.1f}%" if total else key_name, icon=icon) for key, name, icon, key_name, _ in kinds], "rows", 2),
        _group("下一个里程碑", [_row(name, f"{min(to_int(looted.get(key)), goal[key]):,}/{goal[key]:,}", pct=to_int(looted.get(key)) / goal[key] * 100, icon=icon, tone=_done(to_int(looted.get(key)), goal[key])) for key, name, icon, *_ in kinds if goal.get(key)], "bars", 2, value=f"{at_step}/{len(steps)}") if goal
        else _group("里程碑", [_row("全部里程碑", "已完成", tone="gold")], "chips", value=f"{at_step}/{len(steps)}"),
        _group("化石", [_row(f"{pretty_id(key)} Fossil", "已捐赠" if key in donated else "未捐赠", f"对应宠物 {pet}", icon=icon, tone="xp" if key in donated else "muted") for key, icon, pet in fossils], "rows", 2, value=f"{sum(k in donated for k, *_ in fossils)}/{len(fossils)}"),
    )  # fmt: skip
    return {"title": "冰川尸体", "groups": groups if data else [], "foot": ""}


# ---------- /eh ----------
def events_ctx(member: dict[str, Any]) -> dict[str, Any]:
    stats, winter = member.get("player_stats") or {}, at(member, "player_stats.winter") or {}
    candy, myth = stats.get("candy_collected") or {}, stats.get("mythos") or {}
    fests = {k: v for k, v in candy.items() if "festival" in k and isinstance(v, dict)}
    top = max(fests.values(), key=lambda v: to_int(v.get("total")), default={})
    bats = at(stats, "spooky.bats_spawned") or {}
    gifts, races = stats.get("gifts") or {}, stats.get("races") or {}
    end = stats.get("end_island") or {}
    fight, dragons = end.get("dragon_fight") or {}, _data("dragons")
    pick = lambda key, kind: at(fight, f"{key}.{kind}")  # noqa: E731
    burrow = lambda kind: at(myth, f"{kind}.total") or 0  # noqa: E731
    hub = races.get("dungeon_hub") or {}
    by_rarity = {r: sum(to_int(at(myth, f"{k}.{r}")) for k in ("burrows_dug_next", "burrows_dug_combat", "burrows_dug_treasure")) for r in ("COMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC")}
    groups = _some(
        _group("Spooky Festival", [
            _row("糖果总数", candy.get("total"), tone="gold", icon="GREEN_CANDY"), _row("Green Candy", candy.get("green_candy")), _row("Purple Candy", candy.get("purple_candy")), _row("Dark Candy", candy.get("dark_candy") or 0),
            _row("参加次数", len(fests)), _row("单次最多", top.get("total") or 0, f"绿 {count(top.get('green_candy') or 0)}，紫 {count(top.get('purple_candy') or 0)}"), _row("召唤蝙蝠", bats.get("total") or 0),
        ], icon="PURPLE_CANDY") if candy or bats else None,
        _group("Mythological Ritual", [
            _row("神话怪物击杀", myth.get("kills") or 0, tone="gold"), _row("挖掘线索洞穴", burrow("burrows_dug_next")), _row("挖掘战斗洞穴", burrow("burrows_dug_combat")), _row("挖掘宝藏洞穴", burrow("burrows_dug_treasure")),
            _row("完成洞穴链", burrow("burrows_chains_complete")), *(_row(f"{pretty_id(r)} Griffin", n, "挖掘洞穴") for r, n in by_rarity.items() if n),
        ], icon="GRIFFIN_FEATHER") if myth else None,
        _group("Season of Jerry", [
            _row("最多命中雪球", winter.get("most_snowballs_hit") or 0), _row("最高伤害", winter.get("most_damage_dealt") or 0), _row("最高岩浆伤害", winter.get("most_magma_damage_dealt") or 0), _row("最多命中炮弹", winter.get("most_cannonballs_hit") or 0),
            _row("送出礼物", gifts.get("total_given") or 0, tone="gold"), _row("收到礼物", gifts.get("total_received") or 0, tone="gold"), _row("Refined Jyrre", f"{to_int(at(member, 'winter_player_data.refined_jyrre_uses'))}/5", "已饮用"),
        ], icon="WHITE_GIFT") if winter or gifts else None,
        _group("其他活动", [
            _row("Mining Fiesta 矿石", at(member, "leveling.mining_fiesta_ores_mined") or 0), _row("Fishing Festival 鲨鱼", at(member, "leveling.fishing_festival_sharks_killed") or 0), _row("Crystal Nucleus", at(member, "leveling.completions.NUCLEUS_RUNS") or 0, "完成次数"),
        ], cols=3),
        _group("末影龙", [
            _row("召唤次数", pick("amount_summoned", "total") or 0), _row("放置召唤之眼", pick("summoning_eyes_contributed", "total") or 0), _row("收集召唤之眼", end.get("summoning_eyes_collected") or 0), _row("摧毁水晶", fight.get("ender_crystals_destroyed") or 0),
        ]) if fight else None,
        _group("每种龙的记录", [
            _row(f"{pretty_id(d)} Dragon", fmt_num(pick("most_damage", d)) if pick("most_damage", d) else "—", "，".join(x for x in (
                f"召唤 {count(pick('amount_summoned', d))} 次" if pick("amount_summoned", d) else "", f"最高第 {to_int(pick('highest_rank', d))} 名" if pick("highest_rank", d) else "", f"最快 {_seconds(pick('fastest_kill', d))}" if pick("fastest_kill", d) else "",
            ) if x)) for d in dragons if any(pick(k, d) for k in ("most_damage", "amount_summoned", "highest_rank"))
        ], "rows", 2, note="右边为最高伤害"),
        _group("竞速最佳成绩", [_row(name, _seconds(races[key])) for key, name in _data("races")["list"].items() if races.get(key)], cols=3),
        _group("地牢大厅竞速", [_row(name, _seconds(hub[key]), rule) for key in sorted(hub) if hub[key] for name, rule in [_hub_race(key)]], "rows", 2),
    )  # fmt: skip
    return {"title": "活动记录", "groups": groups, "foot": ""}


def _hub_race(key: str) -> tuple[str, str]:
    """giant_mushroom_no_pearls_with_return_best_time → (Giant Mushroom, 不用珍珠，往返)"""
    found = re.fullmatch(r"(giant_mushroom|crystal_core|precursor_ruins)_(\w+?)_(no|with)_return_best_time", key)
    if not found:
        return pretty_id(key.removesuffix("_best_time")), ""
    rule = {"anything": "不限方式", "no_pearls": "不用珍珠", "no_abilities": "不用技能", "nothing": "不用任何道具"}.get(found[2], pretty_id(found[2]))
    return pretty_id(found[1]), f"{rule}，{'往返' if found[3] == 'with' else '单程'}"


# ---------- /ahh ----------
def auctions_ctx(member: dict[str, Any]) -> dict[str, Any]:
    a = at(member, "player_stats.auctions") or {}
    earned, spent, fees = (float(a.get(k) or 0) for k in ("gold_earned", "gold_spent", "fees"))
    sold, bought, made = a.get("total_sold") or {}, a.get("total_bought") or {}, to_int(a.get("created"))
    order = ["COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "DIVINE", "SPECIAL", "VERY_SPECIAL", "ULTIMATE"]
    kinds = lambda table: [_row(pretty_id(r), table[r], f"占 {to_int(table[r]) / max(1, to_int(table.get('total'))) * 100:.1f}%", color=r.lower(), pct=to_int(table[r]) / max(1, to_int(table.get("total"))) * 100) for r in [*order, *(k for k in table if k not in order and k != "total")] if table.get(r)]  # noqa: E731
    groups = _some(
        _group("", [
            _row("累计收入", fmt_num(earned), count(earned), tone="xp"), _row("累计支出", fmt_num(spent), count(spent), tone="red"), _row("收支差额", ("+" if earned > spent + fees else "") + fmt_num(earned - spent - fees), "已扣除手续费", tone="gold"),
        ], cols=3, size=60),
        _group("出售", [
            _row("上架", a.get("created") or 0), _row("成交", a.get("completed") or 0, f"成交率 {to_int(a.get('completed')) / made * 100:.1f}%" if made else ""), _row("无人出价", a.get("no_bids") or 0), _row("手续费", fmt_num(fees) if fees else "0"),
        ]),
        _group("购买", [_row("出价", a.get("bids") or 0), _row("得标", a.get("won") or 0), _row("最高出价", fmt_num(a.get("highest_bid")) if a.get("highest_bid") else "—", count(a.get("highest_bid")) if a.get("highest_bid") else "", tone="gold")], cols=3),
        _group("售出的稀有度", kinds(sold), "bars", 1, half=True, value=count(sold.get("total") or 0)),
        _group("购入的稀有度", kinds(bought), "bars", 1, half=True, value=count(bought.get("total") or 0)),
    ) if a else []  # fmt: skip
    return {"title": "拍卖累计", "groups": groups, "foot": "统计自该存档创建以来的全部拍卖"}


# ---------- /forge ----------
def _forge_speed(member: dict[str, Any]) -> float:
    """Quick Forge 天赋缩短的时间（0 到 0.3），看正在使用的那一套天赋。"""
    nodes = trees.in_use(member, "mining")[2] if member.get("skill_tree") else {"quick_forge": at(member, "mining_core.nodes.forge_time")}
    level = to_int(nodes.get("quick_forge")) if nodes.get("toggle_quick_forge") is not False else 0
    table = load("trees")["hotm"]["quick_forge"]["stats"][0]["table"]
    return table[min(level, len(table)) - 1] / 100 if level else 0.0


def forge_jobs(member: dict[str, Any], cole: int | None = 0) -> list[dict[str, Any]]:
    """每一格正在锻造的物品：[{slot, name, icon, start, end, quick, cole}]，时间是毫秒；没有收录锻造时间的 end 是 None。

    cole 是 Molten Forge 生效的时间，0 是没有生效，None 是读不到市长。它只对生效后才放入的物品有效，和 Quick Forge 相乘。
    """
    times, cut, out = _data("forge")["times"], _forge_speed(member), []
    slots = at(member, "forge.forge_processes") or {}
    for slot, job in sorted((s, j) for part in slots.values() if isinstance(part, dict) for s, j in part.items() if isinstance(j, dict)):
        item, start = str(job.get("id") or ""), to_int(job.get("startTime"))
        icon = f"PET_{item}" if job.get("type") == "PETS" else item
        name = pretty_id(item) + (" 宠物" if job.get("type") == "PETS" else "")
        need = times.get(icon) or times.get(item)
        molten = bool(cole) and start >= cole
        rate = (1 - cut) * (1 - _data("forge")["molten_forge"] if molten else 1)
        end = None if need is None else int(start + need * 1000 * (rate if need > 60 else 1))
        out.append({"slot": slot, "name": name, "icon": icon, "start": start, "end": end, "quick": round(cut * 100, 1), "cole": None if cole is None else molten})
    return out


def forge_note(jobs: list[dict[str, Any]]) -> str:
    """完成时间算进了哪些加成，和游戏里不同时可以对照。"""
    if not jobs:
        return ""
    quick, used = jobs[0].get("quick"), [j.get("cole") for j in jobs]
    parts = [f"Quick Forge 缩短 {quick:g}%" if quick else "无 Quick Forge", *(["市长 Cole 缩短 25%" + ("" if all(used) else "（部分物品）")] if any(used) else [])]
    return f"完成时间已计入：{'、'.join(parts)}" + ("；市长资料读取失败，未计入 Cole 的加成" if None in used else "")


def _forge_empty(member: dict[str, Any]) -> str:
    """没有物品时的说明。锻造要山心 2 级，见 https://hypixelskyblock.minecraft.wiki/w/The_Forge 。空的时候是读不到资料。"""
    xp = at(member, "skill_tree.experience.mining")
    if xp is None:
        xp = at(member, "mining_core.experience")
    if xp is None and "forge" not in member:
        return ""
    if "forge" in member or lv.tier_level(xp, load("game")["hotm_xp"]) >= 2:
        return "目前没有正在锻造的物品。"
    return "尚未解锁锻造：需要山心 2 级。"


def forge_ctx(member: dict[str, Any], cole: int | None = 0) -> dict[str, Any]:
    jobs, rows, now = forge_jobs(member, cole), [], now_ms()
    for j in jobs:
        name, slot, icon, start, end = j["name"], j["slot"], j["icon"], j["start"], j["end"]
        if end is None:
            rows.append(_row(name, f"第 {slot} 格", f"{when(start)} 开始，已进行 {span(now - start)}", icon=icon, done=False))
            continue
        left = end - now
        rows.append(_row(name, "已完成" if left <= 0 else f"还需 {span(left)}", f"第 {slot} 格，{when(end)} 完成", icon=icon, pct=min(100.0, (now - start) / max(1, end - start) * 100), tone="gold" if left <= 0 else "xp"))
    groups = _some(_group("正在锻造", rows, "rows", 1, value=f"{len(rows)} 件"))
    return {"title": "锻造", "groups": groups, "empty": "" if groups else _forge_empty(member), "foot": "\n".join(x for x in (forge_note(jobs), "完成时通知自己：发送 /forgenotify（仅限已绑定的账号）" if jobs else "") if x)}


# ---------- /contest ----------
def crop_name(key: str) -> str:
    return pretty_id(load("sbxp_tables")["crop_ids"].get(key, key))


def _crop_keys() -> list[str]:
    """存档里 13 种作物的编号。"""
    alias = {v: k for k, v in load("sbxp_tables")["crop_ids"].items()}
    return [alias.get(c, c) for c in load("sbxp_tables")["crop_milestones"]]


def _contest_day(key: str) -> tuple[tuple[int, int, int], str, str]:
    """「385:5_13:NETHER_STALK」→（排序用的年月日，「385 年 5 月 13 日」，作物）。"""
    year, day, crop = key.split(":", 2)
    month, date = day.split("_")
    return (int(year), int(month), int(date)), f"第 {year} 年 {month} 月 {date} 日", crop


def contest_ctx(member: dict[str, Any]) -> dict[str, Any]:
    j, about = member.get("jacobs_contest") or {}, _data("contest")
    contests, best, brackets = j.get("contests") or {}, j.get("personal_bests") or {}, j.get("unique_brackets") or {}
    medals, perks = j.get("medals_inv") or {}, j.get("perks") or {}
    won: Counter[str] = Counter(str(c["claimed_medal"]) for c in contests.values() if c.get("claimed_medal"))
    times = Counter(k.split(":", 2)[2] for k in contests)
    places = [to_int(c["claimed_position"]) + 1 for c in contests.values() if c.get("claimed_position") is not None]
    alias = load("sbxp_tables")["crop_ids"]
    crops = []
    for key in _crop_keys():
        top = next((m for m in ("diamond", "platinum", "gold", "silver", "bronze") if key in (brackets.get(m) or [])), "")
        cap = about["best"].get(alias.get(key, key)) or about["best"].get(key)
        crops.append(_row(crop_name(key), count(best.get(key) or 0), "，".join(x for x in (f"参加 {times.get(key, 0):,} 场", f"最高{MEDALS[top]}牌" if top else "") if x), icon=key, pct=to_int(best.get(key)) / cap * 100 if cap else None, tone=_done(to_int(best.get(key)), cap or 1 << 60)))
    recent = sorted((k for k in contests if k.count(":") >= 2), key=lambda k: _contest_day(k)[0], reverse=True)[:8]
    rows = []
    for key in recent:
        c, (_, day, crop) = contests[key], _contest_day(key)
        place = f"第 {to_int(c['claimed_position']) + 1:,} 名，共 {count(c.get('claimed_participants'))} 人" if c.get("claimed_position") is not None else "尚未领取奖励"
        rows.append(_row(crop_name(crop), c.get("collected"), f"{day}\n{place}", icon=crop, tag=f"{MEDALS[c['claimed_medal']]}牌" if c.get("claimed_medal") in MEDALS else ""))
    groups = _some(
        _group("", [
            _row("参加场次", len(contests), tone="gold"), _row("最高名次", f"第 {min(places):,} 名" if places else "—"), _row("额外掉落", f"{to_int(perks.get('double_drops'))}/{about['double_drops']}", tone=_done(to_int(perks.get("double_drops")), about["double_drops"])),
            _row("农业等级上限", f"+{to_int(perks.get('farming_level_cap'))}/{about['farming_level_cap']}", tone=_done(to_int(perks.get("farming_level_cap")), about["farming_level_cap"])),
        ]),
        _group("获得的奖牌", [_row(f"{MEDALS[m]}牌", won.get(m, 0), f"{len(brackets.get(m) or [])}/{len(crops)} 种作物", color=m) for m in MEDALS], cols=5),
        _group("持有的奖牌", [_row(f"{MEDALS[m]}牌", medals.get(m) or 0, color=m) for m in ("bronze", "silver", "gold")], cols=3),
        _group("个人最佳", crops, "bars", 2, note="进度为个人最佳加成" if perks.get("personal_bests") else "尚未解锁个人最佳加成"),
        _group("最近的竞赛", rows, "rows", 2),
    ) if contests or best else []  # fmt: skip
    return {"title": "农业竞赛", "groups": groups, "foot": ""}


# ---------- /rift ----------
def rift_ctx(member: dict[str, Any]) -> dict[str, Any]:
    rift, stats, about = member.get("rift") or {}, at(member, "player_stats.rift") or {}, _data("rift")
    souls, cats = at(rift, "enigma.found_souls") or [], at(rift, "dead_cats.found_cats") or []
    eyes, charms = at(rift, "wither_cage.killed_eyes") or [], {t.get("type"): t for t in at(rift, "gallery.secured_trophies") or []}
    totals = [("Enigma Souls", len(souls), about["souls"]), ("Montezuma 灵魂碎片", len(cats), len(about["cats"])), ("Porhtal", len(eyes), len(about["eyes"])), ("Timecharm", len(charms), len(about["timecharms"]))]
    fun = {
        "west_cake_part_eaten": "吃掉的蛋糕", "dreadfarm_wilted_harvested": "Wilted Berberis", "dreadfarm_caducous_harvested": "Caducous Stem", "dreadfarm_agaricus_harvested": "Agaricus Cap", "woods_larva_killed": "Larva", "woods_odonata_bottled": "Odonata",
        "lagoon_leech_supreme_killed": "Leech Supreme", "west_hot_dogs_given": "送出的热狗",
    }  # fmt: skip
    groups = _some(
        _group("", [
            _row("Motes", count(at(member, "currencies.motes_purse")), tone="gold"), _row("累计获得 Motes", fmt_num(stats.get("lifetime_motes_earned")) if stats.get("lifetime_motes_earned") else "—"),
            _row("进入次数", stats.get("visits")), _row("拾取 Motes Orb", stats.get("motes_orb_pickup")),
        ]),
        _group("收集进度", [_row(name, f"{have}/{total}", pct=have / total * 100, tone=_done(have, total)) for name, have, total in totals], "bars", 2),
        _group("Timecharm", [_row(name, "已获得" if key in charms else "未获得", when(at(charms.get(key), "timestamp"), ""), icon=f"RIFT_TROPHY_{key.upper()}", tone="xp" if key in charms else "muted") for key, name in about["timecharms"]], "rows", 2),
        _group("已击败的 Eye", [_row(pretty_id(k), "已完成" if k in eyes else "未完成", tone="xp" if k in eyes else "muted") for k in about["eyes"]], "chips"),
        _group("其他统计", [_row(name, stats[key]) for key, name in fun.items() if stats.get(key)]),
    ) if stats.get("visits") or souls or charms else []  # fmt: skip
    return {"title": "Rift", "groups": groups, "foot": ""}


# ---------- /safari ----------
def safari_ctx(member: dict[str, Any]) -> dict[str, Any]:
    data, about, stats = member.get("safari") or {}, _data("safari"), member.get("player_stats") or {}
    found, shiny = set(data.get("discovered_critters") or []), set(data.get("discovered_sparkling_critters") or [])
    caught, steps = data.get("biome_captures") or {}, about["milestones"]
    tickets = data.get("tickets") or {}
    lands = []
    for key, name in about["biomes"].items():
        n = to_int(caught.get(key))
        tier = sum(n >= s for s in steps)
        goal = steps[tier] if tier < len(steps) else None
        lands.append(_row(name, n, f"里程碑 {tier}/{len(steps)}" + (f"，下一级 {goal}" if goal else ""), pct=n / goal * 100 if goal else 100, tone=None if goal else "gold"))
    kinds = [
        _group(f"{name} Critter", [_row(n, "闪光" if i in shiny else "已发现" if i in found else "未发现", icon=f"SHARD_{i}", tone="gold" if i in shiny else "xp" if i in found else "muted") for i, n, b in about["critters"] if b == key], "rows", 2, value=f"{sum(i in found for i, _, b in about['critters'] if b == key)}/{sum(b == key for *_, b in about['critters'])}")
        for key, name in about["biomes"].items()
    ]  # fmt: skip
    groups = _some(
        _group("", [
            _row("捕获总数", sum(to_int(v) for v in caught.values()), tone="gold"), _row("已发现种类", f"{len(found)}/{len(about['critters'])}"), _row("闪光种类", f"{len(shiny)}/{len(about['critters'])}"), _row("捕获闪光", data.get("total_captured_sparkling_critters") or 0),
        ]),
        _group("区域", lands, "bars", 2),
        _group("持有门票", [_row(pretty_id(k), v) for k, v in tickets.items()]),
        *kinds,
        _group("碎片", [_row("融合次数", at(member, "shards.fused") or stats.get("shard_fusions") or 0), *(_row(pretty_id(k.removeprefix("shard_").removesuffix("_hunts")), v, "狩猎次数") for k, v in stats.items() if k.startswith("shard_") and k.endswith("_hunts") and to_int(v))]),
    ) if caught or found else []  # fmt: skip
    return {"title": "Critter Safari", "groups": groups, "foot": ""}


# ---------- /garden ----------
def garden_ctx(member: dict[str, Any], garden: dict[str, Any]) -> dict[str, Any]:
    about, table = _data("garden"), load("sbxp_tables")
    curve = next(f["curve"] for f in _milestones("garden_level"))
    xp = float(garden.get("garden_experience") or 0)
    level = lv.tier_level(xp, curve)
    start, need = sum(curve[:level]), curve[level] if level < len(curve) else 0
    crops, got, ups = [], garden.get("resources_collected") or {}, garden.get("crop_upgrade_levels") or {}
    for key in _crop_keys():
        name = table["crop_ids"].get(key, key)
        n, steps = to_int(got.get(key, got.get(name))), table["crop_milestones"][name]
        tier = lv.tier_level(n, steps)
        done, more = sum(steps[:tier]), steps[tier] if tier < len(steps) else 0
        crops.append({"name": crop_name(key), "icon": key, "count": n, "milestone": tier, "milestone_max": len(steps), "left": round(done + more - n) if more else 0, "pct": round((n - done) / more * 100, 1) if more else 100.0, "upgrade": to_int(ups.get(key, ups.get(name))), "upgrade_max": len(about["crop_upgrade"])})
    crops.sort(key=lambda c: -c["count"])
    visits, box, mine = garden.get("commission_data") or {}, garden.get("composter_data") or {}, member.get("garden_player_data") or {}
    comp, extra = box.get("upgrades") or {}, garden.get("garden_upgrades") or {}
    copper_left = sum(sum(about["crop_upgrade"][c["upgrade"]:]) for c in crops)
    chips = chips_of(at(member, "player_data.garden_chips") or {})
    return {
        "available": bool(garden), "level": level, "level_max": len(curve), "xp": xp, "xp_left": round(start + need - xp) if need else 0, "pct": round((xp - start) / need * 100, 1) if need else 100.0,
        "plots": len(garden.get("unlocked_plots_ids") or []), "plots_max": about["plots"], "barn_skins": len(garden.get("unlocked_barn_skins") or []), "commissions": len(garden.get("active_commissions") or []), "copper": mine.get("copper"),
        "crops": crops, "crop_total": sum(c["count"] for c in crops), "milestones": sum(c["milestone"] for c in crops), "milestones_max": sum(c["milestone_max"] for c in crops), "copper_left": copper_left,
        "visits": sum(to_int(v) for v in (visits.get("visits") or {}).values()), "completed": to_int(visits.get("total_completed")), "visitors": to_int(visits.get("unique_npcs_served")), "visitors_max": about["visitors"],
        "analyzed": len(mine.get("analyzed_greenhouse_crops") or []), "discovered": len(mine.get("discovered_greenhouse_crops") or []), "mutations": about["greenhouse_crops"], "larva": to_int(mine.get("larva_consumed")),
        "upgrades": [{"name": name, "level": to_int(extra.get(k)), "max": most} for k, (name, most) in about["upgrades"].items()],
        "composter": [{"name": name, "level": to_int(comp.get(k)), "max": about["composter_max"]} for k, name in about["composter"].items()],
        "compost": to_int(box.get("compost_items")), "organic": to_int(box.get("organic_matter")), "fuel": to_int(box.get("fuel_units")), "chips": chips,
    }  # fmt: skip


def chips_of(have: dict[str, Any]) -> dict[str, Any]:
    """花园芯片：等级、升下一级和满级各需要多少 Sowdust。没有获得的芯片从 1 级开始算。"""
    about = _data("chips")
    price, items = about["cost"], []
    for key, name, what in about["list"]:
        level = min(len(price) + 1, to_int(have.get(key)))
        spent, rest = sum(price[: max(0, level - 1)]), price[max(0, level - 1):]
        rarity = next(r for r, cap in about["caps"] if level <= cap)
        items.append({"name": name, "what": what, "icon": f"{key.upper()}_GARDEN_CHIP", "level": level, "max": len(price) + 1, "rarity": rarity, "next": rest[0] if level and rest else 0, "left": sum(rest), "spent": spent})
    return {"items": items, "spent": sum(i["spent"] for i in items), "left": sum(i["left"] for i in items), "maxed": sum(not i["left"] for i in items)}


# ---------- 补充到其他卡片 ----------
def crystals(member: dict[str, Any]) -> list[dict[str, Any]]:
    """水晶洞穴的水晶，给 /hotm 用。"""
    have, about = at(member, "mining_core.crystals") or {}, _data("crystals")
    out = []
    for key in [*about["nucleus"], *about["others"]]:
        c = have.get(f"{key}_crystal") or {}
        state = {"FOUND": "持有", "PLACED": "已放置"}.get(str(c.get("state")), "未持有")
        out.append({"name": f"{pretty_id(key)} Crystal", "icon": f"{key.upper()}_CRYSTAL", "state": state, "found": to_int(c.get("total_found")), "placed": to_int(c.get("total_placed")), "nucleus": key in about["nucleus"]})
    return out if have else []


def tree_gifts(member: dict[str, Any]) -> list[dict[str, Any]]:
    """树的礼物和 Starlyn 比赛最佳，给 /hotf 用。"""
    gifts, best, about = at(member, "foraging.tree_gifts") or {}, at(member, "foraging.starlyn.personal_bests") or {}, _data("trees")
    steps, out = about["milestones"], []
    for key, name, log in about["list"]:
        n = to_int(gifts.get(key))
        tier = sum(n >= s for s in steps)
        out.append({"name": f"{name} Tree", "icon": log, "count": n, "tier": tier, "tiers": len(steps), "next": steps[tier] if tier < len(steps) else 0, "best": to_int(best.get(log))})
    return out if gifts or best else []


def community(profile: dict[str, Any]) -> dict[str, Any]:
    """社区商店的存档升级，给 /coop 用。"""
    data, about = profile.get("community_upgrades") or {}, dict(_data("community")["list"])
    top: dict[str, int] = {}
    for u in data.get("upgrade_states") or []:
        top[str(u.get("upgrade"))] = max(top.get(str(u.get("upgrade")), 0), to_int(u.get("tier")))
    now = data.get("currently_upgrading") or {}
    kind = str(now.get("upgrade") or "")
    return {"items": [{"name": about.get(k, pretty_id(k)), "level": top[k]} for k in [*about, *(k for k in top if k not in about)] if k in top], "now": f"{about.get(kind, pretty_id(kind))} {to_int(now.get('new_tier'))} 级，{when(now.get('start_ms'))} 开始" if kind else ""}
