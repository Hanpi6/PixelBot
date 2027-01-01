import { api, badge, button, can, confirmDialog, definePage, drawer, empty, facts, fmtTime, h, logTable, query, searchBox, segmented, timeEl, toast } from '@admin/core';
import { ACTORS } from '@admin/labels';

const PATHS = [[/^\/$/, '打开网站'], [/^\/login$/, '打开登录页'], [/^\/register$/, '打开注册页'], [/^\/dashboard$/, '打开管理后台'], [/^\/api\/auth\/login$/, '登录'], [/^\/api\/auth\/register$/, '注册'], [/^\/api\/auth\/logout$/, '退出登录'],
  [/^\/api\/portal\/me$/, '读取网站栏目'], [/^\/api\/portal\/docs/, '看使用说明'], [/^\/api\/portal\/commands/, '看指令列表'], [/^\/api\/portal\/link/, '账号绑定'], [/^\/api\/portal\/subs/, '我的订阅'], [/^\/api\/portal\/monitors/, '价格监控'], [/^\/api\/portal\/push/, '推送测试'], [/^\/api\/portal\/account/, '我的账号'], [/^\/api\/admin\//, '管理后台']];
const what = r => PATHS.find(([re]) => re.test(r.path))?.[1] || '其他';
const result = r => r.status === 401 && r.path === '/api/auth/login' ? badge('登录失败', 'bad') : r.status === 401 ? badge('未登录', 'warn') : r.status === 403 ? badge('被拒绝', 'bad') : r.status === 429 ? badge('太频繁或已锁定', 'bad') : r.status >= 500 ? badge('程序出错', 'bad') : r.status >= 400 ? badge('失败', 'warn') : badge('成功', 'ok');

const detail = r => {
  const d = drawer({ title: what(r), subtitle: fmtTime(r.created_at, true), body: h('div', { class: 'stack' }, facts([['账号', r.username || '访客'], ['身份', ACTORS[r.actor]], ['IP', r.ip], ['设备', r.device], ['结果', result(r)], ['状态码', r.status], ['用时', `${r.duration_ms} ms`], r.session_id && ['登录会话', `#${r.session_id}`]]), h('p', null, '请求：', h('code', null, `${r.method} ${r.path}`)), h('p', null, h('small', null, r.user_agent || '没有提供设备信息'))),
    footer: [can('admin') && r.actor !== 'admin' && button('封禁这个 IP', async () => {
      if (!await confirmDialog({ title: `封禁 ${r.ip}？`, body: '这个 IP 的所有人都无法访问网站。可以在「安全」页解除。', confirm: '封禁', danger: true })) return;
      await api('/api/admin/ip-blocks', { method: 'POST', body: { ip: r.ip, reason: '从访问记录封禁' } }); d.close(); toast('已封禁');
    }, { kind: 'danger-text' }), h('span', { class: 'spacer' }), h('a', { class: 'btn', href: `#/access?ip=${encodeURIComponent(r.ip)}` }, '这个 IP 的全部记录')] });
};
export default definePage({
  id: 'access', title: '访问记录', group: '网站', order: 30, role: 'admin', keywords: '访客 ip 设备 日志 谁来过',
  desc: '谁在什么时间、用什么设备访问了网站。没有登录的记为访客。后台自动刷新的请求不记录。',
  async render(ctx) {
    const st = ctx.state, holder = h('div'); st.actor ??= ''; st.q ??= ctx.params.get('ip') || ctx.params.get('q') || ''; st.problem ??= false;
    let timer;
    const draw = async () => {
      const t = logTable({
        load: p => api(`/api/admin/access-logs?${query({ actor: st.actor, q: st.q, problem: st.problem, limit: 50, ...p })}`),
        emptyState: empty('没有符合条件的记录'), onRow: detail,
        columns: [
          { label: '时间', render: r => timeEl(r.created_at) },
          { label: '账号', render: r => r.username ? [h('b', null, r.username), h('small', null, ACTORS[r.actor])] : '访客' },
          { label: '内容', class: 'wide', render: r => [what(r), h('small', null, `${r.method} ${r.path}`)] },
          { label: 'IP 和设备', render: r => [r.ip, h('small', null, r.device)] },
          { label: '结果', render: result },
        ],
      });
      await t.start(); holder.replaceChildren(t.el);
    };
    await draw();
    return [h('div', { class: 'toolbar' }, h('div', { class: 'row' },
      segmented([{ value: '', label: '全部' }, { value: 'guest', label: '访客' }, { value: 'user', label: '用户' }, { value: 'admin', label: '管理员' }], st.actor, v => { st.actor = v; draw(); }, '身份'),
      h('label', { class: 'row' }, h('input', { type: 'checkbox', checked: st.problem, onChange: e => { st.problem = e.target.checked; draw(); } }), '只看失败和被拒绝的')),
      searchBox('搜索账号、IP、设备', v => { st.q = v; clearTimeout(timer); timer = setTimeout(draw, 300); }, st.q)), holder];
  },
});
