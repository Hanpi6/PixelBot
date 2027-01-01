import { api, button, can, definePage, enc, h, section, toast, toggle } from '@admin/core';

const put = (key, value) => api(`/api/admin/settings/${key}`, { method: 'PUT', body: { value } });

/** 选字体、看每种卡片的样子。字体由后端 app/renderer/fonts/*.json 提供，放进新字体后这里会自动出现。 */
export default definePage({
  id: 'cards', title: '卡片外观', group: '指令', order: 35, keywords: '图片 字体 font minecraft 图标 预览',
  desc: '查询结果的图片卡片用什么字体，以及每种卡片的样子。',
  async render(ctx) {
    const d = await api('/api/admin/cards'), st = ctx.state, off = !can('super_admin');
    st.font ??= d.font; st.key ??= 'networth.result'; st.compress ??= d.compress;
    const version = Date.now(); // 在「名称」页改过以后，回来要看到新的
    const img = h('img', { class: 'card-preview', alt: '卡片预览' });
    const state = h('p', { class: 'muted', role: 'status' });
    const save = button('使用这套字体', async () => { await put('card_font', st.font); d.font = st.font; draw(); toast('已保存，机器人最多 60 秒后生效'); }, { kind: 'primary' });
    const draw = () => {
      state.textContent = '正在生成预览…'; img.style.opacity = .4;
      img.src = `/api/admin/cards/${enc(st.key)}.png?font=${enc(st.font)}&compress=${st.compress ? 1 : 0}&v=${version}`;
      save.hidden = off || st.font === d.font;
    };
    img.addEventListener('load', async () => {
      const src = img.src; img.style.opacity = 1;
      const tip = st.font === d.font ? '机器人现在用的就是这套字体。' : '只是预览，还没有保存。';
      state.textContent = tip;
      const size = (await (await fetch(src)).blob()).size; // 浏览器已经缓存，不会再下载一次
      if (img.src === src) state.textContent = `${tip}这张图片 ${Math.round(size / 1024)} KB。`;
    });
    img.addEventListener('error', () => { state.textContent = '预览生成失败，请稍后再试。'; });
    const fonts = h('div', { class: 'choices' }, d.fonts.map(f => h('label', null, h('input', { type: 'radio', name: 'card-font', value: f.value, checked: f.value === st.font, onChange: () => { st.font = f.value; draw(); } }), h('span', null, h('b', null, f.label), f.value === d.font && h('small', null, '正在使用')))));
    const which = h('select', { 'aria-label': '看哪张卡片', onChange: () => { st.key = which.value; draw(); } }, d.cards.map(c => h('option', { value: c.key }, c.label)));
    which.value = st.key;
    const flag = (key, label, hint, on, after) => h('div', { class: 'setting' }, h('div', null, h('h3', null, label), h('p', null, hint)), h('div', { class: 'control' }, toggle(on, async v => { await put(key, v); after?.(v); toast('已保存，机器人最多 60 秒后生效'); }, { disabled: off, label })));
    const picker = h('input', { type: 'file', accept: '.zip', hidden: true, 'aria-label': '选择资源包' }), progress = h('p', { class: 'muted', role: 'status' });
    const STEP = 900 * 1024; // 网站一次只收 1 MB 以内，所以切成小段送
    picker.addEventListener('change', async () => {
      const file = picker.files[0]; picker.value = '';
      if (!file) return;
      if (file.size > d.pack_max) { toast(`资源包不能超过 ${Math.round(d.pack_max / 1048576)} MB`, 'bad'); return; }
      choose.disabled = true;
      try {
        for (let at = 0, part = 0; at < file.size; at += STEP, part++) {
          progress.textContent = `正在上传 ${Math.floor(at / file.size * 100)}%，请不要离开这一页`;
          await api(`/api/admin/cards/pack?part=${part}`, { method: 'POST', body: file.slice(at, at + STEP) });
        }
        progress.textContent = '正在检查…';
        const r = await api(`/api/admin/cards/pack/finish?size=${file.size}`, { method: 'POST' });
        toast(`已换上，认得 ${r.items} 个物品`); ctx.refresh();
      } catch (e) { progress.textContent = ''; choose.disabled = false; toast(e.message, 'bad'); }
    });
    const choose = button(d.pack.items ? '换一个资源包' : '上传资源包', () => picker.click(), { kind: 'primary', disabled: off });
    const drop = d.pack.names.includes('pack.zip') && button('删除', async () => { await api('/api/admin/cards/pack', { method: 'DELETE' }); toast('已删除，改用 FurfSky'); ctx.refresh(); }, { kind: 'danger', disabled: off });
    draw();
    return [
      off && h('p', { class: 'note' }, '只有超级管理员可以修改，这里可以预览。'),
      section('字体', {}, h('div', { class: 'stack' }, fonts, h('div', { class: 'row' }, save))),
      section('预览', { hint: ['示例数据，不是真实玩家。卡片上的名称在', h('a', { href: '#/names' }, '「名称」'), '里修改。'], actions: which }, h('div', { class: 'stack' }, state, img)),
      section('物品贴图', { hint: '上传 SkyBlock 资源包的 zip，卡片里的物品就用它的图。没有上传时用 FurfSky Reborn。里面没有的物品用 Hypixel 官方的。' }, h('div', { class: 'stack' },
        h('p', null, d.pack.items ? `正在使用自己的资源包，认得 ${d.pack.items} 个物品。` : `正在使用 FurfSky Reborn，已下载 ${d.styled} 张。它没有的物品用官方的。`), h('div', { class: 'row' }, picker, choose, drop), progress)),
      section('其他', {}, flag('reply_as_card', '用图片卡片回复查询', '关闭后查询结果都用文字回复。', d.enabled), flag('card_compress', '压缩图片', '大小约为原来的三分之一，文字一样清楚，颜色会略少。适合按流量计费的服务器。', d.compress, v => { st.compress = v; draw(); }), flag('card_item_icons', '显示物品图标', `每个物品只下载一次，已经下载 ${d.icon_count} 个，常用的${d.icon_missing ? `还差 ${d.icon_missing} 个，机器人启动后会慢慢下载` : '都有了'}。没有图的用名称的第一个字代替。`, d.icons)),
    ];
  },
});
