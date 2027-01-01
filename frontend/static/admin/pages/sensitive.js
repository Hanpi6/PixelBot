import { api, button, can, definePage, h, replace, section, toast, toggle } from '@admin/core';

const SETTINGS = '/api/admin/settings';
const lines = text => text.split('\n').map(x => x.trim()).filter(Boolean);

/** 敏感内容清单。由管理员填写，没有默认内容；规则在后端 app/core/safety.py。 */
export default definePage({
  id: 'sensitive', title: '敏感内容', group: '指令', order: 38, keywords: '屏蔽 违规 审查 关键词 敏感词',
  desc: '机器人发出的文字、卡片和推送在发送前审查，命中清单的部分只保留首尾，其余换成 *。',
  async render(ctx) {
    const { enabled, words } = await api('/api/admin/sensitive'), off = !can('super_admin');
    const count = h('small', { class: 'muted' });
    const tell = () => { count.textContent = `${lines(box.value).length} 个`; save.disabled = box.value === words; };
    const save = button('保存', async () => {
      await api(`${SETTINGS}/sensitive_words`, { method: 'PUT', body: { value: box.value } });
      await ctx.refresh(); toast('已保存，机器人最多 60 秒后生效');
    }, { kind: 'primary' });
    const box = h('textarea', { rows: 18, disabled: off, spellcheck: 'false', 'aria-label': '清单', onInput: tell });
    box.value = words; tell();
    const result = h('p', { class: 'muted', 'aria-live': 'polite' }, '结果显示在这里。');
    const input = h('input', { type: 'text', maxlength: 2000, placeholder: '输入玩家 ID、公会名或一句话', 'aria-label': '要测试的内容' });
    const test = h('form', { class: 'add-line', onSubmit: async e => {
      e.preventDefault();
      if (!input.value.trim()) { input.focus(); return; }
      try { const { text } = await api('/api/admin/sensitive/test', { method: 'POST', body: { text: input.value } }); replace(result, text === input.value ? '没有命中，会照原样发送。' : ['发送时显示为：', h('b', null, text)]); } catch (err) { toast(err.message, 'bad'); }
    } }, input, h('button', { type: 'submit', class: 'btn' }, '测试'));
    return [
      off && h('p', { class: 'note' }, '只有超级管理员可以修改。'),
      h('div', { class: 'items' }, h('div', { class: `item ${enabled ? '' : 'off'}` }, h('div', { class: 'item-main' }, h('b', null, '发送前审查'), h('div', { class: 'item-sub' }, enabled ? '已开启' : '已关闭，所有内容照原样发送')),
        toggle(enabled, async v => { await api(`${SETTINGS}/sensitive_enabled`, { method: 'PUT', body: { value: v } }); await ctx.refresh(); }, { disabled: off, label: '发送前审查' }))),
      section('测试', { hint: '按已经保存的清单审查。' }, test, result),
      section('清单', { hint: '每行一个词，不分大小写；繁体和简体要分别写。英文默认包含就算；开头加 = 表示要是完整的单词，例如 =bad 不会影响 badge。只有数字的词，和字母连在一起时才算。', actions: !off && save },
        !words && h('p', { class: 'note' }, '清单是空的，目前不会屏蔽任何内容。'), box, count),
    ];
  },
});
