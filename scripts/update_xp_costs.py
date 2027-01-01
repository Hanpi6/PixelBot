"""用 NEU 资料库更新 app/gamedata 的 accessories.json、xp_costs.json、trees.json。整理的方法见 app/services/skyblock/neu_build.py。

    python scripts/update_xp_costs.py

只下载有变动的文件，保存在 app/gamedata/neu.json.gz；网络中断时再执行一次，会接着下载。
机器人自己也会每 7 天更新（见 app/services/neu.py），这个脚本用于改了手写的部分，或不想等的时候。
NEU 没有的部分（Anita 商店、护符袋、个人银行、消耗品，以及天赋的中文说明）是手写的，更新时会保留。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = ROOT / "app" / "gamedata"


def _write(name: str, data: dict[str, Any]) -> None:
    rows = []
    for key, value in data.items():
        if isinstance(value, dict) and value and key != "manual":
            inner = ",\n".join(f"    {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in value.items())
            rows.append(f"  {json.dumps(key, ensure_ascii=False)}: {{\n{inner}\n  }}")
        else:
            rows.append(f"  {json.dumps(key, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)}")
    (DATA / name).write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8", newline="\n")


async def main() -> None:
    from app import gamedata
    from app.core.exceptions import APIError
    from app.core.http_client import http_manager
    from app.services import neu
    from app.services.hypixel.public import fetch_public
    from app.services.skyblock import neu_build

    await http_manager.start()
    try:
        store = neu.read_store(neu.SEED)
        store["official"] = neu_build.official_accessories((await fetch_public("/v2/resources/skyblock/items"))[1]["items"])
        for left in range(4, -1, -1):
            try:
                print(f"下载了 {await neu.download(store, neu.SEED, await neu.latest())} 个文件")
                break
            except APIError as e:
                print(f"  {e}")
                if not left:
                    sys.exit("网络中断太多次，资料没有修改。已下载的已经保存，稍后再执行一次即可")
        neu.write_store(neu.SEED, store)
    finally:
        await http_manager.close()
    try:
        new = neu.build(store, {n: gamedata.shipped(n) for n in neu_build.NAMES})
    except ValueError as e:
        sys.exit(str(e))
    for name, data in new.items():
        _write(f"{name}.json", data)
    print("已更新 accessories.json、xp_costs.json、trees.json。新增的天赋要在 trees.json 补上 text（中文说明），不能购买的新护符要在 accessories.json 的 how 补上取得方式")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    asyncio.run(main())
