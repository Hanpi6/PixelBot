import { api, badge, button, can, confirmDialog, definePage, empty, facts, fmtDuration, fmtTime, h, meter, section, table, timeEl, toast } from '@admin/core';

const sec = v => Number(v).toFixed(2);
const restart = (service, name, ctx) => button(`重启${name}`, async () => {
  if (!await confirmDialog({ title: `重启${name}？`, body: service === 'bot' ? '大约 10 秒内机器人不会回复消息。' : '后台会断开几秒，之后刷新页面即可。', confirm: '重启' })) return;
  const r = await api('/api/admin/system/restart', { method: 'POST', body: { service } }); toast(r.note || '正在重启'); setTimeout(() => ctx.refresh(true), 12000);
});
export default definePage({
  id: 'system', title: '运行状态', group: '系统', order: 10, keywords: '重启 cpu 内存 流量 缓存',
  desc: '程序、服务器、流量和缓存。',
  alerts: async () => {
    const d = await api('/api/admin/system/status'), s = d.system, out = [], used = d.bot.traffic?.total_mb, max = Number(d.budget_mb_per_day);
    if (s.disk_percent >= 90) out.push({ tone: 'bad', text: `磁盘快满了，已用 ${s.disk_percent}%`, detail: '可以在「数据库」清理旧数据和备份。', id: 'db' });
    if (s.memory_percent >= 92) out.push({ tone: 'warn', text: `内存紧张，已用 ${s.memory_percent}%`, id: 'system' });
    if (max > 0 && used >= max) out.push({ tone: 'warn', text: '今天的流量已用完，后台检查已暂停', detail: `已用 ${used} MB，上限 ${max} MB。手动查询不受影响。`, id: 'settings' });
    return out;
  },
  actions: ctx => can('super_admin') && [restart('web', '后台', ctx), restart('bot', '机器人', ctx)],
  async render(ctx) {
    if (!ctx.state.timer) { ctx.state.timer = true; ctx.every(15000); }
    const d = await api('/api/admin/system/status'), { web, bot, system: s, cache: c } = d;
    const apis = Object.entries(bot.traffic?.by_api || {}).map(([name, v]) => ({ name, ...v })).sort((a, b) => b.mb - a.mb), top = Math.max(0.01, ...apis.map(a => a.mb)), max = Number(d.budget_mb_per_day);
    const clear = async (scope, prefix) => { const r = await api('/api/admin/system/cache/clear', { method: 'POST', body: { scope, prefix } }); await ctx.refresh(); return `已清理 ${r.deleted} 条缓存`; };
    return [
      h('div', { class: 'columns' },
        section('机器人', { actions: bot.online ? badge('运行中', 'ok') : badge('没有响应', 'bad') }, facts([['启动时间', fmtTime(bot.started_at)], ['最近响应', bot.heartbeat_age_seconds == null ? '从未' : `${Math.round(bot.heartbeat_age_seconds)} 秒前`], ['定时任务', `${bot.jobs_count} 个`], ['等待执行的操作', d.pending_task_requests], ['进程号', bot.pid]])),
        section('管理后台', { actions: badge('运行中', 'ok') }, facts([['占用内存', `${web.rss_mb} MB`], ['环境', web.app_env], ['自动重启', web.systemd ? '已启用' : '未启用'], ['进程号', web.pid], ['SkyCrypt', d.skycrypt.available ? `可用，缓存 ${fmtDuration(d.skycrypt.cache_ttl)}` : d.skycrypt.configured ? '已关闭' : '没有设置密钥']]))),
      section('指令耗时', { hint: '最近 50 次，单位是秒，重启机器人后重新记录' }, table({ rows: bot.commands, pageSize: 10, emptyState: empty('还没有记录'), columns: [
        { label: '时间', render: r => timeEl(r.at) }, { label: '指令', render: r => r.command }, { label: '总共', class: 'num', render: r => r.total >= 3 ? badge(sec(r.total), 'warn') : sec(r.total) },
        { label: '取资料', class: 'num', render: r => sec(r.data) }, { label: '图标和头像', class: 'num', render: r => sec(r.icons) }, { label: '画图', class: 'num', render: r => sec(r.draw) }, { label: '发送', class: 'num', render: r => sec(r.send) },
        { label: '最慢的网站', render: r => r.site ? `${r.site} ${sec(r.site_seconds)}` : '—' }, { label: '收到消息前', class: 'num', render: r => `${r.delay}` },
      ] })),
      section('服务器', { hint: s.load_avg && `负载 ${s.load_avg.map(x => x.toFixed(2)).join('、')}` }, h('div', { class: 'meters' }, meter('CPU', s.cpu_percent), meter('内存', s.memory_percent, `${Math.round(s.memory_used_mb)} / ${Math.round(s.memory_total_mb)} MB`), meter('磁盘', s.disk_percent, `${s.disk_used_gb} / ${s.disk_total_gb} GB`))),
      section('今天的流量', { hint: bot.traffic ? `机器人共用了 ${bot.traffic.total_mb} MB${max > 0 ? `，每日上限 ${max} MB` : '，没有设置上限'}` : null }, table({ rows: apis, emptyState: empty('今天还没有流量记录'), columns: [{ label: '来源', render: a => a.name }, { label: '请求', class: 'num', render: a => a.requests }, { label: '流量', class: 'num', render: a => `${a.mb} MB` }, { label: '占比', class: 'wide', render: a => h('div', { class: 'bar', 'aria-hidden': 'true', style: 'width:100%' }, h('i', { style: `width:${a.mb / top * 100}%` })) }] })),
      section('缓存', { hint: `${c.keys} 条，${c.mb} MB，其中 ${c.expired} 条已过期`, actions: can('admin') && [button('清理过期缓存', async () => toast(await clear('expired'))), button('清空全部缓存', async () => { if (await confirmDialog({ title: '清空全部缓存？', body: '不会影响设置和绑定，但接下来的查询会变慢，流量也会增加。', confirm: '清空', danger: true })) toast(await clear('all')); }, { kind: 'danger-text' })] },
        table({ rows: Object.entries(c.prefixes || {}).map(([name, v]) => ({ name, ...v })).sort((a, b) => b.bytes - a.bytes), emptyState: empty('没有缓存'), columns: [{ label: '类别', render: p => p.name }, { label: '条数', class: 'num', render: p => p.keys }, { label: '大小', class: 'num', render: p => `${(p.bytes / 1048576).toFixed(2)} MB` }], actions: can('admin') ? p => [button('清理', async () => toast(await clear('prefix', `${p.name}:`)), { kind: 'small' })] : null })),
    ];
  },
});
