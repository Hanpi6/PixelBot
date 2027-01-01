import { api, badge, button, can, definePage, h, section, table, toast } from '@admin/core';

const BASE = '/api/admin/portal';
export default definePage({
  id: 'portal', title: '网站内容', group: '网站', order: 20, keywords: '开放 栏目 显示 隐藏 访客 注册 普通用户 界面',
  desc: '决定访客和普通用户能看到哪些内容。隐藏的栏目，对应的功能也会一起关闭。',
  actions: () => h('a', { class: 'btn', href: '#/settings?open=web_register_enabled' }, '注册和数量限制'),
  async render() {
    const d = await api(BASE), config = d.config, off = !can('admin');
    const box = (s, who, label) => h('input', { type: 'checkbox', checked: config.sections[s.key][who], disabled: off, 'aria-label': `${s.label}对${label}显示`, onChange: e => { config.sections[s.key][who] = e.target.checked; save.disabled = false; } });
    const save = button('保存', async () => { await api(BASE, { method: 'PUT', body: config }); toast('已保存，几秒内生效'); }, { kind: 'primary', disabled: true });
    return [
      section('栏目', { hint: '管理员始终可以看到完整的后台。', actions: d.register_enabled ? badge('已开放注册', 'ok') : badge('没有开放注册', 'warn') }, table({ rows: d.sections, columns: [
        { label: '栏目', class: 'wide', render: s => [h('b', null, s.label), h('small', null, s.desc)] },
        { label: '访客', render: s => s.guest_allowed ? box(s, 'guest', '访客') : h('span', { class: 'muted' }, '需要登录') },
        { label: '普通用户', render: s => box(s, 'user', '普通用户') }] })),
      section('指令列表里显示的分类', { hint: '管理指令从不公开。取消勾选只是不在网站上显示，QQ 里仍然可以使用。' }, h('div', { class: 'checks' }, d.categories.map(c => h('label', null, h('input', { type: 'checkbox', checked: !config.hidden_categories.includes(c.key), disabled: off, onChange: e => { config.hidden_categories = e.target.checked ? config.hidden_categories.filter(k => k !== c.key) : [...config.hidden_categories, c.key]; save.disabled = false; } }), h('span', null, c.label))))),
      !off && h('div', { class: 'row' }, save, h('small', null, '想看访客看到的样子，请用浏览器的无痕窗口打开网站。')),
    ];
  },
});
