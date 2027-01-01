import { api, badge, bubble, button, can, confirmDialog, definePage, empty, enc, form, formDrawer, h, searchBox, segmented, table, toast } from '@admin/core';

const BASE = '/api/admin/commands';
const words = text => text.split(/[,，、\s]+/).filter(Boolean);
const REASONS = { disabled: '指令已停用', removed_command: '这个旧名称已经不用了', removed_subcommand: '这个旧子指令名称已经不用了', chat: '指令后面直接接着文字，当作聊天内容' };

function openEditor(c, features, ctx) {
  // 只提交改过的部分，没动的内容继续跟随系统默认
  const initial = { name: c.name, aliases: (c.aliases || []).join('、'), enabled: c.enabled, feature: c.feature || '', summary: c.summary || '', details: (c.details || []).join('\n'), examples: (c.examples || []).join('\n') };
  const subs = (c.sub_flat || []).map(s => {
    const init = { name: s.name, aliases: (s.aliases || []).join('、'), desc: s.desc || '', example_args: s.example_args || '' };
    const f = form([{ name: 'name', label: '名称', required: true }, { name: 'aliases', label: '别名' }, { name: 'desc', label: '说明', wide: true }, { name: 'example_args', label: '示例参数', wide: true }], init);
    return { s, f, el: h('details', { class: 'subcmd', style: `margin-left:${Math.min(3, s.depth || 0) * 16}px` }, h('summary', null, h('code', null, s.usage || s.name), ' ', s.is_overridden && badge('已修改', 'warn')), f.el) };
  });
  formDrawer({
    title: `/${c.name}`, subtitle: `${c.category_label}，${c.permission_label}可用`, wide: true, values: initial, isDirty: () => subs.some(x => x.f.isDirty()),
    fields: [
      { name: 'name', label: '指令名', required: true, help: '改名后旧名称立即失效，除非把它加到别名里。' },
      { name: 'aliases', label: '别名', help: '用顿号、逗号或空格分开。' },
      { name: 'feature', label: '群功能开关', type: 'select', options: [{ value: '', label: '不受限制' }, ...features.map(f => ({ value: f.key, label: f.label }))], help: '群里关闭该功能后，这条指令不会回复。' },
      { name: 'enabled', label: '启用', type: 'toggle' },
      { name: 'summary', label: '简介', wide: true, help: '显示在 /help 列表里。' },
      { name: 'details', label: '详细说明', type: 'textarea', wide: true, help: '每行一条。' },
      { name: 'examples', label: '示例', type: 'textarea', wide: true, rows: 3, help: '每行一条。' },
    ],
    after: subs.length ? h('div', { style: 'margin-top:24px' }, h('h3', { style: 'margin-bottom:8px' }, `子指令（${subs.length}）`), h('div', { class: 'subcmds' }, subs.map(x => x.el))) : null,
    extraActions: close => c.is_overridden && button('恢复默认', async () => {
      if (!await confirmDialog({ title: `把 /${c.name} 恢复成默认设置？`, body: '名称、别名、说明和子指令的修改都会清除。', confirm: '恢复默认', danger: true })) return;
      await api(`${BASE}/${enc(c.key)}`, { method: 'DELETE' }); close(); await ctx.refresh(); toast('已恢复默认');
    }, { kind: 'danger-text' }),
    submit: async v => {
      const body = {};
      for (const k of Object.keys(initial)) if (v[k] !== initial[k]) body[k] = k === 'aliases' ? words(v[k]) : v[k];
      if (subs.some(x => x.f.isDirty())) {
        const bad = subs.find(x => !x.f.validate());
        if (bad) { bad.el.open = true; throw new Error(`子指令「${bad.s.name}」没有填完整`); }
        body.subcommands = subs.map(x => { const sv = x.f.values(); return { path: x.s.path, ...sv, aliases: words(sv.aliases) }; });
      }
      if (Object.keys(body).length) await api(`${BASE}/${enc(c.key)}`, { method: 'PUT', body });
      await ctx.refresh();
      return '已保存，约 2 秒后生效';
    },
  });
}

async function explain(text) {
  const [r, d] = await Promise.all([api(`${BASE}/route-preview`, { method: 'POST', body: { text } }), api(BASE)]);
  if (r.kind === 'block') return bubble(`不会回复：${REASONS[r.reason] || r.reason}`, { error: true });
  const first = text.trim().replace(/^[/／]/, '').split(/\s+/)[0].toLowerCase();
  const custom = d.custom.find(c => c.is_enabled && c.trigger.toLowerCase() === first);
  if (custom) return bubble(`自定义指令「${custom.trigger}」${custom.kind === 'alias' ? `，等于 ${custom.target}` : '，固定回复'}`);
  const cmd = d.items.find(c => [c.name, ...(c.aliases || [])].some(n => n.toLowerCase() === first));
  if (cmd) return bubble(`会执行 /${cmd.name}：${cmd.summary}\n${cmd.permission_label}可用`);
  return bubble(r.kind === 'rewrite' ? `识别为 ${r.text}` : '不是指令，机器人不会处理', { error: r.kind !== 'rewrite' });
}

export default definePage({
  id: 'commands', title: '指令管理', group: '指令', order: 10, keywords: '改名 别名 停用 help',
  desc: '修改指令的名称、别名、说明和子指令。/help 会同步更新。',
  searchItems: async () => (await api(BASE)).items.map(c => ({ kind: '指令', title: `/${c.name}`, text: `${c.name} ${(c.aliases || []).join(' ')} ${c.summary} ${c.key}`, href: `#/commands?open=${enc(c.key)}` })),
  actions: () => button('测试一条消息', () => {
    const out = h('div');
    formDrawer({ title: '测试一条消息', subtitle: '看看机器人会把它识别成哪条指令，不会真的执行。', submitLabel: '测试', fields: [{ name: 'text', label: '消息内容', wide: true, required: true, placeholder: '/sb steve' }], after: h('div', { style: 'margin-top:16px' }, out),
      submit: async v => { out.replaceChildren(await explain(v.text)); throw new Error(''); } });
  }),
  async render(ctx) {
    const d = await api(BASE), st = ctx.state;
    st.cat ??= ''; st.q ??= '';
    const present = new Set(d.items.map(c => c.category));
    const known = d.categories.filter(c => present.has(c.key));
    const extra = [...present].filter(k => !known.some(c => c.key === k)).map(k => ({ key: k, label: k }));
    const holder = h('div');
    const draw = () => holder.replaceChildren(table({
      rows: d.items.filter(c => (!st.cat || (st.cat === '*' ? c.is_overridden : c.category === st.cat)) && `${c.name} ${(c.aliases || []).join(' ')} ${c.summary} ${(c.usages || []).join(' ')}`.toLowerCase().includes(st.q)),
      emptyState: empty('没有匹配的指令'), onRow: can('admin') ? c => openEditor(c, d.features, ctx) : null,
      columns: [
        { label: '指令', render: c => [h('code', null, `/${c.name}`), h('small', null, (c.aliases || []).slice(0, 5).join('、'))] },
        { label: '用途', class: 'wide', render: c => c.summary },
        { label: '谁能用', render: c => c.permission_label },
        { label: '状态', render: c => h('span', { class: 'chips' }, !c.enabled ? badge('已停用', 'bad') : badge('启用', 'ok'), c.is_overridden && badge('已修改', 'warn')) },
        { label: '子指令', class: 'num', render: c => (c.sub_flat || []).length || '—' }],
    }));
    draw();
    const open = d.items.find(c => c.key === ctx.params.get('open'));
    if (open && can('admin')) openEditor(open, d.features, ctx);
    return [h('div', { class: 'toolbar' }, segmented([{ value: '', label: '全部' }, ...[...known, ...extra].map(c => ({ value: c.key, label: c.label })), { value: '*', label: '已修改' }], st.cat, v => { st.cat = v; draw(); }), searchBox('搜索指令、别名或用途', v => { st.q = v; draw(); }, st.q)), holder];
  },
});
