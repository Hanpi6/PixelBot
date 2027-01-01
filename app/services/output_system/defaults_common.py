"""默认输出模板：通用错误 / 基础查询（ping / mc / skin / hypixel / 在线人数 / 小游戏）。"""

from __future__ import annotations

from typing import Any

from app.services.output_system import samples
from app.services.output_system.schema import D, V

_GUILD_VARS = {
    "name": "公会名", "tag": "公会标签", "tag_color": "公会标签的颜色名", "description": "公会简介", "level": "公会等级", "level_pct": "这一级的进度百分比", "next_exp": "升级还需的经验", "exp": "累计经验",
    "created": "创建时间", "count": "成员数量", "joinable": "是否可以直接加入", "master": "会长", "preferred": "主要游戏",
    "week": "全体成员近 7 天的经验", "days": "每天的经验：date / exp", "games": "各游戏的累计经验：name / exp", "ranks": "职位：name / tag / count",
    "best_exp": "单日最高经验", "best_online": "同时在线最多人数", "best_wins": "单日最多胜场", "top": "近 7 天经验最高的成员：no / name / title_text（Hypixel 称号）/ rank（公会职位）/ week",
    "members": "全部成员，按职位和近 7 天经验排列：no / name / title_text（Hypixel 称号）/ rank（公会职位）/ week / joined / quests / me", "unread": "还没有读到称号的人数", "list": "查看成员名单的指令", "online": "查看在线成员的指令",
}  # fmt: skip


def _guild_vars(*keys: str) -> list[dict[str, Any]]:
    return [V(k, _GUILD_VARS[k], samples.GUILD[k]) for k in keys]


DEFS = [
    D(
        "help.result",
        "/help 指令列表",
        "common",
        "help",
        "全部指令的列表。单条指令的用法由「指令管理」里的内容自动生成，不在这里修改。",
        """📖 指令列表
{% for g in groups %}
【{{ g.title }}】
{% for c in g.commands %}{{ c.name }}　{{ c.summary }}
{% endfor %}{% endfor %}
查看指令用法：{{ help }} {{ example }}""",
        [
            V("groups", "按分类列出的指令 [{title, commands: [{name, summary}]}]", [
                {"title": "基础", "commands": [{"name": "/help", "summary": "查看指令列表和用法"}, {"name": "/bind", "summary": "绑定游戏 ID，查询自己时无需输入玩家名"}]},
                {"title": "SkyBlock", "commands": [{"name": "/sb", "summary": "总览：总资产、技能、地牢、即将升级的项目"}, {"name": "/skill", "summary": "每个技能的等级和进度"}, {"name": "/nw", "summary": "总资产，以及每一类价值最高的物品"}]},
                {"title": "市场行情", "commands": [{"name": "/bazaar", "summary": "集市物品的价格和走势"}, {"name": "/ahs", "summary": "搜索拍卖行的物品，从最低价开始"}]},
            ]),
            V("help", "帮助指令的名字", "/help"),
            V("example", "用来举例的指令", "skill"),
        ],
    ),
    D(
        "group_switch.on", "/enable 启用", "common", "enable", "启用本群。",
        "{% if changed %}✅ 已启用本群，发送 /{{ cmd.help }} 查看可用指令。{% else %}本群已处于启用状态。{% endif %}{% if level == 'all' %}\n当前为完全静音，发送 /{{ cmd.unmute }} 恢复响应。{% elif level == 'push' %}\n当前已停止主动推送，发送 /{{ cmd.unmute }} 恢复。{% endif %}",
        [V("changed", "有没有改变", True), V("level", "静音状态：off、push（不推送）、all（不发送任何消息）", "off"), V("cmd", "指令名 {enable, unmute, help}", {"enable": "enable", "unmute": "unmute", "help": "help"})],
    ),
    D(
        "group_switch.off", "/disable 停用", "common", "disable", "停用本群。",
        "⛔ {% if changed %}已停用本群{% else %}本群已处于停用状态{% endif %}，不响应指令，也不会推送。\n机器人管理员发送 /{{ cmd.enable }} 可以恢复。",
        [V("changed", "有没有改变", True), V("level", "静音状态，同上", "off"), V("cmd", "指令名 {enable, unmute, help}", {"enable": "enable", "unmute": "unmute", "help": "help"})],
    ),
    D(
        "group_switch.denied", "启用停用 没有权限", "common", "enable", "不是机器人管理员时的提示。",
        "⚠️ 只有机器人管理员可以启用或停用群。\n群主和管理员可以用 /{{ cmd.mute }} 静音机器人。", [V("cmd", "指令名 {mute}", {"mute": "mute"})],
    ),
    D("group_switch.private", "群开关 私聊", "common", "enable", "在私聊里发送时的提示。", "请在要设置的群里发送这条指令。"),
    D(
        "mute.result", "/mute 和 /unmute", "common", "mute", "静音或取消静音后的反馈。",
        "{% if level == 'all' %}🔇 已完全静音，机器人不会发送任何消息。\n发送 /{{ cmd.unmute }} 恢复。{% elif level == 'push' %}🔕 已停止主动推送，指令可正常使用。\n发送 /{{ cmd.unmute }} 恢复；完全静音请发送 /{{ cmd.mute }} all{% elif changed %}🔔 已取消静音，推送和指令已恢复。{% else %}当前未静音。{% endif %}",
        [V("level", "off 正常，push 不推送，all 不发送任何消息", "push"), V("changed", "有没有改变", True), V("cmd", "指令名 {mute, unmute}", {"mute": "mute", "unmute": "unmute"})],
    ),
    D(
        "mute.usage", "/mute 用法", "common", "mute", "参数写错时的提示。",
        "/{{ cmd.mute }}　停止主动推送，指令可正常使用\n/{{ cmd.mute }} all　不发送任何消息\n/{{ cmd.unmute }}　恢复", [V("cmd", "指令名 {mute, unmute}", {"mute": "mute", "unmute": "unmute"})],
    ),
    D("mute.denied", "/mute 没有权限", "common", "mute", "不是群主或管理员时的提示。", "⚠️ 只有群主和管理员可以静音机器人。"),
    D("bind.usage", "/bind 用法", "common", "bind", "还没有绑定时的提示。", "尚未绑定游戏 ID。\n发送 /bind 游戏ID，例如：/bind Steve\n绑定后可直接发送 /sb、/skill、/nw 查询自己。"),
    D("bind.ok", "/bind 成功", "common", "bind", "绑定成功。", "✅ 已绑定 {{ name }}{% if replaced %}，原绑定 {{ replaced|join('、') }} 已解除{% endif %}\n之后可直接发送 /sb、/skill、/nw 查询自己，无需输入玩家名。", [V("name", "玩家的真实 ID", "Steve"), V("replaced", "被替换的账号，没有时为空", ["XiaoMai"])]),
    D(
        "bind.show",
        "/bind 查看",
        "common",
        "bind",
        "没有写玩家名时，显示现在绑定的账号。",
        "当前绑定：{{ name }}{% if others %}\n其他绑定：{{ others|join('、') }}\n更换默认账号请发送 /bind 玩家名{% endif %}\n解除绑定：/unbind",
        [V("name", "默认账号", "Steve"), V("others", "其他绑定的账号", ["XiaoMai"])],
    ),
    D("bind.failed", "/bind 失败", "common", "bind", "绑定失败的原因。", "⚠️ 绑定失败：{{ error }}", [V("error", "原因", "玩家不存在：Stevei")]),
    D(
        "bind.removed",
        "/unbind 成功",
        "common",
        "unbind",
        "解除绑定成功。",
        "✅ 已解除绑定 {{ name }}{% if next %}\n当前默认账号：{{ next }}{% endif %}",
        [V("name", "解除的账号", "Steve"), V("next", "接下来默认使用的账号，没有时为空", "XiaoMai")],
    ),
    D("bind.none", "/unbind 没有绑定", "common", "unbind", "未找到要解除的绑定。", "{% if name %}未绑定 {{ name }}{% else %}尚未绑定游戏 ID{% endif %}", [V("name", "要解除的账号，没有写时为空", "")]),
    D("weblink.usage", "网页绑定用法", "common", "weblink", "没有填写验证码时的说明。", "发送 /weblink 加上验证码，例如：/weblink ABCD2345\n验证码在网站「账号绑定」页获取，10 分钟内有效。\n解除绑定：/weblink off"),
    D(
        "weblink.ok",
        "网页绑定成功",
        "common",
        "weblink",
        "QQ 成功绑定到网站账号。",
        "✅ 已将 QQ {{ qq }} 绑定到网站账号「{{ username }}」\n如非本人操作，请立即发送：/weblink off",
        [V("username", "网站用户名", "steve"), V("qq", "QQ 号", "123456789")],
    ),
    D("weblink.failed", "网页绑定失败", "common", "weblink", "验证码错误或过期。", "⚠️ {{ error }}，请在网站重新获取", [V("error", "原因", "验证码不正确或已过期")]),
    D("weblink.too_many", "网页绑定尝试过多", "common", "weblink", "短时间内尝试次数过多。", "⚠️ 尝试次数过多，请 10 分钟后再试"),
    D("weblink.unlinked", "网页绑定已解除", "common", "weblink", "解除 QQ 与网站账号的绑定。", "✅ 已解除和网站账号「{{ username }}」的绑定", [V("username", "网站用户名", "steve")]),
    D("weblink.none", "没有网页绑定", "common", "weblink", "当前 QQ 没有绑定网站账号。", "当前 QQ 没有绑定网站账号"),
    D(
        "common.error_not_found",
        "未找到 / 不存在提示",
        "common",
        "通用",
        "各查询指令在资源不存在（玩家/商品/记录等）时使用的错误文本。",
        "❌ {{ message }}",
        [V("message", "错误原因（来自接口或本地校验）", "玩家不存在或从未登录 Hypixel：Steve")],
    ),
    D(
        "common.error_failed",
        "查询失败提示",
        "common",
        "通用",
        "外部 API 超时/失败时的通用错误文本。",
        "⚠️ 查询失败：{{ message }}",
        [V("message", "错误原因", "Hypixel API 返回失败：Rate limit exceeded")],
    ),
    D(
        "common.error_param",
        "参数错误提示",
        "common",
        "通用",
        "指令参数格式错误时使用的错误文本。",
        "⚠️ 参数错误：{{ message }}",
        [V("message", "参数错误说明", "规则 ID 必须是数字")],
    ),
    D(
        "common.error_op",
        "操作失败提示",
        "common",
        "通用",
        "管理/写入类操作异常时的通用错误文本。",
        "⚠️ 操作失败：{{ message }}",
        [V("message", "错误说明", "数据库连接超时")],
    ),
    D(
        "common.admin_only",
        "仅管理员提示",
        "common",
        "通用",
        "普通用户尝试使用管理员指令时的回复。",
        "⛔ 权限不足，仅管理员可使用该指令。",
    ),
    D(
        "common.super_only",
        "仅超级管理员提示",
        "common",
        "通用",
        "非超级管理员（.env SUPERUSERS）尝试使用超管指令时的回复。",
        "⛔ 仅超级管理员可用。",
    ),
    D(
        "ping.ok",
        "/ping 回复",
        "common",
        "ping",
        "/ping（及别名 在吗）的回复文本。",
        "pong! 机器人连接正常 ✅",
    ),
    D(
        "ping.bare",
        "裸文本 ping 回复",
        "common",
        "ping",
        "不带斜杠直接发送 ping 时的回复；scene 为“私聊”或“群聊”。",
        "pong! {{ scene }}连接正常 ✅",
        [V("scene", "会话场景：私聊 / 群聊", "群聊")],
    ),
    D(
        "mc.usage",
        "/mc 用法",
        "common",
        "mc",
        "未提供玩家名时的用法提示。",
        "请指定要查询的玩家。\n· 查询玩家：/mc 玩家名\n· 查询自己：先发送 /bind 游戏ID，再发送 /mc",
    ),
    D(
        "mc.result",
        "/mc 查询结果",
        "common",
        "mc",
        "Minecraft 账号：UUID、历史 ID、皮肤和披风。",
        """🎮 {{ name }}
UUID：{{ uuid }}
皮肤：{{ {'slim': '纤细', 'default': '经典', 'classic': '经典'}.get(skin_model, '默认') }}
官方披风：{{ capes|selectattr('kind', 'equalto', 'official')|map(attribute='name')|join('、') or '无' }}{% if capes_note %}（{{ capes_note }}）{% endif %}
OptiFine 披风：{{ optifine }}{% if not history %}
曾用名：{{ '无' if history_known else '查询失败' }}{% else %}

历史 ID
{% for h in history %}{{ h.no }}. {{ h.name or '隐藏' }}{% if h.date %}（{{ h.date }}）{% endif %}
{% endfor %}{% endif %}

官方披风记录来自第三方网站：玩家佩戴过，且佩戴时被网站查询到，才会有记录，可能不完整。""",
        [
            V("name", "当前玩家名", "Steve"),
            V("uuid", "带横线的 UUID", "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8"),
            V("history", "历史 ID，新的在前面，每条含 no 编号 / name（玩家隐藏的为空）/ date。无名字时为空", samples.NAMES),
            V("history_known", "历史 ID 有没有查到", True),
            V("name_count", "一共有几个名字", len(samples.NAMES)),
            V("skin_model", "皮肤模型：classic / slim；默认皮肤时为空", "slim"),
            V("capes", "披风，每件含 name / active 正在用 / kind（official 或 optifine）", samples.CAPES),
            V("capes_note", "披风资料不完整时的说明", ""),
            V("optifine", "有没有 OptiFine 披风：有 / 没有 / 查询失败", "有"),
        ],
    ),
    D(
        "skin.usage",
        "/skin 用法",
        "common",
        "skin",
        "未提供玩家名时的用法提示。",
        "请指定要查询的玩家。\n· 查询玩家：/skin 玩家名\n· 查询自己：先发送 /bind 游戏ID，再发送 /skin",
    ),
    D(
        "skin.no_custom",
        "/skin 无自定义皮肤",
        "common",
        "skin",
        "玩家未设置自定义皮肤时的提示。",
        "{{ name }} 使用默认皮肤，没有可下载的皮肤文件",
        [V("name", "玩家的真实 ID", "Steve")],
    ),
    D(
        "skin.caption",
        "/skin 图片说明",
        "common",
        "skin",
        "文件发不出去、改成发图片时附带的文字。",
        "{{ name }} 的皮肤（文件发送失败，已改为图片）",
        [V("name", "查询的玩家名", "Steve")],
    ),
    D(
        "hypixel.usage",
        "/hypixel 用法",
        "hypixel",
        "hypixel",
        "未提供玩家名时的用法提示。",
        "请指定要查询的玩家。\n· 查询玩家：/hypixel 玩家名\n· 查询自己：先发送 /bind 游戏ID，再发送 /hypixel",
    ),
    D(
        "hypixel.result",
        "/hypixel 结果",
        "hypixel",
        "hypixel",
        "Hypixel 账号资料：在线状态、等级、成就、任务、公会等。",
        """{% if status == 'online' %}🟢 {{ player }} 在线{% if playing %}，当前游戏 {{ playing }}{% endif %}{% elif status == 'offline' %}🔴 {{ player }} 离线{% else %}⚪ {{ player }} 未公开在线状态{% endif %}
等级：{{ level }}
成就点数：{{ achievement_points|comma }}
完成任务：{{ quests|comma }}
完成挑战：{{ challenges|comma }}
声望：{{ karma|comma }}
公会：{% if guild %}{{ guild.name }}{% elif guild is none %}查询失败{% else %}无{% endif %}
赠送会员：{{ ranks_gifted|comma }}
每日奖励：连续 {{ reward_streak }} 天，最长 {{ reward_best }} 天
语言：{{ language or '未设置' }}
首次登录：{{ first_login or '查询失败' }}
最后登录：{{ last_login or '未公开' }}
最后登出：{{ last_logout or '未公开' }}""",
        [V(k, d, samples.HYPIXEL[k]) for k, d in [
            ("player", "玩家的真实 ID"), ("status", "online 在线 / offline 离线 / unknown 未公开"), ("playing", "当前游戏的游戏，离线时为空"), ("recent", "最近游戏游戏"),
            ("level", "Hypixel 等级"), ("level_pct", "这一级的进度百分比"), ("next_level", "下一级"), ("next_exp", "升级还需的经验"),
            ("first_login", "首次登录的时间"), ("last_login", "最后登录的时间"), ("last_logout", "最后登出的时间"),
            ("achievement_points", "成就点数"), ("quests", "完成任务的次数"), ("challenges", "完成挑战的次数"), ("karma", "人品"),
            ("ranks_gifted", "赠送会员的次数"), ("language", "游戏语言"), ("reward_streak", "每日奖励连续天数"), ("reward_best", "每日奖励最长连续天数"), ("reward_total", "每日奖励累计领取的次数"),
            ("guild", "公会：name / tag / rank / joined / members；没有公会时为空，查询失败时是 none"), ("discord", "玩家公开的 Discord"), ("cmd", "指令现在的名字，按 key 取：cmd.bedwars、cmd.skywars"),
        ]],
    ),
    D(
        "guild.usage",
        "/guild 用法",
        "hypixel",
        "guild",
        "未提供名称、也没有绑定时的用法提示。",
        "请指定玩家或公会。\n· 玩家所在的公会：/guild 玩家名\n· 按公会名查询：/guild 公会名\n· 查询自己：先发送 /bind 游戏ID，再发送 /guild",
    ),
    D(
        "guild.result",
        "/guild 结果",
        "hypixel",
        "guild",
        "公会资料，不含成员名单。",
        """🏰 {{ name }}{% if tag %} [{{ tag }}]{% endif %}
等级：{{ level }}（距下一级 {{ next_exp|comma }} 经验）
会长：{{ master or '查询失败' }}
成员：{{ count }}/125
创建时间：{{ created or '查询失败' }}
近 7 天经验：{{ week|comma }}{% if description %}
简介：{{ description }}{% endif %}{% if top %}

近 7 天经验最高{% for m in top %}
{{ m.no }}. {% if m.title_text %}{{ m.title_text }} {% endif %}{{ m.name or '名称查询失败' }}，{{ m.week|comma }}{% endfor %}{% endif %}

成员名单：{{ list }}
在线成员：{{ online }}""",
        _guild_vars("name", "tag", "tag_color", "description", "level", "level_pct", "next_exp", "exp", "created", "count", "joinable", "master", "preferred", "week", "days", "games", "ranks", "best_exp", "best_online", "best_wins", "top", "unread", "list", "online"),
    ),
    D(
        "guild.list",
        "/guild list 成员名单",
        "hypixel",
        "guild",
        "公会的全部成员，按职位分组。",
        """🏰 {{ name }}{% if tag %} [{{ tag }}]{% endif %} 成员（共 {{ count }} 人，数字为近 7 天经验）
{% for m in members %}{% if loop.changed(m.rank) %}
【{{ m.rank }}】
{% endif %}{% if m.title_text %}{{ m.title_text }} {% endif %}{{ m.name or '名称查询失败' }} {{ m.week|num if m.week else 0 }}
{% endfor %}""",
        _guild_vars("name", "tag", "tag_color", "count", "members", "unread"),
    ),
    D("guild.wait", "/guild list、online 读取中", "hypixel", "guild", "第一次读取成员较多的公会时先发送的提示。", "正在读取 {{ name }} 的 {{ count }} 名成员，约需 {{ seconds }} 秒。", [V("name", "公会名", "Peach Garden"), V("count", "成员数量", 96), V("seconds", "预计秒数", 48)]),
    D(
        "guild.online", "/guild online 在线成员", "hypixel", "guild", "只列出在线的成员，按正在玩的游戏排列。",
        """🏰 {{ name }}{% if tag %} [{{ tag }}]{% endif %} 在线 {{ members|length }}/{{ count }} 人
{% for m in members %}
· {% if m.title_text %}{{ m.title_text }} {% endif %}{{ m.name or '名称查询失败' }}{% if m.game %}　{{ m.game }}{% endif %}{% endfor %}{% if unchecked %}

{{ unchecked }} 人的在线状态尚未读取，稍后重新查询即可显示{% endif %}""",
        [
            *(V(k, _GUILD_VARS[k], samples.GUILD_ONLINE[k]) for k in ("name", "tag", "tag_color", "count", "unread")), V("unchecked", "还没有读到在线状态的人数", 1),
            V("members", "在线的成员 [{name, title_text 称号, game 正在玩的游戏, me}]", samples.GUILD_ONLINE["members"]),
        ],
    ),
    D("guildnw.mismatch", "/guild nw 没有密钥", "hypixel", "guild", "没有这个公会的 API key，或 key 无法使用。", "公会 API key 未匹配"),
    D(
        "guildnw.wait", "/guild nw 读取中", "hypixel", "guild", "需要读取成员时先发送的提示；正在计算时再次查询也用这一条。",
        "{% if busy %}正在计算 {{ name }} 的总资产，已完成 {{ done }}/{{ count }}，请稍后再查询{% else %}正在读取 {{ name }} 的 {{ count }} 名成员，约需 {{ minutes }} 分钟，完成后发送结果{% endif %}",
        [V("name", "公会名", "Peach Garden"), V("count", "需要读取的人数", 96), V("done", "已完成的人数", 0), V("minutes", "大约几分钟", 5), V("busy", "是不是已经在计算", False)],
    ),
    D(
        "guildnw.result", "/guild nw 公会总资产", "hypixel", "guild", "公会全部成员的总资产，由高到低。",
        """🏰 {{ name }}{% if tag %} [{{ tag }}]{% endif %} 的总资产
合计 {{ total|num }}，平均 {{ average|num }}（{{ read }}/{{ count }} 人）
{% for m in members %}
{{ m.no }}. {{ m.name or '名称查询失败' }} {{ m.networth|num }}{% if m.closed %}（未开放物品栏 API）{% endif %}{% endfor %}

不含博物馆和装饰品{% if empty %}
{{ empty }} 人没有 SkyBlock 存档{% endif %}{% if failed %}
{{ failed }} 人读取失败，重新查询时再次读取{% endif %}""",
        [
            *(V(k, _GUILD_VARS[k], samples.GUILD_NETWORTH[k]) for k in ("name", "tag", "tag_color", "count")), V("total", "合计，同一合作存档的银行只算一次", samples.GUILD_NETWORTH["total"]), V("average", "平均每人", samples.GUILD_NETWORTH["average"]),
            V("read", "计入的人数", 5), V("failed", "读取失败的人数", 1), V("empty", "没有存档的人数", 1), V("closed", "没有开放物品栏 API 的人数", 1), V("data_time", "最早一名成员的读取时间", "2026-12-28 09:12:40"),
            V("members", "成员，由高到低 [{no, name, title_text 称号, networth, profile 存档名, sb_level, closed 未开放物品栏 API, me}]", samples.GUILD_NETWORTH["members"]),
        ],
    ),
    D(
        "stats.usage",
        "小游戏 用法",
        "hypixel",
        "bw / sw / …",
        "未提供玩家名时的用法提示。",
        "请指定要查询的玩家。\n· 查询玩家：/{{ word }} 玩家名\n· 查询自己：先发送 /bind 游戏ID，再发送 /{{ word }}",
        [V("word", "这个小游戏的指令", "bw")],
    ),
    D(
        "stats.empty",
        "小游戏 无记录",
        "hypixel",
        "bw / sw / …",
        "玩家暂无该游戏的记录时的回复。",
        "{{ player }} 暂无 {{ game }} 的记录",
        [V("player", "玩家的真实 ID", "Steve"), V("game", "游戏名称", "疯狂战墙 Crazy Walls"), V("key", "游戏编号，决定标题的背景", "crazywalls")],
    ),
    D(
        "stats.result",
        "小游戏 数据",
        "hypixel",
        "bw / sw / …",
        "一个 Hypixel 小游戏的详细数据。",
        """🎮 {{ player }} 的{{ game }}{% if level %}
{{ level.name }}：{{ level.value }}（{{ level.left }}）{% endif %}
{% for v in versus %}
{{ v.win }} {{ v.got }}，{{ v.lose }} {{ v.lost }}，比率 {{ v.ratio }}{% endfor %}
{% for s in stats %}
{{ s.name }}：{{ s.value }}{% endfor %}{% for g in groups %}

{{ g.title }}
{% for s in g.stats %}{{ s.name }} {{ s.value }}{% if not loop.last %}，{% endif %}{% endfor %}{% endfor %}""",
        [V(k, d, samples.STATS_GAME[k]) for k, d in [
            ("player", "玩家的真实 ID"), ("game", "游戏名称"), ("key", "游戏编号，决定标题的背景"), ("icon", "图标编号"), ("level", "等级 / 段位：name / value / pct / left / right，没有时为空"),
            ("versus", "成对的数据：win / lose 名称，got / lost 数值，ratio 比率，next 比率提高 0.01 还要几次"), ("stats", "其他数据：name / value"),
            ("groups", "分组的数据：title / stats"), ("modes", "模式数据的表格：columns / rows / more 没列出的数量"),
        ]],
    ),
    D(
        "counts.result",
        "/online 在线人数",
        "hypixel",
        "online",
        "Hypixel 全服和每个游戏的在线人数。",
        """🌐 Hypixel 在线 {{ total|comma }} 人

{% for g in games %}· {{ g.name }}：{{ g.players|comma }}
{% endfor %}{% if places %}
大厅和其他
{% for g in places %}· {{ g.name }}：{{ g.players|comma }}
{% endfor %}{% endif %}""",
        [
            V("total", "全服总在线人数", samples.COUNTS["total"]),
            V("games", "全部游戏，由多到少，每条含 name / players / icon", samples.COUNTS["games"]),
            V("places", "大厅、挂机等不是游戏的地方，格式同 games", samples.COUNTS["places"]),
        ],
    ),
]
