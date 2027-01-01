/**
 * 后台公共组件。页面文件只需 import 这里的函数，不直接拼 HTML 字符串：
 * h() 生成的文本节点天然转义，QQ 昵称、群名等外部内容不会变成代码。
 */

// ---------- DOM ----------
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, val] of Object.entries(props || {})) {
    if (val === null || val === undefined || val === false) continue;
    if (key === 'class') el.className = val;
    else if (key === 'dataset') Object.assign(el.dataset, val);
    else if (key === 'style') el.style.cssText = val;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2).toLowerCase(), val);
    else if (['value', 'checked', 'disabled', 'selected', 'open', 'indeterminate'].includes(key)) el[key] = val;
    else el.setAttribute(key, val === true ? '' : val);
  }
  add(el, children);
  return el;
}
function add(el, child) {
  if (child === null || child === undefined || child === false) return;
  if (Array.isArray(child)) child.forEach(c => add(el, c));
  else el.append(child instanceof Node ? child : String(child));
}
export function replace(el, ...children) { el.replaceChildren(); add(el, children); return el; }

// ---------- 当前用户 ----------
export const session = { user: null };
export const ROLE_LABELS = { super_admin: '超级管理员', admin: '管理员', readonly: '只读用户', user: '普通用户' };
// guest / user 用于对外网站，低于所有管理员角色
const ROLE_LEVEL = { guest: -2, user: -1, readonly: 0, admin: 1, super_admin: 2 };
/** 当前账号是否达到某角色。仅用于显示/隐藏按钮，真正的权限由后端校验。 */
export const can = role => (ROLE_LEVEL[session.user?.role] ?? -9) >= (ROLE_LEVEL[role] ?? 9);

// ---------- 网络 ----------
function cookie(name) {
  const hit = document.cookie.split('; ').find(c => c.startsWith(name + '='));
  return hit ? decodeURIComponent(hit.slice(name.length + 1)) : '';
}
export const net = { auto: false }; // 自动刷新期间为 true，这类请求不写访问记录
export async function api(path, { method = 'GET', body } = {}) {
  const headers = {};
  const raw = body instanceof Blob; // 上传文件时直接送内容
  if (body !== undefined) headers['Content-Type'] = raw ? 'application/octet-stream' : 'application/json';
  if (method !== 'GET') headers['X-CSRF-Token'] = cookie('qqbot_csrf');
  else if (net.auto) headers['X-Auto-Refresh'] = '1';
  let resp;
  try {
    resp = await fetch(path, { method, headers, credentials: 'same-origin', body: body === undefined ? undefined : raw ? body : JSON.stringify(body) });
  } catch {
    throw new Error('连不上后台服务，请检查网络或服务是否在运行');
  }
  if (resp.status === 401) { location.href = '/login'; throw new Error('登录已过期'); }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const d = data.detail;
    const text = Array.isArray(d) ? d.map(x => `${(x.loc || []).slice(-1)[0] || ''} ${x.msg}`).join('；') : d || `请求失败（HTTP ${resp.status}）`;
    throw Object.assign(new Error(text), { status: resp.status });
  }
  return data;
}
export const enc = encodeURIComponent;

// ---------- 格式化 ----------
/** 后台设置的时区，例如 UTC+8、UTC+5:30 */
export const zoneName = () => window.__APP__?.zone || 'UTC+8';
function toZone(d) {
  const [, sign, hours, minutes] = zoneName().match(/([+-])(\d+)(?::(\d+))?/);
  return new Date(d.getTime() + (sign === '-' ? -1 : 1) * (hours * 60 + Number(minutes || 0)) * 60000).toISOString();
}
export function parseTime(v) {
  if (!v) return null;
  let s = v;
  // 后端时间不带时区，均为 UTC
  if (typeof v === 'string' && /^\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(v)) s = v.replace(' ', 'T') + 'Z';
  const d = new Date(s);
  return isNaN(d) ? null : d;
}
export function fmtTime(v, withSeconds = false) {
  const d = parseTime(v);
  if (!d) return '—';
  const [date, clock] = toZone(d).split('T'), [year] = date.split('-');
  return `${toZone(new Date()).startsWith(year) ? date.slice(5) : date} ${clock.slice(0, withSeconds ? 8 : 5)}`;
}
export function fmtAgo(v) {
  const d = parseTime(v);
  if (!d) return '从未';
  const s = Math.round((Date.now() - d) / 1000), a = Math.abs(s);
  const text = a < 45 ? `${a} 秒` : a < 3600 ? `${Math.round(a / 60)} 分钟` : a < 86400 ? `${Math.round(a / 3600)} 小时` : `${Math.round(a / 86400)} 天`;
  return a < 5 ? (s < 0 ? '马上' : '刚刚') : s >= 0 ? `${text}前` : `${text}后`;
}
/** 相对时间，悬停显示完整时间 */
export const timeEl = v => h('time', { title: parseTime(v) ? `${fmtTime(v, true)}（${zoneName()}）` : null }, fmtAgo(v));
export function fmtNum(v, digits = 2) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v), a = Math.abs(n);
  if (!isFinite(n)) return String(v);
  for (const [size, unit] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']]) if (a >= size) return `${+(n / size).toFixed(digits)}${unit}`;
  return String(+n.toFixed(digits));
}
export function fmtBytes(b) {
  const n = Number(b) || 0;
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${(n / 1024).toFixed(0)} KB` : `${n} B`;
}
export function fmtDuration(sec) {
  const n = Number(sec);
  if (!n) return '—';
  if (n % 86400 === 0) return `${n / 86400} 天`;
  if (n % 3600 === 0) return `${n / 3600} 小时`;
  if (n % 60 === 0) return `${n / 60} 分钟`;
  return `${n} 秒`;
}

// ---------- 小组件 ----------
/** tone: ok | warn | bad | plain */
export const badge = (text, tone = 'plain') => h('span', { class: `badge ${tone}` }, text);
export const code = text => h('code', null, text);
export function button(label, onClick, { kind = '', disabled = false, title } = {}) {
  const el = h('button', { type: 'button', class: `btn ${kind}`, disabled, title }, label);
  // 异步操作期间禁用按钮，避免重复提交；失败统一弹提示
  el.addEventListener('click', async e => {
    e.stopPropagation();
    const result = onClick?.(e);
    if (!(result instanceof Promise)) return;
    el.disabled = true; el.classList.add('busy');
    try { await result; } catch (err) { toast(err.message, 'bad'); } finally { el.disabled = disabled; el.classList.remove('busy'); }
  });
  return el;
}
export function toggle(checked, onChange, { disabled = false, label = '启用' } = {}) {
  const input = h('input', { type: 'checkbox', role: 'switch', checked, disabled, 'aria-label': label });
  input.addEventListener('change', async () => {
    input.disabled = true;
    try { await onChange(input.checked); } catch (err) { input.checked = !input.checked; toast(err.message, 'bad'); } finally { input.disabled = disabled; }
  });
  return h('label', { class: 'switch', onClick: e => e.stopPropagation() }, input, h('i'));
}
export function empty(title, hint, action) {
  return h('div', { class: 'empty' }, h('strong', null, title), hint && h('p', null, hint), action);
}
export function section(title, { hint, actions, id } = {}, ...body) {
  return h('section', { class: 'section', id }, (title || actions) && h('header', null, h('div', null, h('h2', null, title), hint && h('p', null, hint)), actions && h('div', { class: 'row' }, actions)), body);
}
export function facts(pairs) {
  return h('dl', { class: 'facts' }, pairs.filter(Boolean).map(([k, v]) => h('div', null, h('dt', null, k), h('dd', null, v ?? '—'))));
}
export function meter(label, percent, detail) {
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  return h('div', { class: `meter ${p >= 90 ? 'bad' : p >= 75 ? 'warn' : ''}` },
    h('div', null, h('span', null, label), h('b', null, `${p}%`)),
    h('div', { class: 'bar', role: 'meter', 'aria-label': label, 'aria-valuenow': p, 'aria-valuemin': 0, 'aria-valuemax': 100 }, h('i', { style: `width:${p}%` })),
    detail && h('small', null, detail));
}
/** 机器人回复的预览，按 QQ 气泡样式显示 */
export const bubble = (text, { error = false } = {}) => h('div', { class: `bubble ${error ? 'error' : ''}` }, h('span', { class: 'avatar', 'aria-hidden': 'true' }), h('pre', null, text || '（空）'));
export function segmented(options, value, onChange, label = '筛选') {
  const el = h('div', { class: 'segmented', role: 'group', 'aria-label': label });
  const draw = () => replace(el, options.map(o => h('button', { type: 'button', 'aria-pressed': String(o.value === value), onClick: () => { value = o.value; draw(); onChange(value); } }, o.label, o.count !== undefined && h('small', null, o.count))));
  draw();
  return el;
}
export function searchBox(placeholder, onInput, value = '') {
  return h('input', { type: 'search', value, class: 'search', placeholder, 'aria-label': placeholder, onInput: e => onInput(e.target.value.trim().toLowerCase()) });
}

// ---------- 提示 ----------
export function toast(text, tone = 'ok') {
  const box = document.getElementById('toasts');
  // 对话框位于浏览器顶层，提示也要放进最上面的对话框才看得见
  const host = [...document.querySelectorAll('dialog[open]')].pop() || document.body;
  if (box.parentElement !== host) host.append(box);
  const el = h('div', { class: `toast ${tone}`, role: tone === 'bad' ? 'alert' : 'status' }, text, h('button', { type: 'button', 'aria-label': '关闭', onClick: () => el.remove() }, '×'));
  box.append(el);
  setTimeout(() => el.remove(), tone === 'bad' ? 9000 : 4500);
}
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); } catch {
    // http 网站不能使用剪贴板接口，改用选中复制
    const t = h('textarea', { style: 'position:fixed;opacity:0' }); t.value = text;
    ([...document.querySelectorAll('dialog[open]')].pop() || document.body).append(t); t.select(); document.execCommand('copy'); t.remove();
  }
  toast('已复制');
}

// ---------- 对话框 / 侧边面板 ----------
function openDialog(cls, content, { onRequestClose } = {}) {
  const dlg = h('dialog', { class: cls }, content);
  const close = () => {
    const box = document.getElementById('toasts');
    if (dlg.contains(box)) document.body.append(box);
    dlg.close(); dlg.remove();
  };
  const request = async () => { if (!onRequestClose || await onRequestClose()) close(); };
  dlg.addEventListener('cancel', e => { e.preventDefault(); request(); });
  dlg.addEventListener('mousedown', e => { if (e.target === dlg) request(); });
  document.body.append(dlg);
  dlg.showModal();
  return { el: dlg, close, request };
}
/** 确认框。传 phrase 时需要输入指定文字才能继续。 */
export function confirmDialog({ title, body, confirm = '确定', danger = false, phrase }) {
  return new Promise(resolve => {
    const input = phrase && h('input', { type: 'text', autocomplete: 'off', 'aria-label': `输入 ${phrase}` });
    const ok = h('button', { type: 'submit', class: `btn ${danger ? 'danger' : 'primary'}`, disabled: !!phrase }, confirm);
    input?.addEventListener('input', () => { ok.disabled = input.value.trim().toUpperCase() !== phrase; });
    const finish = value => { dlg.close(); resolve(value); };
    const dlg = openDialog('modal', h('form', { onSubmit: e => { e.preventDefault(); if (!ok.disabled) finish(phrase || true); } },
      h('h2', null, title), body && h('div', { class: 'modal-body' }, body),
      phrase && h('label', { class: 'field' }, h('span', null, '输入 ', code(phrase), ' 继续'), input),
      h('footer', null, h('button', { type: 'button', class: 'btn', onClick: () => finish(false) }, '取消'), ok)), { onRequestClose: () => { resolve(false); return true; } });
    (input || ok).focus();
  });
}
export function drawer({ title, subtitle, body, footer, wide = false, isDirty }) {
  const d = openDialog(`drawer ${wide ? 'wide' : ''}`, [], {
    onRequestClose: async () => !isDirty?.() || await confirmDialog({ title: '放弃未保存的修改？', confirm: '放弃修改', danger: true }),
  });
  replace(d.el, h('header', null, h('div', null, h('h2', null, title), subtitle && h('p', null, subtitle)), h('button', { type: 'button', class: 'btn icon', 'aria-label': '关闭', onClick: d.request }, '×')),
    h('div', { class: 'drawer-body' }, body), footer && h('footer', null, footer));
  return d;
}

// ---------- 表单 ----------
/**
 * 字段：{ name, label, type, help, options, required, placeholder, unit, min, max, showIf(values), wide }
 * type：text | number | amount（支持 1.5M / 20K）| textarea | password | select | choice | checks | toggle | targets
 * advanced: true 的字段收进「更多选项」，默认折叠；平时用不到的设置都放这里。
 * 需要新控件时，给字段传 build(value) 返回 { el, get } 即可。
 */
export function form(fields, initial = {}) {
  const controls = {}, rows = {};
  const el = h('div', { class: 'form' });
  const extra = fields.some(f => f.advanced) && h('div', { class: 'form' }), more = extra && h('details', { class: 'advanced' }, h('summary', null, '更多选项'), extra);
  const values = () => Object.fromEntries(fields.filter(f => !f.showIf || f.showIf(raw())).map(f => [f.name, controls[f.name].get()]));
  const raw = () => Object.fromEntries(Object.entries(controls).map(([k, c]) => [k, c.get()]));
  const refresh = () => { const v = raw(); for (const f of fields) if (f.showIf) rows[f.name].hidden = !f.showIf(v); };
  for (const f of fields) {
    const c = controls[f.name] = (f.build || CONTROLS[f.type || 'text'])(initial[f.name] ?? f.default, f);
    const grouped = ['choice', 'checks', 'targets', 'toggle'].includes(f.type) || c.grouped;
    const error = h('small', { class: 'error', role: 'alert' });
    const title = h(grouped ? 'legend' : 'span', null, f.label, f.required && h('em', { title: '必填' }, '*'));
    rows[f.name] = h(grouped ? 'fieldset' : 'div', { class: `field ${f.wide || grouped ? 'wide' : ''}` }, grouped ? [title, c.el] : h('label', { class: 'field' }, title, c.el),
      f.help && h('small', null, typeof f.help === 'function' ? f.help() : f.help), error);
    rows[f.name].error = error;
    // 开始修改后就收起这一项的错误提示
    const clear = () => { error.textContent = ''; rows[f.name].classList.remove('invalid'); };
    rows[f.name].addEventListener('input', clear); rows[f.name].addEventListener('change', clear);
    (f.advanced ? extra : el).append(rows[f.name]);
  }
  if (more) el.append(more);
  el.addEventListener('input', refresh); el.addEventListener('change', refresh);
  refresh();
  const start = JSON.stringify(raw());
  return {
    el, values,
    isDirty: () => JSON.stringify(raw()) !== start,
    set: (name, value) => { controls[name].set?.(value); refresh(); },
    control: name => controls[name],
    validate() {
      let first = null;
      const v = values();
      for (const f of fields) {
        const val = v[f.name];
        const blank = val === '' || val === null || val === undefined || (Array.isArray(val) && !val.length);
        const problem = !(f.name in v) ? '' : f.required && blank ? '请填写这一项' : Number.isNaN(val) ? '数字格式不对，可写 1500000 或 1.5M' : (!blank && f.check?.(val, v)) || '';
        rows[f.name].error.textContent = problem;
        rows[f.name].classList.toggle('invalid', !!problem);
        if (problem && !first) first = rows[f.name];
      }
      if (first && more?.contains(first)) more.open = true;
      first?.querySelector('input,select,textarea')?.focus();
      return !first;
    },
  };
}
const inputControl = (type, extra = {}) => (value, f) => {
  const input = h('input', { type, value: value ?? '', placeholder: f.placeholder, min: f.min, max: f.max, autocomplete: f.autocomplete || 'off', ...extra });
  return { el: f.unit ? h('div', { class: 'with-unit' }, input, h('span', null, f.unit)) : input, get: () => input.value.trim(), set: v => { input.value = v ?? ''; } };
};
export function parseAmount(text) {
  const m = String(text).replace(/[,，\s]/g, '').match(/^(-?\d+(?:\.\d+)?)([kmb万亿]?)$/i);
  if (!m) return text === '' ? null : NaN;
  return Number(m[1]) * ({ k: 1e3, m: 1e6, b: 1e9, 万: 1e4, 亿: 1e8 }[m[2].toLowerCase()] || 1);
}
const CONTROLS = {
  text: inputControl('text'),
  password: (value, f) => { const c = inputControl('password')(value, f), input = c.el; return { ...c, get: () => input.value }; },
  number: (value, f) => { const c = inputControl('number', { step: 'any' })(value, f); return { ...c, get: () => (c.el.querySelector?.('input') || c.el).value === '' ? null : Number((c.el.querySelector?.('input') || c.el).value) }; },
  amount: (value, f) => { const c = inputControl('text', { inputmode: 'decimal' })(value, f); const get = c.get; return { ...c, get: () => parseAmount(get()) }; },
  textarea: (value, f) => { const t = h('textarea', { rows: f.rows || 4, placeholder: f.placeholder, spellcheck: 'false' }); t.value = value ?? ''; return { el: t, get: () => t.value, set: v => { t.value = v ?? ''; } }; },
  select: (value, f) => { const s = h('select', null, f.options.map(o => h('option', { value: o.value }, o.label))); s.value = value ?? f.options[0]?.value ?? ''; return { el: s, get: () => s.value, set: v => { s.value = v; } }; },
  choice: (value, f) => {
    const name = `c${Math.random().toString(36).slice(2)}`;
    const cur = value ?? f.options[0]?.value;
    const el = h('div', { class: 'choices' }, f.options.map(o => h('label', null, h('input', { type: 'radio', name, value: o.value, checked: o.value === cur }), h('span', null, h('b', null, o.label), o.hint && h('small', null, o.hint)))));
    return { el, get: () => el.querySelector('input:checked')?.value ?? null };
  },
  checks: (value, f) => {
    const picked = new Set(value || []);
    const el = h('div', { class: 'checks' }, f.options.map(o => h('label', { title: o.hint }, h('input', { type: 'checkbox', value: o.value, checked: picked.has(o.value) }), h('span', null, o.label, o.hint && h('small', null, o.hint)))));
    return { el, get: () => [...el.querySelectorAll('input:checked')].map(i => i.value) };
  },
  toggle: value => { const i = h('input', { type: 'checkbox', role: 'switch', checked: !!value }); return { el: h('label', { class: 'switch' }, i, h('i')), get: () => i.checked }; },
  targets: value => targetPicker(value),
};

// ---------- 推送目标 ----------
let targetCache = null;
export async function knownTargets(force = false) {
  if (!targetCache || force) targetCache = api('/api/admin/known-targets').catch(err => { targetCache = null; throw err; });
  return targetCache;
}
const splitTarget = key => { const i = key.indexOf(':'); return [key.slice(0, i), key.slice(i + 1)]; };
export const targetKey = t => (typeof t === 'string' ? t : `${t.target_type}:${t.target_id}`);
const targetNames = {};
function targetName(key) {
  const [type, id] = splitTarget(key);
  const name = targetNames[key];
  return `${type === 'group' ? '群' : 'QQ'} ${name && name !== id ? `${name}（${id}）` : id}`;
}
export async function loadTargetNames() {
  const k = await knownTargets();
  for (const type of ['group', 'private']) for (const t of k[type] || []) targetNames[`${type}:${t.target_id}`] = t.label;
}
export const targetList = targets => targets?.length ? h('span', { class: 'chips' }, targets.map(t => h('span', { class: 'chip' }, targetName(targetKey(t))))) : badge('没有推送目标', 'warn');

/** 「推送测试」按钮：把这一条推送现在的样子发给它的目标 */
export const pushTest = (url, targets) => button('推送测试', async () => {
  if (!targets?.length) return toast('还没有选择推送到哪里', 'warn');
  if (!await confirmDialog({ title: '发送一条推送测试？', body: `会发到：${targets.map(t => targetName(targetKey(t))).join('、')}。开头会写明是测试。`, confirm: '发送' })) return;
  const r = await api(url, { method: 'POST' });
  toast(r.queued ? `已加入发送队列，机器人会在 30 秒内发出，共 ${r.queued} 个目标` : '没有发送，目标可能在黑名单里', r.queued ? 'ok' : 'warn');
}, { kind: 'small' });

/** 从机器人见过的群和 QQ 里勾选；没见过的输入号码即可添加 */
function targetPicker(value) {
  const picked = new Set((value || []).map(targetKey));
  const chips = h('div', { class: 'chips' }), list = h('div', { class: 'target-list' });
  const search = h('input', { type: 'search', placeholder: '搜索群名、昵称，或直接输入号码', 'aria-label': '搜索推送目标' });
  const el = h('div', { class: 'targets' }, chips, search, list);
  const changed = () => { draw(); el.dispatchEvent(new Event('change', { bubbles: true })); };
  const set = (key, on) => { on ? picked.add(key) : picked.delete(key); changed(); };
  let known = [];
  const draw = () => {
    replace(chips, picked.size ? [...picked].map(k => h('span', { class: 'chip' }, targetName(k), h('button', { type: 'button', 'aria-label': `移除 ${targetName(k)}`, onClick: () => set(k, false) }, '×'))) : h('small', null, '还没有选择，结果只会记录，不会推送'));
    const q = search.value.trim().toLowerCase();
    const shown = known.filter(k => targetName(k).toLowerCase().includes(q));
    replace(list, shown.map(k => h('label', null, h('input', { type: 'checkbox', checked: picked.has(k), onChange: e => { e.stopPropagation(); set(k, e.target.checked); } }), targetName(k))),
      /^\d{5,20}$/.test(q) && ['group', 'private'].filter(t => !known.includes(`${t}:${q}`)).map(t => h('button', { type: 'button', class: 'btn', onClick: () => { search.value = ''; set(`${t}:${q}`, true); } }, `添加${t === 'group' ? '群' : ' QQ'} ${q}`)),
      !shown.length && !/^\d{5,20}$/.test(q) && h('small', null, known.length ? '没有匹配的群或 QQ' : '机器人还没有收到过消息，请直接输入群号或 QQ 号'));
  };
  search.addEventListener('input', e => { e.stopPropagation(); draw(); });
  loadTargetNames().then(() => { known = Object.keys(targetNames).sort((a, b) => a[0].localeCompare(b[0])); draw(); }).catch(() => draw());
  draw();
  return { el, get: () => [...picked], grouped: true };
}
/** 把目标列表的增删同步到 base/targets 接口 */
export async function syncTargets(base, before, after) {
  const old = new Set(before.map(targetKey)), now = new Set(after);
  for (const k of now) if (!old.has(k)) { const [target_type, target_id] = splitTarget(k); await api(`${base}/targets`, { method: 'POST', body: { target_type, target_id } }); }
  for (const k of old) if (!now.has(k)) { const [t, id] = splitTarget(k); await api(`${base}/targets/${t}/${enc(id)}`, { method: 'DELETE' }); }
}

/** 打开侧边表单。submit(values) 抛错时保持打开并显示原因；返回字符串则作为成功提示。 */
export function formDrawer({ title, subtitle, fields, values, submit, submitLabel = '保存', before, after, extraActions, wide, isDirty }) {
  const f = form(fields, values);
  const error = h('p', { class: 'form-error', role: 'alert' });
  const save = async () => {
    error.textContent = '';
    if (!f.validate()) return;
    try {
      const message = await submit(f.values(), f);
      d.close();
      if (message) toast(message);
    } catch (err) { error.textContent = err.message; error.scrollIntoView({ block: 'nearest' }); }
  };
  const d = drawer({
    title, subtitle, wide, isDirty: () => f.isDirty() || Boolean(isDirty?.()),
    body: h('form', { onSubmit: e => { e.preventDefault(); ok.click(); } }, before, f.el, typeof after === 'function' ? after(f) : after, error, h('button', { type: 'submit', hidden: true })),
    footer: [extraActions && extraActions(() => d.close(), f), h('span', { class: 'spacer' }), button('取消', () => d.request())],
  });
  const ok = button(submitLabel, save, { kind: 'primary' });
  d.el.querySelector('footer').append(ok);
  f.el.querySelector('input:not([type=checkbox]):not([type=radio]),select,textarea')?.focus();
  return d;
}

// ---------- 表格 ----------
/**
 * 列：{ label, render(row), class }。onRow(row) 让整行可点击。
 * actions(row) 返回按钮数组；窄屏时每行自动变成卡片。
 */
export function table({ columns, rows, onRow, actions, emptyState, pageSize = 50 }) {
  if (!rows.length) return emptyState || empty('还没有记录');
  let shown = pageSize;
  const body = h('tbody');
  const more = h('div', { class: 'more' });
  const draw = () => {
    replace(body, rows.slice(0, shown).map(r => {
      const tr = h('tr', { class: onRow ? 'clickable' : '', tabindex: onRow ? '0' : null },
        columns.map(c => h('td', { class: c.class, 'data-label': c.label }, c.render(r))),
        actions && h('td', { class: 'actions' }, h('div', { class: 'row' }, actions(r))));
      if (onRow) {
        const open = e => { if (!e.target.closest('button,a,input,label,summary')) onRow(r); };
        tr.addEventListener('click', open);
        tr.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target === tr) onRow(r); });
      }
      return tr;
    }));
    replace(more, shown < rows.length && button(`再显示 ${Math.min(pageSize, rows.length - shown)} 条（共 ${rows.length} 条）`, () => { shown += pageSize; draw(); }));
  };
  draw();
  return h('div', { class: 'table' }, h('table', null, h('thead', null, h('tr', null, columns.map(c => h('th', { class: c.class }, c.label)), actions && h('th', null, h('span', { class: 'sr' }, '操作')))), body), more);
}

// ---------- 指令说明 ----------
/** 解释用法里的 < >、[ ]、|。后台说明和对外网站的指令列表共用，内容来自后端 NOTATION。 */
export const notationBox = n => h('div', { class: 'notation' }, h('b', null, '用法里的符号'), n.items.map(i => h('div', null, code(i.symbol), ` ${i.meaning}。${i.example}`)), h('div', null, n.tip));
/** 一条指令的用法：参数逐个说明，子指令一行一条，例子点一下就能复制 */
export function commandHelp(c) {
  const leaves = (c.subs || c.sub_flat || []).filter(s => s.desc && !s.has_children);
  return [
    c.aliases?.length > 0 && h('div', { class: 'chips' }, '别名：', c.aliases.map(a => code(`/${a}`))),
    leaves.length ? h('ul', { class: 'plain' }, leaves.map(s => h('li', null, code(s.usage), h('small', { style: 'display:block' }, s.desc)))) : h('div', { class: 'chips' }, (c.usages || []).map(code)),
    c.params?.length > 0 && h('ul', null, c.params.map(p => h('li', null, h('b', null, p.name), p.required ? '（必填）：' : '（可选）：', p.desc))),
    (c.rendered_examples || c.examples)?.length > 0 && h('div', { class: 'row' }, '示例', (c.rendered_examples || c.examples).map(e => button(e, () => copyText(e), { kind: 'small', title: '点击复制' }))),
    c.details?.length > 0 && h('ul', null, c.details.map(d => h('li', null, d)))];
}

// ---------- 页面注册 ----------
/** 菜单分组顺序。页面写了这里没有的分组名时，会自动追加到末尾。 */
export const GROUPS = ['', '指令', '推送', '成员', '数据', '网站', '系统'];
/**
 * 定义一个页面：
 *   id、title、group、order       菜单位置
 *   desc                          标题下的一句话说明
 *   role                          最低角色，默认 readonly
 *   keywords                      Ctrl+K 搜索时的别名
 *   actions(ctx)                  标题右侧按钮
 *   render(ctx)                   返回页面内容（可 async）
 *   alerts()                      返回 [{ tone, text, detail, id, params }]，显示在概览「需要处理」
 *   searchItems()                 返回 [{ kind, title, text, href }]，加入 Ctrl+K 搜索
 *   aliases                       旧的页面 id，访问时自动跳转
 * ctx：{ params, state, refresh(), every(ms), onLeave(fn), go(id, params) }
 *   state 在刷新后保留，离开页面后清空
 */
export const definePage = def => ({ group: '', order: 100, role: 'readonly', keywords: '', ...def });

/**
 * 标准「列表 + 新建 + 编辑 + 删除」页面，大多数新功能用它就够了。
 *   list            GET 接口，返回 { items: [...] }
 *   itemUrl(row)    单条记录的接口地址
 *   columns         见 table()
 *   fields(row)     表单字段；row 为空表示新建
 *   toForm(row)     记录 → 表单初值（可选）
 *   create/update   自定义提交（可选，默认 POST list / PATCH itemUrl）
 *   filters         [{ label, value, match(row) }]（可选）
 *   searchText(row) 提供后显示搜索框
 *   rowActions(row, reload)、above(data, ctx)、noun、emptyHint
 */
export function resourcePage(def) {
  const write = def.writeRole || 'admin';
  let reload = () => {};
  const openForm = (row, data) => formDrawer({
    title: row ? `编辑${def.noun}` : `添加${def.noun}`,
    subtitle: row && def.rowTitle?.(row),
    fields: def.fields(row, data), values: row ? (def.toForm ? def.toForm(row) : row) : def.defaults,
    submitLabel: row ? '保存' : `添加${def.noun}`,
    submit: async v => {
      const res = row ? await (def.update ? def.update(row, v) : api(def.itemUrl(row), { method: 'PATCH', body: v })) : await (def.create ? def.create(v) : api(def.list, { method: 'POST', body: v }));
      await reload();
      return typeof res === 'string' ? res : row ? '已保存' : `已添加${def.noun}`;
    },
    extraActions: row && def.itemUrl && def.deletable?.(row) !== false && (close => button('删除', async () => {
      if (!await confirmDialog({ title: `删除${def.noun}「${def.rowTitle?.(row) || ''}」？`, body: def.deleteHint, confirm: '删除', danger: true })) return;
      await api(def.itemUrl(row), { method: 'DELETE' });
      close(); await reload(); toast('已删除');
    }, { kind: 'danger-text' })),
  });
  let current = null;
  return definePage({
    ...def,
    actions: ctx => [can(write) && def.creatable !== false && button(`添加${def.noun}`, () => (current ? openForm(null, current) : ctx.refresh()), { kind: 'primary' }), def.actions?.(ctx)],
    async render(ctx) {
      reload = ctx.refresh;
      const [data] = await Promise.all([api(def.list), def.prepare?.()]);
      current = data;
      const st = ctx.state; // 刷新后保留筛选和搜索
      st.filter ??= def.filters?.[0]?.value; st.q ??= '';
      const holder = h('div'), top = def.above?.(data, ctx);
      const draw = () => {
        const match = def.filters?.find(f => f.value === st.filter)?.match;
        const rows = data.items.filter(r => (!match || match(r)) && (!st.q || def.searchText(r).toLowerCase().includes(st.q)));
        replace(holder, table({
          columns: def.columns, rows,
          onRow: can(write) ? (r => def.editable?.(r) === false ? toast(def.lockedHint || '这一条不能修改', 'warn') : openForm(r, data)) : null,
          actions: def.rowActions && can(write) ? r => def.rowActions(r, reload) : null,
          emptyState: data.items.length ? empty('没有符合条件的记录', '换个关键词或筛选条件试试') : empty(`还没有${def.noun}`, def.emptyHint, can(write) && def.creatable !== false && button(`添加${def.noun}`, () => openForm(null, data), { kind: 'primary' })),
        }));
      };
      draw();
      const openId = ctx.params.get('open');
      if (openId && can(write)) { const row = data.items.find(r => String(r.id) === openId); if (row) openForm(row, data); }
      return [top, (def.filters || def.searchText) && data.items.length > 0 && h('div', { class: 'toolbar' },
        def.filters && segmented(def.filters.map(f => ({ ...f, count: f.match ? data.items.filter(f.match).length : data.items.length })), st.filter, v => { st.filter = v; draw(); }),
        def.searchText && searchBox(`搜索${def.noun}`, v => { st.q = v; draw(); }, st.q)), holder];
    },
  });
}

/**
 * 可以一直往前翻的记录列表。load({ before_id }) 返回 { items, has_more }，items 按编号倒序。
 */
export function logTable({ load, columns, emptyState, onRow }) {
  const holder = h('div', { class: 'stack' }), rows = [];
  const next = async () => {
    const d = await load({ before_id: rows.at(-1)?.id });
    rows.push(...d.items);
    replace(holder, table({ rows, columns, emptyState, onRow, pageSize: Infinity }), d.has_more && h('div', { class: 'more' }, button('更早的记录', next)));
  };
  return { el: holder, start: next };
}
export const query = params => new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== false)).toString();
