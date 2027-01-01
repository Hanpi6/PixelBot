"""用 NEU 资料库更新 app/gamedata/ 的四个文件：

    icon_heads.json  宠物、属性碎片、符文、市长、Abiphone 联系人的头像贴图编号，SkyCofl 没有图时使用
    pets.json        每种宠物有哪些稀有度，/pet 用来列出缺少的宠物
    shards.json      属性碎片在集市的编号对应的名字和稀有度
    contacts.json    Abiphone 的全部联系人：名字、所在岛屿、加入条件

    git clone --depth 1 https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO ../neu
    python scripts/update_icon_heads.py ../neu

不更新也能用：新物品没有图时，卡片只是显示名称的第一个字；新宠物不会出现在「还缺的宠物」里。
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "app" / "gamedata"


def skull(path: Path) -> str | None:
    """物品的头像贴图编号，也就是 textures.minecraft.net/texture/ 后面那一串。"""
    found = re.search(r'Value:\\?"([A-Za-z0-9+/=]+)', path.read_text(encoding="utf-8"))
    if not found:
        return None
    try:
        text = base64.b64decode(found[1].rstrip("=") + "==").decode("utf-8", "replace")
    except ValueError:
        return None
    url = re.search(r"/texture/([0-9a-f]{40,64})\b", text)  # 有几个物品写的不是标准 JSON，所以直接找网址
    return url[1] if url else None


def build(neu: Path) -> dict[str, str]:
    items, table = neu / "items", neu / "constants"
    out: dict[str, str | None] = {}
    for pet in json.loads((table / "petnums.json").read_text(encoding="utf-8")):
        files = sorted(items.glob(f"{pet};[0-5].json"))
        out[f"PET_{pet}"] = skull(files[-1]) if files else None
    for a in json.loads((table / "attribute_shards.json").read_text(encoding="utf-8"))["attributes"]:
        file = items / f"{a['internalName']}.json"
        out[a["bazaarName"]] = skull(file) if file.exists() else None
    for file in sorted(items.glob("*_RUNE;[1-3].json")):
        out["RUNE_" + file.name.partition("_RUNE;")[0]] = skull(file)
    for file in sorted(items.glob("*_MAYOR_MONSTER.json")):
        out["MAYOR_" + file.name.partition("_")[0]] = skull(file)
    for name, info in phone(neu).items():
        file = items / f"{info.get('id')}.json"
        out[npc(name)] = skull(file) if file.exists() else None
    return {k: v for k, v in sorted({**out, **RABBITS}.items()) if v}


# 巧克力工厂的员工，NEU 没有按编号提供，取自 meowdding-repo（MIT）的 repo/pv/chocolate_factory/textures.json
RABBITS = {
    "NPC_RABBIT_BRO": "287934bdd9df2705b251bb997e029b18c1e94df12992b8107e74497b205ca7e8",
    "NPC_RABBIT_COUSIN": "a982825c01b658f348a099b4579029a180d2e415183951b2e6e5e27257df4254",
    "NPC_RABBIT_DOG": "35ca98bede3865dd1205e4d091036cd9dc36791b83ea4e0ff4a99ad61b71e898",
    "NPC_RABBIT_FATHER": "57cab0c34d7ddcf72db56ff36f2883f554cff76eb5d3b3e0562338036c976043",
    "NPC_RABBIT_GRANDMA": "d6eb2d85ee8e3af1c2ec934beb70a39c5e766b23bdab63210bd2aacd73cbbfc8",
    "NPC_RABBIT_SIS": "fd076e0e3d4072d0fffee0a87a5d726fc34b2bcec38c264fb9b67871a8ead633",
    "NPC_RABBIT_UNCLE": "a865176723a0b9ee2916180a55a04cccb7704ad1f31fdf3e9d89c798f6802e6b",
}

# 存档里的联系人编号和名字对不上的，按公开存档和 NPC 的工作核对过；没有核对到的不写，卡片会显示「无法确认」
CONTACT_IDS = {
    "Fear Mongerer": "spooky", "Maddox the Slayer": "slayer", "Phillip": "pesthunter_phillip", "Plumber Joe": "plumber", "Queen Nyx": "queen", "Tia the Fairy": "fairy", "Trevor": "trevor_the_trapper",
    "Jax": "arrow_forger", "Elizabeth": "community_shop", "Jotraeline Greatforge": "drill_fuel_mechanic", "Fred": "forge_foreman", "Kat": "pet_sitter", "George": "pet_collector", "Maxwell": "thaumaturgist",
    "Bulvar": "", "Gemma": "", "Rusty": "",
}  # fmt: skip


def phone(neu: Path) -> dict[str, dict]:
    return json.loads((neu / "constants" / "abiphone.json").read_text(encoding="utf-8"))


def npc(name: str) -> str:
    return "NPC_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")


def contacts(neu: Path) -> dict[str, list[str]]:
    out = {}
    for name, info in sorted(phone(neu).items()):
        need = "，".join(t for t in (re.sub(r"§.", "", r).strip(" -.") for r in info.get("requirement") or ()) if t)
        key = CONTACT_IDS.get(name, npc(name)[4:].lower())
        out[name] = [key, npc(name), info.get("island") or "", "" if need == "No Requirement" else need]
    return out


def pet_tiers(neu: Path) -> dict[str, list[str]]:
    pets = json.loads((neu / "constants" / "petnums.json").read_text(encoding="utf-8"))
    order = ("COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "SPECIAL", "VERY_SPECIAL")
    return {k: [t for t in order if t in v] for k, v in sorted(pets.items()) if any(t in v for t in order)}


def shard_names(neu: Path) -> dict[str, list[str]]:
    shards = json.loads((neu / "constants" / "attribute_shards.json").read_text(encoding="utf-8"))["attributes"]
    return {a["bazaarName"]: [a["displayName"], a["rarity"]] for a in sorted(shards, key=lambda a: a.get("bazaarName") or "") if a.get("bazaarName")}


def table(rows: dict[str, list[str]], pad: str = "  ") -> str:
    return ",\n".join(f"{pad}{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in rows.items())


def write(name: str, text: str) -> None:
    json.loads(text)
    (DATA / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = Path(sys.argv[1])
    heads, pets, shards = build(source), pet_tiers(source), shard_names(source)
    write("icon_heads.json", json.dumps(heads, indent=0) + "\n")
    old = (DATA / "pets.json").read_text(encoding="utf-8")  # 开头的说明和 becomes 是手写的，保留
    write("pets.json", old.partition('  "tiers": {')[0] + '  "tiers": {\n' + table(pets, "    ") + "\n  }\n}\n")
    write("shards.json", "{\n" + table(shards) + "\n}\n")
    people = contacts(source)
    write("contacts.json", '{\n  "_说明": "Abiphone 联系人：名字 → [存档里的编号（空的是还没有核对到）, 头像, 岛屿, 加入条件]。由 scripts/update_icon_heads.py 从 NEU 的 constants/abiphone.json 产生",\n  "contacts": {\n' + table(people, "    ") + "\n  }\n}\n")
    print(f"写入 {len(heads)} 个贴图、{len(pets)} 种宠物、{len(shards)} 种碎片、{len(people)} 个联系人")
