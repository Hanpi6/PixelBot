import { api, badge, button, definePage, empty, form, formDrawer, h, section, session, table, timeEl, toast } from '@admin/core';
import { actionLabel } from '@admin/labels';

const pw = v => (v.length < 8 ? '至少 8 位' : '');
export default definePage({
  id: 'account', title: '我的账号', group: '我的', order: 90, role: 'user', keywords: '密码 设备 登录记录 注销',
  async render(ctx) {
    const [devices, activity] = await Promise.all([api('/api/auth/sessions'), api('/api/portal/account/activity')]);
    const f = form([
      { name: 'current_password', label: '当前密码', type: 'password', autocomplete: 'current-password', required: true, wide: true },
      { name: 'new_password', label: '新密码', type: 'password', autocomplete: 'new-password', required: true, check: pw },
      { name: 'again', label: '再输入一次新密码', type: 'password', autocomplete: 'new-password', required: true, check: (v, all) => (v !== all.new_password ? '两次输入不一致' : '') }]);
    const save = button('修改密码', async () => {
      if (!f.validate()) return;
      const { again, ...body } = f.values();
      await api('/api/portal/account/password', { method: 'PATCH', body }); await ctx.refresh(); toast('密码已修改，其他设备已退出');
    }, { kind: 'primary' });
    const remove = () => formDrawer({
      title: '注销账号', subtitle: `账号「${session.user.username}」会永久删除，无法恢复。`, submitLabel: '注销账号',
      fields: [{ name: 'password', label: '输入密码确认', type: 'password', autocomplete: 'current-password', required: true, wide: true }, session.user.qq_id && { name: 'purge', label: '同时删除我的订阅、监控和玩家绑定', type: 'toggle', help: '不勾选时，它们会继续推送到你的 QQ。' }].filter(Boolean),
      submit: async v => { await api('/api/portal/account/delete', { method: 'POST', body: v }); location.href = '/'; },
    });
    return [
      section('修改密码', { hint: session.user.username }, h('form', { class: 'stack', onSubmit: e => { e.preventDefault(); save.click(); } }, f.el, h('div', { class: 'row' }, save), h('button', { type: 'submit', hidden: true }))),
      section('登录中的设备', { hint: '如有陌生设备，请将其退出并修改密码。' }, table({ rows: devices.items, columns: [{ label: '设备', class: 'wide', render: s => [s.device, ' ', s.is_current && badge('当前', 'ok')] }, { label: 'IP', render: s => s.ip }, { label: '最近使用', render: s => timeEl(s.last_seen_at) }],
        actions: s => [!s.is_current && button('退出', async () => { await api(`/api/auth/sessions/${s.id}`, { method: 'DELETE' }); await ctx.refresh(); toast('已让设备退出'); }, { kind: 'small' })] })),
      section('我的操作记录', { hint: '包括在 QQ 里用指令做的修改。' }, table({ rows: activity.items, pageSize: 10, emptyState: empty('还没有记录'), columns: [
        { label: '操作', class: 'wide', render: a => [actionLabel(a.action), a.target && `：${a.target}`, a.detail && h('small', null, a.detail)] }, { label: '来源', render: a => a.ip ? [a.ip, h('small', null, a.device)] : a.actor === 'qq' ? 'QQ' : '—' }, { label: '时间', render: a => timeEl(a.created_at) }] })),
      section('注销账号', { hint: '删除网站账号、登录状态和 QQ 绑定。', actions: button('注销账号', remove, { kind: 'danger-text' }) }),
    ];
  },
});
