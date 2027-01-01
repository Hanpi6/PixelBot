import { api, badge, button, confirmDialog, copyText, definePage, drawer, empty, formDrawer, h, section, table, timeEl, toast } from '@admin/core';

const BASE = '/api/portal/link';
async function start(status, ctx) {
  const c = await api(`${BASE}/code`, { method: 'POST' }), before = status.linked_at;
  const state = h('p', { class: 'muted', role: 'status' }, '等待机器人确认，收到后这里会自动更新。');
  const d = drawer({ title: status.qq_id ? '更换 QQ' : '绑定 QQ', subtitle: '使用要绑定的 QQ 发送一条消息，以确认归属。', body: h('div', { class: 'stack' },
    h('ol', { class: 'steps' },
      h('li', null, h('b', null, c.bot_qq ? `打开和机器人（QQ ${c.bot_qq}）的私聊` : '打开和机器人的私聊'), h('p', null, '不能私聊时，也可以在机器人所在的群里发送。'), c.bot_qq && button('复制机器人 QQ', () => copyText(c.bot_qq), { kind: 'small' })),
      h('li', null, h('b', null, '发送这条消息'), h('p', { class: 'code-big' }, c.message), button('复制', () => copyText(c.message), { kind: 'primary' })),
      h('li', null, h('b', null, '收到「已绑定」的回复即表示完成'), state)),
    h('p', { class: 'note' }, '验证码 10 分钟内有效，只能用一次。不要发送别人给你的验证码，否则你的 QQ 会绑定到他的账号。')) });
  const timer = setInterval(async () => {
    if (!d.el.isConnected) { clearInterval(timer); return; }
    if (new Date() > new Date(`${c.expires_at}Z`)) { clearInterval(timer); state.textContent = '验证码已过期，请关闭后重新获取。'; return; }
    const now = await api(BASE).catch(() => null);
    if (now?.qq_id && now.linked_at !== before) { clearInterval(timer); d.close(); await ctx.refresh(); toast(`已绑定 QQ ${now.qq_id}`); }
  }, 3000);
}
export default definePage({
  id: 'link', title: '账号绑定', group: '我的', order: 10, role: 'user', keywords: 'qq minecraft 玩家 验证码',
  desc: '绑定 QQ 后才能使用订阅、监控和推送测试。',
  async render(ctx) {
    const s = await api(BASE);
    const addPlayer = () => formDrawer({
      title: '绑定玩家', submitLabel: '绑定',
      fields: [{ name: 'minecraft_name', label: 'Minecraft 玩家名', required: true, wide: true, check: v => (/^[A-Za-z0-9_-]{1,36}$/.test(v) ? '' : '玩家名只能包含字母、数字和下划线') }],
      submit: async v => { const r = await api(`${BASE}/players`, { method: 'POST', body: v }); await ctx.refresh(); return `已绑定 ${r.minecraft_name}`; },
    });
    return [
      section('QQ', { hint: '订阅和价格提醒会私聊发到这个 QQ。', actions: s.qq_id && [button('解除绑定', async () => { if (!await confirmDialog({ title: `解除绑定 QQ ${s.qq_id}？`, body: '已有的订阅和监控不会删除，仍会推送到这个 QQ，但你不能再在网站上管理它们。', confirm: '解除绑定', danger: true })) return; await api(`${BASE}/qq`, { method: 'DELETE' }); await ctx.refresh(); toast('已解除绑定'); }, { kind: 'danger-text' }), button('更换 QQ', () => start(s, ctx))] },
        s.qq_id ? h('p', null, h('b', null, s.nickname ? `${s.nickname}（${s.qq_id}）` : s.qq_id), ' ', s.banned ? badge('已被管理员封禁', 'bad') : badge('已绑定', 'ok'), ' ', h('small', null, '绑定于 ', timeEl(s.linked_at)))
          : empty('还没有绑定 QQ', '需要用你的 QQ 给机器人发一条消息，大约半分钟。', button('绑定 QQ', () => start(s, ctx), { kind: 'primary' }))),
      s.qq_id && !s.banned && section('Minecraft 玩家', { hint: '绑定新的玩家会替换旧的。', actions: s.bindings.length > 0 && button('更换玩家', addPlayer) }, table({
        rows: s.bindings, emptyState: empty('还没有绑定玩家', '绑定自己的 Minecraft 账号。', button('绑定玩家', addPlayer, { kind: 'primary' })),
        columns: [{ label: '玩家', class: 'wide', render: b => [h('b', null, b.minecraft_name), ' ', b.is_default && badge('默认', 'ok')] }, { label: '绑定时间', render: b => timeEl(b.created_at) }],
        actions: b => [!b.is_default && button('设为默认', async () => { await api(`${BASE}/players/${b.id}/default`, { method: 'PUT' }); await ctx.refresh(); toast(`默认玩家已改为 ${b.minecraft_name}`); }, { kind: 'small' }),
          button('解除绑定', async () => { if (!await confirmDialog({ title: `解除绑定 ${b.minecraft_name}？`, confirm: '解除绑定', danger: true })) return; await api(`${BASE}/players/${b.id}`, { method: 'DELETE' }); await ctx.refresh(); toast('已解除绑定'); }, { kind: 'small danger-text' })],
      })),
    ];
  },
});
