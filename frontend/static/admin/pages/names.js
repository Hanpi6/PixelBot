import { api, button, can, definePage, empty, h, replace, searchBox, section, toast } from '@admin/core';

const field = (label, value, placeholder, onInput) => h('input', { type: 'text', value, placeholder, maxlength: 30, disabled: !can('super_admin'), 'aria-label': label, onInput: e => onInput(e.target.value.trim()) });

/** 机器人用到的全部名称。清单由后端 app/services/names.py 产生，游戏资料新增内容后这里会自动出现。 */
export default definePage({
  id: 'names', title: '名称', group: '指令', order: 36, keywords: '改名 替换 翻译 英文 原名 地牢 叫法 术语 词汇',
  desc: '左边是英文原名和默认翻译，右边填写自己的译名。改一次，卡片、文字回复、推送和网站的指令说明都会一起变。',
  async render(ctx) {
    const d = await api('/api/admin/names'), st = ctx.state, off = !can('super_admin');
    const own = new Map(d.groups.flatMap(g => g.items).filter(i => i.own).map(i => [i.name, i.own]));
    const others = d.others.map(o => [...o]), saved = d.text;
    // 空白表示不改；行里的顺序不影响结果
    const text = () => [...[...own].filter(([, v]) => v), ...others.filter(([a, b]) => a || b)].map(([a, b]) => `${a}=${b}`).join('\n');
    const put = async value => { await api('/api/admin/settings/card_words', { method: 'PUT', body: { value } }); await ctx.refresh(); toast('已保存，机器人最多 60 秒后生效'); };
    const save = button('保存', () => put(text()), { kind: 'primary', disabled: true });
    const initial = text(), changed = () => { save.disabled = text() === initial; };

    const rows = d.groups.flatMap(g => g.items.map(i => ({ g, i, el: h('label', { class: `name-row ${i.own ? 'own' : ''}` },
      h('span', null, h('b', null, i.en), h('small', null, i.en === i.name ? '默认不翻译' : `默认：${i.name}`)),
      field(`${i.en} 的译名`, i.own, i.auto, v => { own.set(i.name, v); changed(); }),
      h('small', null, i.own ? (i.own === i.name ? '不变' : '已修改') : i.auto !== i.name ? '跟着变' : '')) })));
    const secs = d.groups.map(g => ({ g, el: section(g.label, {}, h('div', { class: 'names' }, rows.filter(r => r.g === g).map(r => r.el))) }));
    const none = empty('没有找到', '可以在最下面的「其他词」里添加。');
    const filter = () => {
      for (const { i, el } of rows) el.hidden = (st.only && !i.own && i.auto === i.name) || !`${i.name} ${i.en} ${i.own} ${i.auto}`.toLowerCase().includes(st.q || '');
      for (const s of secs) s.el.hidden = rows.filter(r => r.g === s.g).every(r => r.el.hidden);
      none.hidden = secs.some(s => !s.el.hidden);
    };
    const only = h('label', { class: 'row' }, h('input', { type: 'checkbox', checked: !!st.only, onChange: e => { st.only = e.target.checked; filter(); } }), '只看改过的');

    const list = h('div', { class: 'words' });
    const drawOthers = () => replace(list, others.map((o, n) => h('div', { class: 'row' },
      field('原来的词', o[0], '原来的词', v => { o[0] = v; changed(); }), h('span', { class: 'muted' }, '改成'), field('新的词', o[1], '新的词', v => { o[1] = v; changed(); }),
      !off && button('删除', () => { others.splice(n, 1); drawOthers(); changed(); }, { kind: 'small' }))));
    drawOthers(); filter();
    const all = h('textarea', { rows: 8, 'aria-label': '全部改过的名称', disabled: off, spellcheck: 'false' }); all.value = saved;

    return [
      off && h('p', { class: 'note' }, '只有超级管理员可以修改。'),
      h('p', { class: 'muted' }, '留空则使用默认翻译（输入框里的灰字是现在显示的内容），想直接显示英文就填英文原名。改了「地牢」，「地牢大厅」这类名称会跟着变，也可以单独填写；想让它保持默认，就填默认翻译。'),
      h('div', { class: 'toolbar names-bar' }, searchBox('搜索英文或中文', q => { st.q = q; filter(); }, st.q || ''), h('div', { class: 'row' }, only, h('a', { href: '#/cards' }, '看卡片预览'), !off && save)),
      secs.map(s => s.el), none,
      section('其他词', { hint: '上面没有的词写在这里，要和回复里的写法一样。英文要写完整的单词。', actions: !off && button('加一个', () => { others.push(['', '']); drawOthers(); list.lastElementChild.querySelector('input').focus(); }) }, list),
      section('全部改过的名称', { hint: '每行一个「默认翻译=自己的译名」。可以整份复制出来备份，或者贴上来一次改完。', actions: !off && button('保存这份清单', () => put(all.value)) }, all),
    ];
  },
});
