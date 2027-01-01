import { api, badge, bubble, button, can, h, resourcePage, toggle } from '@admin/core';

const BASE = '/api/admin/custom-commands';
export default resourcePage({
  id: 'custom', title: '自定义指令', group: '指令', order: 20, noun: '自定义指令', keywords: '缩写 固定回复 快捷',
  desc: '给常用指令起个短名，或设置固定回复。修改后约 10 秒生效。',
  list: BASE, itemUrl: c => `${BASE}/${c.id}`, rowTitle: c => c.trigger, searchText: c => `${c.trigger} ${c.target} ${c.description}`,
  emptyHint: '例如：发送「查 玩家名」等于发送「/sb 玩家名」。',
  filters: [{ label: '全部', value: 'all' }, { label: '缩写', value: 'alias', match: c => c.kind === 'alias' }, { label: '固定回复', value: 'reply', match: c => c.kind === 'reply' }],
  columns: [
    { label: '触发词', render: c => [h('b', null, c.trigger), h('small', null, c.kind === 'alias' ? '缩写' : '固定回复')] },
    { label: '内容', class: 'wide', render: c => [c.kind === 'alias' ? h('code', null, c.target) : c.target.slice(0, 120), h('small', null, c.description)] },
    { label: '限制', render: c => h('span', { class: 'chips' }, c.require_admin && badge('仅管理员', 'warn'), c.feature && badge(c.feature), !c.require_admin && !c.feature && '无') },
    { label: '使用次数', class: 'num', render: c => c.use_count },
    { label: '启用', render: c => toggle(c.is_enabled, async on => { await api(`${BASE}/${c.id}`, { method: 'PATCH', body: { is_enabled: on } }); c.is_enabled = on; }, { disabled: !can('admin') }) },
  ],
  defaults: { is_enabled: true, kind: 'alias' },
  fields: (row, data) => [
    { name: 'kind', label: '类型', type: 'choice', options: [{ value: 'alias', label: '缩写', hint: '换成一条内置指令来执行' }, { value: 'reply', label: '固定回复', hint: '直接回复一段文字' }] },
    { name: 'trigger', label: '触发词', required: true, placeholder: '查', check: v => ((data?.reserved || []).includes(v.toLowerCase()) ? '这个词已经是内置指令' : '') },
    { name: 'feature', label: '群功能开关', type: 'select', options: [{ value: '', label: '不受限制' }, ...(data?.features || []).map(f => ({ value: f.key, label: f.label }))] },
    { name: 'target', label: '内容', type: 'textarea', wide: true, required: true, placeholder: '/sb {args}', help: '缩写写成内置指令，{args} 代表触发词后面的文字。固定回复还可以用 {qq}、{group}、{time}、{date}。' },
    { name: 'description', label: '备注', wide: true },
    { name: 'require_admin', label: '仅管理员可用', type: 'toggle' },
    { name: 'is_enabled', label: '启用', type: 'toggle' },
    { name: '_preview', label: '试一下', build: () => {
      const args = h('input', { type: 'text', value: 'steve', 'aria-label': '示例参数' }), out = h('div');
      const el = h('div', { class: 'stack' }, h('div', { class: 'row', style: 'flex-wrap:nowrap' }, args, button('预览结果', async e => {
        const box = e.target.closest('.form'), kind = box.querySelector('input[type=radio]:checked').value, target = box.querySelector('textarea').value;
        const r = await api(`${BASE}/preview`, { method: 'POST', body: { kind, target, args: args.value, qq: '10001', group: '20001' } });
        out.replaceChildren(bubble(r.output));
      })), out);
      return { el, get: () => null, grouped: true };
    } },
  ],
  create: ({ _preview, ...body }) => api(BASE, { method: 'POST', body }).then(() => null),
  update: (c, { _preview, ...body }) => api(`${BASE}/${c.id}`, { method: 'PATCH', body }),
});
