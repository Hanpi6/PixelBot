"""测试公共工具：NBT 样本构造、临时 SQLite 数据库。"""

from __future__ import annotations

import base64
import gzip
import io
import json
from typing import Any

import pytest


def _make_nbt_gz(specs: list[dict[str, Any]]) -> bytes:
    from nbt import nbt as nbtlib

    root = nbtlib.TAG_Compound()
    root.name = ""
    inv = nbtlib.TAG_Compound()
    inv.name = "i"
    for idx, spec in enumerate(specs):
        it = nbtlib.TAG_Compound()
        it.name = str(idx)
        it.tags.append(nbtlib.TAG_Int(name="Count", value=int(spec.get("count", 1))))
        tag = nbtlib.TAG_Compound()
        tag.name = "tag"
        extra = nbtlib.TAG_Compound()
        extra.name = "ExtraAttributes"
        extra.tags.append(nbtlib.TAG_String(name="id", value=str(spec["item_id"])))
        if spec.get("uuid"):
            extra.tags.append(nbtlib.TAG_String(name="uuid", value=str(spec["uuid"])))
        if spec.get("modifier"):
            extra.tags.append(nbtlib.TAG_String(name="modifier", value=str(spec["modifier"])))
        if spec.get("stars"):
            extra.tags.append(nbtlib.TAG_Int(name="upgrade_level", value=int(spec["stars"])))
        if spec.get("hpb") is not None:
            extra.tags.append(
                nbtlib.TAG_Int(name="hot_potato_count", value=int(spec["hpb"]))
            )
        if spec.get("rarity_upgrades"):
            extra.tags.append(
                nbtlib.TAG_Int(name="rarity_upgrades", value=int(spec["rarity_upgrades"]))
            )
        if spec.get("soulbound"):
            extra.tags.append(nbtlib.TAG_Byte(name="soulbound", value=1))
        if spec.get("enchantments"):
            ench = nbtlib.TAG_Compound()
            ench.name = "enchantments"
            for k, v in spec["enchantments"].items():
                ench.tags.append(nbtlib.TAG_Int(name=str(k), value=int(v)))
            extra.tags.append(ench)
        if spec.get("runes"):
            runes = nbtlib.TAG_Compound()
            runes.name = "runes"
            for k, v in spec["runes"].items():
                runes.tags.append(nbtlib.TAG_Int(name=str(k), value=int(v)))
            extra.tags.append(runes)
        if spec.get("gems"):
            gems = nbtlib.TAG_Compound()
            gems.name = "gems"
            for slot, info in spec["gems"].items():
                if isinstance(info, dict):
                    g = nbtlib.TAG_Compound()
                    g.name = str(slot)
                    g.tags.append(nbtlib.TAG_String(name="quality", value=str(info.get("quality", "FLAWLESS"))))
                    gems.tags.append(g)
                    if info.get("type"):
                        gems.tags.append(nbtlib.TAG_String(name=f"{slot}_gem", value=str(info["type"])))
                else:
                    gems.tags.append(nbtlib.TAG_String(name=str(slot), value=str(info)))
            extra.tags.append(gems)
        if spec.get("pet_info"):
            extra.tags.append(
                nbtlib.TAG_String(
                    name="petInfo", value=json.dumps(spec["pet_info"])
                )
            )
        tag.tags.append(extra)
        it.tags.append(tag)
        inv.tags.append(it)
    root.tags.append(inv)
    nbt_file = nbtlib.NBTFile()
    nbt_file.name = ""
    nbt_file.tags = root.tags
    buf = io.BytesIO()
    nbt_file.write_file(buffer=buf)
    return gzip.compress(buf.getvalue())


def build_container_b64(specs: list[dict[str, Any]]) -> str:
    return base64.b64encode(_make_nbt_gz(specs)).decode("ascii")


def build_item_bytes(spec: dict[str, Any]) -> str:
    return build_container_b64([spec])


@pytest.fixture
async def temp_db(tmp_path, monkeypatch):
    """临时 SQLite 数据库（替换 app.database.async_session_factory），建好全部表。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.database as db
    import app.database.models_registry  # noqa: F401
    from app.database import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(db, "async_session_factory", factory)
    yield factory
    await engine.dispose()
