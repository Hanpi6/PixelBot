import { api, badge, h, resourcePage, timeEl } from '@admin/core';

const BASE = '/api/admin/groups';
let features = [];
const all = g => !g.feature_list.length || g.feature_list.includes('all');
const label = k => features.find(f => f.key === k)?.label || k;
const quiet = g => g.is_muted ? 'all' : g.push_muted ? 'push' : 'off';
const pack = ({ access, scope, picked, mute, ...v }) => ({ ...v, is_muted: mute === 'all', push_muted: mute === 'push' || mute === 'all', is_whitelisted: access === 'white', is_blacklisted: access === 'black', features_enabled: scope === 'all' ? 'all' : picked });
export default resourcePage({
  id: 'groups', title: '群聊', group: '成员', order: 20, noun: '群', keywords: '功能开关 黑名单 白名单 静音 mute',
  desc: '设置每个群能用哪些功能。修改约 20 秒后生效。',
  list: BASE, itemUrl: g => `${BASE}/${g.group_id}`, prepare: async () => { features = (await api('/api/admin/features')).items; },
  rowTitle: g => g.group_name || g.group_id, searchText: g => `${g.group_id} ${g.group_name} ${g.note}`,
  above: d => d.hidden > 0 && h('small', null, `列出最近活跃的 200 个群，以及全部白名单、黑名单和静音的群。另有 ${d.hidden} 个未列出。`),
  emptyHint: '机器人收到群消息后，群会自动出现在这里。',
  filters: [{ label: '全部', value: 'all' }, { label: '白名单', value: 'white', match: g => g.is_whitelisted }, { label: '黑名单', value: 'black', match: g => g.is_blacklisted }, { label: '静音', value: 'muted', match: g => quiet(g) !== 'off' }, { label: '限制了功能', value: 'part', match: g => !all(g) }],
  columns: [
    { label: '群', render: g => [h('b', null, g.group_name || g.group_id), g.group_name && h('small', null, g.group_id)] },
    { label: '状态', render: g => g.is_blacklisted ? badge('黑名单', 'bad') : [g.is_whitelisted ? badge('白名单', 'ok') : quiet(g) === 'off' && '正常', quiet(g) !== 'off' && badge(quiet(g) === 'all' ? '完全静音' : '不推送', 'warn')] },
    { label: '可用功能', class: 'wide', render: g => all(g) ? '全部功能' : h('span', { class: 'chips' }, g.feature_list.map(k => badge(label(k)))) },
    { label: '备注', render: g => g.note || '—' }, { label: '最近活跃', render: g => timeEl(g.last_active_at) },
  ],
  toForm: g => ({ ...g, mute: quiet(g), access: g.is_blacklisted ? 'black' : g.is_whitelisted ? 'white' : 'none', scope: all(g) ? 'all' : 'some', picked: all(g) ? features.map(f => f.key) : g.feature_list }),
  fields: g => [
    !g && { name: 'group_id', label: '群号', required: true, check: v => (/^\d{5,20}$/.test(v) ? '' : '群号应为 5 到 20 位数字') },
    { name: 'group_name', label: '群名' }, { name: 'note', label: '备注', wide: true },
    { name: 'access', label: '名单', type: 'choice', options: [{ value: 'none', label: '不设置' }, { value: 'white', label: '白名单', hint: '群聊设为「仅白名单」时才回复' }, { value: 'black', label: '黑名单', hint: '对所有人都不回复，包括超级管理员' }] },
    { name: 'mute', label: '静音', type: 'choice', options: [{ value: 'off', label: '正常' }, { value: 'push', label: '不推送', hint: '指令照常可以用，和群里发 /mute 一样' }, { value: 'all', label: '什么都不发', hint: '和群里发 /mute all 一样' }] },
    { name: 'join_review', label: '入群审核', type: 'toggle', advanced: true, help: '有人申请入群时，交给超级管理员在「申请」页或私聊中处理。机器人须为群管理员。' },
    { name: 'welcome', label: '新成员欢迎词', type: 'textarea', advanced: true, wide: true, help: '新成员入群时 @ 对方并发送，留空则不发送。', check: v => (v.length > 500 ? '最多 500 个字' : '') },
    { name: 'scope', label: '可用功能', type: 'choice', options: [{ value: 'all', label: '全部功能', hint: '以后新增的功能也会自动开启' }, { value: 'some', label: '只开放选中的' }] },
    { name: 'picked', label: '选择功能', type: 'checks', required: true, options: features.map(f => ({ value: f.key, label: f.label, hint: f.commands })), showIf: v => v.scope === 'some' },
  ].filter(Boolean),
  create: v => api(BASE, { method: 'POST', body: pack(v) }).then(() => null), update: (g, v) => api(`${BASE}/${g.group_id}`, { method: 'PATCH', body: pack(v) }),
  deleteHint: '只删除设置，群里再有消息时会以默认设置重新出现。',
});
