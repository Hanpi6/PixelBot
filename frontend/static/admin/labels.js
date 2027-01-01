/** 多个页面共用的中文名称。没有收录的值直接显示原文，不会丢信息。 */
export const EVENTS = { release: '正式版', alpha: 'Alpha 版', version: '版本号变化', status: '状态变化', incident: '故障', maintenance: '维护', snapshot: '快照', 'pre-release': '预发布', rc: '候选版 (RC)', new_version: '新版本', prerelease: '预发布', beta: 'Beta 版', changelog: '更新日志修改', tags: '标签变化', online: '上线', offline: '下线', sale: 'Fire Sale', done: '锻造完成' };
export const METRICS = { buy_price: '立即买入价', sell_price: '立即卖出价', change_pct: '24 小时涨跌幅（%）', buy_orders: '卖单数量', sell_orders: '买单数量', buy_volume: '买入成交量', sell_volume: '卖出成交量', weekly_volume: '周成交量' };
export const MONITOR_STATUS = { ok: ['未达到条件', 'plain'], triggered: ['已触发', 'ok'], cooldown: ['冷却中', 'warn'], error: ['取价失败', 'bad'], no_data: ['没有数据', 'warn'], paused: ['已暂停', 'plain'] };
export const NOTIFY_STATUS = { sent: ['已送达', 'ok'], failed: ['失败', 'bad'], pending: ['等待发送', 'warn'] };
export const ACTORS = { admin: '管理员', user: '用户', guest: '访客', qq: 'QQ 指令', system: '自动处理' };

/** 操作记录的动作名称 */
export const ACTIONS = {
  'auth.login': '登录', 'auth.login_failed': '登录失败', 'auth.login_suspended': '停用账号尝试登录', 'auth.logout': '退出登录', 'auth.session_revoke': '让设备退出', 'access.denied': '尝试进入管理后台',
  'user.register': '注册账号', 'user.qq_link': '绑定 QQ', 'user.qq_unlink': '解除绑定 QQ', 'user.link_code': '获取绑定验证码', 'user.player_bind': '绑定玩家', 'user.player_unbind': '解除绑定玩家', 'user.player_default': '更换默认玩家',
  'user.sub_add': '添加订阅', 'user.sub_edit': '修改订阅', 'user.sub_delete': '删除订阅', 'user.monitor_add': '添加监控', 'user.monitor_edit': '修改监控', 'user.monitor_delete': '删除监控', 'user.monitor_check': '检查监控', 'user.push_test': '测试推送', 'user.password': '修改密码', 'user.delete_self': '注销账号',
  'web_user.suspend': '停用用户', 'web_user.resume': '恢复用户', 'web_user.note': '修改用户备注', 'web_user.password': '重设用户密码', 'web_user.unlink': '解除用户的 QQ', 'web_user.delete': '删除用户',
  'ip_block.add': '封禁 IP', 'ip_block.remove': '解除封禁 IP', 'ip_block.auto': '自动封禁 IP', 'portal.update': '修改网站内容',
  'setting.update': '修改设置', 'alias.add': '添加物品别名', 'alias.delete': '删除物品别名', 'setting.reset': '设置恢复默认', 'setting.reveal': '查看密钥', 'qq_user.upsert': '添加 QQ 用户', 'qq_user.patch': '修改 QQ 用户', 'qq_user.delete': '删除 QQ 用户', 'group.upsert': '添加群', 'group.patch': '修改群', 'group.delete': '删除群', 'group.enable': '启用群', 'group.disable': '停用群', 'group.mute': '静音群', 'request.approve': '同意申请', 'request.reject': '拒绝申请', 'request.add': '预先同意加好友或加群',
  'cards.pack_upload': '上传资源包', 'cards.pack_delete': '删除资源包',
  'subscription.create': '添加订阅', 'subscription.update': '修改订阅', 'subscription.delete': '删除订阅', 'subscription.test': '测试订阅推送', 'subscription.targets': '修改订阅的推送目标', 'monitor.create': '添加监控', 'monitor.update': '修改监控', 'monitor.delete': '删除监控', 'monitor.test': '测试监控推送', 'monitor.targets': '修改监控的推送目标', 'binding.save': '添加玩家绑定', 'binding.delete': '删除玩家绑定',
  'command.update': '修改指令', 'command.reset': '指令恢复默认', 'output_template.save': '修改回复文案', 'output_template.reset': '文案恢复默认', 'output_template.reset_all': '全部文案恢复默认', 'custom_command.save': '添加自定义指令', 'custom_command.patch': '修改自定义指令', 'custom_command.delete': '删除自定义指令',
  'account.create': '添加后台账号', 'account.patch': '修改后台账号', 'account.delete': '删除后台账号', 'account.self_update': '修改自己的账号', 'account.logout_all': '让账号退出所有设备', 'task.action': '操作定时任务', 'system.restart': '重启', 'system.cache_clear': '清理缓存', 'skyblock.cache_clear': '清理查询缓存',
  'db.backup': '备份数据库', 'db.restore': '恢复数据库', 'db.cleanup': '清理旧数据', 'db.export': '导出数据', 'mayor.subscription.save': '添加市长推送目标', 'mayor.subscription.toggle': '开关市长推送目标', 'mayor.subscription.delete': '删除市长推送目标', 'mayor.notify_test': '测试市长推送',
  'qq.monitor': '用 QQ 管理监控', 'qq.sub': '用 QQ 管理订阅', 'qq.qqadmin': '用 QQ 管理机器人', 'qq.bind': '用 QQ 绑定玩家', 'qq.unbind': '用 QQ 解除绑定玩家', 'qq.customcmd': '用 QQ 管理自定义指令', 'qq.mayor': '用 QQ 开关市长推送', 'http.write': '其他操作',
};
export const actionLabel = a => ACTIONS[a] || a;
export const eventLabel = e => EVENTS[e] || e;
