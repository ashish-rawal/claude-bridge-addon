"""
ha_client.py — Async client for Home Assistant and Supervisor APIs.
All calls use the SUPERVISOR_TOKEN injected by HA OS into the add-on environment.
"""
import os
import httpx

HA_BASE = "http://homeassistant/api"
SUPERVISOR_BASE = "http://supervisor"
_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {_TOKEN}",
        "Content-Type": "application/json",
    }


# ── HA Core API ──────────────────────────────────────────────────────────────

async def ha_get(path: str):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{HA_BASE}/{path}", headers=_headers())
        r.raise_for_status()
        return r.json()


async def ha_post(path: str, data: dict = None):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{HA_BASE}/{path}", headers=_headers(), json=data or {})
        r.raise_for_status()
        return r.json()


async def ha_get_text(path: str) -> str:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{HA_BASE}/{path}", headers=_headers())
        r.raise_for_status()
        return r.text


# ── Supervisor API ────────────────────────────────────────────────────────────

async def supervisor_get(path: str):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{SUPERVISOR_BASE}/{path}", headers=_headers())
        r.raise_for_status()
        return r.json()


async def supervisor_post(path: str, data: dict = None):
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{SUPERVISOR_BASE}/{path}", headers=_headers(), json=data or {})
        r.raise_for_status()
        return r.json()


async def get_ha_error_log() -> str:
    return await ha_get_text("error_log")


async def get_addon_logs(slug: str) -> str:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{SUPERVISOR_BASE}/addons/{slug}/logs", headers=_headers())
        r.raise_for_status()
        return r.text
