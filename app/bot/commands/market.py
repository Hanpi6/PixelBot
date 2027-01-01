"""市场查询指令（Bazaar / AH / Flip / 排行 / 趋势）；输出文本由通用输出模板渲染。"""

from __future__ import annotations

import re

import structlog

from app.bot.core import Bot, Finished, Message, MessageEvent, on_command
from app.bot.query import OFF_WORDS, fail, last_list, parse, parse_amount, reply, split_args, take_text_flag
from app.core.config.settings import settings
from app.core.exceptions import APIError, APINotFoundError
from app.core.timeutil import fmt_time, from_ms, to_ms, utcnow
from app.services import alias_admin, audit, item_aliases
from app.services import auction as auction_svc
from app.services import bazaar as bazaar_svc
from app.services import command_registry
from app.services import output_system as out
from app.services import permissions
from app.services.auction import detail as auction_detail
from app.services.bazaar import lookup
from app.services.minecraft import player as mc_player
from app.services.skyblock import items as item_db

logger = structlog.get_logger("bot.market")


def _fmt_time_left(seconds: int | None) -> str:
    if seconds is None:
        return "未知"
    if seconds <= 0:
        return "已结束"
    d, rem = divmod(int(seconds), 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d > 0:
        return f"{d}天{h}小时{m}分{s}秒"
    if h > 0:
        return f"{h}小时{m}分{s}秒"
    return f"{m}分{s}秒" if m else f"{s}秒"


PAGE, MOST = 20, 200  # 列表一页几个，最多列出几个


async def _paged(rows: list, page: int, command: str, words: str = "", size: int = PAGE) -> dict:
    """取出一页，并写好翻页用的变量。command 是原来的指令名，words 是翻页时要重复写的内容。"""
    rows = rows[:MOST]
    pages = max(1, -(-len(rows) // size))
    page = min(page, pages)
    start = (page - 1) * size
    name = (await command_registry.command_names(command))[command]
    more = " ".join(x for x in (f"/{name}", words, f"p{page + 1}") if x) if page < pages else ""
    return {"rows": [{"index": i, **r} for i, r in enumerate(rows[start : start + size], start + 1)], "page": page, "pages": pages, "count": len(rows), "next": more}


# ===== Bazaar 查询 =====
BZ_SPAN = (lookup.WEEK, "7 天")  # 没有写时长时
_LIST_WORDS = {"列表", "全部", "list", "all"}

bz_cmd = on_command("bazaar", aliases={"集市", "bz", "bztrend", "集市走势"})


@bz_cmd.handle()
async def handle_bazaar(bot: Bot, event: MessageEvent, arg: Message):
    words, page, as_text = split_args(arg.extract_plain_text())
    words, span = lookup.take_span(words)
    listing = page > 1 or any(w.lower() in _LIST_WORDS for w in words[1:])
    query = " ".join(w for i, w in enumerate(words) if i == 0 or w.lower() not in _LIST_WORDS)
    if not query:
        await bz_cmd.finish(await out.render("bazaar.usage"))
    try:
        key, ctx = await bazaar_ctx(query, *(span or BZ_SPAN), page, listing)
    except Exception as e:  # noqa: BLE001
        await fail(bz_cmd, e)
        return
    if key not in ("bazaar.result", "bazaar.list"):
        await bz_cmd.finish(await out.render(key, **ctx))
    await reply(bz_cmd, key, ctx, as_text=as_text)


async def bazaar_ctx(query: str, hours: float, span: str, page: int = 1, listing: bool = False) -> tuple[str, dict]:
    """返回 (模板, 变量)：能确定是哪个物品时是详细资料，否则是全部名字对得上的列表。"""
    products = (await bazaar_svc.get_bazaar_all())["products"]
    found = await bazaar_svc.find_products(query, products)
    if not listing and (name := await bazaar_svc.alias_of(query, found)) != query:  # 别名直接显示那个物品，其他对得上的仍然列在下面
        named = await bazaar_svc.find_products(name, products)
        if not named.best:  # 不在集市出售的物品
            query, found = name, named
        else:
            found = lookup.Found(named.best, [p for p in (found.best, *found.others) if p and p != named.best])
    every = [p for p in (found.best, *found.others) if p]
    if not every:
        hit = next((i for i in await item_db.search_items(query) if i["id"] not in products), None)
        ah = (await command_registry.command_names("ahs"))["ahs"]
        return "bazaar.not_found", {"query": query, "other": lookup.display_name(hit["id"], {hit["id"]: hit}) if hit else "", "ah": ah}
    if listing or not found.best:
        return "bazaar.list", {"query": query, "total": len(every), **await _paged(await bazaar_svc.brief(every[:MOST]), page, "bazaar", f"{query} 列表")}

    info = await bazaar_svc.query_product(found.best)
    past = await bazaar_svc.product_window(found.best, hours, info)
    points, shown = past["points"], found.others[:10]
    name = (await command_registry.command_names("bazaar"))["bazaar"]
    return "bazaar.result", {
        "name": info["item_name"], "id": info["product_id"], "rarity": info["rarity"], "npc_price": info["npc_price"],
        **{k: info.get(k) for k in ("buy_price", "sell_price", "spread", "fee_per_unit", "flip_profit_per_unit", "instant_profit_per_unit", "buy_moving_week", "sell_moving_week", "buy_orders", "sell_orders", "ask_depth", "bid_depth")},
        "spread_pct": info.get("spread_pct") or 0,
        "fee_rate_pct": round(float(info.get("fee_rate") or 0) * 100, 2),
        "flip_profit_margin_pct": info.get("flip_profit_margin_pct") or 0,
        **{f"{side}_value": sum(price * n for price, n in info.get(f"{side}_levels") or []) or None for side in ("ask", "bid")},
        "ask_total": info.get("buy_volume"), "bid_total": info.get("sell_volume"),
        **{k: past.get(k) for k in ("low_buy_day", "high_sell_day", "buy_change_day", "sell_change_day")},
        "last_updated": fmt_time(from_ms(info["last_updated"])) if info.get("last_updated") else "",
        "span": span if past["complete"] else lookup.span_text(past["hours"]), "asked_span": span, "span_complete": past["complete"],
        **{k: past.get(k) for k in ("avg", "avg_buy", "avg_sell", "high", "low", "buy_volume", "sell_volume")},
        "chart": {"times": [to_ms(p["at"]) for p in points], **{k: [p[k] for p in points] for k in ("buy", "sell", "avg", "buy_week", "sell_week")}, "asks": [p.get("asks") for p in points], "bids": [p.get("bids") for p in points]},
        "days": past["days"],
        "smooth": lookup.smooth_text(hours), "source": past["source"],
        "similar": await bazaar_svc.brief(shown),
        "similar_more": f"/{name} {query} 列表" if len(found.others) > len(shown) else "", "similar_total": len(found.others),
    }  # fmt: skip


# ===== Bazaar Flip 分析 =====
flip_cmd = on_command("flip", aliases={"bazaarflip", "集市翻倍"})


async def flip_ctx(page: int, budget: float | None) -> dict | None:
    """倒卖排行的一页。没有合适的物品时返回 None。"""
    flips = await bazaar_svc.flip_opportunities(limit=MOST)
    if not flips:
        return None
    pages = -(-len(flips) // PAGE)
    page = min(page, pages)
    stats = await bazaar_svc.window_stats()
    rows = []
    for i, f in enumerate(flips[(page - 1) * PAGE : page * PAGE], (page - 1) * PAGE + 1):
        s = stats["products"].get(f["product_id"]) or {}
        buy_1d = bazaar_svc.day_volume(f.get("buy_moving_week"), s.get("buy_week_ago"))
        sell_1d = bazaar_svc.day_volume(f.get("sell_moving_week"), s.get("sell_week_ago"))
        qty = None
        if budget and f["sell_price"]:  # 挂买单的成本是现在的最高买单价；一天买卖的数量不会超过市场一天的成交量
            qty = int(min(budget // f["sell_price"], *(v for v in (buy_1d, sell_1d) if v is not None)))
        rows.append(
            {
                "index": i,
                **{k: f.get(k) for k in ("item_name", "product_id", "sell_price", "buy_price", "order_book_profit_per_unit", "weekly_volume", "capacity_per_hour")},
                "budget_qty": qty,
                "budget_profit": None if qty is None else qty * f["order_book_profit_per_unit"],
                "flip_profit_margin_pct": f.get("flip_profit_margin_pct", 0) or 0,
                "has_budget": bool(budget),
                **{k: s.get(k) for k in ("buy_1d", "sell_1d", "buy_7d", "sell_7d")},
                "buy_volume_1d": buy_1d,
                "sell_volume_1d": sell_1d,
                "buy_volume_7d": f.get("buy_moving_week"),
                "sell_volume_7d": f.get("sell_moving_week"),
            }
        )
    at = (await bazaar_svc.get_bazaar_all()).get("last_updated")
    return {
        "flips": rows, "page": page, "pages": pages, "total": len(flips), "budget": budget, "price_time": fmt_time(from_ms(at)) if at else "",
        "since": fmt_time(stats["since"]) if stats["since"] else "", "cmd": (await command_registry.command_names("flip"))["flip"],
    }  # fmt: skip


@flip_cmd.handle()
async def handle_flip(bot: Bot, event: MessageEvent, arg: Message):
    words, page, as_text = split_args(arg.extract_plain_text())
    budget: float | None = None
    if words:
        try:
            budget = parse_amount(words[0])
        except ValueError:
            await flip_cmd.finish(await out.render("flip.usage"))
    try:
        ctx = await flip_ctx(page, budget)
    except Exception as e:  # noqa: BLE001
        await fail(flip_cmd, e)
        return
    if ctx is None:
        await flip_cmd.finish(await out.render("flip.empty"))
    await reply(flip_cmd, "flip.result", ctx, as_text=as_text)


# ===== Bazaar 排行 =====
bztop_cmd = on_command("bztop", aliases={"集市排行"})


@bztop_cmd.handle()
async def handle_bztop(bot: Bot, event: MessageEvent, arg: Message):
    words, page, as_text = split_args(arg.extract_plain_text())
    kind = words[0].lower() if words else "volume"
    try:
        if kind in ("volume", "成交", "成交量", "交易量", "量"):
            ctx = await _paged(await bazaar_svc.top_volume(MOST), page, "bztop", "成交")
            await reply(bztop_cmd, "bztop.volume", ctx, as_text=as_text)
        if kind in ("gainers", "涨", "涨幅", "losers", "跌", "跌幅"):
            which = "losers" if kind in ("losers", "跌", "跌幅") else "gainers"
            rows, ref_time = await bazaar_svc.top_movers(which, MOST)
            if not rows:
                await bztop_cmd.finish(await out.render("bztop.no_history", interval_min=settings.bazaar_history_interval // 60))
            label = "跌幅" if which == "losers" else "涨幅"
            rows = [{**r, "change_pct": r.get("change_pct") or 0, "sign": "+" if (r.get("change_pct") or 0) >= 0 else ""} for r in rows]
            await reply(bztop_cmd, "bztop.movers", {"label": label, "ref_time": fmt_time(ref_time), **await _paged(rows, page, "bztop", label[0])}, as_text=as_text)
        await bztop_cmd.finish(await out.render("bztop.usage"))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(bztop_cmd, e)


# ===== AH 搜索 =====
ahs_cmd = on_command("ahs", aliases={"拍卖", "lb", "lowestbin", "拍卖搜索"})


def _parse_ah_args(text: str) -> dict:
    """解析 "/ahs <物品名...> [min=] [max=] [star=] [reforge=] [enchant=] [pages=]"。"""
    opts: dict = {}
    words: list[str] = []
    for tok in text.split():
        if "=" in tok:
            key, _, val = tok.partition("=")
            key = key.lower()
            if key in ("min", "max"):
                opts[key] = parse_amount(val)
            elif key == "pages":
                opts[key] = int(val)
            elif key in ("star", "stars"):
                opts["stars"] = int(val)
            elif key in ("reforge", "modifier"):
                opts["reforge"] = val
            elif key in ("enchant", "ench"):
                opts["enchant"] = val
            else:
                words.append(tok)
        else:
            words.append(tok)
    opts["query"] = " ".join(words).strip()
    return opts


def _ah_tags(it: dict) -> str:
    """名字里没有写出来的特点。重铸和星星通常已经在名字里（Heroic Hyperion ✪✪✪✪✪），不再重复。"""
    tags, name = [], str(it.get("item_name") or "").lower()
    if it.get("modifier") and str(it["modifier"]).lower() not in name:
        tags.append(str(it["modifier"]))
    if it.get("stars") and "✪" not in name:
        tags.append(f"★{it['stars']}")
    return f"（{'，'.join(tags)}）" if tags else ""


def _name_only(seller: str | None) -> str:
    """有的来源只写卖家的 UUID，这时不显示。"""
    return "" if not seller or len(seller) == 32 else seller


def _merge(results: list[dict]) -> list[dict]:
    """同样名字、同样价格的合并成一行，写明有几个。"""
    rows: dict[tuple, dict] = {}
    for it in results:
        row = rows.setdefault((it.get("item_name"), it.get("price"), it.get("count") or 1, _ah_tags(it)), {**it, "same": 0})
        row["same"] += 1
        if row.get("seller") != it.get("seller"):
            row["seller"] = None
        left = [v for v in (row.get("remaining_seconds"), it.get("remaining_seconds")) if v is not None]
        row["remaining_seconds"] = min(left) if left else None
    return [
        {
            "item_name": it.get("item_name"), "icon": it.get("item_id"), "tier": it.get("tier") or "", "tags_text": _ah_tags(it), "price": it.get("price"),
            "amount": it.get("count") or 1, "same": it["same"], "auction": it.get("uuid"), "seller": _name_only(it.get("seller")), "remaining": _fmt_time_left(it.get("remaining_seconds")),
        }
        for it in rows.values()
    ]  # fmt: skip


async def _ah_item(query: str, results: list[dict]) -> dict[str, str]:
    """标题用的物品名、图标和稀有度。"""
    pid = str(results[0].get("item_id") or "")
    item = await item_db.get_item(pid) if pid else None
    if item:
        return {"name": lookup.display_name(pid, {pid: item}), "icon": pid, "rarity": str(item.get("tier") or "").lower()}
    tiers = {str(r.get("tier") or "").lower() for r in results}  # 宠物等不在物品库里，稀有度都一样时才上色
    return {"name": lookup.display_name(pid.removeprefix("PET_"), {}) if pid else query, "icon": pid, "rarity": tiers.pop() if len(tiers) == 1 else ""}


@ahs_cmd.handle()
async def handle_ahs(bot: Bot, event: MessageEvent, arg: Message):
    words, page, as_text = split_args(arg.extract_plain_text())
    if not words:
        await ahs_cmd.finish(await out.render("ah.usage", max_pages=settings.ah_max_pages_per_query))
    try:
        opts = _parse_ah_args(" ".join(words))
    except ValueError:
        await ahs_cmd.finish(await out.render("common.error_param", message="min 和 max 填写价格，例如 max=800m；star 和 pages 填写数字"))
    query = item_aliases.real(opts.get("query") or "")
    if not query:
        await ahs_cmd.finish(await out.render("ah.no_query"))
    filters = {"min_price": opts.get("min"), "max_price": opts.get("max"), "stars": opts.get("stars"), "reforge": opts.get("reforge"), "enchant": opts.get("enchant")}
    try:
        if opts.get("pages") is not None:  # 指定页数时扫描官方的拍卖列表
            results, meta = await auction_svc.search_item(query, max_pages=max(1, min(int(opts["pages"]), 10)), limit=MOST, **filters)
        else:
            results, meta = await auction_svc.list_bins(query, limit=MOST, **filters)
    except Exception as e:  # noqa: BLE001
        await fail(ahs_cmd, e)
        return

    scope = {"query": query, "scope_text": meta["scope_text"], "scanned": meta["pages_scanned"], "total": meta["total_pages"]}
    if not results:
        ended: list = []
        try:
            ended, _ = await auction_svc.search_ended(query, limit=PAGE)
        except Exception as e:  # noqa: BLE001
            logger.warning("ah_ended_fallback_failed", error=repr(e))
        if ended:
            rows = [
                {
                    "item_name": it.get("item_name"), "icon": it.get("item_id"), "tier": it.get("tier") or "", "tags_text": _ah_tags(it),
                    "price": it.get("price"), "kind": "BIN" if it.get("bin") else "竞价", "ended_at": fmt_time(from_ms(it.get("timestamp"))),
                }
                for it in ended
            ]  # fmt: skip
            await reply(ahs_cmd, "ah.ended", {**scope, **await _ah_item(query, ended), "rows": rows}, as_text=as_text)
        await ahs_cmd.finish((await out.render("ah.no_result", **scope)).rstrip())
    rows = _merge(results)
    listed = meta.get("total_auctions") if meta["source"] == "coflnet" else None
    ctx = {
        **scope, **await _ah_item(query, results),
        "partial_label": "部分结果" if meta.get("partial") else "全部页",
        "last_updated": fmt_time(from_ms(meta["last_updated"])) if meta.get("last_updated") else "",
        **await _paged(rows, page, "ahs", " ".join(words)),
        "auctions": [r["auction"] for r in rows], "inspect": await _inspect_name(),
        "count": len(results), "listed": max(listed or 0, len(results)),
    }  # fmt: skip
    await reply(ahs_cmd, "ah.result", ctx, as_text=as_text)


# ===== 玩家上架的物品 =====
ah_cmd = on_command("ah", aliases={"上架"})


async def _inspect_name() -> str:
    return (await command_registry.command_names("inspect"))["inspect"]


@ah_cmd.handle()
async def handle_ah(event: MessageEvent, arg: Message):
    words, _, _ = split_args(arg.extract_plain_text())
    ahs = (await command_registry.command_names("ahs"))["ahs"]
    if len(words) > 1:  # 玩家名没有空格，多半是想搜索物品
        await ah_cmd.finish(await out.render("ah.search_hint", ahs=ahs, query=" ".join(words)))
    try:
        q = await parse(event, arg.extract_plain_text())
        ctx = await player_auctions_ctx(q.uuid, q.player, q.page) if q else None
    except APINotFoundError:
        await ah_cmd.finish(await out.render("ah.player_not_found", player=words[0] if words else "", ahs=ahs))
    except Exception as e:  # noqa: BLE001
        await fail(ah_cmd, e)
        return
    if q is None:
        await ah_cmd.finish(await out.render("ah.player_usage", ahs=ahs))
    if not ctx["rows"] and not ctx["sold"] and not ctx["expired"]:
        await ah_cmd.finish(await out.render("ah.player_empty", player=q.player, ahs=ahs))
    await reply(ah_cmd, "ah.player", ctx, as_text=q.as_text, uuid=q.uuid)


async def player_auctions_ctx(uuid: str, player: str, page: int = 1) -> dict:
    found, source = await auction_detail.by_player(uuid)
    groups: dict[str, list[dict]] = {"active": [], "sold": [], "expired": []}
    for a in found:
        groups[auction_detail.state(a)].append(a)
    active = sorted(groups["active"], key=lambda a: a["end_ms"])
    now = to_ms(utcnow())
    rows = [
        {
            "item_name": a["item_name"], "icon": a["item_id"], "tier": a["tier"], "tags_text": "", "price": a["highest"] or a["starting"], "bin": a["bin"],
            "bids": len(a["bids"]), "has_bid": bool(a["highest"]), "remaining": _fmt_time_left((a["end_ms"] - now) // 1000),
        }
        for a in active
    ]  # fmt: skip
    return {
        "player": player, **await _paged(rows, page, "ah", player), "total_price": sum(r["price"] or 0 for r in rows), "source": source,
        "sold": len(groups["sold"]), "sold_price": sum(a["highest"] for a in groups["sold"]), "expired": len(groups["expired"]),
        "auctions": [a["uuid"] for a in active], "inspect": await _inspect_name(),
    }  # fmt: skip


# ===== 单件物品 =====
inspect_cmd = on_command("inspect", aliases={"查看物品", "物品详情"})


@inspect_cmd.handle()
async def handle_inspect(event: MessageEvent, arg: Message):
    text, as_text = take_text_flag(arg.extract_plain_text())
    names = await command_registry.command_names("ah", "ahs", "inspect")
    auction = text.replace("-", "").lower()
    if not re.fullmatch(r"[0-9a-f]{32}", auction):
        listed = last_list(event)
        if not text.isdigit() or listed is None:
            await inspect_cmd.finish(await out.render("inspect.usage", **names))
        if not 1 <= int(text) <= len(listed):
            await inspect_cmd.finish(await out.render("inspect.bad_index", count=len(listed)))
        auction = listed[int(text) - 1]
    try:
        ctx = await inspect_ctx(auction)
    except Exception as e:  # noqa: BLE001
        await fail(inspect_cmd, e)
        return
    if ctx is None:
        await inspect_cmd.finish(await out.render("inspect.not_found"))
    await reply(inspect_cmd, "inspect.result", ctx, as_text=as_text)


async def inspect_ctx(auction: str) -> dict | None:
    a = await auction_detail.one(auction)
    if a is None:
        return None
    bids = a["bids"][:5]
    names = await mc_player.resolve_uuids_to_names([a["seller"], *(b["bidder"] for b in bids)])
    status, count = auction_detail.state(a), a.get("count") or 1

    def when(ms: int | None) -> str:
        return fmt_time(from_ms(ms)) if ms else ""

    return {
        "item_name": a["item_name"], "item_id": a["item_id"], "rarity": a["tier"].lower(), "bin": a["bin"], "status": status, "count": count,
        "price": a["highest"] or a["starting"], "starting": a["starting"], "bid_count": len(a["bids"]), "lore": a["lore"],
        "enchantments": [lookup.display_name(f"ENCHANTMENT_{k.upper().removesuffix('_NEW')}_{v}", {}) for k, v in sorted(a["enchantments"].items())],
        "seller": names.get(a["seller"]) or "", "start_at": when(a["start_ms"]), "end_at": when(a["end_ms"]), "created_at": when(a.get("created_ms")),
        "remaining": _fmt_time_left((a["end_ms"] - to_ms(utcnow())) // 1000) if status == "active" else "",
        "item_uuid": a.get("item_uuid") or "", "auction": a["uuid"],
        "bids": [{"bidder": names.get(b["bidder"]) or "未知", "amount": b["amount"], "at": when(b["at_ms"])} for b in bids],
    }  # fmt: skip


# ===== 物品别名（管理员） =====
alias_cmd = on_command("alias", aliases={"物品别名"})


async def edit_alias(text: str, by: str) -> str:
    """「物品名 = 别名1、别名2」添加，「别名 off」删除，不写时列出全部。"""
    text = text.strip().replace("＝", "=")
    if not text:
        return await out.render("alias.list", items=[{"name": n, "aliases": a} for n, a in (await alias_admin.current()).items()])
    words = text.split()
    if "=" not in text and len(words) > 1 and words[-1].lower() in OFF_WORDS:
        gone = item_aliases.clean(" ".join(words[:-1]))
        if not (left := await alias_admin.remove(gone, by)):
            return await out.render("alias.unknown", alias=gone)
        await audit.write("alias.delete", left[0], gone, username=by, actor="qq")
        return await out.render("alias.done", name=left[0], aliases=left[1], removed=gone)
    asked, _, rest = text.partition("=")
    new = item_aliases.split(rest)
    if not asked.strip() or not new:
        return await out.render("alias.usage")
    name, similar = await alias_admin.resolve(asked)
    if not name:
        return await out.render("alias.not_found", query=asked.strip(), similar=similar[:5])
    try:
        aliases = await alias_admin.add(name, new, by)
    except ValueError as e:
        return await out.render("common.error_op", message=str(e))
    await audit.write("alias.add", name, "、".join(new), username=by, actor="qq")
    return await out.render("alias.done", name=name, aliases=aliases, removed="")


@alias_cmd.handle()
async def handle_alias(event: MessageEvent, arg: Message):
    qq = str(event.get_user_id())
    if not await permissions.is_admin(qq):
        await alias_cmd.finish(await out.render("common.admin_only"))
    await alias_cmd.finish(await edit_alias(arg.extract_plain_text(), f"QQ:{qq}"))


# ===== AH 价格索引刷新（管理员） =====
ahrefresh_cmd = on_command("ahrefresh", aliases={"刷新ah"}, superuser=True)


@ahrefresh_cmd.handle()
async def handle_ahrefresh(bot: Bot, event: MessageEvent, arg: Message):
    text = arg.extract_plain_text().strip()
    pages = 1
    if text.isdigit():
        pages = max(1, min(60, int(text)))
    try:
        res = await auction_svc.update_price_index(pages=pages, start_page=0, force=True)
    except APIError as e:
        await ahrefresh_cmd.finish(await out.render("ahrefresh.failed", message=e.message))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("ahrefresh_error", error=repr(e))
        await ahrefresh_cmd.finish(await out.render("ahrefresh.failed", message=str(e)))
    ctx = {
        "pages_scanned": res.get("pages_scanned"),
        "total_pages": res.get("total_pages"),
        "index_items": res.get("index_items"),
        "estimated_mb": f"{float(res.get('pages_scanned') or 0) * 1.3:.1f}",
    }
    await ahrefresh_cmd.finish((await out.render("ahrefresh.result", **ctx)).rstrip())


# ===== AH 价格趋势 =====
ahtrend_cmd = on_command("ahtrend", aliases={"ah趋势", "价格趋势"})


@ahtrend_cmd.handle()
async def handle_ahtrend(bot: Bot, event: MessageEvent, arg: Message):
    words, _, as_text = split_args(arg.extract_plain_text())
    words, picked = lookup.take_span(words)
    item_id = item_aliases.real(" ".join(words))
    if not item_id:
        await ahtrend_cmd.finish(await out.render("ahtrend.usage"))
    (hours, span), month = picked or BZ_SPAN, (720.0, "30 天")
    try:
        trend = await auction_svc.price_trend(item_id, hours)
        if not picked and len(trend.get("points") or []) < 2:  # 一周没有成交的稀有物品，看久一点
            (hours, span), trend = month, await auction_svc.price_trend(item_id, month[0])
    except Exception as e:  # noqa: BLE001
        await fail(ahtrend_cmd, e)
        return
    if not trend.get("available"):
        await ahtrend_cmd.finish(await out.render("ahtrend.no_data", item_id=item_id))
    item, points, times = await item_db.get_item(trend["item_id"]) or {}, trend.get("points") or [], trend.get("times") or []
    known = (trend["last_at"] - trend["first_at"]).total_seconds() / 3600 if trend.get("first_at") and trend.get("last_at") else hours
    ctx = {
        "item_id": trend["item_id"],
        "item_name": lookup.display_name(trend["item_id"].removeprefix("PET_"), {trend["item_id"]: item}),
        "rarity": str(item.get("tier") or "").lower(),
        "span": span if known >= hours * 0.8 else lookup.span_text(known),
        "points": points,
        "times": [to_ms(t) for t in times],
        "points_avg": lookup.rolling_mean(times, points, lookup.smooth_hours(hours)) if times else [],
        "smooth": lookup.smooth_text(hours),
        "scope_text": trend["scope_text"],
        "price_label": trend["price_label"],
        "samples": trend.get("samples"),
        "latest": trend.get("latest"),
        "min": trend.get("min"),
        "max": trend.get("max"),
        "avg": trend.get("avg"),
        "change_pct": trend.get("change_pct"),
        "change_day_pct": trend.get("change_day_pct"),
        "lowest_bin": trend.get("lowest_bin"),
        "volumes": [(to_ms(at), n) for at, n in trend.get("volumes") or []],
        "days": trend.get("days") or [],
        "anomaly": bool(trend.get("anomaly")),
        "first_at": fmt_time(trend.get("first_at")),
        "last_at": fmt_time(trend.get("last_at")),
    }
    await reply(ahtrend_cmd, "ahtrend.result", ctx, as_text=as_text)
