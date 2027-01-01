"""接入层：每个文件负责一个平台。新增平台的步骤见 docs/接入其他平台.md。

qq.py 用 NoneBot2 连接 OneBot v11（NeroNet、NapCat、Lagrange 等），是默认的平台
discord.py 直接连接 Discord，填写 DISCORD_TOKEN 后启用
bridge.py 让 AstrBot 等其他框架用 WebSocket 接进来，填写 BRIDGE_TOKEN 后启用
"""
