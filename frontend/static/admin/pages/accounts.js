import { ROLE_LABELS, api, badge, button, can, confirmDialog, definePage, form, formDrawer, h, section, session, table, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/accounts';
const pw = v => (v.length < 8 ? '至少 8 位' : '');
const roles = [{ value: 'admin', label: '管理员', hint: '日常管理，不能改密钥、恢复数据和管理账号' }, { value: 'readonly', label: '只读用户', hint: '只能查看' }, { value: 'super_admin', label: '超级管理员', hint: '全部权限' }];
const open = (a, ctx) => formDrawer({
  title: a ? `编辑账号「${a.username}」` : '添加账号', submitLabel: a ? '保存' : '添加账号', values: a || { is_active: true, role: 'admin' },
  fields: [{ name: 'username', label: '用户名', required: true, help: '3 到 32 位字母、数字、下划线、点或连字符。' }, { name: 'password', label: a ? '重设密码' : '初始密码', type: 'password', autocomplete: 'new-password', required: !a, check: pw, help: a ? '留空表示不修改。' : '至少 8 位。' }, { name: 'role', label: '角色', type: 'choice', options: roles }, { name: 'is_active', label: '允许登录', type: 'toggle' }],
  submit: async v => { if (a && !v.password) delete v.password; await api(a ? `${BASE}/${a.id}` : BASE, { method: a ? 'PATCH' : 'POST', body: v }); await ctx.refresh(); return a ? '已保存' : '已添加账号'; },
  extraActions: close => a && !a.is_self && [button('退出所有设备', async () => { const r = await api(`${BASE}/${a.id}/logout`, { method: 'POST' }); toast(`已让 ${r.count} 个设备退出`); }), button('删除', async () => { if (!await confirmDialog({ title: `删除账号「${a.username}」？`, confirm: '删除', danger: true })) return; await api(`${BASE}/${a.id}`, { method: 'DELETE' }); close(); await ctx.refresh(); toast('已删除'); }, { kind: 'danger-text' })],
});
const devices = (items, ctx) => section('登录中的设备', { hint: '发现不认识的设备，请让它退出并修改密码。' }, table({ rows: items, columns: [
  { label: '设备', render: s => [s.device, ' ', s.is_current && badge('当前', 'ok')] }, { label: 'IP', render: s => s.ip }, { label: '登录时间', render: s => timeEl(s.created_at) }, { label: '最近使用', render: s => timeEl(s.last_seen_at) }],
  actions: s => [!s.is_current && button('退出', async () => { await api(`/api/auth/sessions/${s.id}`, { method: 'DELETE' }); await ctx.refresh(); toast('已让设备退出'); }, { kind: 'small' })] }));
export default definePage({
  id: 'accounts', aliases: ['account'], title: '后台账号', group: '系统', order: 40, keywords: '密码 登录 角色 权限',
  desc: '登录这个后台用的账号，和 QQ 用户的权限是分开的。',
  actions: ctx => can('super_admin') && button('添加账号', () => open(null, ctx), { kind: 'primary' }),
  async render(ctx) {
    const [list, mine] = await Promise.all([can('super_admin') ? api(BASE) : null, api('/api/auth/sessions')]);
    const f = form([
      { name: 'current_password', label: '当前密码', type: 'password', autocomplete: 'current-password', required: true },
      { name: 'username', label: '用户名', required: true },
      { name: 'new_password', label: '新密码', type: 'password', autocomplete: 'new-password', check: pw, help: '不修改就留空。' },
      { name: 'again', label: '再输入一次新密码', type: 'password', autocomplete: 'new-password', check: (v, all) => (v !== all.new_password ? '两次输入不一致' : '') }], { username: session.user.username });
    const save = button('保存', async () => {
      if (!f.validate()) return;
      const v = f.values(), body = { current_password: v.current_password };
      if (v.new_password && v.new_password !== v.again) throw new Error('两次输入的新密码不一致');
      if (v.username !== session.user.username) body.username = v.username;
      if (v.new_password) body.new_password = v.new_password;
      if (Object.keys(body).length === 1) { toast('用户名和密码都没有变化', 'warn'); return; }
      await api('/api/auth/account', { method: 'PATCH', body });
      if (body.username) { session.user.username = body.username; document.querySelector('.me b').textContent = body.username; }
      await ctx.refresh(); toast('已保存，下次登录使用新的信息');
    }, { kind: 'primary' });
    return [
      section('我的账号', { hint: `${session.user.username}，${ROLE_LABELS[session.user.role]}` }, h('form', { class: 'stack', onSubmit: e => { e.preventDefault(); save.click(); } }, f.el, h('div', { class: 'row' }, save), h('button', { type: 'submit', hidden: true }))),
      devices(mine.items, ctx),
      list && section('全部账号', {}, table({ rows: list.items, onRow: a => open(a, ctx), columns: [{ label: '用户名', render: a => [h('b', null, a.username), ' ', a.is_self && badge('你')] }, { label: '角色', render: a => ROLE_LABELS[a.role] || a.role }, { label: '状态', render: a => a.is_active ? badge('可以登录', 'ok') : badge('已停用', 'bad') }, { label: '创建时间', render: a => timeEl(a.created_at) }] })),
    ];
  },
});
