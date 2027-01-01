"""默认输出模板：好友申请、群邀请和入群申请。"""

from __future__ import annotations

from app.services.output_system.schema import D, V

_ITEM = {"id": 12, "kind": "invite", "qq": "123456789", "nickname": "小明", "group_id": "987654321", "group_name": "SkyBlock 交流", "comment": "", "status": "pending", "error": "", "handled_by": ""}
_FRIEND = {**_ITEM, "id": 13, "kind": "friend", "group_id": "", "group_name": "", "comment": "想查询数据"}
_FIELDS = "{id, kind, qq, nickname, group_id, group_name, comment, status, error}，kind 是 friend（加好友）、invite（邀请机器人进群）、join（申请入群），status 是 pending（等待处理）、expected（已预先同意）、approved（已同意）"
_CMD = V("cmd", "指令名 {acceptfriend, acceptgroup, joingroup, disable}", {k: k for k in ("acceptfriend", "acceptgroup", "joingroup", "disable")})
_NAMES = """{% macro person(i) %}{{ i.nickname ~ '（' ~ i.qq ~ '）' if i.nickname else i.qq }}{% endmacro %}{% macro place(i) %}{{ i.group_name ~ '（' ~ i.group_id ~ '）' if i.group_name else i.group_id }}{% endmacro %}{% macro title(i) %}{% if i.kind == 'friend' %}好友 {{ person(i) }}{% elif i.kind == 'join' %}{{ person(i) }} 申请加入群 {{ place(i) }}{% else %}群 {{ place(i) }}{% if i.qq %}，邀请人 {{ person(i) }}{% endif %}{% endif %}{% endmacro %}"""

DEFS: list[dict] = [
    D(
        "requests.notice", "申请通知", "updates", "acceptfriend", "有申请等待处理，或预先同意的申请已通过时，私聊发给超级管理员。",
        _NAMES + """{% if item.status == 'approved' %}✅ 已按预先同意通过
{{ title(item) }}{% else %}📨 {{ {'friend': '好友申请', 'invite': '群邀请', 'join': '入群申请'}[item.kind] }} #{{ item.id }}
{{ title(item) }}{% if item.comment %}
留言：{{ item.comment }}{% endif %}{% if item.error %}
⚠️ 自动同意失败：{{ item.error }}{% endif %}

{% set name = cmd.acceptfriend if item.kind == 'friend' else cmd.acceptgroup %}同意：/{{ name }} {{ item.id }}
拒绝：/{{ name }} {{ item.id }} no{% endif %}""",
        [V("item", f"申请 {_FIELDS}", _ITEM), _CMD],
    ),
    D(
        "requests.list", "待处理的申请", "updates", "acceptfriend", "/acceptfriend、/acceptgroup 不写编号，或编号不能确定是哪一条时。",
        _NAMES + """{% if asked and not items %}没有找到等待处理的申请：{{ asked }}{% elif not items %}没有等待处理的{{ '加群' if group else '好友' }}申请{% else %}📨 {{ '加群' if group else '好友' }}申请
{% for i in items %}#{{ i.id }} {{ title(i) }}{% if i.status == 'expected' %}（已预先同意，等待对方申请）{% elif i.comment %}
  留言：{{ i.comment }}{% endif %}
{% endfor %}
同意：/{{ cmd }} <编号>
拒绝或取消：/{{ cmd }} <编号> no
全部同意：/{{ cmd }} all{% endif %}""",
        [V("items", f"申请列表 [{_FIELDS}]", [_FRIEND]), V("asked", "查找的号码，没有时为空", ""), V("cmd", "指令名", "acceptfriend"), V("group", "是不是加群申请", False)],
    ),
    D(
        "requests.done", "申请处理结果", "updates", "acceptfriend", "同意或拒绝申请之后的回复。",
        _NAMES + """{% for i in items %}{% if i.error %}⚠️ #{{ i.id }} {{ title(i) }}
处理失败：{{ i.error }}{% else %}{{ '✅ 已同意' if approve else '已拒绝' }} #{{ i.id }} {{ title(i) }}{% if approve and i.kind == 'invite' %}
该群已启用{% endif %}{% endif %}{% if not loop.last %}
{% endif %}{% endfor %}""",
        [V("items", f"申请列表 [{_FIELDS}]，error 是失败原因", [_ITEM]), V("approve", "同意还是拒绝", True)],
    ),
    D(
        "requests.usage", "处理申请的用法", "updates", "acceptfriend", "/acceptfriend、/acceptgroup 参数不对时。",
        "用法：\n/{{ cmd }}：查看等待处理的申请\n/{{ cmd }} <编号或{{ '群号' if group else 'QQ号' }}>：同意\n/{{ cmd }} <编号> no：拒绝\n/{{ cmd }} all：全部同意",
        [V("cmd", "指令名", "acceptfriend"), V("group", "是不是加群申请", False)],
    ),
    D(
        "requests.add_usage", "加好友和加群的用法", "updates", "addfriend", "/addfriend、/joingroup 参数不对时。",
        "用法：/{{ cmd }} <{{ '群号' if group else 'QQ号' }}>",
        [V("cmd", "指令名", "addfriend"), V("group", "是不是加群", False)],
    ),
    D(
        "requests.added", "加好友和加群的结果", "updates", "addfriend", "/addfriend、/joingroup 之后的回复。",
        """{% if state == 'already' %}{{ '机器人已在群 ' ~ target ~ ' 内，该群已启用' if group else target ~ ' 已经是好友' }}{% elif state == 'approved' %}✅ 已同意{{ '群 ' ~ target ~ ' 的邀请，该群已启用' if group else ' ' ~ target ~ ' 的好友申请' }}{% else %}✅ 已预先同意{{ '群' if group else '' }} {{ target }}
机器人不能主动{{ '申请加群' if group else '添加好友' }}，请让{{ '群成员邀请机器人进群' if group else '对方添加机器人为好友' }}，收到后自动通过。
机器人 QQ：{{ bot_qq }}{% endif %}""",
        [V("state", "already（已经是好友或已在群内）、approved（同意了已有的申请）、expected（等待对方申请）", "expected"), V("target", "QQ 号或群号", "123456789"), V("bot_qq", "机器人的 QQ 号", "10000"), V("group", "是不是加群", False)],
    ),
    D("requests.private", "请在私聊使用", "updates", "acceptfriend", "在群里使用处理申请的指令时。", "请在私聊中使用该指令。"),
    D("requests.friend_welcome", "好友欢迎词", "updates", "acceptfriend", "同意好友申请后，发给对方的使用说明。", "你好，这里是 SkyBlock 查询机器人。\n发送 /bind <游戏ID> 绑定账号\n发送 /help 查看全部指令"),
    D(
        "requests.joined", "机器人被直接拉进群", "updates", "joingroup", "没有经过同意就进了群时，私聊发给超级管理员。人数较少的群可以直接拉人。",
        """📥 机器人已被拉入群 {{ group_name ~ '（' ~ group_id ~ '）' if group_name else group_id }}{% if qq %}
操作人：{{ qq }}{% endif %}
{% if enabled %}该群目前可以使用机器人。停用：在群内发送 /{{ cmd.disable }}{% else %}该群目前未启用。启用：/{{ cmd.joingroup }} {{ group_id }}{% endif %}""",
        [V("group_id", "群号", "987654321"), V("group_name", "群名，读不到时为空", "SkyBlock 交流"), V("qq", "操作人，读不到时为空", "123456789"), V("enabled", "该群能不能使用机器人", False), _CMD],
    ),
    D(
        "requests.left", "机器人离开群", "updates", "joingroup", "机器人被移出群、退群或群解散时，私聊发给超级管理员。",
        """📤 机器人已不在群 {{ group_name ~ '（' ~ group_id ~ '）' if group_name else group_id }}{% if qq %}
操作人：{{ qq }}{% endif %}
已停用该群，不再推送消息。""",
        [V("group_id", "群号", "987654321"), V("group_name", "群名，没有时为空", "SkyBlock 交流"), V("qq", "操作人，读不到时为空", "123456789"), _CMD],
    ),
]  # fmt: skip
