import { api, badge, commandHelp, definePage, empty, h, notationBox, searchBox, section, segmented } from '@admin/core';

const command = c => h('details', null, h('summary', null, h('code', null, `/${c.name}`), c.summary, ' ', !c.enabled && badge('已停用', 'bad'), c.permission !== 'public' && badge(c.permission_label, 'warn')),
  h('div', { class: 'inner' }, commandHelp(c)));
export default definePage({
  id: 'docs', title: '使用说明', group: '指令', order: 40, keywords: '帮助 文档 教程 faq 模板语法',
  desc: '全部指令，以及各功能的规则和限制。',
  searchItems: async () => { const el = await guide(); return [...el.querySelectorAll('.section')].map(s => ({ kind: '说明', title: s.querySelector('h2').textContent, text: `${s.querySelector('h2').textContent} ${[...s.querySelectorAll('h3,summary')].map(x => x.textContent).join(' ')}`, href: `#/docs?to=${s.id}` })); },
  async render(ctx) {
    const [d, text] = await Promise.all([api('/api/admin/commands'), guide()]), st = ctx.state; st.cat ??= ''; st.q ??= '';
    const list = h('div', { class: 'cmds' }), present = new Set(d.items.map(c => c.category));
    const custom = (d.custom || []).filter(c => c.is_enabled);
    const draw = () => {
      const hits = d.items.filter(c => (!st.cat || c.category === st.cat) && `${c.name} ${(c.aliases || []).join(' ')} ${c.summary} ${(c.usages || []).join(' ')}`.toLowerCase().includes(st.q));
      list.replaceChildren(...(hits.length ? hits.map(command) : [empty('没有匹配的指令')]));
    };
    draw();
    const cmds = section('全部指令', { id: 'doc-commands', hint: '点开查看用法。这里和 /help 都会跟着「指令管理」的修改更新。' }, notationBox(d.notation),
      h('div', { class: 'toolbar', style: 'max-width:none' }, segmented([{ value: '', label: '全部' }, ...d.categories.filter(c => present.has(c.key)).map(c => ({ value: c.key, label: c.label }))], st.cat, v => { st.cat = v; draw(); }), searchBox('搜索指令', v => { st.q = v; draw(); }, st.q)), list,
      custom.length > 0 && h('div', null, h('h3', null, '自定义指令'), h('ul', null, custom.map(c => h('li', null, h('b', null, c.trigger), ' ', c.description || (c.kind === 'alias' ? `等于 ${c.target}` : '固定回复'))))));
    const body = h('div', { class: 'prose' }, cmds, text), secs = [...body.querySelectorAll('.section')];
    const to = ctx.params.get('to'); if (to) setTimeout(() => document.getElementById(to)?.scrollIntoView(), 0);
    return h('div', { class: 'docs' }, h('nav', { 'aria-label': '目录' }, secs.map(s => h('button', { type: 'button', onClick: () => s.scrollIntoView() }, s.querySelector('h2').textContent))), body);
  },
});
/** 说明正文由后端模板 _usage_docs.html 提供，是我们自己的内容，可以直接作为 HTML 使用 */
async function guide() {
  const resp = await fetch('/usage-docs', { credentials: 'same-origin' });
  if (!resp.ok) throw new Error('说明加载失败');
  const el = h('div', { class: 'prose' }); el.innerHTML = await resp.text();
  return el;
}
