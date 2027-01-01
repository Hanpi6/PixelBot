# PixelBot for AstrBot

把 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 接到 PixelBot，在 AstrBot 支持的平台查询 Hypixel SkyBlock 和 Minecraft 数据。插件只负责转发消息，需要另外运行 PixelBot。

需要 AstrBot 4.9.2 或更新版本。

## 安装

1. 在 PixelBot 的 `.env` 填写 `BRIDGE_TOKEN`（自己定的一段随机文字），然后重启 PixelBot。
2. 把这个文件夹复制到 AstrBot 的 `data/plugins/`，重启 AstrBot。
3. 在 AstrBot 的插件设置里填写：

| 设置 | 说明 |
| --- | --- |
| 地址 | 默认 `ws://127.0.0.1:8090`，两个程序在同一台电脑时不用改 |
| Token | 和 `BRIDGE_TOKEN` 相同 |
| 回复时引用原消息 | 平台不支持引用、导致回复失败时关闭 |

发送 `/ping`，收到「机器人连接正常」就表示完成。

PixelBot 认得的指令由它回复，其他消息照常交给 AstrBot。推送只能发到机器人收到过消息的会话。

## 授权

MIT。插件通过网络接口和 PixelBot 通信，不包含 AstrBot 的代码。AstrBot 使用 AGPL-3.0。
