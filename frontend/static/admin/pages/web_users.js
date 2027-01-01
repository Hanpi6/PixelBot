import { api, badge, button, confirmDialog, definePage, drawer, empty, facts, fmtTime, formDrawer, h, query, searchBox, segmented, table, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/web-users';
const state = u => u.is_active ? badge('正常', 'ok') : badge('已停用', 'bad');
const qq = u => u.qq_id ? [u.qq_nickname ? `${u.qq_nickname}（${u.qq_id}）` : u.qq_id, ' ', u.qq_banned && badge('QQ 在黑名单', 'bad')] : h('span', { class: 'muted' }, '没有绑定');

function open(u, ctx) {
  const patch = body => api(`${BASE}/${u.id}`, { method: 'PATCH', body });
  const done = async text => { d.close(); await ctx.refresh(); toast(text); };
  const suspend = () => formDrawer({
    title: `停用「${u.username}」`, subtitle: '停用后立即退出登录，也不能再登录。', submitLabel: '停用',
    fields: [{ name: 'suspend_reason', label: '原因', wide: true, help: '对方登录时会看到。' }, u.qq_id && { name: 'ban_qq', label: '同时把绑定的 QQ 加入黑名单', type: 'toggle', help: '机器人不再回复这个 QQ，也不再推送订阅和监控。' }].filter(Boolean),
    submit: async v => { await patch({ ...v, is_active: false }); d.close(); await ctx.refresh(); return '已停用'; },
  });
  const d = drawer({
    title: u.username, subtitle: `用户编号 ${u.id}`,
    body: h('div', { class: 'stack' },
      facts([['状态', state(u)], ['QQ', qq(u)], ['监控', `${u.monitors} 个`], ['订阅', `${u.subscriptions} 个`], ['注册时间', fmtTime(u.created_at)], ['注册 IP', u.register_ip], ['最近登录', fmtTime(u.last_login_at)], ['登录 IP', u.last_login_ip]]),
      !u.is_active && u.suspend_reason && h('p', { class: 'note bad' }, `停用原因：${u.suspend_reason}`), u.note && h('p', { class: 'note' }, u.note),
      h('div', { class: 'row' },
        h('a', { class: 'btn', href: `#/audit?q=${encodeURIComponent(u.username)}` }, '操作记录'), h('a', { class: 'btn', href: `#/access?q=${encodeURIComponent(u.username)}` }, '访问记录'),
        button('修改备注', () => formDrawer({ title: '修改备注', values: u, fields: [{ name: 'note', label: '备注', wide: true, help: '只有管理员能看到。' }], submit: async v => { await patch(v); d.close(); await ctx.refresh(); return '已保存'; } })),
        button('重设密码', () => formDrawer({ title: `重设「${u.username}」的密码`, submitLabel: '重设密码', fields: [{ name: 'password', label: '新密码', type: 'password', autocomplete: 'new-password', required: true, wide: true, check: v => (v.length < 8 ? '至少 8 位' : ''), help: '重设后所有设备都会退出，请把新密码告诉对方。' }], submit: async v => { await api(`${BASE}/${u.id}/password`, { method: 'POST', body: v }); return '已重设密码'; } })),
        u.qq_id && button('解除 QQ 绑定', async () => { if (!await confirmDialog({ title: `解除 ${u.username} 和 QQ ${u.qq_id} 的绑定？`, body: '已有的监控和订阅会继续推送到这个 QQ。', confirm: '解除绑定' })) return; await api(`${BASE}/${u.id}/qq`, { method: 'DELETE' }); await done('已解除绑定'); }))),
    footer: [button('删除账号', async () => { if (!await confirmDialog({ title: `删除账号「${u.username}」？`, body: '无法撤销。操作记录会保留。', confirm: '删除', danger: true })) return; await api(`${BASE}/${u.id}`, { method: 'DELETE' }); await done('已删除'); }, { kind: 'danger-text' }), h('span', { class: 'spacer' }),
      u.is_active ? button('停用账号', suspend, { kind: 'danger' }) : button('恢复账号', async () => { await patch({ is_active: true, ban_qq: u.qq_banned ? false : null }); await done('已恢复'); }, { kind: 'primary' })],
  });
}
export default definePage({
  id: 'web_users', title: '网站用户', group: '网站', order: 10, role: 'admin', keywords: '注册 普通用户 停用 封号 重设密码',
  desc: '在网站上注册的普通用户。他们不能进入管理后台，后台账号在「后台账号」里管理。',
  async render(ctx) {
    const st = ctx.state, holder = h('div'); st.q ??= ctx.params.get('q') || ''; st.status ??= '';
    let timer;
    const draw = async () => {
      const { items } = await api(`${BASE}?${query({ q: st.q, status: st.status })}`);
      holder.replaceChildren(table({ rows: items, onRow: u => open(u, ctx), emptyState: st.q || st.status ? empty('没有符合条件的用户') : empty('还没有人注册', '把网站地址分享给大家，注册后会出现在这里。'), columns: [
        { label: '用户', render: u => [h('b', null, u.username), u.note && h('small', null, u.note)] }, { label: 'QQ', class: 'wide', render: qq }, { label: '监控和订阅', render: u => `${u.monitors} / ${u.subscriptions}` }, { label: '状态', render: state },
        { label: '最近登录', render: u => h('div', null, timeEl(u.last_login_at), h('small', null, u.last_login_ip)) }, { label: '注册', render: u => timeEl(u.created_at) }] }));
    };
    await draw();
    return [h('div', { class: 'toolbar' }, segmented([{ value: '', label: '全部' }, { value: 'unlinked', label: '没有绑定 QQ' }, { value: 'suspended', label: '已停用' }], st.status, v => { st.status = v; draw(); }), searchBox('搜索用户名、QQ、IP', v => { st.q = v; clearTimeout(timer); timer = setTimeout(draw, 300); }, st.q)), holder];
  },
});
