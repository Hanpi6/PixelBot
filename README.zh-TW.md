<h1 align="center"><strong>PixelBot</strong></h1>

<p align="center"><a href="README.md">简体中文</a> | <strong>繁體中文</strong> | <a href="README.en.md">English</a></p>

## 前言

PixelBot（暫定名稱）是一個開發中的聊天機器人，用來查詢 Minecraft、Hypixel 和 SkyBlock 的資料，支援圖片卡片和文字訊息回覆，並附有網站和管理後台。目前還處於毛胚屋狀態，說明文件也是如此。有任何 Bug 或建議，歡迎提交 Issue，並請附上詳細的說明。專案最初以 [NoneBot](https://github.com/nonebot/nonebot2) 開發，後期才對其他平台（如 Discord）和框架（如 [AstrBot](https://github.com/AstrBotDevs/AstrBot)）做了基礎支援。目前只在 QQ 上完整測試過並支援全部功能，不保證其他平台可以完整使用。


<span style="color:#D83931" data-color="red">**注意**</span>：此專案由 Claude Opus 5.6 全程負責程式碼的實作與審查，不保證程式碼品質，也沒有經過人工完整審查，**請留意使用風險**。部署此專案即視為部署者同意承擔所有風險，出現任何問題，開發者本人不承擔任何責任。


機器人的回覆、網站和 `docs/` 裡的文件為簡體中文，多語言功能~~可能~~將在未來得到支援。

## 功能

- **Minecraft 基礎查詢**：外觀（Skin）、披風、歷史 ID 等
- **Hypixel 資料查詢**：大廳資料、小遊戲資料、公會資料等
- **SkyBlock 存檔**：技能、地下城、Slayer、寵物、收藏、博物館、花園、鍛造、背包、經驗進度等
- **SkyBlock 日曆**：市長選舉、活動、農業競賽、Fire Sale、Bingo
- **總資產**：個人和合作存檔的估值，演算法參照 [SkyHelper-Networth](https://github.com/Altpapier/SkyHelper-Networth)
- **市場**：集市價格和走勢、拍賣行搜尋、玩家上架的物品、價格提醒
- **進度規劃**：還沒取得的 SkyBlock 經驗和費用、護符的推薦提升路線、地下城等級計算
- **訂閱推送**：SkyBlock 版本更新、更新日誌、鍛造完成、Fire Sale 等；Minecraft 版本更新；Hypixel 伺服器狀態，以及 Modrinth 和 GitHub 上的專案更新
- **管理後台**：權限、群組、指令名稱、回覆文案、訂閱、監控、備份和記錄，都在網頁上修改
- **對外網站**：玩家可以查看說明，註冊後管理自己的訂閱和價格監控

## 效果展示

<p>
  <img src="docs/images/networth.png" width="32%" alt="總資產卡片">
  <img src="docs/images/dungeon.png" width="32%" alt="地下城卡片">
  <img src="docs/images/mayor.png" width="32%" alt="市長選舉卡片">
</p>

## 支援的平台

| 平台 | 接入方式 |
| --- | --- |
| QQ | 任何 OneBot v11 實作，例如 NapCat |
| Discord（未測試） | 直接接入，支援斜線指令 |
| Telegram、飛書、KOOK 等（未測試） | 透過 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 和附帶的外掛 |
| 其他框架（未測試） | 通用 WebSocket 介面，不限語言 |

可以同時使用幾種。設定方法和介面格式見 [接入其他平台](docs/接入其他平台.md)。

## 測試環境

<table style="width:527px" data-header="false" data-header-col="true">
<colgroup><col width="123"><col width="404"></colgroup>
<tbody>
<tr style="height:41px"><th scope="row">伺服器</th><td>阿里雲 ECS 2 vCPU（Intel Xeon Platinum）1 核心 2 執行緒</td></tr>
<tr><th scope="row">作業系統</th><td>Debian 13.8</td></tr>
<tr><th scope="row">Python 版本</th><td>3.13.5</td></tr>
<tr><th scope="row">QQ 版本</th><td>Linux QQ 3.2.36-55539</td></tr>
<tr><th scope="row">後端框架</th><td>NoneBot2 2.5.0 + nonebot-adapter-onebot 2.4.6</td></tr>
<tr><th scope="row">Web 服務</th><td>FastAPI 0.168.3 + Uvicorn 0.58.0</td></tr>
<tr><th scope="row">資料庫</th><td>SQLite 3.46.1</td></tr>
</tbody>
</table>

## 安裝

需要 Python 3.12 或更新版本，以及一個 [Hypixel API 金鑰](https://developer.hypixel.net/)。

```bash
git clone https://github.com/Hanpi6/PixelBot pixelbot
cd pixelbot
python -m venv .venv
source .venv/bin/activate        # Windows：.venv\Scripts\activate
pip install -e .                 # 需要 Discord 時：pip install -e ".[discord]"
cp .env.example .env             # Windows：copy .env.example .env
```

打開 `.env`，至少填寫下面幾項：

| 設定 | 內容 |
| --- | --- |
| `WEB_ADMIN_USER`、`WEB_ADMIN_PASSWORD` | 後台第一個超級管理員的使用者名稱和密碼 |
| `SUPERUSERS` | 你的 QQ 號，例如 `["123456789"]` |
| `HYPIXEL_API_KEY` | Hypixel 金鑰，也可以之後在後台填寫 |
| `ONEBOT_V11_WS_URLS`、`ONEBOT_V11_ACCESS_TOKEN` | QQ：OneBot 程式的位址和 Token。不使用 QQ 時設定 `QQ_ENABLED=false` |
| `DISCORD_TOKEN` | Discord：機器人的 Token。中國大陸的伺服器另外要填 `DISCORD_PROXY` |
| `BRIDGE_TOKEN` | AstrBot 等框架：自己訂的一段隨機文字，外掛裡填相同的內容 |

然後：

```bash
alembic upgrade head             # 建立資料庫
python -m app.api                # 網站和後台：http://127.0.0.1:8080
python -m app.bot                # 機器人，在另一個視窗執行
```

傳送 `/ping`，收到回覆就表示連線正常。

Linux 伺服器、更新和開放網站的方法見 [部署說明](docs/部署说明.md)。

## 使用

指令以 `/` 開頭。`<>` 必須填寫，`[]` 可以不填。先用 `/bind 玩家名` 綁定，以後查詢自己就不用寫名字。
在指令最後加「文字」，會用文字回覆。在 Discord 可以使用斜線指令、`@機器人 指令` 或私訊。

### 玩家指令

| 指令 | 內容 |
| --- | --- |
| `/help [指令]` | 全部指令，或一條指令的用法 |
| `/bind [玩家名]`、`/unbind` | 綁定或解除綁定遊戲帳號 |
| `/sb`、`/skill`、`/dungeon`、`/slayer`、`/pet`、`/collection`、`/museum`、`/garden` | SkyBlock 存檔，後面加 `[玩家名] [存檔名]` |
| `/hotm`、`/hotf`、`/forge`、`/cf`、`/gtc`、`/rift`、`/safari`、`/trophy`、`/contest` | 山心、樹心、鍛造、巧克力工廠、冰川屍體等 |
| `/inventory`、`/ec`、`/bp` | 物品欄、終界箱、背包 |
| `/nw [玩家名]`、`/coop [玩家名]` | 個人或合作存檔的總資產 |
| `/exp`、`/expguide`、`/missing`、`/etc <等級>` | 經驗進度、未取得的經驗、缺少的護符、地下城等級計算 |
| `/bazaar <物品名>`、`/bztop`、`/flip` | 集市價格、排行、差價 |
| `/ahs <物品名>`、`/ah [玩家名]`、`/ahtrend <物品名>` | 搜尋拍賣行、玩家上架的物品、價格走勢 |
| `/monitor` | 價格提醒 |
| `/mayor`、`/sm`、`/events`、`/fc`、`/calendar`、`/firesale`、`/bingo` | 選舉、活動、競賽、日曆 |
| `/mc`、`/skin`、`/hyp`、`/guild`、`/bw`、`/sw` 等 | Minecraft 帳號、Hypixel 帳號、公會、小遊戲 |
| `/forgenotify` | 鍛造完成時提醒 |

完整的指令和用法傳送 `/help`，或打開網站的「指令列表」。

### 管理員

- **超級管理員**：寫在 `.env` 的 `SUPERUSERS`，可以使用全部指令。在 `/help` 能看到管理員指令。
- **機器人管理員**：在後台「QQ 用户」新增，或使用 `/qqadmin`。
- **群主和群管理員**：可以用 `/mute`、`/unmute` 控制機器人在群組裡的推送和回覆。

常用的管理員指令：`/enable`、`/disable` 啟用或停用一個群組，`/sub` 管理更新訂閱，`/adminstatus` 查看執行狀態。其他操作在後台進行。

後台的網址是 `http://127.0.0.1:8080`，用 `WEB_ADMIN_USER` 和 `WEB_ADMIN_PASSWORD` 登入。網站上有兩份說明：玩家看到的「使用说明」，以及登入後台後看到的管理說明。

## 開發

```bash
pip install -e ".[dev,discord]"
python -m pytest -q -W ignore                      # 全部測試，不需要金鑰
python scripts/dev/bot.py sb nw                     # 用範例玩家測試指令，不用連接聊天平台
python scripts/dev/cards.py dungeon.result         # 用範例資料畫卡片
python scripts/dev/site.py                         # 啟動裝好範例資料的網站
```

| 目錄 | 內容 |
| --- | --- |
| `app/bot/core.py` | 訊息介面。指令只依賴它，不依賴某個機器人框架 |
| `app/bot/adapters/` | QQ、Discord、通用介面 |
| `app/bot/commands/` | 指令 |
| `app/services/` | 資料查詢、估值、訂閱、監控等 |
| `app/renderer/` | 圖片卡片 |
| `app/gamedata/` | 遊戲數值和名稱。SkyBlock 更新後通常只改這裡，見 [遊戲更新指南](docs/游戏更新指南.md) |
| `app/api/`、`frontend/` | 網站和後台 |
| `integrations/` | 給其他框架使用的外掛 |

機器人和網站是兩個行程，共用一個 SQLite 資料庫。技術：Python、NoneBot2（只用於 QQ）、FastAPI、SQLAlchemy、Pillow，前端沒有建置步驟。

歡迎提交 Issue 和 Pull Request。提交前請執行測試；遊戲數值請附上出處。不要在 Issue 裡貼出金鑰、Token 或 `.env` 的內容。

## 使用前請注意

- 必須遵守 [Hypixel API 政策](https://developer.hypixel.net/policies)：金鑰要登記為自己的應用，不能用於收費服務。可能不符合政策的功能在後台「实验性功能」裡，預設停用。
- 用個人 QQ 接入機器人不是騰訊提供的方式，帳號可能受到限制。
- 資料來源和各自的條款見 [第三方授權](docs/第三方授权.md)。

## 授權

程式碼使用 [MIT 授權](LICENSE)。

`app/gamedata/` 裡整理自 Hypixel SkyBlock Wiki 的內容使用 CC BY-NC-SA 3.0，**不能用於商業用途**；字型使用 SIL OFL 1.1。詳見 [第三方授權](docs/第三方授权.md)。

NOT AN OFFICIAL MINECRAFT SERVICE. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.

## 特別感謝

部分查詢結果和卡片樣式參考了 [Necron-Dev](https://github.com/Necron-Dev) 的 Necron喵 Bot，以及 op_qo 的 Rick Bot。

感恩喵

> 非官方專案，和 Hypixel、Mojang、Microsoft 沒有關聯。
