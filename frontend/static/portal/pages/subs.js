import { api, badge, button, confirmDialog, h, resourcePage, timeEl, toast, toggle } from '@admin/core';
import { eventLabel } from '@admin/labels';

const BASE = '/api/portal/subs';
let sources = [];
const label = s => sources.find(x => x.source === s.source)?.label || s.source;
const name = s => (sources.find(x => x.source === s.source)?.needs_ref ? s.ref_name : label(s));
export default resourcePage({
  id: 'subs', title: '我的订阅', group: '我的', order: 20, role: 'user', writeRole: 'user', noun: '订阅', keywords: '更新 新闻 hypixel minecraft modrinth github',
  desc: '有新版本、新闻或服务器维护时，私聊通知你。',
  list: BASE, itemUrl: s => `${BASE}/${s.id}`, rowTitle: name,
  emptyHint: '添加后只推送之后出现的新内容。',
  editable: s => s.owned, lockedHint: '这个订阅由管理员添加，你可以取消推送，但不能修改内容。',
  above: d => { sources = d.sources; return d.items.length > 0 && h('small', null, `已添加 ${d.items.filter(s => s.owned).length} 个，最多 ${d.max} 个。`); },
  columns: [
    { label: '订阅', class: 'wide', render: s => [h('b', null, name(s)), ' ', !s.owned && badge('管理员添加'), h('small', null, `${name(s) === label(s) ? '' : `${label(s)}，`}${(s.events || '').split(',').filter(Boolean).map(eventLabel).join('、')}`)] },
    { label: '最近检查', render: s => h('div', null, timeEl(s.last_checked_at), s.failed && h('small', { class: 'error-text' }, '上次检查失败，会自动重试')) },
    { label: '启用', render: s => toggle(!s.is_paused, on => api(`${BASE}/${s.id}`, { method: 'PATCH', body: { paused: !on } }), { disabled: !s.owned }) },
  ],
  rowActions: (s, reload) => [!s.owned && button('取消推送', async () => {
    if (!await confirmDialog({ title: `取消「${name(s)}」的推送？`, body: '以后不再通知你。重新开启须联系管理员。', confirm: '取消推送', danger: true })) return;
    await api(`${BASE}/${s.id}`, { method: 'DELETE' }); await reload(); toast('已取消推送');
  }, { kind: 'small danger-text' })],
  toForm: s => ({ [`events_${s.source}`]: s.events.split(',') }),
  fields: (row, data) => { sources = data.sources; return [
    !row && { name: 'source', label: '订阅什么', type: 'choice', options: sources.filter(s => s.enabled).map(s => ({ value: s.source, label: s.label })) },
    !row && { name: 'ref', label: '项目地址', wide: true, required: true, placeholder: 'https://modrinth.com/mod/sodium', help: '填 Modrinth 或 GitHub 的网址，GitHub 也可以填 owner/repo。', showIf: v => v.source !== 'player' && sources.find(s => s.source === v.source)?.needs_ref },
    !row && { name: 'player', label: '玩家名', required: true, placeholder: 'Steve', help: '对方须在 Hypixel 公开在线状态。', showIf: v => v.source === 'player' },
    ...sources.filter(s => !row || s.source === row.source).map(s => ({ name: `events_${s.source}`, label: '通知哪些内容', type: 'checks', required: true, default: s.default_events, options: s.events.map(e => ({ value: e, label: eventLabel(e) })), showIf: v => row || v.source === s.source }))].filter(Boolean); },
  create: v => api(BASE, { method: 'POST', body: { source: v.source, ref: (v.source === 'player' ? v.player : v.ref) || '', events: v[`events_${v.source}`] } }).then(() => '已添加订阅，有新内容时会私聊通知你'),
  update: (s, v) => api(`${BASE}/${s.id}`, { method: 'PATCH', body: { events: v[`events_${s.source}`] } }),
  deleteHint: '以后不再通知你。',
});
