import { api, badge, button, can, definePage, empty, enc, h, replace, searchBox, section, toast } from '@admin/core';

const BASE = '/api/admin/item-aliases';

/** 物品别名：查集市和拍卖行时可以用的叫法。规则在后端 app/services/alias_admin.py。 */
export default definePage({
  id: 'aliases', title: '物品别名', group: '指令', order: 37, keywords: '缩写 简称 叫法 集市 拍卖行 bz ahs alias',
  desc: '给物品设置其他叫法。例如把 juice 设为 Sludge Juice 的别名，发送 /bz juice 就直接显示 Sludge Juice。',
  async render(ctx) {
    const { items, text } = await api(BASE), st = ctx.state, on = can('admin');

    const name = h('input', { type: 'text', maxlength: 100, autocomplete: 'off', spellcheck: 'false', placeholder: 'Sludge Juice' });
    const alias = h('input', { type: 'text', maxlength: 500, autocomplete: 'off', spellcheck: 'false', placeholder: 'juice、sj' });
    const hints = h('div', { class: 'chips', 'aria-live': 'polite' });
    const pick = n => { name.value = n; replace(hints); alias.focus(); };
    let timer = 0;
    name.addEventListener('input', () => {
      clearTimeout(timer);
      const q = name.value.trim();
      if (q.length < 2) { replace(hints); return; }
      timer = setTimeout(async () => {
        if (!hints.children.length) replace(hints, h('small', { class: 'muted' }, '正在查找…'));
        try {
          const { names } = await api(`${BASE}/suggest?q=${enc(q)}`);
          if (name.value.trim() !== q) return; // 已经继续输入
          replace(hints, names.length ? names.map(n => button(n, () => pick(n), { kind: 'small' })) : h('small', { class: 'muted' }, '没有找到物品，请使用英文名'));
        } catch { replace(hints); }
      }, 300);
    });
    ctx.onLeave(() => clearTimeout(timer));
    const submit = h('button', { type: 'submit', class: 'btn primary' }, '添加');
    const add = h('form', { class: 'form', onSubmit: async e => {
      e.preventDefault();
      const missing = [name, alias].find(i => !i.value.trim());
      if (missing) { missing.focus(); return; }
      submit.disabled = true;
      try { const r = await api(BASE, { method: 'POST', body: { name: name.value, aliases: alias.value } }); await ctx.refresh(); toast(`已保存：${r.name}，机器人最多 60 秒后生效`); } catch (err) { toast(err.message, 'bad'); } finally { submit.disabled = false; }
    } },
    h('div', { class: 'field' }, h('label', { class: 'field' }, h('span', null, '物品名'), name, h('small', null, '输入一部分英文名，再点选下面的物品')), hints),
    h('label', { class: 'field' }, h('span', null, '别名'), alias, h('small', null, '可以填写多个，用顿号或逗号分开')),
    h('div', { class: 'field wide' }, h('div', null, submit)));

    const remove = a => button('×', async () => { await api(`${BASE}?alias=${enc(a)}`, { method: 'DELETE' }); await ctx.refresh(); toast(`已删除「${a}」`); }, { kind: 'chip-x', title: `删除「${a}」` });
    const rows = items.map(i => ({ i, el: h('div', { class: 'item' },
      h('div', { class: 'item-main' }, h('b', null, i.name), ' ', !i.known && badge('没有这个物品', 'warn'), h('div', { class: 'item-sub chips' }, i.aliases.map(a => h('span', { class: 'chip' }, a, on && remove(a))))),
      on && button('添加别名', () => { pick(i.name); add.scrollIntoView({ block: 'center' }); }, { kind: 'small' })) }));
    const none = empty('没有找到');
    const filter = q => { st.q = q; for (const { i, el } of rows) el.hidden = !`${i.name} ${i.aliases.join(' ')}`.toLowerCase().includes(q); none.hidden = rows.some(r => !r.el.hidden); };
    filter(st.q || '');

    const all = h('textarea', { rows: 8, spellcheck: 'false', 'aria-label': '全部别名', placeholder: 'Sludge Juice=juice、sj' }); all.value = text;
    const count = items.reduce((n, i) => n + i.aliases.length, 0);
    return [
      on ? section('添加别名', {}, add) : h('p', { class: 'note' }, '只有管理员可以修改。'),
      section('已设置的别名', { hint: items.length ? `${items.length} 个物品，共 ${count} 个别名` : '', actions: items.length > 5 && searchBox('搜索物品或别名', filter, st.q || '') },
        items.length ? [h('div', { class: 'items' }, rows.map(r => r.el)), none] : empty('还没有别名', '在上面添加，或在 QQ 发送 /alias 物品名 = 别名。')),
      can('super_admin') && section(null, {}, h('details', { class: 'fold' }, h('summary', null, '批量编辑'),
        h('div', { class: 'stack' }, h('p', { class: 'muted' }, '每行一个物品，写成「物品名=别名1、别名2」。可以整份复制备份，或一次贴上。'), all,
          h('div', null, button('保存全部', async () => { await api('/api/admin/settings/item_aliases', { method: 'PUT', body: { value: all.value } }); await ctx.refresh(); toast('已保存，机器人最多 60 秒后生效'); }, { kind: 'primary' }))))),
    ];
  },
});
