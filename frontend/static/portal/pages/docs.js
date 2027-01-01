import { api, definePage, h } from '@admin/core';

async function guide() {
  const resp = await fetch('/api/portal/docs', { credentials: 'same-origin' });
  if (!resp.ok) throw new Error('说明加载失败，请稍后再试');
  const el = h('div', { class: 'prose' });
  el.innerHTML = await resp.text(); // 正文是我们自己写的模板 _public_docs.html
  return el;
}
export default definePage({
  id: 'docs', title: '使用说明', order: 10, role: 'guest', keywords: '帮助 教程 怎么用',
  desc: '在聊天中查询 Hypixel SkyBlock 数据的机器人。',
  searchItems: async () => [...(await guide()).querySelectorAll('.section')].map(s => ({ kind: '说明', title: s.querySelector('h2').textContent, text: s.textContent, href: `#/docs?to=${s.id}` })),
  async render(ctx) {
    const body = await guide(), secs = [...body.querySelectorAll('.section')], to = ctx.params.get('to');
    if (to) setTimeout(() => document.getElementById(to)?.scrollIntoView(), 0);
    return h('div', { class: 'docs' }, h('nav', { 'aria-label': '目录' }, secs.map(s => h('button', { type: 'button', onClick: () => s.scrollIntoView() }, s.querySelector('h2').textContent))), body);
  },
});
