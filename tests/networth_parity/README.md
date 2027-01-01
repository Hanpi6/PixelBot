# 总资产对照测试

`/nw` 的结果要和 SkyHelper、SkyCrypt 对得上。这里用同一份存档、同一张价格表，让两边各算一次再比较。

- `profile.json.gz`：SkyHelper-Networth 自带的真实玩家物品（约 1100 件，MIT 许可），已转成 Hypixel API 的格式，
  并附上当时的价格和 SkyHelper 算出的答案。`tests/test_phase18.py` 每次测试都会核对。
- `build.js`：重新生成上面的文件。

SkyHelper 更新算法后（看它仓库的 commit），这样重新生成，再跑测试，就知道哪一类物品开始对不上：

```bash
git clone https://github.com/Altpapier/SkyHelper-Networth shn && (cd shn && npm i)
git clone https://github.com/SkyHelperBot/Prices prices
git clone https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO neu
node tests/networth_parity/build.js "$PWD/shn" prices/pricesV2.json neu tests/networth_parity/profile.json.gz
```

运行前把 `shn/managers/NetworthManager.js` 里的 `this.itemsPromise = this.updateItems(...)` 改成 `Promise.resolve()`，
否则它会先去下载官方物品库，盖掉这里准备好的资料。
