import { api, badge, button, can, definePage, drawer, empty, bubble, facts, fmtTime, formDrawer, h, loadTargetNames, segmented, table, targetList, timeEl, toast } from '@admin/core';
import { NOTIFY_STATUS } from '@admin/labels';

const BASE = '/api/admin/notifications';
// 锻造推送会提前写好，到时间才发送
const waiting = n => n.send_at && !n.retry_count && Date.parse(/Z|[+-]\d\d:\d\d$/.test(n.send_at) ? n.send_at : `${n.send_at}Z`) > Date.now();
const status = n => waiting(n) ? badge('已定时', 'plain') : badge(...(NOTIFY_STATUS[n.status] || [n.status, 'plain']));
const resend = async (n, ctx) => { await api(`${BASE}/${n.id}/resend`, { method: 'POST' }); toast('已加入发送队列，机器人会在 30 秒内发出'); await ctx.refresh(); };

export default definePage({
  id: 'notify', title: '通知记录', group: '推送', order: 40, keywords: '发送失败 重发 测试消息',
  desc: '所有自动推送的消息和送达情况。',
  alerts: async () => { const { items } = await api(`${BASE}?status=failed&limit=200`); return items.length ? [{ tone: 'bad', text: `${items.length}${items.length === 200 ? '+' : ''} 条通知没有送达`, detail: items[0].error, id: 'notify', params: { status: 'failed' } }] : []; },
  actions: ctx => can('admin') && [
    button('重发全部失败', async () => { const r = await api(`${BASE}/retry-failed`, { method: 'POST' }); toast(r.queued ? `${r.queued} 条通知已重新加入发送队列` : '没有失败的通知'); await ctx.refresh(); }),
    button('发送测试消息', () => formDrawer({
      title: '发送测试消息', submitLabel: '发送', values: { content: '这是一条来自后台的测试消息。' },
      fields: [{ name: 'targets', label: '发送到', type: 'targets', required: true }, { name: 'content', label: '内容', type: 'textarea', wide: true, required: true }],
      submit: async v => { for (const t of v.targets) { const [target_type, target_id] = t.split(':'); await api(`${BASE}/test`, { method: 'POST', body: { target_type, target_id, content: v.content } }); } ctx.refresh(true); return '已加入发送队列，机器人会在 30 秒内发出'; },
    }), { kind: 'primary' })],
  async render(ctx) {
    const st = ctx.state; st.status ??= ctx.params.get('status') || '';
    if (!st.timer) { st.timer = true; ctx.every(20000); }
    const [{ items }] = await Promise.all([api(`${BASE}?limit=200${st.status ? `&status=${st.status}` : ''}`), loadTargetNames().catch(() => {})]);
    return [
      segmented([{ value: '', label: '全部' }, { value: 'failed', label: '失败' }, { value: 'pending', label: '等待发送' }, { value: 'sent', label: '已送达' }], st.status, v => { st.status = v; ctx.refresh(); }),
      table({ rows: items, emptyState: empty('没有通知', st.status ? '这个状态下没有记录。' : '订阅、监控或市长推送触发后会出现在这里。'),
        onRow: n => { const d = drawer({ title: '通知详情', body: h('div', { class: 'stack' }, facts([['状态', status(n)], ['发送到', targetList([n])], waiting(n) && ['发送时间', fmtTime(n.send_at, true)], ['创建时间', fmtTime(n.created_at, true)], ['送达时间', fmtTime(n.sent_at, true)]].filter(Boolean)), n.error && h('p', { class: 'note bad' }, n.error), bubble(n.content)), footer: can('admin') && button('重新发送', async () => { await resend(n, ctx); d.close(); }, { kind: 'primary' }) }); },
        columns: [
          { label: '内容', class: 'wide', render: n => [(n.content || n.event_id || '').split('\n').find(Boolean)?.slice(0, 90), n.error && h('small', { class: 'error-text' }, n.error)] },
          { label: '发送到', render: n => targetList([n]) }, { label: '状态', render: status }, { label: '时间', render: n => timeEl(n.sent_at || (waiting(n) ? n.send_at : n.created_at)) }],
        actions: can('admin') ? n => [button('重发', () => resend(n, ctx), { kind: 'small' })] : null }),
    ];
  },
});
