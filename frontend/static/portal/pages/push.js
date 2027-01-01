import { api, badge, bubble, button, definePage, drawer, empty, h, section, table, timeEl, toast } from '@admin/core';
import { NOTIFY_STATUS } from '@admin/labels';

const status = s => badge(...(NOTIFY_STATUS[s] || [s, 'plain']));
export default definePage({
  id: 'push', title: '推送测试', group: '我的', order: 40, role: 'user', keywords: '收不到 通知 测试消息',
  desc: '确认机器人能否发送私聊消息，并查看最近的推送。',
  async render(ctx) {
    const { items } = await api('/api/portal/push');
    const test = button('发送测试消息', async () => { await api('/api/portal/push/test', { method: 'POST' }); toast('已提交，机器人会在 30 秒内发给你'); for (const ms of [500, 12000, 35000]) setTimeout(() => ctx.refresh(true), ms); }, { kind: 'primary' });
    return [
      section('测试', { hint: '10 分钟内最多 3 次。', actions: test }, h('p', null, '收不到时，请先加机器人为好友，或检查是否屏蔽了临时会话，再重试。')),
      section('最近的推送', {}, table({ rows: items, emptyState: empty('还没有推送', '订阅或监控触发后会出现在这里。'), onRow: n => drawer({ title: '推送内容', body: h('div', { class: 'stack' }, h('p', null, status(n.status)), bubble(n.content)) }), columns: [
        { label: '内容', class: 'wide', render: n => n.content.split('\n').find(Boolean)?.slice(0, 80) }, { label: '状态', render: n => status(n.status) }, { label: '时间', render: n => timeEl(n.sent_at || n.created_at) }] })),
    ];
  },
});
