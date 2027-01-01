import { api, button, confirmDialog, h, loadTargetNames, resourcePage, targetList, timeEl, toast } from '@admin/core';

const BASE = '/api/admin/players/bindings';
export default resourcePage({
  id: 'players', title: '玩家绑定', group: '成员', order: 30, noun: '绑定', keywords: 'minecraft bind uuid',
  desc: '每个 QQ 绑定一个玩家，绑定新的会替换旧的。绑定后，用户查询自己的数据时不用再输入玩家名。',
  list: BASE, prepare: () => loadTargetNames().catch(() => {}), searchText: b => `${b.qq_id} ${b.minecraft_name} ${b.minecraft_uuid}`,
  editable: () => false, lockedHint: '绑定不能直接修改，请删除后重新添加。', emptyHint: '用户在 QQ 里绑定后会出现在这里，也可以由你添加。',
  columns: [
    { label: '玩家', render: b => [h('b', null, b.minecraft_name), h('small', null, b.minecraft_uuid)] }, { label: 'QQ', render: b => targetList([`private:${b.qq_id}`]) },
    { label: '绑定时间', render: b => timeEl(b.created_at) }],
  fields: () => [
    { name: 'qq_id', label: 'QQ 号', required: true, check: v => (/^\d{5,20}$/.test(v) ? '' : 'QQ 号应为 5 到 20 位数字') },
    { name: 'minecraft_name', label: 'Minecraft 玩家名', required: true, help: '会自动查找对应的 UUID。这个 QQ 原来绑定的玩家会被替换。' }],
  create: async v => { const r = await api(BASE, { method: 'POST', body: v }); return `已绑定 ${r.minecraft_name}`; },
  rowActions: (b, reload) => [button('解除绑定', async () => { if (!await confirmDialog({ title: `解除 ${b.minecraft_name} 和 QQ ${b.qq_id} 的绑定？`, confirm: '解除绑定', danger: true })) return; await api(`${BASE}/${b.id}`, { method: 'DELETE' }); await reload(); toast('已解除绑定'); }, { kind: 'small danger-text' })],
});
