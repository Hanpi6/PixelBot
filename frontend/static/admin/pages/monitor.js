import { api, badge, button, can, drawer, empty, fmtNum, h, loadTargetNames, pushTest, resourcePage, syncTargets, table, targetList, timeEl, toast, toggle } from '@admin/core';
import { METRICS, MONITOR_STATUS } from '@admin/labels';

const BASE = '/api/admin/monitor/rules';
const metricOf = r => { try { return JSON.parse(r.extra_filters || '{}').metric || 'sell_price'; } catch { return 'sell_price'; } };
const what = r => (r.monitor_type === 'ah' ? '拍卖行最低价' : METRICS[metricOf(r)] || metricOf(r));
const when = r => r.condition === 'below' ? `低于 ${fmtNum(r.threshold)} ` : r.condition === 'above' ? `高于 ${fmtNum(r.threshold)} ` : `在 ${fmtNum(r.threshold)} 到 ${fmtNum(r.threshold_max)} 之间`;
const name = r => r.item_name || r.item_id;
const status = s => { const [text, tone] = MONITOR_STATUS[s] || [s || '还没检查', 'plain']; return badge(text, tone); };

export default Object.assign(resourcePage({
  id: 'monitor', title: '价格监控', group: '推送', order: 20, noun: '监控', keywords: 'bazaar ah 拍卖 价格 提醒',
  desc: '物品价格达到条件时提醒指定的群或 QQ。',
  list: BASE, itemUrl: r => `${BASE}/${r.id}`, prepare: () => loadTargetNames().catch(() => {}),
  rowTitle: name, searchText: r => `${name(r)} ${r.item_id} ${r.note || ''}`,
  emptyHint: '例如：附魔钻石块的立即买入价低于 1.2K 时提醒我。',
  filters: [{ label: '全部', value: 'all' }, { label: '集市', value: 'bazaar', match: r => r.monitor_type === 'bazaar' }, { label: '拍卖行', value: 'ah', match: r => r.monitor_type === 'ah' }, { label: '有问题', value: 'bad', match: r => !!r.last_error }],
  columns: [
    { label: '物品', class: 'wide', render: r => [h('b', null, name(r)), h('small', null, `${what(r)}${when(r)}时提醒`), r.note && h('small', null, r.note), r.last_error && h('small', { class: 'error-text' }, r.last_error)] },
    { label: '当前值', render: r => h('div', null, h('b', null, metricOf(r) === 'change_pct' && r.monitor_type === 'bazaar' && r.last_value !== null ? `${fmtNum(r.last_value)}%` : fmtNum(r.last_value)), h('small', null, timeEl(r.last_checked_at))) },
    { label: '状态', render: r => status(r.last_status) },
    { label: '推送到', render: r => targetList(r.targets) },
    { label: '启用', render: r => toggle(!r.is_paused, on => api(`${BASE}/${r.id}`, { method: 'PATCH', body: { is_paused: !on } }), { disabled: !can('admin') }) },
  ],
  rowActions: (r, reload) => [
    button('立即检查', async () => {
      const x = await api(`${BASE}/${r.id}/check`, { method: 'POST' });
      if (x.error) throw new Error(`取价失败：${x.error}`);
      toast(`当前 ${fmtNum(x.value)}，${x.triggered ? '已达到条件并发出提醒' : x.suppressed_by_cooldown ? '已达到条件，但还在冷却时间内，没有重复提醒' : '还没有达到条件'}`);
      await reload();
    }, { kind: 'small' }),
    pushTest(`${BASE}/${r.id}/test`, r.targets),
    button('记录', async () => {
      const { items } = await api(`/api/admin/monitor/events?rule_id=${r.id}&limit=50`);
      drawer({ title: name(r), subtitle: '最近 50 次检查', wide: true, body: table({ rows: items, emptyState: empty('还没有检查记录'), columns: [{ label: '时间', render: e => timeEl(e.checked_at) }, { label: '数值', render: e => fmtNum(e.value) }, { label: '状态', render: e => status(e.status) }, { label: '说明', class: 'wide', render: e => e.message || '—' }] }) });
    }, { kind: 'small' })],
  toForm: r => ({ ...r, metric: metricOf(r), minutes: r.check_interval / 60, cooldown_min: r.cooldown / 60 }),
  fields: row => [
    !row && { name: 'monitor_type', label: '在哪里监控', type: 'choice', options: [{ value: 'bazaar', label: '集市 Bazaar', hint: '大宗材料的买卖价和成交量' }, { value: 'ah', label: '拍卖行 AH', hint: '单件物品的一口价最低价' }] },
    !row && { name: 'item_id', label: '物品', required: true, wide: true, placeholder: 'ENCHANTED_DIAMOND_BLOCK 或 Hyperion', help: '填物品 ID 或英文名。' },
    (!row || row.monitor_type === 'bazaar') && { name: 'metric', label: '看哪个数值', type: 'select', options: Object.entries(METRICS).map(([value, label]) => ({ value, label })), showIf: v => row || v.monitor_type === 'bazaar' },
    { name: 'condition', label: '条件', type: 'select', options: [{ value: 'below', label: '低于' }, { value: 'above', label: '高于' }, { value: 'range', label: '在两个数之间' }] },
    { name: 'threshold', label: '数值', type: 'amount', required: true, placeholder: '1.5M', help: '可以写 20K、1.5M、2B。' },
    { name: 'threshold_max', label: '上限', type: 'amount', required: true, showIf: v => v.condition === 'range', check: (v, all) => (v < all.threshold ? '上限不能小于前一个数值' : '') },
    { name: 'targets', label: '推送到', type: 'targets' },
    { name: 'minutes', label: '检查间隔', type: 'number', unit: '分钟', min: 1, placeholder: '默认', check: v => (v < 1 ? '不能少于 1 分钟' : '') },
    { name: 'cooldown_min', label: '提醒后冷却', type: 'number', unit: '分钟', min: 1, placeholder: '默认', help: '冷却期内不重复提醒。', check: v => (v < 1 ? '不能少于 1 分钟' : '') },
    { name: 'note', label: '备注', wide: true },
  ].filter(Boolean),
  create: async v => { await api(BASE, { method: 'POST', body: body(v) }); },
  update: async (r, v) => { const { targets, ...rest } = body(v); await api(`${BASE}/${r.id}`, { method: 'PATCH', body: rest }); await syncTargets(`${BASE}/${r.id}`, r.targets, targets); },
}), {
  alerts: async () => (await api(BASE)).items.filter(r => !r.is_paused && r.last_error).map(r => ({ tone: 'warn', text: `监控「${name(r)}」取不到价格`, detail: r.last_error, id: 'monitor', params: { open: r.id } })),
});
function body({ minutes, cooldown_min, ...v }) { return { ...v, check_interval: minutes ? Math.round(minutes * 60) : null, cooldown: cooldown_min ? Math.round(cooldown_min * 60) : null }; }
