import { api, badge, button, can, confirmDialog, definePage, empty, enc, formDrawer, h, loadTargetNames, pushTest, replace, section, syncTargets, table, targetList, timeEl, toast, toggle } from '@admin/core';
import { eventLabel } from '@admin/labels';

const BASE = '/api/admin/subscriptions';
const LIVE = ['player', 'forge']; // 按玩家添加，间隔在「实验性功能」里统一修改
let sources = [];
const src = key => sources.find(s => s.source === key) || { label: key, note: '', events: [], default_events: [] };
const name = s => (src(s.source).needs_ref ? s.ref_name || s.ref_id : src(s.source).label);
/** 用户在网站上自己加的订阅，只推送给他自己 */
const isPersonal = s => !!s.owner_qq && s.targets.length === 1 && s.targets[0].target_type === 'private' && s.targets[0].target_id === s.owner_qq;
/** 从网址或文字判断是哪种项目：owner/repo 是 GitHub，其余当作 Modrinth 项目名 */
export function detect(text) {
  const t = text.trim();
  if (!t) return null;
  if (/github\.com/i.test(t)) return { source: 'github', ref: t };
  if (/modrinth\.com/i.test(t)) return { source: 'modrinth', ref: t };
  return /^[\w.-]+\/[\w.-]+$/.test(t) ? { source: 'github', ref: t } : { source: 'modrinth', ref: t };
}

async function resend(event, sub) {
  const r = await api(`/api/admin/update-events/${event.id}/resend${sub ? `?subscription_id=${sub}` : ''}`, { method: 'POST' });
  toast(r.sent ? '已加入发送队列，机器人会在 30 秒内发出' : '没有可推送的目标', r.sent ? 'ok' : 'warn');
}
const eventTable = (items, sub) => table({
  rows: items, emptyState: empty('还没有更新记录', '发现新内容后会保存在这里。'),
  columns: [
    { label: '标题', class: 'wide', render: e => [e.url && /^https?:/.test(e.url) ? h('a', { href: e.url, target: '_blank', rel: 'noopener noreferrer' }, e.title) : e.title, h('small', null, `${src(e.source).label}，${eventLabel(e.category)}`)] },
    { label: '发布', render: e => timeEl(e.published_at || e.created_at) },
  ],
  actions: can('admin') ? e => [button('重新推送', () => resend(e, sub), { kind: 'small' })] : null,
});

/** 折叠区：第一次展开时才读取内容 */
function fold(title, hint, load) {
  const body = h('div');
  const el = h('details', { class: 'section fold' }, h('summary', null, h('b', null, title), hint && h('small', null, hint)), body);
  el.addEventListener('toggle', async () => {
    if (!el.open || body.childElementCount) return;
    replace(body, h('small', null, '正在读取…'));
    try { replace(body, await load()); } catch (err) { replace(body, h('p', { class: 'error-text' }, err.message)); }
  });
  return el;
}
const history = s => fold('更新和检查记录', '', async () => {
  const [events, logs] = await Promise.all([api(`${BASE}/${s.id}/history?limit=10`), api(`${BASE}/${s.id}/logs?limit=10`)]);
  return h('div', { class: 'stack' }, eventTable(events.items, s.id), table({ rows: logs.items, emptyState: empty('还没有检查过'), columns: [
    { label: '检查时间', render: l => timeEl(l.checked_at) },
    { label: '结果', class: 'wide', render: l => l.error ? [badge('失败', 'bad'), h('small', null, l.error)] : `读到 ${l.fetched_count} 条，其中 ${l.new_events} 条是新的` }] }));
});

const fields = source => [
  { name: 'targets', label: '推送到哪里', type: 'targets' },
  { name: 'events', label: '推送哪些内容', type: 'checks', required: true, advanced: true, default: src(source).default_events, options: src(source).events.map(e => ({ value: e, label: eventLabel(e) })) },
  !LIVE.includes(source) && { name: 'minutes', label: '多久检查一次', type: 'number', unit: '分钟', min: 10, placeholder: String((src(source).default_interval || 1800) / 60), advanced: true, help: '最短 10 分钟。一般不用改。', check: v => (v < 10 ? '不能少于 10 分钟' : '') },
].filter(Boolean);
const seconds = v => (v ? Math.round(v * 60) : null);

function addForm(source, ref, ctx) {
  formDrawer({
    title: `订阅${src(source).needs_ref ? ` ${ref}` : `「${src(source).label}」`}`, subtitle: src(source).note, fields: fields(source), submitLabel: '订阅',
    submit: async v => {
      if (!v.targets.length) throw new Error('请选择至少一个群或 QQ');
      await api(BASE, { method: 'POST', body: { source, ref, events: v.events.join(','), interval: seconds(v.minutes), targets: v.targets } });
      await ctx.refresh();
      return '已订阅，之后有新内容就会推送';
    },
  });
}
function editForm(s, ctx) {
  formDrawer({
    title: name(s), subtitle: src(s.source).note, wide: true, fields: fields(s.source),
    values: { targets: s.targets, events: (s.events || '').split(',').filter(Boolean), minutes: s.interval / 60 },
    before: s.last_error && h('p', { class: 'form-error' }, `上次检查失败：${s.last_error}`),
    after: history(s),
    extraActions: close => [
      button('取消订阅', async () => {
        if (!await confirmDialog({ title: `取消订阅「${name(s)}」？`, body: '以后不再检查和推送。只想暂时停一下的话，关掉开关就可以。', confirm: '取消订阅', danger: true })) return;
        await api(`${BASE}/${s.id}`, { method: 'DELETE' }); close(); await ctx.refresh(); toast('已取消订阅');
      }, { kind: 'danger-text' }),
      button('立即检查', async () => {
        const r = await api(`${BASE}/${s.id}/check`, { method: 'POST' });
        if (r.ok === false) throw new Error(`检查失败：${r.error}`);
        toast(r.new_events ? `发现 ${r.new_events} 条新内容，已加入发送队列` : '检查完成，没有新内容');
      })],
    submit: async v => {
      await api(`${BASE}/${s.id}`, { method: 'PATCH', body: { events: v.events.join(','), interval: seconds(v.minutes) } });
      await syncTargets(`${BASE}/${s.id}`, s.targets, v.targets);
      await ctx.refresh();
      return '已保存';
    },
  });
}

/** 一条订阅：左边是名称和推送目标，右边是开关和设置 */
function row(s, ctx) {
  return h('div', { class: `item ${s.is_paused ? 'off' : ''}` },
    h('div', { class: 'item-main' }, h('b', null, name(s)), ' ', src(s.source).needs_ref && badge({ github: 'GitHub', player: '玩家', forge: '锻造' }[s.source] || 'Modrinth'),
      h('div', { class: 'item-sub' }, s.is_paused ? '已暂停' : ['推送到 ', targetList(s.targets)]),
      s.last_error && !s.is_paused && h('small', { class: 'error-text' }, '上次检查失败，点「设置」看原因')),
    can('admin') && pushTest(`${BASE}/${s.id}/test`, s.targets),
    can('admin') && button('设置', () => editForm(s, ctx), { kind: 'small' }),
    toggle(!s.is_paused, async on => { await api(`${BASE}/${s.id}`, { method: 'PATCH', body: { paused: !on } }); await ctx.refresh(); }, { disabled: !can('admin'), label: `推送${name(s)}` }));
}
const offRow = (source, ctx) => h('div', { class: 'item off' }, h('div', { class: 'item-main' }, h('b', null, source.label), h('div', { class: 'item-sub' }, source.note)), can('admin') && button('订阅', () => addForm(source.source, '', ctx), { kind: 'small' }));

function playerInput(source, ctx) {
  const input = h('input', { type: 'text', autocomplete: 'off', placeholder: 'Minecraft 玩家名', 'aria-label': 'Minecraft 玩家名' });
  return h('form', { class: 'add-line', onSubmit: e => { e.preventDefault(); input.value.trim() ? addForm(source, input.value.trim(), ctx) : input.focus(); } }, input, h('button', { type: 'submit', class: 'btn primary' }, '监控'));
}
function projectInput(ctx) {
  const input = h('input', { type: 'text', autocomplete: 'off', placeholder: '粘贴网址，或填 sodium、CaffeineMC/sodium', 'aria-label': 'Modrinth 或 GitHub 项目' });
  return h('form', { class: 'add-line', onSubmit: e => { e.preventDefault(); const hit = detect(input.value); hit ? addForm(hit.source, hit.ref, ctx) : input.focus(); } }, input, h('button', { type: 'submit', class: 'btn primary' }, '订阅'));
}

const load = async () => { const [subs, meta] = await Promise.all([api(BASE), api('/api/admin/update-sources'), loadTargetNames().catch(() => {})]); sources = meta.items; return subs.items; };
export default definePage({
  id: 'subs', title: '更新订阅', group: '推送', order: 10, keywords: 'hypixel minecraft github modrinth 更新 新闻',
  desc: '有新内容时，自动通知你选择的群或 QQ。只推送订阅之后出现的内容。',
  searchItems: async () => (await load()).map(s => ({ kind: '订阅', title: name(s), text: `${name(s)} ${s.source}`, href: `#/subs?open=${enc(s.id)}` })),
  async render(ctx) {
    const items = await load(), shared = items.filter(s => !isPersonal(s)), personal = items.filter(isPersonal);
    const official = sources.filter(s => !s.needs_ref), projects = shared.filter(s => src(s.source).needs_ref && !LIVE.includes(s.source)), players = shared.filter(s => s.source === 'player'), forges = shared.filter(s => s.source === 'forge');
    const open = items.find(s => String(s.id) === ctx.params.get('open')); if (open && can('admin')) editForm(open, ctx);
    const LAB = () => h('a', { href: '#/experimental' }, '「实验性功能」'), OFF = () => ['未启用，不会检查和通知。在', LAB(), '中开启。'];
    return [
      section('官方消息', {}, h('div', { class: 'items' }, official.flatMap(o => { const own = shared.filter(s => s.source === o.source); return own.length ? own.map(s => row(s, ctx)) : [offRow(o, ctx)]; }))),
      section('模组和项目', { hint: 'Modrinth 或 GitHub 上的项目发布新版本时通知。' }, can('admin') && projectInput(ctx), projects.length ? h('div', { class: 'items' }, projects.map(s => row(s, ctx))) : h('small', null, '还没有订阅项目。')),
      section('玩家上下线', { hint: src('player').enabled ? ['玩家登录或退出 Hypixel 时通知，对方须公开在线状态。间隔在', LAB(), '修改。'] : OFF() }, src('player').enabled && can('admin') && playerInput('player', ctx), players.length ? h('div', { class: 'items' }, players.map(s => row(s, ctx))) : h('small', null, '还没有监控玩家。')),
      section('锻造监控', { hint: !src('forge').enabled ? OFF() : ['定时读取玩家的锻造，完成时通知。只有管理员可以添加；间隔在', LAB(), '修改，合并时间在', h('a', { href: '#/settings?open=forge_merge_minutes' }, '「设置」'), '修改，推送内容在', h('a', { href: '#/outputs?open=forge.push' }, '「回复文案」'), '修改。'] }, src('forge').enabled && can('admin') && playerInput('forge', ctx), forges.length ? h('div', { class: 'items' }, forges.map(s => row(s, ctx))) : h('small', null, '还没有监控玩家。')),
      personal.length > 0 && fold('用户自己的订阅', `${personal.length} 个，只推送给本人`, async () => h('div', { class: 'items' }, personal.map(s => row(s, ctx)))),
      fold('最近的更新', '机器人读到的内容，可以重新推送', async () => eventTable((await api('/api/admin/update-events?limit=20')).items)),
    ];
  },
  async alerts() {
    return (await load()).filter(s => !s.is_paused).flatMap(s => [
      s.last_error && { tone: 'warn', text: `订阅「${name(s)}」检查失败`, detail: s.last_error, id: 'subs', params: { open: s.id } },
      !s.targets.length && { tone: 'warn', text: `订阅「${name(s)}」没有选择推送到哪里`, detail: '有新内容时不会通知任何人。', id: 'subs', params: { open: s.id } }].filter(Boolean));
  },
});
