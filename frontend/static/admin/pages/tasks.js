import { api, badge, button, can, confirmDialog, definePage, empty, enc, fmtDuration, formDrawer, h, section, table, timeEl, toast } from '@admin/core';

const ACTIONS = { run: '立即执行', pause: '暂停', resume: '恢复', interval: '修改间隔', remove: '移除', restart: '重启', request: '处理申请' };
const RESULT = { ok: ['成功', 'ok'], done: ['完成', 'ok'], error: ['失败', 'bad'], pending: ['等待中', 'warn'], processing: ['执行中', 'warn'] };
const result = s => badge(...(RESULT[s] || [s, 'plain']));
const short = v => { const s = typeof v === 'string' ? v : v ? JSON.stringify(v) : ''; return s.length > 200 ? `${s.slice(0, 200)}…` : s; };
export default definePage({
  id: 'tasks', title: '定时任务', group: '系统', order: 20, keywords: '调度 job 间隔 执行记录',
  desc: '机器人在后台自动做的事。操作会在几秒内由机器人执行。',
  alerts: async () => {
    const seen = new Set(), { items } = await api('/api/admin/tasks/logs?limit=100');
    // 只看每个任务最近一次的结果，已经恢复的不再提醒
    return items.filter(l => !seen.has(l.job_id) && seen.add(l.job_id)).filter(l => l.status === 'error').map(l => ({ tone: 'warn', text: `定时任务 ${l.job_id} 上次执行失败`, detail: l.error, id: 'tasks' }));
  },
  async render(ctx) {
    if (!ctx.state.timer) { ctx.state.timer = true; ctx.every(10000); }
    const [jobs, reqs, logs] = await Promise.all([api('/api/admin/tasks/jobs'), api('/api/admin/tasks/requests?limit=20'), api('/api/admin/tasks/logs?limit=50')]);
    const act = async (id, action, interval) => { const r = await api(`/api/admin/tasks/jobs/${enc(id)}/action`, { method: 'POST', body: { action, interval } }); setTimeout(() => ctx.refresh(true), 6000); await ctx.refresh(); return `已提交「${ACTIONS[action]}」，机器人约 5 秒内执行`; };
    const removed = jobs.overrides.filter(o => o.is_removed && !jobs.items.some(j => j.id === o.job_id)).map(o => ({ id: o.job_id, removed: true }));
    return [
      jobs.heartbeat?.stale !== false && h('p', { class: 'note bad' }, '机器人没有响应，提交的操作要等它恢复后才会执行。'),
      table({ rows: [...jobs.items, ...removed], emptyState: empty('还没有任务信息', '机器人启动后会显示在这里。'),
        columns: [
          { label: '任务', class: 'wide', render: j => [h('b', null, j.description || j.id), h('small', null, j.id)] },
          { label: '间隔', render: j => [j.interval_seconds ? `每 ${fmtDuration(j.interval_seconds)}` : '—', j.override?.interval_seconds && h('small', null, '已自定义')] },
          { label: '下次执行', render: j => (j.paused || j.removed ? '—' : timeEl(j.next_run_time)) },
          { label: '状态', render: j => j.removed ? badge('已移除', 'bad') : j.paused ? badge('已暂停', 'warn') : j.core ? badge('核心任务') : badge('运行中', 'ok') }],
        actions: can('admin') ? j => j.removed ? [button('恢复', async () => toast(await act(j.id, 'resume')), { kind: 'small' })] : [
          button('立即执行', async () => toast(await act(j.id, 'run')), { kind: 'small' }),
          button('修改', () => formDrawer({ title: j.description || j.id, subtitle: j.id, submitLabel: '保存间隔', values: { minutes: +(j.interval_seconds / 60).toFixed(2) }, fields: [{ name: 'minutes', label: '执行间隔', type: 'number', unit: '分钟', min: 0, required: true, check: v => (v > 0 ? '' : '请填写大于 0 的数字') }], submit: v => act(j.id, 'interval', Math.max(1, Math.round(v.minutes * 60))),
            extraActions: close => !j.core && button('移除任务', async () => { if (!await confirmDialog({ title: `移除任务 ${j.id}？`, body: '移除后不再自动执行，之后可以在列表里恢复。', confirm: '移除', danger: true })) return; const m = await act(j.id, 'remove'); close(); toast(m); }, { kind: 'danger-text' }) }), { kind: 'small' }),
          !j.core && button(j.paused ? '恢复' : '暂停', async () => toast(await act(j.id, j.paused ? 'resume' : 'pause')), { kind: 'small' })] : null }),
      h('div', { class: 'columns' },
        section('操作记录', { hint: '从后台提交的操作' }, table({ rows: reqs.items, pageSize: 10, emptyState: empty('还没有操作'), columns: [{ label: '操作', class: 'wide', render: r => [`${ACTIONS[r.kind] || r.kind} ${r.job_id || ''}`, h('small', { class: r.error ? 'error-text' : '' }, short(r.error) || r.requested_by)] }, { label: '结果', render: r => result(r.status) }, { label: '时间', render: r => timeEl(r.created_at) }] })),
        section('执行记录', { hint: '定时任务每次执行的结果' }, table({ rows: logs.items, pageSize: 10, emptyState: empty('还没有执行过'), columns: [{ label: '任务', class: 'wide', render: l => [l.job_id, h('small', { class: l.error ? 'error-text' : '' }, short(l.error || l.summary))] }, { label: '结果', render: l => result(l.status) }, { label: '时间', render: l => timeEl(l.started_at) }] }))),
    ];
  },
});
