import { api, badge, bubble, button, can, confirmDialog, definePage, empty, facts, formDrawer, h, loadTargetNames, pushTest, section, table, targetList, toast, toggle } from '@admin/core';

const BASE = '/api/admin/mayor/subscriptions';
export default definePage({
  id: 'mayor', title: '市长选举', group: '推送', order: 30, keywords: 'mayor election 选举 特殊市长',
  desc: '当前市长、选情，以及新市长当选时的推送。',
  actions: ctx => can('admin') && button('添加推送目标', () => formDrawer({
    title: '添加推送目标', submitLabel: '添加', fields: [{ name: 'targets', label: '推送到', type: 'targets', required: true }, { name: 'note', label: '备注', wide: true }],
    submit: async v => { for (const t of v.targets) { const [target_type, target_id] = t.split(':'); await api(BASE, { method: 'POST', body: { target_type, target_id, note: v.note } }); } await ctx.refresh(); return '已添加推送目标'; },
  }), { kind: 'primary' }),
  async render(ctx) {
    const [d] = await Promise.all([api('/api/admin/mayor/overview'), loadTargetNames().catch(() => {})]);
    const m = d.mayor, sp = d.next_special;
    return [
      d.error && h('p', { class: 'note bad' }, `读取选举数据失败。原因：${d.error}`),
      h('div', { class: 'columns' },
        section(m ? `当前市长 ${m.name}` : '当前市长', { hint: d.term_end_text && `任期到 ${d.term_end_text}` }, m ? h('div', { class: 'stack' },
          m.perks.map(p => h('div', null, h('h3', null, p.name), h('p', { class: 'muted' }, p.description))),
          m.minister && h('div', null, h('h3', null, `部长 ${m.minister.name}：${m.minister.perk_name}`), h('p', { class: 'muted' }, m.minister.perk_description))) : empty('暂时没有数据')),
        section(d.election_year ? `第 ${d.election_year} 年选举` : '选举', { hint: d.candidates.length ? `${d.election_status_text}，共 ${d.total_votes_text} 票` : d.election_status_text }, d.candidates.length
          ? h('div', { class: 'stack' }, d.candidates.map(c => h('div', { class: 'vote' }, h('b', null, c.name), h('div', { class: 'bar' }, h('i', { style: `width:${Number(c.pct) || 0}%` })), h('span', null, `${c.votes_text}（${c.pct_text}）`))))
          : empty(d.ok ? '现在没有进行中的选举' : '暂时没有数据'))),
      sp && section(`下一位特殊市长 ${sp.name}`, { hint: sp.description, actions: sp.is_ongoing && badge('正在参选', 'ok') }, facts([['选举年份', `第 ${sp.year} 年`], ['开始参选', sp.open_text], ['选举结束', sp.close_text], ['就任', sp.takes_office_text]])),
      section('当选推送', { hint: '新市长当选后自动发到下面的群和 QQ。', actions: [h('span', null, '总开关'), toggle(d.global_enabled, on => api('/api/admin/settings/mayor_notify_enabled', { method: 'PUT', body: { value: on } }).then(() => toast(on ? '已开启当选推送' : '已关闭当选推送')), { disabled: !can('super_admin'), label: '当选推送总开关' })] },
        table({ rows: d.subscriptions, emptyState: empty('还没有推送目标', '添加群或 QQ 后，新市长当选时会自动通知。'), columns: [
          { label: '推送到', render: s => targetList([s]) }, { label: '备注', class: 'wide', render: s => s.note || '—' },
          { label: '启用', render: s => toggle(s.is_enabled, on => api(`${BASE}/${s.id}`, { method: 'PATCH', body: { is_enabled: on } }), { disabled: !can('admin') }) }],
          actions: can('admin') ? s => [pushTest(`/api/admin/mayor/notify-test?sub_id=${s.id}`, [s]), button('删除', async () => { if (!await confirmDialog({ title: '删除这个推送目标？', confirm: '删除', danger: true })) return; await api(`${BASE}/${s.id}`, { method: 'DELETE' }); await ctx.refresh(); toast('已删除'); }, { kind: 'small danger-text' })] : null })),
      d.push_preview && section('推送预览', { hint: '文案可以在「回复文案」里修改。', actions: can('admin') && pushTest('/api/admin/mayor/notify-test', d.subscriptions.filter(s => s.is_enabled)) }, bubble(d.push_preview)),
    ];
  },
});
