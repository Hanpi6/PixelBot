import { api, badge, h, knownTargets, resourcePage, timeEl } from '@admin/core';

const BASE = '/api/admin/qq-users';
let supers = new Set();
const isSuper = u => u.is_super_admin || supers.has(u.qq_id);
export default resourcePage({
  id: 'users', title: 'QQ 用户', group: '成员', order: 10, noun: '用户', keywords: '权限 管理员 白名单 黑名单 封禁',
  desc: '给机器人发过消息的人会自动出现在这里。权限修改约 20 秒后生效。',
  list: BASE, itemUrl: u => `${BASE}/${u.qq_id}`, prepare: async () => { supers = new Set((await knownTargets(true)).superusers); },
  rowTitle: u => u.nickname || u.qq_id, searchText: u => `${u.qq_id} ${u.nickname} ${u.note}`,
  editable: u => u.editable !== false, lockedHint: '超级管理员在服务器的 .env 里设置，等他给机器人发过消息后可以改昵称和备注。', deletable: u => !isSuper(u),
  above: d => d.hidden > 0 && h('small', null, `列出最近活跃的 200 人，以及全部管理员、白名单和黑名单。另有 ${d.hidden} 人未列出。`),
  emptyHint: '也可以直接用 QQ 号添加。',
  filters: [{ label: '全部', value: 'all' }, { label: '管理员', value: 'admin', match: u => u.is_admin || isSuper(u) }, { label: '白名单', value: 'white', match: u => u.is_whitelisted }, { label: '黑名单', value: 'ban', match: u => u.is_banned }],
  columns: [
    { label: '用户', render: u => [h('b', null, u.nickname || u.qq_id), u.nickname && h('small', null, u.qq_id)] },
    { label: '权限', render: u => h('span', { class: 'chips' }, isSuper(u) ? badge('超级管理员', 'ok') : u.is_admin && badge('管理员', 'ok'), u.is_whitelisted && badge('白名单'), u.is_banned && badge('黑名单', 'bad'), !isSuper(u) && !u.is_admin && !u.is_whitelisted && !u.is_banned && '普通用户') },
    { label: '备注', class: 'wide', render: u => u.note || '—' },
    { label: '最近活跃', render: u => timeEl(u.last_active_at) },
  ],
  fields: u => [
    !u && { name: 'qq_id', label: 'QQ 号', required: true, check: v => (/^\d{5,20}$/.test(v) ? '' : 'QQ 号应为 5 到 20 位数字') },
    { name: 'nickname', label: '昵称' }, { name: 'note', label: '备注', wide: true },
    !(u && isSuper(u)) && { name: 'is_admin', label: '机器人管理员', type: 'toggle', help: '可以用管理指令，不受群功能开关和白名单限制。' },
    { name: 'is_whitelisted', label: '私聊白名单', type: 'toggle', help: '只在私聊设为「仅白名单」时起作用。' },
    !(u && isSuper(u)) && { name: 'is_banned', label: '黑名单', type: 'toggle', help: '机器人完全不理这个人，也不发任何提示。他想用指令时会私聊告诉超级管理员，可以在「设置」里关闭。' },
  ].filter(Boolean),
  deleteHint: '只删除权限和备注，对方再发消息时会重新出现。',
});
