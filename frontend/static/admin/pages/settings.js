import { api, badge, button, can, confirmDialog, definePage, h, searchBox, section, toast, toggle } from '@admin/core';

const BASE = '/api/admin/settings';
const TESTABLE = new Set(['hypixel_api_key', 'github_token', 'skycrypt_api_key']);
const CHOICES = { open: '回复所有人', whitelist: '仅白名单', DEBUG: '调试', INFO: '正常', WARNING: '仅警告', ERROR: '仅错误' };
const EXPERIMENTAL = '实验性功能'; // 有单独的页面，见 experimental.js
const anchor = i => `set-${i}`;

/** 每个设置项都由后端 SETTING_DEFS 描述，后端新增设置后这里会自动出现，不用改前端。 */
function control(it, reload) {
  const off = !can('super_admin');
  const save = async value => { const r = await api(`${BASE}/${it.key}`, { method: 'PUT', body: { value } }); toast(r.note || '已保存'); };
  if (it.type === 'bool') return toggle(!!it.value, async v => { await save(v); await reload(); }, { disabled: off, label: it.label });
  if (it.type === 'words') return h('a', { href: '#/names' }, '在「名称」页修改');
  if (it.type === 'sensitive') return h('a', { href: '#/sensitive' }, '在「敏感内容」页修改');
  if (it.type === 'choice') {
    const s = h('select', { disabled: off, 'aria-label': it.label, onChange: async () => { try { await save(s.value); await reload(); } catch (e) { s.value = it.value; toast(e.message, 'bad'); } } }, it.choices.map(c => h('option', { value: c }, it.choice_labels?.[c] || CHOICES[c] || c)));
    s.value = it.value; return s;
  }
  if (it.type === 'aliases') return h('a', { href: '#/aliases' }, '在「物品别名」页修改');
  const secret = it.type === 'secret';
  if (secret && off) return badge(it.configured ? '已设置' : '没有设置', it.configured ? 'ok' : 'warn');
  const input = h('input', { type: secret ? 'password' : it.type === 'int' ? 'number' : 'text', value: secret ? '' : it.value ?? '', placeholder: it.keys ? '输入要添加的密钥' : secret ? (it.configured ? '已设置，输入新的可替换' : '没有设置') : null, min: it.min, max: it.max, disabled: off, autocomplete: secret ? 'new-password' : 'off', 'aria-label': it.label });
  const ok = button(it.keys ? '添加' : '保存', async () => { await save(it.type === 'int' ? Number(input.value) : input.value.trim()); await reload(); }, { kind: 'primary', disabled: true });
  input.addEventListener('input', () => { ok.disabled = !input.value.trim() && (secret || it.type === 'int'); });
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !ok.disabled) ok.click(); });
  return [h('div', { class: 'row' }, input, it.unit && h('span', { class: 'muted' }, it.unit), !off && ok), it.keys?.map((k, i) => h('div', { class: 'row' }, h('span', null, `第 ${i + 1} 个${k.tail ? `，末尾 ${k.tail}` : ''}`), button('删除', async () => { if (!await confirmDialog({ title: `删除第 ${i + 1} 个${it.label}？`, body: '对应的公会将无法查询总资产。', confirm: '删除', danger: true })) return; await api(`${BASE}/${it.key}/keys/${k.id}`, { method: 'DELETE' }); await reload(); toast('已删除'); }, { kind: 'small danger-text' }))), secret && !it.keys && h('div', { class: 'row' },
    it.configured && button('显示', async e => { const btn = e.target; const { items } = await api(`${BASE}/secrets`); input.type = 'text'; input.value = items[it.key]; btn.hidden = true; }, { kind: 'small' }),
    TESTABLE.has(it.key) && it.configured && button('测试是否可用', async () => { const r = await api(`${BASE}/test/${it.key}`, { method: 'POST' }); toast(`${r.message}${r.remaining != null ? `，剩余额度 ${r.remaining}/${r.limit}` : ''}`, r.ok ? 'ok' : 'bad'); }, { kind: 'small' }))];
}
export default definePage({
  id: 'settings', title: '设置', group: '系统', order: 30, keywords: 'api key 密钥 hypixel 白名单 流量',
  desc: '保存后最多 60 秒生效，不用重启。',
  searchItems: async () => (await api(BASE)).items.map(i => ({ kind: '设置', title: i.label, text: `${i.label} ${i.key} ${i.help} ${i.category}`, href: i.category === EXPERIMENTAL ? '#/experimental' : `#/settings?open=${i.key}` })),
  alerts: async () => (await api(BASE)).items.filter(i => i.key === 'hypixel_api_key' && !i.configured).map(() => ({ tone: 'bad', text: '没有设置 Hypixel API 密钥', detail: '玩家和存档查询都会失败。', id: 'settings', params: { open: 'hypixel_api_key' } })),
  async render(ctx) {
    const { items: all } = await api(BASE), items = all.filter(i => i.category !== EXPERIMENTAL), st = ctx.state, focus = ctx.params.get('open');
    window.__APP__.zone = items.find(i => i.key === 'bot_timezone').value; // 改了时区不用刷新页面
    const cats = [...new Set(items.map(i => i.category))];
    // 访问控制最常用，放最前面；其余保持后端的顺序
    cats.sort((a, b) => Number(b === '访问控制') - Number(a === '访问控制'));
    const rows = items.map(it => ({ it, el: h('div', { class: `setting ${focus === it.key ? 'flash' : ''}`, id: `s-${it.key}` },
      h('div', null, h('h3', null, it.label, ' ', it.has_override && it.type !== 'secret' && badge('已修改', 'warn')), h('p', null, it.help, it.help && !/[。！？]$/.test(it.help) && '。'), it.restart && h('p', null, '重启机器人后生效。'),
        it.min != null && h('p', null, `可填 ${it.min} 到 ${it.max ?? '不限'}`)),
      h('div', { class: 'control' }, control(it, ctx.refresh), it.has_override && can('super_admin') && button('恢复默认', async () => {
        if (it.type === 'secret' && !await confirmDialog({ title: `清除后台保存的${it.label}？`, body: '会改用服务器 .env 里的值；.env 没有设置时，相关查询会失败。', confirm: '恢复默认', danger: true })) return;
        await api(`${BASE}/${it.key}`, { method: 'DELETE' }); await ctx.refresh(); toast('已恢复默认');
      }, { kind: 'small' }))) }));
    const secs = cats.map((c, i) => ({ c, id: anchor(i), el: section(c, { id: anchor(i) }, rows.filter(r => r.it.category === c).map(r => r.el)) }));
    const filter = q => { st.q = q; for (const r of rows) r.el.hidden = !`${r.it.label} ${r.it.key} ${r.it.help}`.toLowerCase().includes(q); for (const s of secs) s.el.hidden = rows.filter(r => r.it.category === s.c).every(r => r.el.hidden); };
    filter(st.q || '');
    if (focus) setTimeout(() => document.getElementById(`s-${focus}`)?.scrollIntoView({ block: 'center' }), 0);
    return [!can('super_admin') && h('p', { class: 'note' }, '只有超级管理员可以修改设置。'), searchBox('搜索设置', filter, st.q || ''),
      h('div', { class: 'settings' }, h('nav', { 'aria-label': '设置分类' }, secs.map(s => h('button', { type: 'button', onClick: () => s.el.scrollIntoView() }, s.c))), h('div', { class: 'stack' }, secs.map(s => s.el)))];
  },
});
