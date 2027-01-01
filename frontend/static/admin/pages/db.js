import { api, button, can, confirmDialog, definePage, empty, enc, facts, fmtBytes, formDrawer, h, section, table, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/db';
const verdict = r => (r.ok ? toast(`数据完整，没有发现损坏（${r.size_mb} MB）`) : toast(`发现问题：${r.messages.join('；')}`, 'bad'));
export default definePage({
  id: 'db', title: '数据库', group: '数据', order: 20, keywords: '备份 恢复 清理 导出 sqlite',
  desc: '备份、恢复、清理和查看数据。',
  actions: ctx => can('admin') && button('立即备份', async () => { const r = await api(`${BASE}/backup`, { method: 'POST', body: { label: 'manual' } }); await ctx.refresh(); toast(`备份完成：${r.file}（${r.mb} MB）`); }, { kind: 'primary' }),
  async render(ctx) {
    const [st, backups, tables] = await Promise.all([api(`${BASE}/status`), api(`${BASE}/backups`), api(`${BASE}/tables`)]);
    const size = Object.values(st.database || {}).filter(v => typeof v === 'number');
    return [
      section('状态', { actions: [button('检查完整性', async () => verdict(await api(`${BASE}/integrity`))), can('super_admin') && button('清理旧数据', async () => {
        const { items } = await api(`${BASE}/cleanup-targets`);
        formDrawer({ title: '清理旧数据', submitLabel: '清理', values: { days: 30 }, fields: [{ name: 'targets', label: '清理哪些', type: 'checks', required: true, options: items.map(i => ({ value: i.key, label: i.label })) }, { name: 'days', label: '保留最近', type: 'number', unit: '天', min: 1, required: true, check: v => (v >= 1 ? '' : '至少保留 1 天') }],
          submit: async v => {
            const confirm = await confirmDialog({ title: `删除 ${v.days} 天以前的数据？`, body: '删除后无法撤销，建议先备份。等待发送的通知不会删除。', confirm: '删除', danger: true, phrase: 'CLEAN' });
            if (!confirm) throw new Error('没有执行清理');
            const r = await api(`${BASE}/cleanup`, { method: 'POST', body: { ...v, confirm } }); await ctx.refresh();
            return `清理完成，共删除 ${Object.values(r.deleted).reduce((a, b) => a + b, 0)} 条`;
          } });
      })] }, facts([['数据库大小', fmtBytes(st.database.total_bytes ?? Math.max(0, ...size))], ['数据表', st.tables], ['备份', `${st.backups.count} 份，${fmtBytes(st.backups.bytes)}`], ['缓存', `${st.cache.keys} 条，${st.cache.mb} MB`]])),
      section('备份', { hint: '恢复前会自动再备份一次当前数据。' }, table({ rows: backups.items, pageSize: 10, emptyState: empty('还没有备份', '修改设置或更新程序前，建议先备份一次。'), columns: [{ label: '文件', class: 'wide', render: b => b.file }, { label: '大小', render: b => `${b.mb} MB` }, { label: '时间', render: b => timeEl(b.modified_at) }],
        actions: b => [button('检查', async () => verdict(await api(`${BASE}/backups/${enc(b.file)}/integrity`)), { kind: 'small' }), can('super_admin') && button('恢复', async () => {
          const confirm = await confirmDialog({ title: '用这个备份替换当前数据？', body: [h('p', null, b.file), h('p', null, '备份之后的绑定、订阅和设置修改都会丢失。恢复后所有人（包括你）需要重新登录。')], confirm: '恢复', danger: true, phrase: 'RESTORE' });
          if (!confirm) return;
          const r = await api(`${BASE}/restore`, { method: 'POST', body: { file: b.file, confirm } }); await confirmDialog({ title: '恢复完成', body: `原来的数据保存在 ${r.safety_backup}。请重新登录，再到「运行状态」重启机器人。`, confirm: '去登录' }); location.href = '/login';
        }, { kind: 'small danger-text' })] })),
      browser(tables.items, ctx.state),
    ];
  },
});
function browser(tables, st) {
  const holder = h('div', { class: 'stack' });
  const pick = h('select', { 'aria-label': '选择数据表', onChange: e => { st.table = e.target.value; st.offset = 0; load(); } }, h('option', { value: '' }, '选择数据表'), tables.map(t => h('option', { value: t.name }, `${t.name}（${t.rows} 行）`)));
  pick.value = st.table || '';
  const load = async () => {
    if (!st.table) { holder.replaceChildren(); return; }
    try {
      const d = await api(`${BASE}/tables/${enc(st.table)}?limit=50&offset=${st.offset || 0}`), off = d.offset;
      const cell = v => { const s = v === null ? '空' : typeof v === 'object' ? JSON.stringify(v) : String(v); return h('span', { title: s.length > 80 ? s : null, class: v === null ? 'muted' : '' }, s.length > 80 ? `${s.slice(0, 80)}…` : s); };
      const cols = d.columns.map(c => c.name || c), t = d.rows.length ? table({ rows: d.rows, columns: cols.map((c, i) => ({ label: c, render: r => cell(Array.isArray(r) ? r[i] : r[c]) })) }) : empty('这个表是空的');
      t.classList.add('raw');
      holder.replaceChildren(t, h('div', { class: 'row' }, h('small', null, d.total ? `第 ${off + 1} 到 ${off + d.rows.length} 行，共 ${d.total} 行` : ''), h('span', { class: 'spacer' }), button('上一页', () => { st.offset = Math.max(0, off - 50); return load(); }, { disabled: !off }), button('下一页', () => { st.offset = off + 50; return load(); }, { disabled: off + 50 >= d.total })));
    } catch (e) { holder.replaceChildren(empty('读取失败', e.message)); }
  };
  load();
  const dl = format => button(`导出 ${format.toUpperCase()}`, () => { if (!st.table) { toast('先选择一个数据表', 'warn'); return; } h('a', { href: `${BASE}/tables/${enc(st.table)}/export?format=${format}&limit=5000`, download: '' }).click(); });
  return section('查看数据', { hint: '只能查看，密码和密钥会隐藏。最多导出最近的 5,000 行。', actions: [pick, dl('csv'), dl('json')] }, holder);
}
