import { api, badge, bubble, button, definePage, empty, facts, fmtNum, fmtTime, form, h, section, table } from '@admin/core';

const MODES = { normal: '普通', ironman: '铁人', bingo: 'Bingo', island: '搁浅' };
export default definePage({
  id: 'skyblock', title: '玩家查询', group: '数据', order: 10, keywords: 'skyblock profile networth skycrypt',
  desc: '和 QQ 里的 /sb 使用同样的数据，适合排查查询问题。',
  alerts: async () => {
    const { version, items } = await api('/api/admin/skyblock/gaps');
    if (!items.length) return [];
    const names = items.map(g => g.kind === 'id' ? g.name : `${g.title}（资料写最多 ${fmtNum(g.max)}，有人拿到 ${fmtNum(g.have)}）`);
    return [{ tone: 'warn', text: 'SkyBlock 可能更新了，经验资料要补', detail: `资料对应 ${version} 版，有 ${items.length} 处对不上：${names.slice(0, 6).join('、')}${names.length > 6 ? ' 等' : ''}。做法见 docs/游戏更新指南.md。` }];
  },
  async render(ctx) {
    const f = form([
      { name: 'player', label: '玩家名或 UUID', required: true, default: ctx.params.get('player') }, { name: 'profile', label: '存档名', placeholder: '留空使用当前存档' },
      { name: 'source', label: '数据来源', type: 'select', options: [{ value: 'auto', label: '自动（优先 Hypixel）' }, { value: 'hypixel', label: 'Hypixel' }, { value: 'skycrypt', label: 'SkyCrypt' }] },
      { name: 'extra', label: '选项', type: 'checks', options: [{ value: 'refresh', label: '跳过缓存', hint: '重新请求 Hypixel' }, { value: 'include_skycrypt', label: '同时查 SkyCrypt', hint: '用来对照' }] }]);
    const out = h('div', { class: 'stack' });
    const ok = button('查询', async () => {
      if (!f.validate()) return;
      const v = f.values(), p = new URLSearchParams({ player: v.player, source: v.source });
      if (v.profile) p.set('profile', v.profile); v.extra.forEach(k => p.set(k, 'true'));
      out.replaceChildren(h('div', { class: 'loading' }, h('i'), h('i'), h('i')));
      let d;
      try { d = await api(`/api/admin/skyblock/player?${p}`); } catch (e) { out.replaceChildren(empty('查询失败', e.message)); return; }
      const s = d.hypixel?.selected, sc = d.skycrypt;
      out.replaceChildren(...[
        ...Object.entries(d.errors || {}).map(([k, m]) => h('p', { class: 'note' }, `${k === 'hypixel' ? 'Hypixel' : 'SkyCrypt'}：${m}`)),
        s && section(`存档 ${s.cute_name || ''}`, { hint: `Hypixel 数据，获取于 ${fmtTime(d.hypixel.fetched_at)}` }, facts([['等级', s.sb_level], ['模式', MODES[s.game_mode] || s.game_mode], ['钱包', fmtNum(s.coin_purse)], ['银行', fmtNum(s.bank_balance)], ['成员', s.members_count]])),
        sc && section('SkyCrypt', { hint: 'SkyCrypt 缓存的数据，可能有延迟。Data from SkyCrypt' }, facts([['等级', sc.skyblock_level], ['技能平均', sc.skill_average], ['总资产', fmtNum(sc.networth_normal)], ['不含装饰', fmtNum(sc.networth_non_cosmetic)]])),
        section('机器人的回复', {}, bubble(d.formatted)),
        d.hypixel?.profiles?.length > 1 && section(`全部存档（${d.hypixel.profile_count}）`, {}, table({ rows: d.hypixel.profiles, columns: [{ label: '存档', render: x => [x.cute_name, ' ', x.is_selected && badge('当前', 'ok')] }, { label: '模式', render: x => MODES[x.game_mode] || x.game_mode }, { label: '等级', render: x => x.sb_level }, { label: '钱包', render: x => fmtNum(x.coin_purse) }] })),
      ].filter(Boolean));
    }, { kind: 'primary' });
    return [section('', {}, h('form', { class: 'stack', onSubmit: e => { e.preventDefault(); ok.click(); } }, f.el, h('div', { class: 'row' }, ok), h('button', { type: 'submit', hidden: true }))), out];
  },
});
