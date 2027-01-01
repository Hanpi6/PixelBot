<h1 align="center"><strong>PixelBot</strong></h1>

<p align="center"><strong>简体中文</strong> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.en.md">English</a></p>


## 前言

PixelBot（暂定名）是一个正在开发中的查询 Minecraft、Hypixel和SkyBlock数据的聊天机器人，支持图片卡片和文字消息回复，以及网站和管理后台。目前还处于毛坯房状态，包括说明文档等，有任何Bug或建议欢迎提交Issues，并请附上详细的说明。项目最开始基于[NoneBot](https://github.com/nonebot/nonebot2)开发，开发末尾进行了其他平台（如Discord）和框架（如 [AstrBot](https://github.com/AstrBotDevs/AstrBot)）的基础适配，目前仅在QQ完整测试并支持全部功能，其他平台不保证可以完整使用。


<span style="color:#D83931" data-color="red">**注意**</span>：此项目由Claude Opus 5.6全程进行代码实现与审查，不保证代码质量，并且未人工完整审查所有内容，**注意使用风险**。部署此项目后即视为部署者默认接受所有风险，出现任何问题开发者本人不承担任何责任。

## 功能

- **Minecraft基础查询**：皮肤、披风、历史ID等
- **Hypixel数据查询**：大厅数据、小游戏数据、公会数据等
- **SkyBlock存档**：技能、地牢、Slayer、宠物、收藏、博物馆、花园、锻造、背包、经验进度等
- **SkyBlock日历**：市长选举、活动、农业竞赛、Fire Sale、Bingo
- **总资产**：个人和合作存档的估值，算法参照 [SkyHelper-Networth](https://github.com/Altpapier/SkyHelper-Networth)
- **市场**：集市价格和走势、拍卖行搜索、玩家上架的物品、价格提醒
- **进度规划**：还没取得的 SkyBlock 经验和费用、护符的推荐提升路线、地牢等级计算
- **订阅推送**：SkyBlock版本更新、更新日志、Forge完成、Fire Sale等；Minecraft版本更新；Hypixel 服务器状态，以及 Modrinth 和 GitHub 上的项目更新推送
- **管理后台**：权限、群聊、指令名称、回复文案、订阅、监控、备份和记录，都在网页上修改
- **对外网站**：玩家可以查看说明，注册后管理自己的订阅和价格监控


## 效果展示

<p>
  <img src="docs/images/networth.png" width="32%" alt="总资产卡片">
  <img src="docs/images/dungeon.png" width="32%" alt="地牢卡片">
  <img src="docs/images/mayor.png" width="32%" alt="市长选举卡片">
</p>

## 支持的平台

| 平台 | 接入方式 |
| --- | --- |
| QQ | 任何 OneBot v11 实现，例如 NapCat |
| Discord（未测试） | 直接接入，支持斜线指令 |
| Telegram、飞书、KOOK 等（未测试） | 通过 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 和附带的插件 |
| 其他框架（未测试） | 通用 WebSocket 接口，不限语言 |

可以同时使用几种。设置方法和接口格式见 [接入其他平台](docs/接入其他平台.md)。

## 测试环境

<table style="width:527px" data-header="false" data-header-col="true">
<colgroup><col width="123"><col width="404"></colgroup>
<tbody>
<tr style="height:41px"><th scope="row">服务器</th><td>阿里云ECS 2 vCPU（Intel Xeon Platinum）1 核 2 线程 2GB RAM</td></tr>
<tr><th scope="row">操作系统</th><td>Debian 13.8</td></tr>
<tr><th scope="row">Python版本</th><td>3.13.5</td></tr>
<tr><th scope="row">QQ版本</th><td>Linux QQ 3.2.36-55539</td></tr>
<tr><th scope="row">后端框架</th><td>NoneBot2 2.5.0 + nonebot-adapter-onebot 2.4.6</td></tr>
<tr><th scope="row">Web 服务</th><td>FastAPI 0.168.3 + Uvicorn 0.58.0</td></tr>
<tr><th scope="row">数据库</th><td>SQLite 3.46.1</td></tr>
</tbody>
</table>

## 安装

需要 Python 3.12 或更新版本，以及一个 [Hypixel API 密钥](https://developer.hypixel.net/)。

```bash
git clone https://github.com/Hanpi6/PixelBot pixelbot
cd pixelbot
python -m venv .venv
source .venv/bin/activate        # Windows：.venv\Scripts\activate
pip install -e .                 # 需要 Discord 时：pip install -e ".[discord]"
cp .env.example .env             # Windows：copy .env.example .env
```

打开 `.env`，填写 `WEB_ADMIN_PASSWORD`、`SUPERUSERS`、`HYPIXEL_API_KEY`，以及要使用的平台。然后：

```bash
alembic upgrade head             # 建立数据库
python -m app.api                # 网站和后台：http://127.0.0.1:8080
python -m app.bot                # 机器人，在另一个窗口运行
```

发送 `/ping`，收到回复就表示连接正常。

每一项设置的说明、Linux 服务器、更新和开放网站的方法见 [部署说明](docs/部署说明.md)。

## 使用

指令以 `/` 开头。`<>` 必须填写，`[]` 可以不填。先用 `/bind 玩家名` 绑定，以后查询自己就不用写名字。
在指令最后加「文字」，会用文字回复。在 Discord 可以使用斜线指令、`@机器人 指令` 或私聊。

### 玩家指令

| 指令 | 内容 |
| --- | --- |
| `/help [指令]` | 全部指令，或一条指令的用法 |
| `/bind [玩家名]`、`/unbind` | 绑定或解除绑定游戏账号 |
| `/sb`、`/skill`、`/dungeon`、`/slayer`、`/pet`、`/collection`、`/museum`、`/garden` | SkyBlock 存档，后面加 `[玩家名] [存档名]` |
| `/hotm`、`/hotf`、`/forge`、`/cf`、`/gtc`、`/rift`、`/safari`、`/trophy`、`/contest` | 山心、树心、锻造、巧克力工厂、冰川尸体等 |
| `/inventory`、`/ec`、`/bp` | 物品栏、末影箱、背包 |
| `/nw [玩家名]`、`/coop [玩家名]` | 个人或合作存档的总资产 |
| `/exp`、`/expguide`、`/missing`、`/etc <等级>` | 经验进度、未取得的经验、缺少的护符、地牢等级计算 |
| `/bazaar <物品名>`、`/bztop`、`/flip` | 集市价格、排行、差价 |
| `/ahs <物品名>`、`/ah [玩家名]`、`/ahtrend <物品名>` | 搜索拍卖行、玩家上架的物品、价格走势 |
| `/monitor` | 价格提醒 |
| `/mayor`、`/sm`、`/events`、`/fc`、`/calendar`、`/firesale`、`/bingo` | 选举、活动、竞赛、日历 |
| `/mc`、`/skin`、`/hyp`、`/guild`、`/bw`、`/sw` 等 | Minecraft 账号、Hypixel 账号、公会、小游戏 |
| `/forgenotify` | 锻造完成时提醒 |

完整的指令和用法发送 `/help`，或打开网站的「指令列表」。

### 管理员

- **超级管理员**：写在 `.env` 的 `SUPERUSERS`，可以使用全部指令。在 `/help` 能看到管理员指令。
- **机器人管理员**：在后台「QQ 用户」添加，或使用 `/qqadmin`。
- **群主和群管理员**：可以用 `/mute`、`/unmute` 控制机器人在群里的推送和回复。

常用的管理员指令：`/enable`、`/disable` 启用或停用一个群，`/sub` 管理更新订阅，`/adminstatus` 查看运行状态。其他操作在后台进行。

后台的地址是 `http://127.0.0.1:8080`，用 `WEB_ADMIN_USER` 和 `WEB_ADMIN_PASSWORD` 登录。网站上有两份说明：玩家看到的「使用说明」，以及登录后台后看到的管理说明。

## 开发

```bash
pip install -e ".[dev,discord]"
python -m pytest -q -W ignore                      # 全部测试，不需要密钥
python scripts/dev/bot.py sb nw                     # 用示例玩家测试指令，不用连接聊天平台
python scripts/dev/cards.py dungeon.result         # 用示例数据画卡片
python scripts/dev/site.py                         # 启动装好示例数据的网站
```

| 目录 | 内容 |
| --- | --- |
| `app/bot/core.py` | 消息接口。指令只依赖它，不依赖某个机器人框架 |
| `app/bot/adapters/` | QQ、Discord、通用接口 |
| `app/bot/commands/` | 指令 |
| `app/services/` | 数据查询、估值、订阅、监控等 |
| `app/renderer/` | 图片卡片 |
| `app/gamedata/` | 游戏数值和名称。SkyBlock 更新后通常只改这里，见 [游戏更新指南](docs/游戏更新指南.md) |
| `app/api/`、`frontend/` | 网站和后台 |
| `integrations/` | 给其他框架使用的插件 |

机器人和网站是两个进程，共用一个 SQLite 数据库。技术：Python、NoneBot2（只用于 QQ）、FastAPI、SQLAlchemy、Pillow，前端没有构建步骤。

欢迎提交 Issue 和 Pull Request。提交前请运行测试；游戏数值请附上出处。不要在 Issue 里贴出密钥、Token 或 `.env` 的内容。

## 使用前请注意

- 必须遵守 [Hypixel API 政策](https://developer.hypixel.net/policies)：密钥要登记为自己的应用，不能用于收费服务。可能不符合政策的功能在后台「实验性功能」里，默认停用。
- 用个人 QQ 接入机器人不是腾讯提供的方式，账号可能受到限制。
- 数据来源和各自的条款见 [第三方授权](docs/第三方授权.md)。

## 授权

代码使用 [MIT 授权](LICENSE)。

`app/gamedata/` 里整理自 Hypixel SkyBlock Wiki 的内容使用 CC BY-NC-SA 3.0，**不能用于商业用途**；字体使用 SIL OFL 1.1。详见 [第三方授权](docs/第三方授权.md)。

NOT AN OFFICIAL MINECRAFT SERVICE. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.


## 特别致谢

部分查询结果和卡片样式参考了[Necron-Dev](https://github.com/Necron-Dev)的Necron喵 Bot，和op_qo的Rick Bot

感恩喵




> 非官方项目，和 Hypixel、Mojang、Microsoft 没有关联。
