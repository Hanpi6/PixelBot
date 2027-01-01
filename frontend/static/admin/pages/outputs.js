import { api, badge, bubble, button, can, confirmDialog, definePage, drawer, empty, enc, h, searchBox, segmented, table, toast } from '@admin/core';

const BASE = '/api/admin/outputs';
function openEditor(t, d0, ctx) {
  const syntax = d0.syntax;
  let saved = t.content, timer, seq = 0;
  const area = h('textarea', { rows: 16, spellcheck: 'false', 'aria-label': '模板内容', disabled: !can('admin') }); area.value = t.content;
  const preview = h('div', { 'aria-live': 'polite' }, bubble(t.render_error || t.preview, { error: !!t.render_error }));
  const refresh = async () => {
    const mine = ++seq;
    try { const r = await api(`${BASE}/preview`, { method: 'POST', body: { key: t.key, content: area.value } }); if (mine === seq) preview.replaceChildren(bubble(r.error || r.render_error || r.preview, { error: !!(r.error || r.render_error) })); }
    catch (e) { if (mine === seq) preview.replaceChildren(bubble(e.message, { error: true })); }
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(refresh, 400); };
  area.addEventListener('input', later);
  const insert = text => { area.setRangeText(text, area.selectionStart, area.selectionEnd, 'end'); area.focus(); later(); };
  const variable = (v, sub) => h('button', { type: 'button', class: sub ? 'sub' : '', disabled: !can('admin'), title: v.sample !== undefined ? `示例：${typeof v.sample === 'object' ? JSON.stringify(v.sample) : v.sample}` : null, onClick: () => insert(`{{ ${v.path || v.name} }}`) }, h('code', null, v.path || v.name), h('small', null, v.desc));
  const d = drawer({
    title: t.label, subtitle: t.description || t.command, wide: true, isDirty: () => area.value !== saved,
    body: h('div', { class: 'split' },
      h('div', { class: 'stack mono' }, h('h3', null, '模板'), area,
        t.has_card && h('p', { class: 'notation' }, d0.cards_enabled ? '这条查询平时用图片卡片回复。这里的文字在玩家加上「文字」、或图片发送失败时使用。' : '已在「设置」里关闭图片卡片，现在用这里的文字回复。'),
        h('small', null, '改完停顿一下，右边会用示例数据显示效果。写法说明见「使用说明」里的「回复文案」。'),
        h('details', null, h('summary', null, '默认模板'), h('pre', { style: 'white-space:pre-wrap;margin-top:8px' }, t.default)),
        syntax?.filters && h('small', null, '可用过滤器：', syntax.filters.join('、'))),
      h('div', { class: 'stack' }, h('h3', null, t.has_card ? '文字效果' : '效果预览'), preview, t.has_card && [h('h3', null, '卡片'), h('img', { src: `/api/admin/cards/${t.key}.png?v=${Date.now()}`, alt: `${t.label} 的卡片示例`, loading: 'lazy', class: 'card-preview' })], h('h3', null, '可用变量，点一下插入'), t.variables.length ? h('div', { class: 'vars' }, t.variables.flatMap(v => [variable(v), ...(v.fields || []).map(f => variable(f, true))])) : h('small', null, '这条回复没有变量'))),
    footer: can('admin') && [
      t.is_overridden && button('恢复默认', async () => { if (!await confirmDialog({ title: `把「${t.label}」恢复成默认文案？`, confirm: '恢复默认', danger: true })) return; await api(`${BASE}/${enc(t.key)}`, { method: 'DELETE' }); d.close(); await ctx.refresh(); toast('已恢复默认'); }, { kind: 'danger-text' }),
      h('span', { class: 'spacer' }), button('取消', () => d.request()),
      button('保存', async () => { await api(`${BASE}/${enc(t.key)}`, { method: 'PUT', body: { content: area.value } }); saved = area.value; d.close(); await ctx.refresh(); toast('已保存，约 2 秒后生效'); }, { kind: 'primary' })],
  });
}
export default definePage({
  id: 'outputs', title: '回复文案', group: '指令', order: 30, keywords: '输出模板 文字 格式 template',
  desc: '修改机器人每条回复的文字和排版。',
  searchItems: async () => (await api(BASE)).items.map(t => ({ kind: '回复文案', title: t.label, text: `${t.label} ${t.key} ${t.command} ${t.description}`, href: `#/outputs?open=${enc(t.key)}` })),
  actions: ctx => can('admin') && button('全部恢复默认', async () => { if (!await confirmDialog({ title: '把所有回复文案恢复成默认？', body: '你修改过的文案都会清除，无法撤销。', confirm: '全部恢复', danger: true })) return; const r = await api(`${BASE}/reset-all`, { method: 'POST' }); await ctx.refresh(); toast(`已恢复 ${r.deleted} 条文案`); }, { kind: 'danger-text' }),
  async render(ctx) {
    const d = await api(BASE), st = ctx.state; st.cat ??= ''; st.q ??= '';
    const cats = new Map(d.items.map(t => [t.category, t.category_label || t.category]));
    const holder = h('div');
    const draw = () => holder.replaceChildren(table({
      rows: d.items.filter(t => (!st.cat || (st.cat === '*' ? t.is_overridden : t.category === st.cat)) && `${t.label} ${t.key} ${t.command} ${t.description} ${t.content}`.toLowerCase().includes(st.q)),
      emptyState: empty('没有匹配的文案'), onRow: t => openEditor(t, d, ctx),
      columns: [
        { label: '文案', render: t => [h('b', null, t.label), h('small', null, t.key)] },
        { label: '指令', render: t => t.command && h('code', null, t.command) },
        { label: '效果', class: 'wide', render: t => t.render_error ? h('span', { class: 'error-text' }, `模板有错误：${t.render_error}`) : h('span', { class: 'muted' }, t.preview.split('\n').find(l => l.trim())?.slice(0, 80)) },
        { label: '状态', render: t => h('span', { class: 'chips' }, t.has_card && badge('有卡片', 'ok'), t.is_overridden ? badge('已修改', 'warn') : badge('默认')) }],
    }));
    draw();
    const open = d.items.find(t => t.key === ctx.params.get('open')); if (open) openEditor(open, d, ctx);
    return [h('div', { class: 'toolbar' }, segmented([{ value: '', label: '全部' }, ...[...cats].map(([value, label]) => ({ value, label })), { value: '*', label: '已修改', count: d.overridden }], st.cat, v => { st.cat = v; draw(); }), searchBox('搜索文案、指令或内容', v => { st.q = v; draw(); }, st.q)), holder];
  },
});
