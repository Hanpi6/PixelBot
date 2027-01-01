/** 外壳：加载页面、菜单、路由、全局搜索、主题。后台和对外网站共用，新增功能不需要修改这个文件。 */
import { GROUPS, ROLE_LABELS, api, button, can, empty, h, net, replace, session, toast } from '@admin/core';

const { mode, pages: pageFiles } = window.__APP__; // mode：admin 管理后台 / portal 对外网站
const portal = mode === 'portal';

const root = document.getElementById('app');
const pages = new Map();
let leaveHooks = [], renderToken = 0;

// ---------- 主题 ----------
const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* 隐私模式下不保存 */ } } };
const THEMES = { auto: '跟随系统', light: '浅色', dark: '深色' };
function applyTheme(name) {
  if (name === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = name;
  store.set('qqbot-theme', name);
}

// ---------- 页面 ----------
async function loadPages() {
  const files = pageFiles;
  const mods = await Promise.allSettled(files.map(f => import(f)));
  mods.forEach((m, i) => {
    // 单个页面文件出错时跳过它，其余功能照常可用
    if (m.status === 'rejected') { console.error(files[i], m.reason); toast(`页面加载失败：${files[i].split('/').pop().split('?')[0]}`, 'bad'); return; }
    const p = m.value.default;
    if (can(p.role)) pages.set(p.id, p);
  });
}
const groupsInUse = () => [...new Set([...GROUPS, ...[...pages.values()].map(p => p.group)])];
const pagesOf = g => [...pages.values()].filter(p => p.group === g).sort((a, b) => a.order - b.order || a.title.localeCompare(b.title));
/** 菜单里的第一页，也是打开网站时的默认页 */
const home = () => groupsInUse().flatMap(pagesOf)[0]?.id;
const href = (id, params) => `#/${id}${params ? '?' + new URLSearchParams(params) : ''}`;

function shell() {
  const nav = h('nav', { 'aria-label': '主菜单' }, groupsInUse().map(g => { const list = pagesOf(g); return list.length ? h('div', { class: 'nav-group' }, g && h('h2', null, g), list.map(p => h('a', { href: href(p.id), dataset: { id: p.id } }, p.title, h('span', { class: 'nav-mark' })))) : null; }));
  const theme = h('select', { 'aria-label': '界面主题', onChange: e => applyTheme(e.target.value) }, Object.entries(THEMES).map(([v, l]) => h('option', { value: v }, l)));
  theme.value = store.get('qqbot-theme') || 'auto';
  replace(root,
    h('a', { class: 'skip', href: '#main' }, '跳到内容'),
    h('aside', { id: 'side' },
      h('a', { class: 'brand', href: `#/${home()}` }, h('i', { 'aria-hidden': 'true' }), 'SkyBlock 机器人'),
      h('button', { type: 'button', class: 'find', onClick: openPalette }, '搜索', h('kbd', null, 'Ctrl K')),
      nav,
      h('footer', null,
        can('user') ? h('a', { href: portal ? '#/account' : '#/accounts', class: 'me' }, h('b', null, session.user.username), h('small', null, ROLE_LABELS[session.user.role]))
          : h('div', { class: 'row' }, h('a', { class: 'btn primary', href: '/login' }, '登录'), session.registerEnabled && h('a', { class: 'btn', href: '/register' }, '注册')),
        h('div', { class: 'row' }, theme, can('user') && button('退出', async () => { await api('/api/auth/logout', { method: 'POST' }).catch(() => {}); location.href = portal ? '/' : '/login'; })))),
    h('div', { class: 'scrim', onClick: () => root.classList.remove('nav-open') }),
    h('main', { id: 'main', tabindex: '-1' }));
}

async function route() {
  const legacy = location.hash.match(/^#tab=(\w+)/);
  const [, id = home(), query = ''] = location.hash.match(/^#\/([\w-]+)(?:\?(.*))?/) || [];
  const target = legacy?.[1] || id;
  const renamed = [...pages.values()].find(p => p.aliases?.includes(target))?.id;
  if (legacy || renamed) { location.replace(href(renamed || target)); return; }
  leaveHooks.forEach(f => f()); leaveHooks = [];
  document.querySelectorAll('dialog[open]').forEach(d => { d.close(); d.remove(); });
  root.classList.remove('nav-open');
  const page = pages.get(id);
  document.querySelectorAll('#side nav a').forEach(a => a.toggleAttribute('aria-current', a.dataset.id === id));
  document.querySelector('#side nav a[aria-current]')?.scrollIntoView({ block: 'nearest' });
  document.title = `${page?.title || '找不到页面'} - SkyBlock 机器人`;
  const main = document.getElementById('main');
  const actions = h('div', { class: 'row' }), body = h('div', { class: 'page-body' });
  replace(main, h('header', { class: 'page-head' }, h('button', { type: 'button', class: 'btn icon menu', 'aria-label': '打开菜单', onClick: () => root.classList.add('nav-open') }, '☰'),
    h('div', null, h('h1', null, page?.title || '找不到页面'), page?.desc && h('p', null, page.desc)), actions), body);
  main.scrollTop = 0; window.scrollTo(0, 0);
  if (!page) { replace(body, empty('这个页面不存在', '可能已改名，或你的账号没有权限。', h('a', { class: 'btn', href: `#/${home()}` }, '回到首页'))); return; }

  const token = ++renderToken;
  const ctx = {
    params: new URLSearchParams(query), state: {}, pages: [...pages.values()],
    go: (to, params) => { location.hash = href(to, params); },
    onLeave: fn => leaveHooks.push(fn),
    every: ms => { const t = setInterval(() => { if (!document.hidden && !document.querySelector('dialog[open]') && !body.contains(document.activeElement)) ctx.refresh(true); }, ms); leaveHooks.push(() => clearInterval(t)); },
    async refresh(quiet = false) {
      try {
        net.auto = quiet;
        const content = await page.render(ctx).finally(() => { net.auto = false; });
        if (token !== renderToken) return;
        replace(body, content);
        // ?open= 只生效一次，之后刷新不再重复弹出
        if (ctx.params.has('open')) { ctx.params.delete('open'); history.replaceState(null, '', href(id)); }
      } catch (err) {
        if (token !== renderToken) return;
        if (quiet) return;
        if (portal && err.status === 409 && pages.has('link')) {
          replace(actions);
          replace(body, empty('先绑定你的 QQ', '订阅和价格提醒会发到你绑定的 QQ 上。', h('a', { class: 'btn primary', href: '#/link' }, '去绑定')));
          return;
        }
        replace(body, empty('加载失败', err.message, button('重试', () => ctx.refresh(), { kind: 'primary' })));
      }
    },
  };
  replace(actions, page.actions?.(ctx));
  replace(body, h('div', { class: 'loading', 'aria-label': '正在加载' }, h('i'), h('i'), h('i')));
  await ctx.refresh();
}

// ---------- 全局搜索 ----------
let indexCache = null;
// 标题匹配优先于正文匹配；同样匹配时页面在前，回复文案数量多，排最后
const KINDS = ['页面', '设置', '指令', '说明'];
const rank = (i, word) => (i.title.toLowerCase().includes(word) ? 0 : 10) + (i.kind === '回复文案' ? 9 : KINDS.includes(i.kind) ? KINDS.indexOf(i.kind) : 5);
async function buildIndex() {
  const items = [...pages.values()].map(p => ({ kind: '页面', title: p.title, text: `${p.title} ${p.keywords} ${p.desc || ''}`, href: href(p.id) }));
  // 页面可以导出 searchItems()，把自己的内容加进全局搜索
  const extra = await Promise.allSettled([...pages.values()].filter(p => p.searchItems).map(p => p.searchItems()));
  return items.concat(extra.flatMap(r => (r.status === 'fulfilled' ? r.value : [])));
}
function openPalette() {
  if (document.querySelector('dialog.palette')) return;
  const list = h('ul', { role: 'listbox', id: 'palette-list' });
  const input = h('input', { type: 'text', placeholder: portal ? '搜索说明和指令' : '搜索页面、设置、指令、回复文案', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list', 'aria-label': '全局搜索' });
  const dlg = h('dialog', { class: 'palette' }, input, list);
  const close = () => { dlg.close(); dlg.remove(); };
  let items = [], active = 0;
  const draw = () => {
    const words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hits = items.filter(i => words.every(w => i.text.toLowerCase().includes(w)))
      .sort((a, b) => rank(a, words[0] || '') - rank(b, words[0] || '')).slice(0, 12);
    active = Math.min(active, Math.max(0, hits.length - 1));
    replace(list, hits.length ? hits.map((i, n) => h('li', { role: 'option', 'aria-selected': String(n === active) }, h('a', { href: i.href, tabindex: '-1', onClick: close }, h('span', null, i.title), h('small', null, i.kind)))) : h('li', { class: 'none' }, '没有匹配的内容'));
    list.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
  };
  input.addEventListener('input', () => { active = 0; draw(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { active += 1; draw(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { active = Math.max(0, active - 1); draw(); e.preventDefault(); }
    if (e.key === 'Enter') list.querySelector('[aria-selected=true] a')?.click();
  });
  dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
  dlg.addEventListener('mousedown', e => { if (e.target === dlg) close(); });
  document.body.append(dlg); dlg.showModal();
  items = [...pages.values()].map(p => ({ kind: '页面', title: p.title, text: `${p.title} ${p.keywords}`, href: href(p.id) }));
  draw();
  indexCache ??= buildIndex();
  indexCache.then(all => { items = all; draw(); });
}
document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); } });

// ---------- 启动 ----------
try {
  if (portal) {
    const me = await api('/api/portal/me');
    session.user = me.user ? { ...me.user, role: 'user' } : { role: 'guest' };
    session.registerEnabled = me.register_enabled;
  } else session.user = await api('/api/auth/me');
  if (can('user')) await fetch('/api/auth/csrf', { credentials: 'same-origin' });
  await loadPages();
  shell();
  window.addEventListener('hashchange', route);
  await route();
} catch (err) {
  replace(root, empty(portal ? '网站打不开' : '后台打不开', err.message, h('a', { class: 'btn primary', href: '/' }, '重新加载')));
}
