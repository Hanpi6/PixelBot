import { api, badge, button, can, confirmDialog, definePage, empty, formDrawer, h, section, segmented, table, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/requests';
const KINDS = { friend: '加好友', invite: '邀请进群', join: '申请入群' };
const STATUS = { pending: ['等待处理', 'warn'], expected: ['已预先同意', 'plain'], approved: ['已同意', 'ok'], rejected: ['已拒绝', 'bad'], ignored: ['黑名单，未处理', 'plain'] };
const both = (name, id) => name ? [h('b', null, name), h('small', null, id)] : h('b', null, id);
const who = r => r.qq ? both(r.nickname, r.qq) : '—';
const by = r => r.handled_by === 'auto' ? '自动同意' : r.handled_by;
const short = r => r.kind === 'friend' ? `${r.nickname || r.qq} 的好友申请` : r.kind === 'join' ? `${r.nickname || r.qq} 的入群申请` : `群 ${r.group_name || r.group_id} 的邀请`;

export default definePage({
  id: 'requests', title: '申请', group: '成员', order: 5, keywords: '好友 加群 邀请 同意 拒绝 审核 addfriend joingroup acceptfriend acceptgroup',
  desc: '别人加机器人为好友、邀请机器人进群的申请。超级管理员也会收到私聊通知。',
  alerts: async () => {
    const d = await api(BASE), n = d.items.filter(r => r.status === 'pending').length;
    return [n && { tone: 'warn', text: `有 ${n} 条好友或加群申请等待处理`, id: 'requests' }, d.ready === false && { tone: 'warn', text: 'NeroNet 没有开启「好友与加群申请」权限', detail: '开启前无法同意或拒绝申请。', id: 'requests' }].filter(Boolean);
  },
  actions: ctx => can('super_admin') && ['friend', 'invite'].map(kind => button(kind === 'friend' ? '添加好友' : '加入群', () => formDrawer({
    title: kind === 'friend' ? '添加好友' : '加入群', submitLabel: '预先同意',
    before: h('p', { class: 'note' }, kind === 'friend' ? '机器人不能主动添加好友。预先同意后，对方添加机器人时自动通过。' : '机器人不能主动申请加群。预先同意后，群成员邀请机器人时自动通过，并启用该群。'),
    fields: [{ name: 'target', label: kind === 'friend' ? '对方的 QQ 号' : '群号', required: true, check: v => (/^\d{5,12}$/.test(v) ? '' : '应为 5 到 12 位数字') }],
    submit: async v => {
      const r = await api(BASE, { method: 'POST', body: { kind, target: v.target } });
      await ctx.refresh();
      return { already: kind === 'friend' ? '已经是好友' : '机器人已在群内，该群已启用', approved: '对方已有申请，已同意', expected: '已预先同意，等待对方申请' }[r.state];
    },
  }))),
  async render(ctx) {
    const st = ctx.state, boss = can('super_admin');
    if (!st.timer) { st.timer = true; ctx.every(15000); }
    const d = await api(BASE), open = d.items.filter(r => r.status === 'pending'), rest = d.items.filter(r => r.status !== 'pending');
    st.kind ??= '';
    const act = async (r, approve) => {
      if (!approve && r.status !== 'expected' && !await confirmDialog({ title: `拒绝${short(r)}？`, body: '拒绝后，对方需要重新申请。', confirm: '拒绝', danger: true })) return;
      try { await api(`${BASE}/${r.id}`, { method: 'POST', body: { approve } }); toast(approve ? '已同意' : r.status === 'expected' ? '已取消' : '已拒绝'); } finally { await ctx.refresh(true); }
    };
    const columns = [
      { label: '类型', render: r => badge(KINDS[r.kind]) },
      { label: 'QQ', render: who },
      { label: '群', render: r => r.group_id ? both(r.group_name, r.group_id) : '—' },
    ];
    const holder = h('div');
    const draw = () => holder.replaceChildren(table({
      rows: rest.filter(r => !st.kind || r.kind === st.kind), pageSize: 20, emptyState: empty('还没有记录'),
      columns: [...columns, { label: '结果', render: r => [badge(...STATUS[r.status]), by(r) && h('small', null, by(r))] }, { label: '时间', render: r => timeEl(r.handled_at || r.created_at) }],
      actions: boss ? r => [r.status === 'expected' && button('取消', () => act(r, false), { kind: 'small' }), r.status === 'ignored' && button('同意', () => act(r, true), { kind: 'small' })].filter(Boolean) : null,
    }));
    draw();
    return [
      d.ready === false && h('p', { class: 'note bad' }, 'NeroNet 没有开启处理申请的权限。请在 NeroNet 管理界面打开「管理 → 动作权限」，勾选「好友与加群申请」，保存后重启 NeroNet。'),
      section('等待处理', { hint: boss ? '' : '只有超级管理员可以处理' }, table({
        rows: open, emptyState: empty('没有等待处理的申请', d.bot_qq && `机器人 QQ：${d.bot_qq}`),
        columns: [...columns, { label: '留言', class: 'wide', render: r => [r.comment || '—', r.error && h('small', { class: 'error-text' }, r.error)] }, { label: '时间', render: r => timeEl(r.created_at) }],
        actions: boss ? r => [button('同意', () => act(r, true), { kind: 'small primary' }), button('拒绝', () => act(r, false), { kind: 'small' })] : null,
      })),
      section('处理规则', { actions: h('a', { href: '#/settings?open=friend_daily_limit' }, '修改') }, h('ul', { class: 'plain' },
        h('li', null, d.daily_limit ? `好友申请：每天自动同意 ${d.daily_limit} 个，今天已同意 ${d.auto_today} 个，超过的在这里处理` : '好友申请：全部在这里处理'),
        h('li', null, '群邀请：全部在这里处理，同意后自动启用该群'),
        h('li', null, '入群申请和新成员欢迎词：默认关闭，在「', h('a', { href: '#/groups' }, '群聊'), '」中按群开启'),
        h('li', null, '黑名单：不处理，也不回复'))),
      section('记录', { hint: '保留 90 天', actions: segmented([{ value: '', label: '全部' }, ...Object.entries(KINDS).map(([value, label]) => ({ value, label }))], st.kind, v => { st.kind = v; draw(); }, '类型') }, holder),
    ];
  },
});
