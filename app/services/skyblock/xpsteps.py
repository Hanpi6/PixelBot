"""/expguide：把还没拿到的 SkyBlock 经验拆成一条一条具体的来源。

分成两种：
    能用金币换的（捐哪件物品、合成哪一级 Minion、买哪个护符……）：算出价格，按「每 1 经验花多少金币」由便宜到贵排，
    并标出买到哪里可以升到第几级。
    要自己玩的（技能、Slayer、首次通关……）：每一条写下一步是什么、给多少经验。

经验多少一律看 sbxp.json 的规则（sbxp_rules.py），费用在 xp_costs.json，任务编号和名称在 xp_tasks.json。
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from app.core.numbers import to_int
from app.gamedata import load
from app.services.skyblock import accessories as acc
from app.services.skyblock import leveling as lv
from app.services.skyblock import sbxp
from app.services.skyblock import sbxp_rules as rules

Price = Callable[[str], "float | None"]
Step = dict[str, Any]
_TIERS = ("COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC")
_ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
PAGE_SIZE, MAX_PAGES = 24, 99


def nice(raw: str) -> str:
    return raw.replace("_", " ").title()


def _step(task: str, name: str, xp: float, cost: float | None = None, icon: str = "", rarity: str = "", how: str = "") -> Step:
    return {"task": task, "name": name, "xp": round(xp), "cost": cost, "icon": icon, "rarity": rarity.lower(), "how": how}


def _costs() -> dict[str, Any]:
    return load("xp_costs")


def _sum(price: Price, need: dict[str, int]) -> float | None:
    parts = [(price(k), n) for k, n in need.items()]
    return None if any(p is None for p, _ in parts) else sum(p * n for p, n in parts)  # type: ignore[operator]


def _value(src: dict[str, Any], path: str) -> Any:
    return next((v for _, v, _ in rules.find(src, path)), None)


# ============ 能用金币换的 ============
# 每个函数给出几条「线」，一条线里后一步要等前一步做完；整理时每次挑所有线里最划算的下一步

Chain = Iterator[Step]


def _ladder(have: float, options: list[tuple[float, Step]]) -> Chain:
    """同一样东西的几个等级，只算最高的一个。options：[(拿到后的数值, 步骤)]，经验是和现在相差多少。"""
    while options := [(v, s) for v, s in options if v > have]:
        value, step = min(options, key=lambda o: (o[1]["cost"] / (o[0] - have), o[0]))
        yield {**step, "xp": round((value - have) * step["xp"])}
        have = value


def _museum(src: dict[str, Any], price: Price, names: dict[str, Any]) -> Iterator[Chain]:
    """捐了高级的，低级的也算捐过，所以一串升级里先挑最划算的。"""
    if src.get("museum") is None:
        return
    worth, lower, sets = rules.table("museum"), rules.table("museum_children"), _costs()["museum_sets"]

    def below(item: str) -> list[str]:
        out: list[str] = []
        while item and item not in out:
            out.append(item)
            item = lower.get(item, "")
        return out

    done = {x for i in src["museum"] for x in below(str(i))}
    groups: dict[str, list[str]] = {}
    for item in worth:
        if item not in done:
            groups.setdefault(below(item)[-1], []).append(item)

    def chain(items: list[str]) -> Chain:
        got = set(done)
        offers = [(i, _sum(price, dict.fromkeys(sets.get(i, [i]), 1))) for i in items]
        offers = [(i, c) for i, c in offers if c is not None]
        while offers:
            gains = [(sum(worth.get(x, 0) for x in below(i) if x not in got), i, c) for i, c in offers]
            gains = [g for g in gains if g[0] > 0]
            if not gains:
                return
            xp, item, cost = min(gains, key=lambda g: g[2] / g[0])
            pieces = sets.get(item)
            icon = next((p for p in pieces if p.endswith("HELMET")), pieces[0]) if pieces else item
            meta = names.get(icon) or {}
            name = f"{nice(item)} 套装" if pieces else meta.get("name") or nice(item)
            yield _step("museum", name, xp, cost, icon, str(meta.get("tier") or ""))
            got |= set(below(item))
            offers = [o for o in offers if o[0] not in got]

    for items in groups.values():
        yield chain(items)


def _minions(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    done = {str(n) for m in src["team"] for n in (m.get("player_data") or {}).get("crafted_generators") or ()}
    if not done:
        return
    each = next(r["steps"] for t in sbxp.tasks() if t["key"] == "minions" for r in rules.rules_of(t))

    book = _costs()["minions"]

    def worth(item: str) -> float | None:
        """有的 Minion 要用另一种 Minion 合成（Revenant 要用 Zombie），算从头合成到那一级的材料。"""
        gen, minion, n = item.partition("_GENERATOR_")
        if not minion or gen not in book:
            return price(item)
        parts = [_sum(worth, need) if need else None for need in book[gen]["tiers"][: to_int(n)]]
        return None if None in parts else sum(parts)  # type: ignore[arg-type]

    def chain(gen: str, name: str, tiers: list[dict[str, int] | None]) -> Chain:
        for n, need in enumerate(tiers, 1):
            if f"{gen}_{n}" in done:
                continue
            cost = _sum(worth, need) if need else None
            if cost is None:
                return  # 这一级没有价格，后面的也要先有它
            yield _step("minions", f"{name} {_ROMAN[n]}", each[n - 1], cost, f"{gen}_GENERATOR_{n}")

    for gen, m in book.items():
        yield chain(gen, m["name"], m["tiers"])


def _accessories(price: Price, names: dict[str, Any], bag: list[dict[str, Any]] | None) -> Iterator[Chain]:
    """同一系列只算最好的一个（Talisman → Ring → Artifact）。"""
    if bag is None:
        return
    data = load("accessories")
    book, ignored = data["items"], set(data["ignored"])

    def family(i: str) -> str:
        return book[i]["family"] if i in book else i

    have: dict[str, int] = {}
    for it in bag:
        i = str(it.get("item_id"))
        have[family(i)] = max(have.get(family(i), 0), acc.power(i, acc.tier_of(it)))
    options: dict[str, list[tuple[float, Step]]] = {}
    for i, meta in names.items():
        if meta.get("category") != "ACCESSORY" or i in ignored:
            continue
        cost, tier = price(i), str(meta.get("tier") or "COMMON")  # 官方资料没有写稀有度的是 COMMON
        if cost is not None and tier in acc.POWER:
            options.setdefault(family(i), []).append((acc.power(i, tier), _step("accessories", meta["name"], 1, cost, i, tier)))
    for r, offers in options.items():
        yield _ladder(have.get(r, 0), offers)


def _pets(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    if not isinstance((src["member"].get("pets_data") or {}).get("pets"), list):
        return
    data, best = load("pets"), {}
    for p in src["member"]["pets_data"]["pets"]:
        tier = str(p.get("tier") or "").upper()
        if tier in _TIERS:
            best[p.get("type")] = max(best.get(p.get("type"), 0), _TIERS.index(tier) + 1)
    evolved = {low for low, high in data["becomes"].items() if high in best}
    evolved |= {low for low, high in data["becomes"].items() if high in evolved}
    for kind, tiers in data["tiers"].items():
        if kind in evolved:
            continue
        offers = [(t, price(f"LVL_1_{t}_{kind}")) for t in tiers if t in _TIERS]
        yield _ladder(best.get(kind, 0), [(_TIERS.index(t) + 1, _step("pets", nice(kind), 3, c, f"PET_{kind}", t)) for t, c in offers if c is not None])


def _essence(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    """精粹商店。做过的编号会出现在 completed_tasks 里。"""
    done = sbxp.done_tasks(src["member"])
    if done is None:
        return
    tasks = sbxp.tasks()

    def chain(shop: str, perk: str, name: str, costs: list[int]) -> Chain:
        for n, amount in enumerate(costs, 1):
            task_id = f"{shop.removeprefix('ESSENCE_')}_ESSENCE_{perk.upper()}_{n}"
            hit, each = rules.task_xp(task_id, tasks), price(shop)
            if task_id in done:
                continue
            if not hit or each is None:
                return
            yield _step(hit[0], f"{name} {n} 级", hit[1], each * amount, shop, how=f"{amount:,} 个{nice(shop.removeprefix('ESSENCE_'))} 精粹")

    for shop, perks in _costs()["essence"].items():
        for perk, (name, costs) in perks.items():
            yield chain(shop, perk, name, costs)


def _attributes(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    raw = _value(src, "attributes.stacks")
    if not isinstance(raw, dict):
        return
    stacks = {k.lower(): to_int(v) for k, v in raw.items()}
    shards, names, rarity = _costs()["attribute_shards"], load("shards"), {k: r for r, keys in rules.table("attributes").items() for k in keys}

    def chain(key: str, tier: str, have: int, cost: float) -> Chain:
        total, shard = 0, shards[key]
        for n, need in enumerate(load("game")["attribute_levels"][tier], 1):
            total += need
            if (short := total - have) > 0:
                have = total
                yield _step("attributes", f"{nice(key)} {n} 级", 1, cost * short, shard, tier, f"{short} 个 {names.get(shard, [shard])[0]} 碎片")

    for key, tier in rarity.items():
        cost = price(shards[key]) if key in shards else None
        if cost is not None:
            yield chain(key, tier, stacks.get(f"{key}_new", stacks.get(key, 0)), cost)


def _garden(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    if src.get("garden") is None:
        return
    ups = _value(src, "garden:composter_data.upgrades") or {}
    names = {"speed": "堆肥机速度", "multi_drop": "堆肥机多重掉落", "fuel_cap": "堆肥机燃料上限", "organic_matter_cap": "堆肥机有机物上限", "cost_reduction": "堆肥机节省材料"}
    each = next(r["steps"] for t in sbxp.tasks() if t["key"] == "composter" for r in rules.rules_of(t))

    def composter(key: str, tiers: list[Any]) -> Chain:
        for n, (need, copper) in enumerate(tiers, 1):
            if n <= to_int(ups.get(key)):
                continue
            cost = _sum(price, need)
            if cost is None:
                return
            yield _step("composter", f"{names.get(key, nice(key))} {n} 级", rules.per_level(n, each) - rules.per_level(n - 1, each), cost, next(iter(need)), how=f"另需 {copper:,} 铜币")

    def plots() -> Chain:
        for n, (item, amount) in enumerate(_costs()["plots"], 1):
            cost = price(item)
            if n > len(_value(src, "garden:unlocked_plots_ids") or ()) and cost is not None:
                yield _step("plots", f"花园第 {n} 块地", 5, cost * amount, item, how=f"{amount} 个 {nice(item)}")

    for key, tiers in _costs()["composter"].items():
        yield composter(key, tiers)
    yield plots()


def _shops(src: dict[str, Any], price: Price) -> Iterator[Chain]:
    """价格表写在 xp_costs.json 的 manual 里的项目。"""
    book, done, member = _costs()["manual"], sbxp.done_tasks(src["member"]), src["member"]

    def anita(key: str, name: str) -> Chain:
        have = to_int(_value(src, f"jacobs_contest.perks.{key}"))
        for n, (medals, tickets) in enumerate(book["anita"][key], 1):
            cost = (price("JACOBS_TICKET") or 0) * tickets
            if n > have and (cost or not tickets):
                yield _step("anita", f"{name} {n} 级", 10, cost, "JACOBS_TICKET", how=f"{tickets} 张 Jacob's Ticket，另需 {medals} 枚金牌")

    def by_task(items: Iterable[tuple[str, str, float | None, str, str]]) -> Iterator[Step]:
        for task_id, name, cost, icon, how in items:
            hit = rules.task_xp(task_id, sbxp.tasks())
            if done is not None and task_id not in done and cost is not None and hit:
                yield _step(hit[0], name, hit[1], cost, icon, how=how)

    def uses(path: str, item: str, top: int) -> Chain:
        rule = next(r for t in sbxp.tasks() if t["key"] == "consumables" for r in rules.rules_of(t) if r["path"] == path)
        cost = price(item)
        for n in range(to_int(_value(src, path)) + 1, top + 1):
            if cost is not None:
                yield _step("consumables", f"{nice(item).replace(' Of ', ' of ')}（{n}/{top}）", rule["xp"], cost, item)

    if isinstance(member.get("jacobs_contest"), dict):
        yield anita("double_drops", "Extra Farming Fortune")
        yield anita("farming_level_cap", "农业等级上限")
    if isinstance(bag_data := member.get("accessory_bag_storage"), dict):
        known = {str(p).lower() for p in bag_data.get("unlocked_powers") or ()}
        for power, stone in book["power_stones"].items():
            cost = price(stone)
            if power not in known and cost is not None:
                yield iter([_step("powers", f"护符力量 {nice(power)}", 15, cost * 9, stone, how=f"9 个 {nice(stone)}")])
    gold, emerald = price("ENCHANTED_GOLD_BLOCK"), price("ENCHANTED_EMERALD_BLOCK")
    if gold:
        yield by_task((f"BANK_UPGRADE_{k}", f"合作银行升级 {nice(k)}", coins + gold * n, "GOLD_INGOT", f"{n} 个 Enchanted Gold Block 和金币") for k, (coins, n) in book["bank"].items())
    if emerald:
        yield by_task((f"PERSONAL_BANK_{k}", f"个人银行升级 {n}", emerald * amount, "ENCHANTED_EMERALD_BLOCK", f"{amount} 个 Enchanted Emerald Block") for n, (k, amount) in enumerate(book["personal_bank"].items(), 2))
    for place, scroll in book["scrolls"].items():
        yield by_task([(f"FAST_TRAVEL_{place}", f"传送卷轴 {nice(place)}", price(f"{scroll}_TRAVEL_SCROLL"), f"{scroll}_TRAVEL_SCROLL", "")])
    if isinstance(member.get("leveling"), dict):
        for path, (item, top) in book["consumables"].items():
            yield uses(path, item, top)


def buyable(src: dict[str, Any], price: Price, names: dict[str, Any], bag: list[dict[str, Any]] | None) -> list[Step]:
    """全部能用金币换的步骤，由便宜到贵。names 是物品资料库；bag 是护符袋里的物品，读不到时是 None。"""
    chains = [
        *_museum(src, price, names), *_minions(src, price), *_accessories(price, names, bag), *_pets(src, price), *_essence(src, price), *_attributes(src, price), *_garden(src, price), *_shops(src, price),
    ]  # fmt: skip
    heap: list[tuple[float, int, Step]] = []

    def push(i: int) -> None:
        step = next(chains[i], None)
        if step is not None:
            heapq.heappush(heap, (step["cost"] / max(1, step["xp"]), i, step))

    for i in range(len(chains)):
        push(i)
    out = []
    while heap:
        _, i, step = heapq.heappop(heap)
        out.append(step)
        push(i)
    return out


# ============ 要自己玩的 ============


def _next_level(task: dict[str, Any], rule: dict[str, Any], src: dict[str, Any], labels: dict[str, str]) -> Iterator[Step]:
    """技能、Slayer、职业、作物里程碑这类：每一种的下一级。labels 写明有哪几种，没开始的也会列出。"""
    alias, steps = rules.table(rule.get("alias", {})), rules.table(rule["steps"])
    now = {alias.get(k, k): rules.curve_level(rule["curve"], k, v, src, alias) for k, v, _ in rules.values(src, rule["path"]) if k not in rule.get("skip", ())}
    top = steps[-1][0] if isinstance(steps[0], list) else len(steps)
    for key, name in (labels or {"": task["name"]}).items():
        level = (now.get(key) or 0) if key else next(iter(now.values()), 0) or 0
        cap = lv.SKILL_CAPS.get(key, top) if rule["curve"] == "skill" else top
        if level < min(top, cap):
            rest = rules.per_level(min(top, cap), steps) - rules.per_level(level, steps)
            yield _step(task["key"], f"{name} {level + 1} 级", rules.per_level(level + 1, steps) - rules.per_level(level, steps), how=f"目前 {level} 级，到 {min(top, cap)} 级共 {rest:,} XP")


def _next_part(task: dict[str, Any], rule: dict[str, Any], src: dict[str, Any], name: str) -> Iterator[Step]:
    """里程碑和升级：这一条规则的下一步。"""
    have = to_int(next((v for _, v, _ in rules.values(src, rule["path"])), 0))
    if rule["calc"] == "steps":
        steps = rules.table(rule["steps"])
        top = steps[-1][0] if isinstance(steps[0], list) else len(steps)
        if have < top:
            yield _step(task["key"], f"{name} {have + 1} 级", rules.per_level(have + 1, steps) - rules.per_level(have, steps), how=f"目前 {have} 级，最高 {top} 级")
    elif rule["calc"] == "milestones":
        need = rules.table(rule["need"])
        xp = rule["xp"] if isinstance(rule["xp"], list) else [rule["xp"]] * len(need)
        ahead = [(n, x) for n, x in zip(need, xp) if n > have]
        if ahead:
            yield _step(task["key"], f"{name}：{ahead[0][0]:,} 次", ahead[0][1], how=f"目前 {have:,} 次，全部完成共 {sum(x for _, x in ahead)} XP")


def _no_price(src: dict[str, Any], price: Price, names: dict[str, Any], bought: set[str]) -> Iterator[Step]:
    """没有市价的博物馆物品和 Minion。"""
    worth, lower, sets = rules.table("museum"), rules.table("museum_children"), _costs()["museum_sets"]
    seen: set[str] = set()
    for item in src.get("museum") or ():
        while item and item not in seen:
            seen.add(item)
            item = lower.get(item, "")
    above = {low: high for high, low in lower.items()}
    for item, xp in worth.items() if src.get("museum") is not None else ():
        high = item
        while high and _sum(price, dict.fromkeys(sets.get(high, [high]), 1)) is None:
            high = above.get(high, "")
        if item not in seen and not high:  # 高一级的有卖，捐那个就算
            icon = sets[item][0] if item in sets else item
            name = f"{nice(item)} 套装" if item in sets else (names.get(item) or {}).get("name") or nice(item)
            yield _step("museum", f"捐赠 {name}", xp, icon=icon, how="无市场价格，需自行取得")
    done = {str(n) for m in src["team"] for n in (m.get("player_data") or {}).get("crafted_generators") or ()}
    each = next(r["steps"] for t in sbxp.tasks() if t["key"] == "minions" for r in rules.rules_of(t))
    for gen, m in _costs()["minions"].items() if done else ():
        for n, need in enumerate(m["tiers"], 1):
            if f"{gen}_{n}" not in done and f"{m['name']} {_ROMAN[n]}" not in bought:
                yield _step("minions", f"{m['name']} {_ROMAN[n]}", each[n - 1], icon=f"{gen}_GENERATOR_{n}", how="需向 NPC 兑换，或暂无合成价格")


def _crops() -> dict[str, str]:
    alias = rules.table("crop_ids")
    back = {v: k for k, v in alias.items()}
    return {k: nice({"INK_SACK:3": "COCOA_BEANS", "NETHER_STALK": "NETHER_WART", "MUSHROOM_COLLECTION": "MUSHROOM", "DOUBLE_PLANT": "SUNFLOWER"}.get(back.get(k, k), k).removesuffix("_ITEM")) for k in rules.table("crop_milestones")}


def _labels(key: str) -> dict[str, str]:
    if key == "skills":
        return {f"SKILL_{k}": v for k, v in lv.SKILL_NAMES.items() if k not in lv.NOT_IN_AVERAGE}
    if key == "slayer_levels":
        return {k: f"{v['en']} Slayer" for k, v in lv.SLAYERS.items()}
    if key == "classes":
        return {k: v["name"] for k, v in load("dungeons")["classes"].items()}
    return {k: f"{v} 里程碑" for k, v in _crops().items()} if key == "crop_milestones" else {}


def _collections(src: dict[str, Any], table: dict[str, Any] | None, each: int) -> Iterator[Step]:
    """每种收集物的下一级。table 是官方资料 {编号: [名称, [每一级需要的数量]]}。"""
    levels: dict[str, int] = {}
    for m in src["team"]:
        for tier in (m.get("player_data") or {}).get("unlocked_coll_tiers") or ():
            name, _, n = str(tier).rpartition("_")
            levels[name] = max(levels.get(name, 0), to_int(n))
    if not table or not levels:
        return
    for key, (name, need) in table.items():
        level = levels.get(key, 0)
        if level < len(need):
            have = sum(to_int((m.get("collection") or {}).get(key)) for m in src["team"])
            yield _step("collections", f"{name} 收集 {level + 1} 级", each, icon=key, how=f"{have:,}/{need[level]:,}，到满级共 {(len(need) - level) * each} XP")


def playable(src: dict[str, Any], data: dict[str, Any], bought: list[Step], collections: dict[str, Any] | None, price: Price, names: dict[str, Any]) -> list[Step]:
    """要自己玩才能拿到的，每一条是下一步。data 见 sbxp.progress；已经列在购买清单里的不重复。"""
    book, done = load("xp_tasks"), sbxp.done_tasks(src["member"])
    raw, in_shop = {t["key"]: t for t in sbxp.tasks()}, {}
    for s in bought:
        in_shop[s["task"]] = in_shop.get(s["task"], 0) + s["xp"]
    unsold: dict[str, list[Step]] = {}
    for s in _no_price(src, price, names, {b["name"] for b in bought if b["task"] == "minions"}):
        unsold.setdefault(s["task"], []).append(s)
    out: list[Step] = []
    for c in data["categories"]:
        for t in c["tasks"]:
            left = None if t["earned"] is None else t["max"] - t["earned"]
            if left is None or left <= 0:
                continue
            task, rows = raw[t["key"]], []
            if t["key"] in book and done is not None:
                for task_id, name in book[t["key"]].items():
                    hit = rules.task_xp(task_id, sbxp.tasks())
                    if task_id not in done and hit:
                        rows.append(_step(t["key"], name, hit[1], how=t["how"]))
            elif t["key"] in unsold:
                rows += unsold[t["key"]]
            elif t["key"] == "abiphone" and done is not None:
                rows += [_step("abiphone", f"添加联系人 {name}", 10, how=need) for i, (name, need) in book["contacts"].items() if i not in done]
            elif t["key"] == "crop_upgrades":
                now = _value(src, "garden:crop_upgrade_levels") or {}
                for crop, name in _crops().items():
                    level = to_int(now.get(crop, now.get({v: k for k, v in rules.table("crop_ids").items()}.get(crop))))
                    if level < len(copper := _costs()["crop_copper"]):
                        rows.append(_step("crop_upgrades", f"{name} 升级 {level + 1} 级", 1, icon=crop, how=f"{copper[level]:,} 铜币，最高 {len(copper)} 级"))
            elif t["key"] in book["parts"]:
                for r, name in zip(rules.rules_of(task), book["parts"][t["key"]]):
                    rows += _next_part(t, r, src, name)
            elif t["key"] == "collections":
                rows += _collections(src, collections, 4)
            elif t["key"] == "slayer_kills":
                for boss, info in lv.SLAYERS.items():
                    for r in rules.rules_of(task):
                        n = to_int(r["path"].rsplit("_", 1)[-1])
                        if n < info["tiers"] and not to_int(_value(src, r["path"].replace("*", boss))):
                            rows.append(_step(t["key"], f"首次击败 {info['en']} {_ROMAN[n + 1]}", r["xp"], icon=info["icon"], how="每个难度第一次击败"))
            else:
                for r in rules.rules_of(task):
                    if r["calc"] == "level":
                        rows += _next_level(t, r, src, _labels(t["key"]))
            rest = left - in_shop.get(t["key"], 0)
            if not rows and rest > 0:  # 没有更细的资料，写整项还差多少
                rows.append(_step(t["key"], t["name"], rest, how=f"{t['how']}。已获得 {t['earned']:,}/{t['max']:,}"))
            out += [{**s, "icon": s["icon"] or c["icon"], "category": c["key"]} for s in rows]
    return out


# ============ 整理成一页 ============


def guide(member: dict[str, Any], page: int, price: Price, names: dict[str, Any], *, bag: list[dict[str, Any]] | None = None, collections: dict[str, Any] | None = None, only: str | None = None, **extra: Any) -> dict[str, Any]:
    """/expguide 的一页。only：play 只看要自己玩的；写类别时两种都看，购买的在前面；不写时只看能用金币换的。"""
    src = {"member": member, "team": extra.get("team") or [member], "garden": extra.get("garden"), "museum": extra.get("museum")}
    data, each = sbxp.progress(member, **extra), load("game")["sb_level_xp"]
    where = {t["key"]: (c["key"], t["name"]) for c in data["categories"] for t in c["tasks"]}
    bought = [{**s, "category": where[s["task"]][0]} for s in buyable(src, price, names, bag) if s["task"] in where]
    play = playable(src, data, bought, collections, price, names) if only else []
    if only and only != "play":
        bought, play = ([s for s in rows if s["category"] == only] for rows in (bought, play))
    elif only == "play":
        bought = []
    xp, spent, rows = data["total"], 0.0, []
    for s in bought:
        rows.append({**s, "group": f"升到 {xp // each + 1} 级", "task_name": where[s["task"]][1]})
        spent, xp = spent + s["cost"], xp + s["xp"]
        rows[-1]["spent"] = spent
    titles = {c["key"]: c["name"] for c in data["categories"]}
    rows += [{**s, "group": f"{titles[s['category']]}（自行完成）", "task_name": where[s["task"]][1]} for s in play]
    if only and only != "play":  # 只看一类时，买的那些不是连续升级，不写等级
        rows = [{**r, "group": "可以购买"} if r["cost"] is not None else r for r in rows]
    pages = max(1, min(MAX_PAGES, -(-len(rows) // PAGE_SIZE)))
    page = max(1, min(page, pages))
    shown = rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    ends = {r["group"]: r.get("spent") for r in rows}  # 每一级的最后一条，就是升到那一级一共要花多少
    whole = {r["group"] for r in rows if r.get("spent") is not None and r["group"] != rows[-1]["group"]}
    groups = [{"title": g, "spent": ends[g] if g in whole and not only else None, "rows": [r for r in shown if r["group"] == g]} for g in dict.fromkeys(r["group"] for r in shown)]
    return {
        "level": data["total"] // each, "to_next": each - data["total"] % each, "total": data["total"], "page": page, "pages": pages, "count": len(rows), "only": only or "", "category": titles.get(only or "", ""),
        "cost": sum(s["cost"] for s in bought), "buy_xp": sum(s["xp"] for s in bought), "play_xp": sum(s["xp"] for s in play), "groups": groups,
    }  # fmt: skip
