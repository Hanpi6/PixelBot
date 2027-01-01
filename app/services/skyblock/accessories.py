"""/missing：护符袋的推荐提升路线，以及还缺哪些护符、怎么升级、要花多少金币。

同一系列（Talisman → Ring → Artifact → Relic）只有最好的一个计入魔法力量，所以按系列比较，再把没有拿到的每一级拆成一步。
每一步都比较两种方法，取便宜的：
    合成升级：材料费，已有的低一级护符不用再买
    直接购买：市场成交价。原来那个用过 R3K 时，新买的要再用一次才不会变差，所以加上 R3K 的价格
推荐路线（route）每次选「每点力量花费最低」的一步，靠进度取得的在最前面；护符袋没有空格时，把扩容的价格算进那一步。
护符的资料在 accessories.json。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from app.core.numbers import to_int
from app.gamedata import load
from app.services.skyblock import leveling as lv
from app.services.skyblock import trees
from app.services.skyblock.format import fmt_num

Price = Callable[[str], "tuple[float, bool] | None"]  # 物品编号 → (价格, 近期有没有成交)
Route = dict[str, Any]
TIERS = ("COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC")
POWER = {"COMMON": 3, "UNCOMMON": 5, "RARE": 8, "EPIC": 12, "LEGENDARY": 16, "MYTHIC": 22}  # 每个稀有度的护符力量，Special 从 0.27.3 起没有
R3K = "RECOMBOBULATOR_3000"
PAGE_SIZE = 20
ROUTE_SIZE = 20  # 推荐路线每页几步
LEVELS = {"hard": "难：需自行完成", "mid": "中：需合成或有条件", "easy": "易：可直接购买", "r3k": "R3K：提升稀有度"}


def power(item_id: str, tier: str) -> int:
    base = POWER.get(tier, 0)
    return base * 2 if item_id == "HEGEMONY_ARTIFACT" else base


def raised(tier: str) -> str:
    """用过 R3K 之后的稀有度。"""
    return TIERS[min(TIERS.index(tier) + 1, len(TIERS) - 1)] if tier in TIERS else tier


def tier_of(item: dict[str, Any]) -> str:
    return str(item.get("rarity") or "").upper().replace(" ", "_")


def _clean(item: dict[str, Any]) -> str:
    raw = str(item.get("item_id") or "").upper()
    return "ABICASE" if raw.startswith("ABICASE") else raw


def _level(member: dict[str, Any]) -> int:
    return to_int((member.get("leveling") or {}).get("experience")) // load("game")["sb_level_xp"]


def _book(names: dict[str, Any], member: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """护符资料，加上游戏新出、资料里还没有的（只能算直接购买）。随玩家进度变化的稀有度和力量也在这里算好。"""
    data = load("accessories")
    book, skip = dict(data["items"]), set(data["ignored"])
    for i, meta in names.items():
        if meta.get("category") == "ACCESSORY" and i not in book and i not in skip:
            shut = meta.get("soulbound") or meta.get("can_auction") is False or meta.get("can_trade") is False
            book[i] = {"name": meta["name"], "tier": meta.get("tier") or "COMMON", "family": i, **({"bound": 1} if shut else {})}
    for i, steps in data["grow"].items():
        book[i] = {**book[i], "tier": next((t for at, t in reversed(steps) if _level(member) >= at), steps[0][1])}
    contacts = ((member.get("nether_island_player_data") or {}).get("abiphone") or {}).get("active_contacts") or []
    book["ABICASE"] = {**book["ABICASE"], "bonus": len(contacts) // 2}  # 每 2 个联系人多 1 点
    return book


def _power(book: dict[str, dict[str, Any]], i: str, tier: str) -> int:
    return power(i, tier) + book[i].get("bonus", 0)


def _order(i: str, item: dict[str, Any]) -> tuple[Any, ...]:
    return power(i, item["tier"]), [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", i)]


class _Shop:
    def __init__(self, book: dict[str, dict[str, Any]], price: Price) -> None:
        self.book, self.price = book, price
        self.r3k = (price(R3K) or (None, True))[0]
        self._seen: dict[tuple[str, str | None, bool], list[Route]] = {}

    def routes(self, i: str, have: str | None, up: bool) -> list[Route]:
        """拿到 i 的方法，便宜的在前。have：已经有的同系列护符；up：它用过 R3K。"""
        key = (i, have, up)
        if key not in self._seen:
            found = [r for r in (self._buy(i, up), self._craft(i, have, up)) if r]
            self._seen[key] = sorted(found, key=lambda r: r["cost"])
        return self._seen[key]

    def _buy(self, i: str, up: bool) -> Route | None:
        found = None if self.book[i].get("bound") else self.price(i)
        if found is None or (up and self.r3k is None):
            return None
        extra = self.r3k if up else 0
        return {"how": "buy", "cost": found[0] + extra, "r3k": extra, "sure": found[1]}

    def _craft(self, i: str, have: str | None, up: bool) -> Route | None:
        item = self.book[i]
        if not item.get("craft"):
            return None
        total, extra, sure, kept = 0.0, 0.0, True, False
        for part, n in item["craft"].items():
            if have and not kept and part in self.book and self.book[part]["family"] == item["family"]:
                if part != have:  # 中间还差几级，先把那几级做出来
                    lower = self.routes(part, have, up)
                    if not lower:
                        return None
                    total, extra, sure = total + lower[0]["cost"], extra + lower[0]["r3k"], sure and lower[0]["sure"]
                kept, n = True, n - 1
            if n > 0:
                if part in self.book:
                    whole = self.routes(part, None, False)
                    unit = (whole[0]["cost"], whole[0]["sure"]) if whole else None
                else:
                    unit = self.price(part)
                if unit is None:
                    return None
                total, sure = total + unit[0] * n, sure and unit[1]
        if up and not kept:  # 配方用不到原来那个，R3K 不会带过去
            if self.r3k is None:
                return None
            total, extra = total + self.r3k, extra + self.r3k
        return {"how": "forge" if item.get("forge") else "craft", "cost": total, "r3k": extra, "sure": sure}


def _owned(items: list[dict[str, Any]], book: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """每个系列最好的一个：{系列: {id, power, up, tier}}"""
    best: dict[str, dict[str, Any]] = {}
    for it in items:
        i = _clean(it)
        if i not in book:
            continue
        up = bool(it.get("rarity_upgrades"))
        tier = tier_of(it)
        if tier not in TIERS:
            tier = raised(book[i]["tier"]) if up else book[i]["tier"]
        got = {"id": i, "tier": tier, "power": _power(book, i, tier), "up": up}
        family = book[i]["family"]
        if family not in best or got["power"] > best[family]["power"]:
            best[family] = got
    return best


def _lacking(need: list[Any] | None, member: dict[str, Any]) -> str:
    """还没达到的使用条件。"""
    if not need:
        return ""
    kind, level = need
    if kind == "hotm":
        return f"需山心 {level} 级" if to_int((trees.tree_ctx("hotm", member) or {}).get("tier")) < level else ""
    xp = (((member.get("slayer") or {}).get("slayer_bosses") or {}).get(kind) or {}).get("xp")
    return f"需 {kind.title()} Slayer {level} 级" if to_int(lv.slayer_level(kind, xp).get("level")) < level else ""


def _ladder(shop: _Shop, tiers: list[str], got: dict[str, Any] | None, member: dict[str, Any]) -> list[dict[str, Any]]:
    """一个系列剩下的每一步。买高一级反而更便宜时，跳过中间那一级。"""
    book, how = shop.book, load("accessories")["how"]
    have, now, up = (got["id"], got["power"], got["up"]) if got else (None, 0, False)
    rows: list[dict[str, Any]] = []
    for at, i in enumerate(tiers):
        item, later = book[i], tiers[at + 1 :]
        tier = raised(item["tier"]) if up else item["tier"]
        gain = _power(book, i, tier) - now
        if gain <= 0:
            continue
        found = shop.routes(i, have, up)
        if any(r and (not found or r[0]["cost"] <= found[0]["cost"]) for r in (shop.routes(x, have, up) for x in later)):
            continue
        row = {"id": i, "name": item["name"], "rarity": tier.lower(), "gain": gain, "from": book[have]["name"] if have else "", "need": _lacking(item.get("need"), member), "note": ""}
        if not found:
            top = book[tiers[-1]]["name"] if later else ""
            rows.append({**row, "level": "hard", "cost": None, "how": "earn", "other": None, "r3k": 0, "sure": True, "note": how.get(i) or how.get(item["family"]) or "暂无市场价格", "top": top})
            return rows  # 这一级要自己完成，后面的等拿到再算
        best, other = found[0], found[1] if len(found) > 1 else None
        easy = any(r["how"] == "buy" and r["sure"] for r in found) and not row["need"]
        rows.append({**row, "level": "easy" if easy else "mid", **best, "other": {k: other[k] for k in ("how", "cost", "r3k")} if other else None, "top": ""})
        have, now = i, now + gain
    if got and (grown := _grown(book, have, now, member)):
        rows.append({**grown, "level": "hard"})
    return rows


def _grown(book: dict[str, dict[str, Any]], i: str, now: int, member: dict[str, Any]) -> dict[str, Any] | None:
    """稀有度跟着 SkyBlock 等级提升的护符，下一次提升。"""
    for at, tier in load("accessories")["grow"].get(i, ()):
        if at > _level(member) and (gain := power(i, tier) - now) > 0:
            note = f"SkyBlock 等级达到 {at} 级（目前 {_level(member)} 级）"
            return {"id": i, "name": book[i]["name"], "rarity": tier.lower(), "gain": gain, "from": "", "need": "", "note": note, "cost": None, "how": "earn", "other": None, "r3k": 0, "sure": True, "top": ""}
    return None


_VERB = {"buy": "直接购买", "craft": "合成", "forge": "锻造"}


def _with_r3k(route: Route) -> str:
    """原有护符用过 R3K 时，重新买的要再用一次，花费里包含这一笔。"""
    return f"（含 R3K {fmt_num(route['r3k'])}）" if route["r3k"] else ""


def _text(r: dict[str, Any]) -> str:
    """一行说明：怎么拿到、另一种方法要多少、还有什么条件。"""
    if r["how"] == "r3k":
        return f"稀有度提升至 {r['rarity'].title()}"
    if r["note"]:
        return r["note"] + (f"，最高可升至 {r['top']}" if r["top"] else "")
    head = _VERB[r["how"]]
    if r["from"]:
        head = f"{head}，取代 {r['from']}" if r["how"] == "buy" else f"由 {r['from']} {head}升级"
    other = f"{_VERB[r['other']['how']]}需 {fmt_num(r['other']['cost'])}{_with_r3k(r['other'])}" if r["other"] else ""
    return "，".join(x for x in (head + _with_r3k(r), other, r["need"], "" if r["sure"] else "近期成交不足，为参考价") if x)


def _boosts(book: dict[str, dict[str, Any]], bag: dict[str, dict[str, Any]], cost: float | None) -> list[dict[str, Any]]:
    """护符袋里还能用 R3K 的护符。"""
    rows = []
    for got in bag.values():
        item, tier = book[got["id"]], raised(got["tier"])
        gain = _power(book, got["id"], tier) - got["power"]
        if not got["up"] and not item.get("no_recomb") and gain > 0:
            rows.append({"id": got["id"], "name": item["name"], "rarity": tier.lower(), "gain": gain, "from": "", "need": "", "note": "", "level": "r3k", "how": "r3k", "cost": cost, "r3k": cost or 0, "other": None, "sure": True, "top": ""})
    return sorted(rows, key=lambda r: (-r["gain"], r["name"]))


def _slot_price(bought: int) -> float | None:
    """Jacobus 下一次扩容的价格，买满时是 None。"""
    slots = load("accessories")["slots"]
    if bought >= slots["count"]:
        return None
    return slots["costs"][bought] if bought < len(slots["costs"]) else slots["then"]


def _next(shop: _Shop, tiers: list[str], got: dict[str, Any] | None, kept: dict[str, Any] | None, member: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """这个系列接下来可以走的每一步，和走不通的原因（need 条件未达到、price 没有价格）。"""
    book, how = shop.book, load("accessories")["how"]
    have, now, up = (got["id"], got["power"], got["up"]) if got else (None, 0, False)
    if kept and kept["power"] > now:
        return [{**kept, "how": "move", "cost": 0, "r3k": 0, "sure": True}], ""
    out, why, earned, climbing = [], "", None, True
    if got and not up and not book[have].get("no_recomb") and shop.r3k is not None:
        tier = raised(got["tier"])
        out.append({"id": have, "tier": tier, "power": _power(book, have, tier), "up": True, "how": "r3k", "cost": shop.r3k, "r3k": shop.r3k, "sure": True})
    for i in tiers:
        item = book[i]
        tier = raised(item["tier"]) if up else item["tier"]
        if (worth := _power(book, i, tier)) <= now:
            continue
        found, note = shop.routes(i, have, up), how.get(i) or how.get(item["family"]) or ""
        if not found:
            if climbing and note:  # 连续几级都要自己完成时，直接写能到的最高一级
                earned = {"id": i, "tier": tier, "power": worth, "up": up, "how": "earn", "cost": None, "r3k": 0, "sure": True, "note": note}
            elif not note:
                why = why or "price"
            continue
        climbing = False
        if _lacking(item.get("need"), member):
            why = "need"
            continue
        out.append({"id": i, "tier": tier, "power": worth, "up": up, **found[0]})
        if not up and not item.get("no_recomb") and shop.r3k is not None:
            tier = raised(tier)
            out.append({"id": i, "tier": tier, "power": _power(book, i, tier), "up": True, **found[0], "cost": found[0]["cost"] + shop.r3k, "r3k": shop.r3k, "new": True})
    if have and (grown := _grown(book, have, now, member)):
        earned = {"id": have, "tier": grown["rarity"].upper(), "power": now + grown["gain"], "up": up, "how": "earn", "cost": None, "r3k": 0, "sure": True, "note": grown["note"]}
    return [*([earned] if earned else []), *(x for x in out if x["power"] > now)], why


_DO = {"buy": "购买", "craft": "合成", "forge": "锻造"}


def _action(s: dict[str, Any], old: str, name: str) -> str:
    """这一步要做什么。"""
    if s["how"] == "earn":
        return s["note"]
    if s["how"] == "move":
        return "已拥有，放入护符袋即可"
    if s["how"] == "r3k":
        return "使用 R3K 提升稀有度"
    head = _DO[s["how"]]
    if old and old != name:
        head = f"{head}，取代 {old}" if s["how"] == "buy" else f"由 {old} {head}升级"
    head += "，并使用 R3K" if s.get("new") else "，需重新使用 R3K" if s["r3k"] else ""
    return head + ("" if s["sure"] else "，近期成交不足，为参考价")


def _route(shop: _Shop, families: dict[str, list[str]], owned: dict[str, dict[str, Any]], spare: dict[str, dict[str, Any]], member: dict[str, Any], free: int) -> dict[str, Any]:
    """一步一步走到没有能花钱提升的为止。free：护符袋的空格。"""
    book, state = shop.book, dict(owned)
    bought = to_int((member.get("accessory_bag_storage") or {}).get("bag_upgrades_purchased"))
    ahead = {f: _next(shop, tiers, state.get(f), spare.get(f), member) for f, tiers in families.items()}
    steps: list[dict[str, Any]] = []
    grown: set[str] = set()  # 跟着等级提升的只列下一次
    total = 0
    while True:
        slot, best = _slot_price(bought), None
        for f, (options, _) in ahead.items():
            now = state[f]["power"] if f in state else 0
            room = 0 if f in state or free > 0 else slot
            if room is None:
                continue
            for o in options:
                if o["how"] == "earn" and f in grown:
                    continue
                cost, gain = (o["cost"] or 0) + room, o["power"] - now
                rank = (cost / gain, o["how"] != "move", -gain, f)
                if best is None or rank < best[0]:
                    best = (rank, f, o, room, gain)
        if best is None:
            break
        _, f, o, room, gain = best
        old = state.get(f)
        name, cost = book[o["id"]]["name"], None if o["cost"] is None and not room else (o["cost"] or 0) + room
        total += gain
        text = _action(o, book[old["id"]]["name"] if old else "", name)
        steps.append({
            "index": len(steps) + 1, "id": o["id"], "name": name, "rarity": o["tier"].lower(), "how": o["how"], "text": text, "slots": load("accessories")["slots"]["each"] if room else 0,
            "cost": cost, "per": None if cost is None else cost / gain, "gain": gain, "sum": total,
        })  # fmt: skip
        if room:
            bought, free = bought + 1, free + load("accessories")["slots"]["each"]
        free -= old is None
        state[f] = {k: o[k] for k in ("id", "tier", "power", "up")}
        if o["how"] == "earn" and o["id"] in load("accessories")["grow"]:
            grown.add(f)
        ahead[f] = _next(shop, families[f], state[f], spare.get(f), member)
    left = [why for _, why in ahead.values() if why]
    return {"steps": steps, "unpriced": left.count("price"), "locked": left.count("need")}


def report(member: dict[str, Any], bag: list[dict[str, Any]], stash: list[dict[str, Any]], price: Price, names: dict[str, Any], page: int = 1, only: str | None = None, *, size: int = 0) -> dict[str, Any]:
    """bag：护符袋；stash：背包、末影箱和仓库里的东西；names：官方物品表；size：护符袋一共几格。

    only：不写是推荐路线，all 是由难到易的全部护符，其余只看 LEVELS 里的一种。
    """
    book = _book(names, member)
    shop = _Shop(book, price)
    owned, spare = _owned(bag, book), _owned(stash, book)
    families: dict[str, list[str]] = {}
    for i in sorted(book, key=lambda x: _order(x, book[x])):
        families.setdefault(book[i]["family"], []).append(i)
    now = sum(x["power"] for x in owned.values())
    size = max(size, len(bag))
    slots = {"used": len(bag), "size": size, "bought": to_int((member.get("accessory_bag_storage") or {}).get("bag_upgrades_purchased")), "max": load("accessories")["slots"]["count"]}
    base = {"only": only or "", "total": len(families), "missing": sum(f not in owned for f in families), "power": now, "slots": slots}
    if not only:
        found = _route(shop, families, owned, spare, member, size - len(bag))
        steps, pages = found["steps"], max(1, -(-len(found["steps"]) // ROUTE_SIZE))
        page = min(max(1, page), pages)
        gain, cost = sum(s["gain"] for s in steps), sum(s["cost"] or 0 for s in steps)
        paid = sum(s["gain"] for s in steps if s["cost"])
        return {
            **base, "page": page, "pages": pages, "count": len(steps), "steps": steps[(page - 1) * ROUTE_SIZE : page * ROUTE_SIZE],
            "cost": cost, "gain": gain, "per": cost / paid if paid else 0, "unpriced": found["unpriced"], "locked": found["locked"],
        }  # fmt: skip

    rows: list[dict[str, Any]] = []
    upgradable = 0
    for family, tiers in families.items():
        got, kept = owned.get(family), spare.get(family)
        moved = []
        if kept and kept["power"] > (got["power"] if got else 0):  # 已经有更好的，只是没放进护符袋
            item = book[kept["id"]]
            moved = [{"id": kept["id"], "name": item["name"], "rarity": kept["tier"].lower(), "gain": kept["power"] - (got["power"] if got else 0), "from": "", "need": "", "level": "easy", "how": "move", "cost": 0, "r3k": 0, "other": None, "sure": True, "note": "已拥有，放入护符袋即可", "top": ""}]
        steps = moved + _ladder(shop, tiers, kept if moved else got, member)
        upgradable += bool(got and steps)
        rows += steps
    boosts = _boosts(book, owned, shop.r3k)

    order = list(LEVELS)
    listed = boosts if only == "r3k" else [r for r in rows if only in ("all", r["level"])]
    listed.sort(key=lambda r: (order.index(r["level"]), r["cost"] or 0, -r["gain"], r["name"]))
    for r in listed:
        r["text"] = _text(r)
    pages = max(1, -(-len(listed) // PAGE_SIZE))
    page = min(max(1, page), pages)
    shown = listed[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    groups = []
    for level in order:
        if part := [r for r in shown if r["level"] == level]:
            whole = [r for r in listed if r["level"] == level]
            groups.append({"key": level, "title": LEVELS[level], "count": len(whole), "cost": sum(r["cost"] or 0 for r in whole), "rows": part})
    paid = [r for r in rows if r["cost"] is not None]
    return {
        **base, "page": page, "pages": pages, "count": len(listed), "groups": groups, "upgradable": upgradable,
        "cost": sum(r["cost"] for r in paid), "gain": sum(r["gain"] for r in paid),
        "r3k": {"price": shop.r3k, "count": len(boosts), "cost": (shop.r3k or 0) * len(boosts), "gain": sum(r["gain"] for r in boosts)},
    }  # fmt: skip


def wanted(products: dict[str, Any]) -> list[str]:
    """需要查成交价的编号：能买卖的护符，以及集市没有的合成材料。"""
    data = load("accessories")
    book = data["items"]
    parts = {p for x in book.values() for p in x.get("craft", {})}
    return sorted({i for i, x in book.items() if not x.get("bound")} | {p for p in parts if p not in book and p not in products and p not in data["cheap"]})
