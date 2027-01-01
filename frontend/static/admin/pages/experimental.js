import { api, badge, button, can, confirmDialog, definePage, h, section, toast, toggle } from '@admin/core';

const BASE = '/api/admin/settings';
const POLICY = () => h('a', { href: 'https://developer.hypixel.net/policies', target: '_blank', rel: 'noopener noreferrer' }, 'Hypixel API 政策');
const DUTY = '开启即表示已了解上述风险。因此造成的密钥停用、查询中断等后果，由开启者自行承担。';

/** 可能违反 Hypixel 规定的功能，全部默认关闭。新增时在 app_settings.py 用 EXPERIMENTAL 分类，再在这里写用法和风险。 */
const FEATURES = [
  {
    on: 'player_watch_enabled', every: 'player_watch_interval',
    use: ['群内由群主或管理员发送 /watch 玩家名，通知发送到该群；私聊发送则仅通知本人。', '发送 /watch 查看列表，/watch 玩家名 off 取消。', '对方须在 Hypixel 公开在线状态。所有群和用户合计最多监控 40 名玩家。', '两次检查之间短暂的上下线不会通知。'],
    risk: ['Hypixel 不允许持续查询玩家资料，也不允许专门追踪特定玩家。', '每名玩家每次检查查询 1 次，上线或下线时再多查询 1 次。监控人数越多、间隔越短，风险越高。', '监控他人前，应先取得对方同意。'],
    calls: s => `监控 5 名玩家时，每天约查询 ${Math.round(5 * 86400 / s)} 次`,
  },
  {
    on: 'forge_watch_enabled', every: 'forge_watch_interval',
    use: ['超级管理员发送 /forgemonitor 玩家名，完成时私聊推送给绑定该玩家的 QQ。', '发送 /forgemonitor 查看列表，/forgemonitor 玩家名 off 取消。', '也可以在后台「更新订阅」中添加，并选择推送到群。最多监控 20 名玩家。', '仅需通知自己时，使用 /forgenotify 即可：只查询一次，不需要开启此功能。'],
    risk: ['Hypixel 不允许持续查询玩家资料，此功能会定时读取玩家的完整存档。', 'Hypixel 建议同一玩家每小时最多查询一次，间隔不宜低于 3600 秒。', '监控他人前，应先取得对方同意。'],
    calls: s => `监控 5 名玩家时，每天约查询 ${Math.round(5 * 86400 / s)} 次`,
  },
];

function card(f, get, ctx) {
  const on = get(f.on), every = get(f.every), off = !can('super_admin');
  const save = (key, value) => api(`${BASE}/${key}`, { method: 'PUT', body: { value } });
  const list = rows => h('ul', { class: 'plain' }, rows.map(r => h('li', null, r)));
  const power = toggle(!!on.value, async v => {
    if (v && !await confirmDialog({ title: `开启「${on.label}」？`, body: [list(['此功能可能违反 Hypixel 规定，API 密钥有被停用的风险。', '密钥停用后，玩家和存档查询都会失败。']), h('p', null, DUTY)], confirm: '了解风险并开启', danger: true })) { await ctx.refresh(); return; }
    await save(f.on, v); await ctx.refresh(); toast(v ? '已开启，机器人最多 60 秒后生效' : '已关闭，机器人最多 60 秒后停止查询');
  }, { disabled: off, label: on.label });
  const input = h('input', { type: 'number', value: every.value, min: every.min, max: every.max, disabled: off, style: 'width: 9em', 'aria-label': every.label });
  const calls = h('small', { class: 'muted' }, f.calls(every.value));
  const ok = button('保存', async () => { await save(f.every, Number(input.value)); await ctx.refresh(); toast('已保存，机器人最多 60 秒后生效'); }, { kind: 'primary', disabled: true });
  input.addEventListener('input', () => { const n = Number(input.value), good = n >= every.min && n <= every.max; ok.disabled = !good; calls.textContent = good ? f.calls(n) : `可填 ${every.min} 到 ${every.max}`; });
  return section([on.label, ' ', badge(on.value ? '已开启' : '未开启', on.value ? 'warn' : '')], { hint: on.help.split('。')[0] + '。', actions: power },
    h('h3', null, '使用方法'), list(f.use),
    h('h3', null, '风险'), list(f.risk),
    h('div', { class: 'field' }, h('span', null, every.label), h('div', { class: 'row' }, input, h('span', { class: 'muted' }, '秒'), !off && ok), calls));
}

export default definePage({
  id: 'experimental', title: '实验性功能', group: '系统', order: 31, keywords: 'watch forgemonitor 上下线 锻造监控 风险 实验',
  desc: '可能违反 Hypixel 规定的功能，默认全部关闭。',
  async render(ctx) {
    const { items } = await api(BASE), get = key => items.find(i => i.key === key);
    return [
      h('div', { class: 'note bad' }, h('p', null, '以下功能会持续查询玩家资料，可能违反', POLICY(), '。API 密钥一旦停用，机器人的玩家和存档查询都会失败。拉长间隔只能降低风险，不代表符合规定；建议先向 Hypixel 取得同意。'), h('p', null, h('b', null, '责任：'), DUTY)),
      !can('super_admin') && h('p', { class: 'note' }, '只有超级管理员可以开启和修改。'),
      ...FEATURES.map(f => card(f, get, ctx)),
    ];
  },
});
