import { api, badge, button, confirmDialog, definePage, empty, facts, formDrawer, h, section, table, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/ip-blocks';
const DURATIONS = [{ value: '24', label: '1 天' }, { value: '168', label: '7 天' }, { value: '720', label: '30 天' }, { value: '', label: '永久' }];
export default definePage({
  id: 'security', title: '安全', group: '网站', order: 40, role: 'admin', keywords: 'ip 黑名单 封禁 暴力破解 登录失败 锁定',
  desc: 'IP 黑名单和登录保护。',
  alerts: async () => {
    const d = await api('/api/admin/security'), out = [];
    if (d.proxy_warning) out.push({ tone: 'bad', text: '识别不到访客的真实 IP', detail: '反向代理没有传来 X-Forwarded-For，黑名单和登录锁定无法正常工作。', id: 'security' });
    if (d.summary.login_failed >= 20) out.push({ tone: 'warn', text: `24 小时内有 ${d.summary.login_failed} 次登录失败`, detail: '可能有人在尝试密码。', id: 'security' });
    return out;
  },
  actions: ctx => button('封禁 IP', () => formDrawer({
    title: '封禁 IP', submitLabel: '封禁', values: { hours: '168' },
    fields: [{ name: 'ip', label: 'IP 或网段', required: true, wide: true, placeholder: '203.0.113.7 或 203.0.113.0/24', help: '封禁网段会影响里面的所有人。' }, { name: 'hours', label: '时长', type: 'select', options: DURATIONS }, { name: 'reason', label: '原因', wide: true }],
    submit: async v => { await api(BASE, { method: 'POST', body: { ip: v.ip, reason: v.reason, hours: v.hours ? Number(v.hours) : null } }); await ctx.refresh(); return '已封禁，几秒内生效'; },
  }), { kind: 'primary' }),
  async render(ctx) {
    const d = await api('/api/admin/security'), s = d.summary, r = d.rules;
    return [
      d.proxy_warning && h('div', { class: 'note bad' }, h('b', null, '识别不到访客的真实 IP。'), ' 网站通过域名访问，但反向代理没有告诉后台访客是谁，黑名单、注册限制和自动封禁都不能正常工作。请让反向代理传来 X-Forwarded-For，配置方法见「使用说明」里的「开放给所有人」。'),
      section('最近 24 小时', { actions: h('a', { href: '#/access' }, '访问记录') }, facts([['请求', s.requests], ['不同的 IP', s.ips], ['登录的用户', s.users], ['被拒绝的请求', s.denied], ['登录失败', s.login_failed], ['你现在的 IP', d.your_ip === '0.0.0.0' ? '识别不到' : d.your_ip === '127.0.0.1' ? '服务器本机' : d.your_ip]])),
      section('登录保护', { actions: h('a', { href: '#/settings?open=login_max_fails' }, '修改') }, h('ul', { class: 'plain' },
        h('li', null, `连续输错 ${r.max_fails} 次密码，锁定 ${r.lock_minutes} 分钟。`),
        h('li', null, r.auto_ban ? `同一 IP 一天内失败 ${r.auto_ban} 次，自动封禁 24 小时。` : '没有开启自动封禁 IP。'),
        h('li', null, d.admin_ip_allowlist ? `管理员只能从这些 IP 使用后台：${d.admin_ip_allowlist}` : '管理员可以从任何 IP 登录。开放给所有人之前，建议填写「管理员允许的 IP」。'))),
      section('IP 黑名单', {}, table({
        rows: d.blocks, emptyState: empty('黑名单是空的', '登录失败太多的 IP 会自动加入，也可以手动封禁。'),
        columns: [{ label: 'IP', render: b => h('b', null, b.network) }, { label: '原因', class: 'wide', render: b => [b.reason || '—', h('small', null, b.source === 'auto' ? '自动封禁' : `由 ${b.created_by} 封禁`)] }, { label: '封禁时间', render: b => timeEl(b.created_at) }, { label: '到期', render: b => !b.active ? badge('已到期') : b.expires_at ? timeEl(b.expires_at) : '永久' }],
        actions: b => [button(b.active ? '解除' : '移除', async () => { if (b.active && !await confirmDialog({ title: `解除对 ${b.network} 的封禁？`, confirm: '解除' })) return; await api(`${BASE}/${b.id}`, { method: 'DELETE' }); await ctx.refresh(); toast('已解除封禁'); }, { kind: 'small' })],
      })),
      section('最近的登录失败', {}, table({ rows: d.failures, pageSize: 10, emptyState: empty('没有登录失败'), columns: [{ label: '用户名', render: f => [h('b', null, f.username), f.target && h('small', null, f.target)] }, { label: '原因', render: f => f.detail }, { label: 'IP 和设备', class: 'wide', render: f => [f.ip, h('small', null, f.device)] }, { label: '时间', render: f => timeEl(f.created_at) }] })),
    ];
  },
});
