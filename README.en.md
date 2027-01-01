<h1 align="center"><strong>PixelBot</strong></h1>

<p align="center"><a href="README.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <strong>English</strong></p>

## Introduction

PixelBot (a working title) is a chat bot, still in development, that looks up Minecraft, Hypixel and SkyBlock data. It replies with image cards or text, and comes with a website and an admin panel. Everything is still rough around the edges, including the documentation. Bug reports and suggestions are welcome: please open an issue and describe it in detail. The project was originally built on [NoneBot](https://github.com/nonebot/nonebot2). Basic support for other platforms (such as Discord) and frameworks (such as [AstrBot](https://github.com/AstrBotDevs/AstrBot)) was added late in development. So far it has only been fully tested on QQ, where every feature is supported. Other platforms are not guaranteed to work completely.

<span style="color:#D83931" data-color="red">**Warning**</span>: All of the code in this project was written and reviewed by Claude Opus 5.6. Code quality is not guaranteed, and the project has not been fully reviewed by a human. **Use it at your own risk.** By deploying this project you accept all risks, and the developer takes no responsibility for any problems that arise.

**The bot's replies, the website and the files in `docs/` are in Simplified Chinese now，multy-languages ~~may~~ be supported in future.** Command names, item names and player names work in English.

## Features

- **Minecraft lookups**: skins, capes, name history and more
- **Hypixel stats**: network profile, minigames, guilds and more
- **SkyBlock profiles**: skills, dungeons, slayers, pets, collections, museum, garden, forge, inventories, SkyBlock XP and more
- **SkyBlock calendar**: mayor elections, events, farming contests, Fire Sales, Bingo
- **Networth**: for a player or a whole co-op, based on the [SkyHelper-Networth](https://github.com/Altpapier/SkyHelper-Networth) algorithm
- **Market**: Bazaar prices and trends, Auction House search, a player's listings, price alerts
- **Planning**: SkyBlock XP you have not earned yet and what it costs, recommended accessory upgrades, dungeon level calculator
- **Notifications**: SkyBlock updates and patch notes, finished forge items, Fire Sales and more; Minecraft releases; Hypixel server status; and updates to projects on Modrinth and GitHub
- **Admin panel**: permissions, groups, command names, reply templates, subscriptions, alerts, backups and logs, all in the browser
- **Public website**: players can read the guide, then sign up to manage their own subscriptions and price alerts

## Screenshots

<p>
  <img src="docs/images/networth.png" width="32%" alt="Networth card">
  <img src="docs/images/dungeon.png" width="32%" alt="Dungeons card">
  <img src="docs/images/mayor.png" width="32%" alt="Mayor election card">
</p>

## Platforms

| Platform | How it connects |
| --- | --- |
| QQ | Any OneBot v11 implementation, such as NapCat |
| Discord (untested) | Built in, with slash commands |
| Telegram, Lark, KOOK and others (untested) | Through [AstrBot](https://github.com/AstrBotDevs/AstrBot) and the included plugin |
| Any other framework (untested) | A small WebSocket interface, usable from any language |

You can use several at once. The interface is described in [接入其他平台](docs/接入其他平台.md) (Chinese; the JSON examples are easy to follow).

## Test environment

<table style="width:527px" data-header="false" data-header-col="true">
<colgroup><col width="123"><col width="404"></colgroup>
<tbody>
<tr style="height:41px"><th scope="row">Server</th><td>Alibaba Cloud ECS, 2 vCPUs (Intel Xeon Platinum, 1 core / 2 threads)</td></tr>
<tr><th scope="row">Operating system</th><td>Debian 13.8</td></tr>
<tr><th scope="row">Python</th><td>3.13.5</td></tr>
<tr><th scope="row">QQ client</th><td>Linux QQ 3.2.36-55539</td></tr>
<tr><th scope="row">Bot framework</th><td>NoneBot2 2.5.0 + nonebot-adapter-onebot 2.4.6</td></tr>
<tr><th scope="row">Web server</th><td>FastAPI 0.168.3 + Uvicorn 0.58.0</td></tr>
<tr><th scope="row">Database</th><td>SQLite 3.46.1</td></tr>
</tbody>
</table>

## Installation

You need Python 3.12 or newer and a [Hypixel API key](https://developer.hypixel.net/).

```bash
git clone https://github.com/Hanpi6/PixelBot pixelbot
cd pixelbot
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[discord]"      # leave out [discord] if you do not need it
cp .env.example .env             # Windows: copy .env.example .env
```

Open `.env` and fill in at least these:

| Setting | Value |
| --- | --- |
| `WEB_ADMIN_USER`, `WEB_ADMIN_PASSWORD` | Login for the first super admin of the admin panel |
| `SUPERUSERS` | IDs of the bot's super admins as a JSON array, such as `["123456789012345678"]`. On Discord this is your user ID |
| `HYPIXEL_API_KEY` | Your key. You can also enter it later in the admin panel |
| `BOT_TIMEZONE` | Time zone used in replies, such as `UTC+0` or `UTC-5`. The default is `UTC+8` |

Then set up at least one platform (next section) and start the bot:

```bash
alembic upgrade head             # create the database
python -m app.api                # website and admin panel: http://127.0.0.1:8080
python -m app.bot                # the bot, in a second window
```

Send `/ping`. A reply means it is connected.

### Discord

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications) and copy the token from the **Bot** page. The Message Content intent is not needed.
2. Under **OAuth2 → URL Generator**, select the scopes `bot` and `applications.commands` and the permissions **Send Messages**, **Attach Files** and **Read Message History**. Open the generated link to add the bot to your server.
3. In `.env`, set `DISCORD_TOKEN`. If you do not use QQ, also set `QQ_ENABLED=false`.

Each channel counts as its own group, so permissions and notifications are set per channel. Members with **Manage Server** are treated as group admins.

### QQ

Run any OneBot v11 implementation with a forward WebSocket server, then set `ONEBOT_V11_WS_URLS` and `ONEBOT_V11_ACCESS_TOKEN`.

### AstrBot

1. Set `BRIDGE_TOKEN` in `.env` to a random string and restart the bot.
2. Copy `integrations/astrbot_plugin_pixelbot` into AstrBot's `data/plugins/` and restart AstrBot.
3. Enter the same token in the plugin's settings.

Commands that PixelBot knows are answered by PixelBot. Everything else is left to AstrBot. Do not connect the same Discord bot through both AstrBot and `DISCORD_TOKEN`, or it will reply twice.

### Running on a server

[部署说明](docs/部署说明.md) (Chinese) covers systemd, updates, SSH tunnels and an Nginx configuration. The short version for Debian or Ubuntu: clone to `/opt/qqbot`, run `EXTRAS=discord PIP_INDEX_URL=https://pypi.org/simple bash scripts/deploy_setup.sh`, create `.env`, run the migration, then install `scripts/qqbot-*.service`. The admin panel listens on localhost only. Do not expose ports 8080 or 8090 directly.

## Usage

Commands start with `/`. `<>` is required and `[]` is optional. Use `/bind PlayerName` once, and later commands look up your own account by default.
Add `text` at the end of a command to get a text reply. On Discord you can use slash commands, mention the bot (`@bot sb PlayerName`), or send it a direct message.

### For players

| Command | What it shows |
| --- | --- |
| `/help [command]` | All commands, or how to use one of them |
| `/bind [player]`, `/unbind` | Link or unlink your Minecraft account |
| `/sb`, `/skill`, `/dungeon`, `/slayer`, `/pet`, `/collection`, `/museum`, `/garden` | SkyBlock profile. Add `[player] [profile]` |
| `/hotm`, `/hotf`, `/forge`, `/cf`, `/gtc`, `/rift`, `/safari`, `/trophy`, `/contest` | Heart of the Mountain, Heart of the Forest, forge, Chocolate Factory, Glacite corpses and more |
| `/inventory`, `/ec`, `/bp` | Inventory, ender chest, backpacks |
| `/nw [player]`, `/coop [player]` | Networth of a player or a co-op |
| `/exp`, `/expguide`, `/missing`, `/etc <level>` | SkyBlock XP progress, XP still available, missing accessories, dungeon level calculator |
| `/bazaar <item>`, `/bztop`, `/flip` | Bazaar prices, rankings, margins |
| `/ahs <item>`, `/ah [player]`, `/ahtrend <item>` | Auction House search, a player's listings, price trend |
| `/monitor` | Price alerts |
| `/mayor`, `/sm`, `/events`, `/fc`, `/calendar`, `/firesale`, `/bingo` | Elections, events, contests, calendar |
| `/mc`, `/skin`, `/hyp`, `/guild`, `/bw`, `/sw` and others | Minecraft account, Hypixel account, guild, minigames |
| `/forgenotify` | Reminds you when your forge items are done |

### For admins

- **Super admins** are listed in `SUPERUSERS` and can use every command. `/help` shows them the admin commands too.
- **Bot admins** are added in the admin panel or with `/qqadmin`.
- **Group owners and admins** can use `/mute` and `/unmute` to control what the bot sends in their group.

Common admin commands: `/enable` and `/disable` turn the bot on or off for a group, `/sub` manages update subscriptions, and `/adminstatus` shows how the bot is running. Everything else is in the admin panel at `http://127.0.0.1:8080`.

The website has two separate guides: one for players, and one for admins that is only visible after logging in to the admin panel.

## Development

```bash
pip install -e ".[dev,discord]"
python -m pytest -q -W ignore                # all tests, no API key needed
python scripts/dev/bot.py sb nw              # run commands with a sample player, no chat platform needed
python scripts/dev/cards.py dungeon.result   # draw a card from sample data
python scripts/dev/site.py                   # start the website with sample data
```

| Path | Contents |
| --- | --- |
| `app/bot/core.py` | The message interface. Commands depend on this, not on a bot framework |
| `app/bot/adapters/` | QQ, Discord and the WebSocket interface |
| `app/bot/commands/` | Commands |
| `app/services/` | Data lookups, networth, subscriptions, alerts |
| `app/renderer/` | Image cards |
| `app/gamedata/` | Game numbers and names. Most SkyBlock updates only need changes here |
| `app/api/`, `frontend/` | Website and admin panel |
| `integrations/` | Plugins for other frameworks |

The bot and the website are two processes that share one SQLite database. NoneBot2 is used only for QQ, and the front end has no build step.

Issues and pull requests are welcome in Chinese or English. Please run the tests first and give a source for any game numbers. Never post keys, tokens or the contents of `.env`.

## Before you run it

- Follow the [Hypixel API policies](https://developer.hypixel.net/policies): register the key for your own application and do not charge for the service. Features that may not comply are grouped under 实验性功能 (experimental features) in the admin panel and are off by default.
- Connecting a bot through a personal QQ account is not supported by Tencent, and the account may be restricted.
- Data sources and their terms are listed in [第三方授权](docs/第三方授权.md) (Chinese).

## License

The code is under the [MIT License](LICENSE).

Parts of `app/gamedata/` are adapted from the Hypixel SkyBlock Wiki and are under CC BY-NC-SA 3.0, so **they may not be used commercially**. The fonts are under the SIL OFL 1.1. See [第三方授权](docs/第三方授权.md) for the full list.

NOT AN OFFICIAL MINECRAFT SERVICE. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.

## Special thanks

Some of the query results and card designs were inspired by Necron喵 Bot from [Necron-Dev](https://github.com/Necron-Dev) and Rick Bot by op_qo.

Thank you, meow!

> This is an unofficial project, not affiliated with Hypixel, Mojang or Microsoft.
