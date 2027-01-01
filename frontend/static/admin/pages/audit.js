import { api, definePage, empty, h, logTable, query, searchBox, segmented, timeEl } from '@admin/core';
import { ACTORS, actionLabel } from '@admin/labels';

export default definePage({
  id: 'audit', title: '操作记录', group: '系统', order: 50, keywords: '审计 audit 日志 谁改了 追溯',
  desc: '管理员、网站用户和 QQ 里做过的修改。密码和密钥的内容不会记录。',
  async render(ctx) {
    const st = ctx.state, holder = h('div'); st.actor ??= ctx.params.get('actor') || ''; st.q ??= ctx.params.get('q') || '';
    let timer;
    const draw = async () => {
      const t = logTable({
        load: p => api(`/api/admin/audit-logs?${query({ actor: st.actor, q: st.q, limit: 50, ...p })}`),
        emptyState: empty('没有符合条件的记录'),
        columns: [
          { label: '时间', render: a => timeEl(a.created_at) },
          { label: '谁', render: a => [h('b', null, a.username || '未登录'), h('small', null, ACTORS[a.actor] || a.actor)] },
          { label: '做了什么', class: 'wide', render: a => [actionLabel(a.action), a.target && `：${a.target}`, a.detail && h('small', null, a.detail)] },
          { label: '来源', render: a => a.ip ? [h('a', { href: `#/access?ip=${encodeURIComponent(a.ip)}` }, a.ip), h('small', null, a.device)] : '—' },
        ],
      });
      await t.start(); holder.replaceChildren(t.el);
    };
    await draw();
    return [h('div', { class: 'toolbar' }, segmented([{ value: '', label: '全部' }, ...Object.entries(ACTORS).map(([value, label]) => ({ value, label }))], st.actor, v => { st.actor = v; draw(); }, '操作者'),
      searchBox('搜索账号、IP、内容', v => { st.q = v; clearTimeout(timer); timer = setTimeout(draw, 300); }, st.q)), holder];
  },
});
