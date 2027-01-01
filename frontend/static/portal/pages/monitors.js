import { api, badge, button, fmtNum, h, resourcePage, timeEl, toast, toggle } from '@admin/core';
import { METRICS, MONITOR_STATUS } from '@admin/labels';

const BASE = '/api/portal/monitors';
const what = r => (r.monitor_type === 'ah' ? '拍卖行最低价' : METRICS[r.metric] || r.metric);
const when = r => r.condition === 'below' ? `低于 ${fmtNum(r.threshold)} ` : r.condition === 'above' ? `高于 ${fmtNum(r.threshold)} ` : `在 ${fmtNum(r.threshold)} 到 ${fmtNum(r.threshold_max)} 之间`;
export default resourcePage({
  id: 'monitors', title: '价格监控', group: '我的', order: 30, role: 'user', writeRole: 'user', noun: '监控', keywords: 'bazaar 集市 拍卖行 ah 价格 提醒',
  desc: '物品价格达到条件时，私聊提醒你。大约每 15 到 30 分钟检查一次。',
  list: BASE, itemUrl: r => `${BASE}/${r.id}`, rowTitle: r => r.item_name || r.item_id,
  emptyHint: '例如：Hyperion 的拍卖行最低价低于 800M 时提醒。',
  above: d => d.items.length > 0 && h('small', null, `已添加 ${d.items.length} 个，最多 ${d.max} 个。`),
  columns: [
    { label: '物品', class: 'wide', render: r => [h('b', null, r.item_name || r.item_id), h('small', null, `${what(r)}${when(r)}时提醒`)] },
    { label: '当前值', render: r => h('div', null, h('b', null, r.metric === 'change_pct' && r.monitor_type === 'bazaar' && r.last_value !== null ? `${fmtNum(r.last_value)}%` : fmtNum(r.last_value)), h('small', null, timeEl(r.last_checked_at))) },
    { label: '状态', render: r => badge(...(MONITOR_STATUS[r.last_status] || ['还没检查', 'plain'])) },
    { label: '启用', render: r => toggle(!r.is_paused, on => api(`${BASE}/${r.id}`, { method: 'PATCH', body: { is_paused: !on } })) },
  ],
  rowActions: (r, reload) => [button('立即检查', async () => {
    const x = await api(`${BASE}/${r.id}/check`, { method: 'POST' });
    await reload();
    if (x.failed) throw new Error('价格查询失败，请确认物品名或稍后再试');
    toast(x.value === null ? '未找到该物品的价格' : `当前 ${fmtNum(x.value)}，${x.triggered ? '已达到条件并发出提醒' : x.suppressed_by_cooldown ? '已达到条件，冷却时间内不重复提醒' : '还没有达到条件'}`, x.value === null ? 'warn' : 'ok');
  }, { kind: 'small' })],
  defaults: { cooldown_minutes: 60 },
  fields: row => [
    !row && { name: 'monitor_type', label: '在哪里监控', type: 'choice', options: [{ value: 'bazaar', label: '集市 Bazaar', hint: '材料的买卖价和成交量' }, { value: 'ah', label: '拍卖行 AH', hint: '单件物品的一口价最低价' }] },
    !row && { name: 'item_id', label: '物品', required: true, wide: true, placeholder: 'Hyperion 或 ENCHANTED_DIAMOND', help: '填英文名或物品 ID。' },
    (!row || row.monitor_type === 'bazaar') && { name: 'metric', label: '看哪个数值', type: 'select', options: Object.entries(METRICS).map(([value, label]) => ({ value, label })), showIf: v => row || v.monitor_type === 'bazaar' },
    { name: 'condition', label: '条件', type: 'select', options: [{ value: 'below', label: '低于' }, { value: 'above', label: '高于' }, { value: 'range', label: '在两个数之间' }] },
    { name: 'threshold', label: '数值', type: 'amount', required: true, placeholder: '1.5M', help: '可以写 20K、1.5M、2B。' },
    { name: 'threshold_max', label: '上限', type: 'amount', required: true, showIf: v => v.condition === 'range', check: (v, all) => (v < all.threshold ? '上限不能小于前一个数值' : '') },
    { name: 'cooldown_minutes', label: '两次提醒至少间隔', type: 'number', unit: '分钟', min: 10, required: true, check: v => (v >= 10 && v <= 10080 ? '' : '请填 10 到 10080') },
  ].filter(Boolean),
  create: v => api(BASE, { method: 'POST', body: v }).then(() => '已添加监控，达到条件时会私聊提醒你'),
  deleteHint: '以后不再提醒。',
});
