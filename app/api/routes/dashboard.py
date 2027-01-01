"""Dashboard 状态路由：NeroNet/QQ/系统状态。"""

from __future__ import annotations

import asyncio
import platform

import httpx
import psutil

from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_user

router = APIRouter()

NERONET_STATUS_URL = "http://127.0.0.1:5100/status"


async def _get_neronet_status() -> dict | None:
    """读取 NeroNet 就绪状态。"""
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                NERONET_STATUS_URL, headers={"Accept": "application/json"}
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception:  # noqa: BLE001
        return None
    return None


@router.get("/api/dashboard/status")
async def dashboard_status(user=Depends(get_current_user)) -> dict:
    """返回 Dashboard 所需的状态信息。"""
    neronet = await _get_neronet_status()

    # 系统信息
    cpu_percent = await asyncio.to_thread(psutil.cpu_percent, 0.5)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")

    return {
        "neronet": {
            "ready": bool(neronet and neronet.get("ready")),
            "native_connected": bool(neronet and neronet.get("nativeConnected")),
            "account_bound": bool(neronet and neronet.get("accountBound")),
            "network_state": (neronet or {}).get("networkState"),
            "version": (neronet or {}).get("version"),
        },
        "system": {
            "cpu_percent": cpu_percent,
            "memory_percent": mem.percent,
            "memory_used_gb": round(mem.used / 1024**3, 2),
            "memory_total_gb": round(mem.total / 1024**3, 2),
            "disk_percent": disk.percent,
            "disk_used_gb": round(disk.used / 1024**3, 2),
            "disk_total_gb": round(disk.total / 1024**3, 2),
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
    }
