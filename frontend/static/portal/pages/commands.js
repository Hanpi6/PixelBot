import { api, commandHelp, definePage, empty, h, notationBox, searchBox, section, segmented } from '@admin/core';

const item = c => h('details', { id: `cmd-${c.name}` }, h('summary', null, h('code', null, `/${c.name}`), c.summary),
  h('div', { class: 'inner' }, commandHelp(c)));
export default definePage({
  id: 'commands', title: '指令列表', order: 20, role: 'guest', keywords: '命令 用法 help',
  desc: '在群里或私聊机器人时发送。点开可以看用法，点示例可以复制。',
  searchItems: async () => (await api('/api/portal/commands')).items.map(c => ({ kind: '指令', title: `/${c.name}`, text: `${c.name} ${c.aliases.join(' ')} ${c.summary}`, href: `#/commands?q=${encodeURIComponent(c.name)}` })),
  async render(ctx) {
    const d = await api('/api/portal/commands'), st = ctx.state, list = h('div', { class: 'cmds' }); st.cat ??= ''; st.q ??= (ctx.params.get('q') || '').toLowerCase();
    const draw = () => {
      const hits = d.items.filter(c => (!st.cat || c.category === st.cat) && `${c.name} ${c.aliases.join(' ')} ${c.summary} ${c.usages.join(' ')}`.toLowerCase().includes(st.q));
      list.replaceChildren(...(hits.length ? hits.map(item) : [empty('没有匹配的指令', '换个关键词试试')]));
      if (hits.length === 1) list.firstChild.open = true;
    };
    draw();
    return [h('div', { class: 'toolbar' }, segmented([{ value: '', label: '全部' }, ...d.categories.map(c => ({ value: c.key, label: c.label }))], st.cat, v => { st.cat = v; draw(); }), searchBox('搜索指令', v => { st.q = v; draw(); }, st.q)),
      h('section', { class: 'section' }, notationBox(d.notation), list),
      d.custom.length > 0 && section('快捷指令', { hint: '管理员设置的短指令，直接发送即可。' }, h('ul', { class: 'plain' }, d.custom.map(c => h('li', null, h('b', null, c.trigger), c.description && ` ${c.description}`))))];
  },
});
