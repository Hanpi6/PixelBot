"""默认输出模板：市长查询 / 特殊市长轮换 / 选举推送。"""

from __future__ import annotations

from app.gamedata import load
from app.services.output_system.schema import D, V



def _candidate(rank: int, name: str, votes: int, pct: float, *perks: str) -> dict:
    return {"rank": rank, "name": name, "votes": votes, "votes_text": f"{votes:,}", "pct": pct, "pct_text": f"{pct}%", "is_leader": rank == 1, "perks": [{"name": p, "description": ""} for p in perks]}


CANDIDATES_SAMPLE = [
    _candidate(1, "Paul", 417787, 69.6, "EZPZ", "Marauder", "Benediction"), _candidate(2, "Diana", 121300, 20.2, "Mythological Ritual"), _candidate(3, "Marina", 61200, 10.2, "Double Trouble", "Fishing Festival"),
]  # fmt: skip


def _special(year: int, name: str, opens: str, closes: str, wait: str, **more: object) -> dict:
    perks = [{"name": n, "description": d} for n, d in load("mayors")["special"]["perks"].get(name, [])]
    return {
        "year": year, "name": name, "known": bool(perks), "description": "、".join(p["name"] for p in perks), "perks": perks, "open_text": opens, "close_text": closes,
        "wait_text": wait, "takes_office_text": f"SkyBlock 第 {year + 1} 年", "is_next": False, "is_ongoing": False, **more,
    }  # fmt: skip


SPECIAL_SAMPLE = _special(536, "Derpy", "2027-01-07 18:15:26", "2027-01-11 15:15:26", "10 天 8 小时 17 分 36 秒", is_next=True)
SPECIALS_SAMPLE = [
    SPECIAL_SAMPLE, _special(544, "Jerry", "2027-02-18 02:15:26", "2027-02-21 23:15:26", "51 天 16 小时 17 分 36 秒"),
    _special(552, "未公布", "2027-03-31 10:15:26", "2027-04-04 07:15:26", "93 天 0 小时 17 分 36 秒"), _special(560, "Derpy", "2027-05-11 18:15:26", "2027-05-15 15:15:26", "134 天 8 小时 17 分 36 秒"),
]  # fmt: skip


DEFS = [
    D(
        "mayor.usage",
        "/mayor 用法",
        "mayor",
        "mayor",
        "参数非法或需要提示时的用法。",
        "/mayor　查看现任市长和选举\n/mayor notify on　新市长当选时在此通知\n/mayor notify off　停止通知\n/sm　查看特殊市长的时间",
    ),
    D(
        "mayor.result",
        "/mayor 查询结果",
        "mayor",
        "mayor",
        "当前市长 Perk/部长/任期、进行中选举的候选人得票与占比、下一位特殊市长及出现时间。",
        """👑 现任市长：{{ mayor_name }}
任期到 {{ term_end_text }}
{% for p in perks %}
· {{ p.name }}
  {{ p.description }}{% endfor %}{% if minister %}

🤝 部长：{{ minister.name }}
· {{ minister.perk_name }}
  {{ minister.perk_description }}{% endif %}
{% if candidates %}
📊 第 {{ election_year }} 年选举（{{ election_status_text }}）
{% for c in candidates %}{{ c.rank }}. {{ c.name }}：{{ c.pct_text }}（{{ c.votes_text }} 票）
{% endfor %}{% endif %}{% if next_special %}
🌟 下一位特殊市长：{{ next_special.name }}
{{ next_special.open_text }} 开始参选{% endif %}""",
        [
            V("calendar_text", "当前时间与 SkyBlock 日历", "2026-12-24 00:40:26 · SkyBlock 第 533 年 · Autumn 20 07:56"),
            V("mayor_name", "当前市长名称", "Paul"),
            V("mayor_key", "当前市长内部 key（小写，如 paul）", "paul"),
            V("elected_year", "当选时的选举年份", 532),
            V("minister", "部长 {name, perk_name, perk_description} 或空", {"name": "Diana", "perk_name": "Mythological Ritual", "perk_description": "Minister Diana will sell the Griffin Pet..."}),
            V("perks", "当前市长 Perk 列表 [{name, description}]", [{"name": "Marauder", "description": "Dungeon reward chests are 20% cheaper."}, {"name": "EZPZ", "description": "Gain 10 bonus score on dungeon runs."}]),
            V("term_start_text", "就任时间", "2026-12-21 23:15:26"),
            V("term_left_text", "任期还剩多久", "2 天 2 小时 17 分 36 秒"),
            V("term_pct", "任期过了百分之几（数值）", 59.0),
            V("open_pct", "选举开始的时间在任期的百分之几（数值）", 26.6),
            V("election_open_text", "选举开始时间", "2026-12-23 08:15:26"),
            V("election_open", "选举是否正在进行", True),
            V("election_wait_text", "距离选举结束（未开始时是距离开始）多久", "2 天 2 小时 17 分 36 秒"),
            V("last_candidates", "上一次选举的票数，内容和 candidates 相同", CANDIDATES_SAMPLE),
            V("last_votes_text", "上一次选举的总票数（带千分位）", "600,287"),
            V("term_end_text", "当前任期结束/新市长就任时间", "2026-12-27 03:15:26"),
            V("election_year", "当前/最近一次选举年份", 533),
            V("election_status_text", "选举状态描述", "进行中，截止 2026-12-27 03:15:26"),
            V("candidates", "候选人得票列表 [{rank, name, votes, votes_text, pct, pct_text, is_leader, perks}]", CANDIDATES_SAMPLE),
            V("total_votes", "总票数（数值）", 600287),
            V("total_votes_text", "总票数（带千分位）", "600,287"),
            V("updated_at_text", "数据更新时间", "2026-12-24 00:38:26"),
            V("next_special", "下一位特殊市长信息", SPECIAL_SAMPLE),
        ],
        extra_sample={"next_special": SPECIAL_SAMPLE},
    ),
    D(
        "sm.result",
        "/sm 特殊市长轮换",
        "mayor",
        "sm",
        "特殊市长轮换规则、接下来几位特殊市长及出现/就任时间。",
        """🌟 后续特殊市长
{% for s in specials %}
{% if s.known %}{{ s.name }}{% else %}人选未公布{% endif %}（第 {{ s.year }} 年）{% if s.is_ongoing %} 正在参选{% elif s.is_next %} 下一位{% endif %}
· 参选：{{ s.open_text }}
· 就任：{{ s.close_text }}
{% endfor %}
每 8 个 SkyBlock 年出现一位，投票胜出后当选。Scorpius 已不再参选。时间为推算值，以游戏内为准。""",
        [
            V("calendar_text", "当前时间与 SkyBlock 日历", "2026-12-24 00:40:26 · SkyBlock 第 533 年 · Autumn 20 07:56"),
            V("sb_year", "当前 SkyBlock 年份（数值）", 533),
            V("specials", "后续特殊市长列表 [{year, name, known, description, perks, open_text, close_text, wait_text, takes_office_text, is_next, is_ongoing}]", SPECIALS_SAMPLE),
        ],
    ),
    D(
        "mayor.notify_usage",
        "/mayor notify 用法",
        "mayor",
        "mayor",
        "notify 子命令参数非法或需要提示时的用法。",
        "/mayor notify on　新市长当选时在此通知\n/mayor notify off　停止通知\n/mayor notify status　查看当前状态",
    ),
    D(
        "mayor.notify_denied",
        "/mayor notify 无权限",
        "mayor",
        "mayor",
        "非群管理员/群主且非机器人管理员尝试修改群推送开关时的回复。",
        "⛔ 只有群主、群管理员或机器人管理员可以修改。",
    ),
    D(
        "mayor.notify_on",
        "/mayor notify 开启",
        "mayor",
        "mayor",
        "开启本会话选举结果推送后的反馈。",
        "✅ 新市长当选时将通知本{{ target_label }}。",
        [V("target_label", "群 / 私聊", "群")],
    ),
    D(
        "mayor.notify_off",
        "/mayor notify 关闭",
        "mayor",
        "mayor",
        "关闭本会话选举结果推送后的反馈。",
        "✅ 已停止通知本{{ target_label }}。",
        [V("target_label", "群 / 私聊", "群")],
    ),
    D(
        "mayor.notify_status",
        "/mayor notify 状态",
        "mayor",
        "mayor",
        "查看本会话选举推送开关状态。",
        """市长当选通知：{{ '已开启' if enabled else '未开启，发送 /mayor notify on 开启' }}{% if not global_enabled %}
管理员已关闭全部市长通知{% endif %}""",
        [
            V("target_label", "群 / 私聊", "群"),
            V("enabled", "本会话是否开启", True),
            V("global_enabled", "全局总开关是否开启", True),
        ],
    ),
    D(
        "mayor.push",
        "选举结果主动推送",
        "mayor",
        "mayor",
        "新市长当选（选举结果确认）后推送到订阅群/目标的消息正文；也用于后台“测试推送当前结果”。",
        """👑 新市长：{{ mayor_name }}{% if candidates %}（得票 {{ candidates[0].pct_text }}）{% endif %}
{% for p in perks %}
· {{ p.name }}
  {{ p.description }}{% endfor %}{% if minister %}

🤝 部长：{{ minister.name }}
· {{ minister.perk_name }}
  {{ minister.perk_description }}{% endif %}""",
        [
            V("mayor_name", "当选市长名称", "Paul"),
            V("elected_year", "当选时的选举年份", 533),
            V("perks", "当选市长 Perk 列表 [{name, description}]", [{"name": "Marauder", "description": "Dungeon reward chests are 20% cheaper."}, {"name": "EZPZ", "description": "Gain 10 bonus score on dungeon runs."}]),
            V("minister", "部长 {name, perk_name, perk_description} 或空", None),
            V("candidates", "最终得票列表 [{rank, name, votes_text, pct_text}]", CANDIDATES_SAMPLE),
            V("next_special", "下一位特殊市长信息（可空）", SPECIAL_SAMPLE),
        ],
        extra_sample={"next_special": SPECIAL_SAMPLE},
    ),
]
