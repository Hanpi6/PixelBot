import { api, badge, button, definePage, empty, fmtAgo, h, meter, section, timeEl } from '@admin/core';

// 16×16 像素图标：每个字符是一格，颜色见 INK
const INK = { g: '#5aa35f', G: '#3c7d45', b: '#8a6240', B: '#6a4a2f', w: '#f4f7f9', s: '#8fa1ae', S: '#5d707e', r: '#c8453a', y: '#e3b341', c: '#5fa8c9', C: '#38799a' };
const ICONS = {
  web: ['................', '.SSSSSSSSSSSSSS.', '.SrSySgSSSSSSSS.', '.SSSSSSSSSSSSSS.', '.SwwwwwwwwwwwwS.', '.SwccccwwwwwwwS.', '.SwccccwssssswS.', '.SwccccwwwwwwwS.', '.SwccccwsssswwS.', '.SwwwwwwwwwwwwS.', '.SwggggggggwwwS.', '.SwwwwwwwwwwwwS.', '.SSSSSSSSSSSSSS.', '................', '................', '................'],
  bot: ['................', '.......yy.......', '.......SS.......', '...ssssssssss...', '..sssssssssssS..', '..sCCCssssCCCS..', '..sCwCssssCwCS..', '..sCCCssssCCCS..', '..sssssssssssS..', '..ssrrrrrrrrsS..', '..sssssssssssS..', '...SSSSSSSSSS...', '.....gggggg.....', '....gGGGGGGg....', '....gGGGGGGg....', '................'],
  link: ['................', '...yy......yy...', '...yy......yy...', '...yy......yy...', '..bbbbbbbbbbbb..', '..bbbbbbbbbbbB..', '..bbbbbbbbbbbB..', '...bbbbbbbbbB...', '....bbbbbbbB....', '.....BBBBBB.....', '.......ss.......', '.......ss.......', '.......ssss.....', '..........ss....', '..........ss....', '................'],
  chat: ['................', '.cccccccccccc...', 'cccccccccccccC..', 'ccwwwwwwwwwccC..', 'cccccccccccccC..', 'ccwwwwwwwccccC..', 'cccccccccccccC..', '.CCcccCCCCCCC...', '...ccC..........', '...cC..ggggggg..', '...C..ggggggggG.', '......gwwwwwggG.', '......ggggggggG.', '.......GGGGggG..', '...........gG...', '............G...'],
};
function icon(name) {
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16'); svg.setAttribute('aria-hidden', 'true');
  ICONS[name].forEach((row, y) => [...row].forEach((ch, x) => {
    if (!INK[ch]) return;
    const r = document.createElementNS(NS, 'rect');
    for (const [k, v] of Object.entries({ x, y, width: 1, height: 1, fill: INK[ch] })) r.setAttribute(k, v);
    svg.append(r);
  }));
  return svg;
}
const link = (name, title, state, text) => h('div', { class: `link ${state}` }, h('div', { class: 'slot' }, icon(name)), h('b', null, title), h('span', null, text));

export default definePage({
  id: 'overview', title: '概览', order: 0, keywords: '首页 状态 dashboard',
  actions: ctx => button('刷新', () => { ctx.state.found = null; return ctx.refresh(); }),
  async render(ctx) {
    if (!ctx.state.timer) { ctx.state.timer = true; ctx.every(20000); }
    // 状态每 20 秒更新；各页面的检查要多查几张表，2 分钟一次就够
    const st = ctx.state, sources = ctx.pages.filter(p => p.alerts), stale = !st.found || Date.now() - st.checkedAt > 120000;
    const [data, sys, dash, found] = await Promise.all([
      api('/api/admin/overview'), api('/api/admin/system/status'), api('/api/dashboard/status'),
      stale ? Promise.all(sources.map(p => p.alerts().catch(e => [{ tone: 'warn', text: `无法检查「${p.title}」`, detail: e.message, id: p.id }]))) : st.found,
    ]);
    const bot = sys.bot || {}, nn = dash.neronet || {}, platforms = bot.platforms || { qq: '' }, useQQ = 'qq' in platforms;
    // 用 NapCat 等其他 OneBot 程序时读不到 NeroNet 的状态，以机器人有没有连上为准
    const nnUp = !!nn.version || nn.ready || nn.native_connected, other = !nnUp && bot.online && !!platforms.qq;
    const extra = Object.entries({ discord: 'Discord', bridge: '通用接口' }).filter(([k]) => k in platforms);
    const chain = [
      link('web', '管理后台', 'ok', '运行中'),
      link('bot', '机器人程序', bot.online ? 'ok' : 'bad', bot.online ? `${Math.round(bot.heartbeat_age_seconds)} 秒前有响应` : bot.ts ? `${fmtAgo(bot.ts)}失去响应` : '从未启动过'),
      useQQ && link('link', other ? 'OneBot' : 'NeroNet', nnUp || other ? 'ok' : 'bad', nnUp || other ? '已连接' : '没有响应'),
      useQQ && link('chat', 'QQ 账号', other || nn.ready && nn.account_bound ? 'ok' : nnUp ? 'bad' : 'unknown', other || nn.ready && nn.account_bound ? '可以收发消息' : !nnUp ? '等待 NeroNet' : nn.account_bound ? '已登录，尚未就绪' : '没有登录'),
      extra.map(([k, title]) => link('link', title, bot.online && platforms[k] ? 'ok' : 'bad', bot.online && platforms[k] ? '已连接' : '没有连接')),
    ];
    if (stale) { st.found = found; st.checkedAt = Date.now(); }
    const alerts = found.flat().sort((a, b) => Number(b.tone === 'bad') - Number(a.tone === 'bad'));
    if (useQQ && !nnUp && !other) alerts.unshift({ tone: 'bad', text: 'NeroNet 没有响应，机器人无法收发消息', detail: '在服务器上检查 NeroNet 是否在运行，恢复后机器人会自动重连。' });
    else if (useQQ && !other && !nn.account_bound) alerts.unshift({ tone: 'bad', text: 'QQ 没有登录', detail: '在 NeroNet 里重新扫码登录。' });
    for (const [k, title] of extra) if (bot.online && !platforms[k]) alerts.unshift({ tone: 'bad', text: `${title}${k === 'discord' ? ' ' : ''}没有连接`, detail: k === 'bridge' ? '在 AstrBot 等框架里检查插件是否启用、地址和 Token 是否正确。' : '检查 DISCORD_TOKEN，以及服务器能否访问 Discord。', id: 'system' });
    if (!bot.online) alerts.unshift({ tone: 'bad', text: '机器人程序没有运行', detail: '在服务器上执行 systemctl status qqbot-bot 查看原因。', id: 'system' });
    const s = sys.system || {}, n = data.notifications, m = data.monitor, subs = data.subscriptions;
    const count = (id, value, label) => h('a', { href: `#/${id}` }, h('b', null, value), h('span', null, label));
    return [
      h('div', { class: 'chain', role: 'group', 'aria-label': '消息链路状态' }, chain),
      section('需要处理', {}, alerts.length
        ? h('ul', { class: 'alerts' }, alerts.map(a => h('li', null, badge(a.tone === 'bad' ? '故障' : '注意', a.tone), h('div', null, a.text, a.detail && h('small', null, a.detail)), a.id && button('去处理', () => ctx.go(a.id, a.params), { kind: 'small' }))))
        : h('p', { class: 'muted' }, '没有发现问题。这里会自动刷新。')),
      h('div', { class: 'columns' },
        section('推送和成员', {}, h('div', { class: 'counts' },
          count('subs', `${subs.active}`, subs.paused ? `个更新订阅，另有 ${subs.paused} 个暂停` : '个更新订阅'),
          count('monitor', `${m.total - m.paused}`, m.paused ? `条价格监控，另有 ${m.paused} 条暂停` : '条价格监控'),
          count('notify', n.sent, '条通知已送达'),
          count('players', data.player_bindings, '个玩家绑定'))),
        section('服务器', { actions: h('a', { href: '#/system' }, '详细状态') }, h('div', { class: 'meters' },
          meter('CPU', s.cpu_percent), meter('内存', s.memory_percent, `${Math.round(s.memory_used_mb)} / ${Math.round(s.memory_total_mb)} MB`), meter('磁盘', s.disk_percent, `${s.disk_used_gb} / ${s.disk_total_gb} GB`)))),
      section('最近的后台任务', { actions: h('a', { href: '#/tasks' }, '全部任务') }, data.recent_tasks.length
        ? h('ul', { class: 'alerts' }, data.recent_tasks.slice(0, 5).map(t => h('li', null, badge(t.status === 'ok' || t.status === 'success' ? '成功' : t.status === 'running' ? '进行中' : t.status === 'error' || t.status === 'failed' ? '失败' : t.status, ['error', 'failed'].includes(t.status) ? 'bad' : 'plain'), h('div', null, t.job_id, h('small', null, t.error || t.summary)), h('small', null, timeEl(t.started_at)))))
        : empty('还没有执行记录', '机器人启动后，定时任务的结果会出现在这里。')),
    ];
  },
});
