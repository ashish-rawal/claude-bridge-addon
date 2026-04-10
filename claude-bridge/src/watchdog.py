"""
watchdog.py — Proactive monitoring loop for Home Assistant.

Runs every WATCHDOG_INTERVAL minutes and checks:
  • Add-on health (unexpected stops)
  • Z-Wave node availability
  • Low battery devices
  • HA error log for new critical errors
  • HA / add-on updates available

Sends push notifications via the configured HA mobile app notify service.
Includes cooldown logic to avoid spamming repeated alerts.
"""
import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta

from ha_client import get_ha_error_log, ha_get, ha_post, supervisor_get

logger = logging.getLogger("watchdog")

NOTIFY_SERVICE = os.environ.get("NOTIFY_SERVICE", "notify.mobile_app")
INTERVAL_MINUTES = int(os.environ.get("WATCHDOG_INTERVAL", "15"))
BATTERY_THRESHOLD = int(os.environ.get("BATTERY_THRESHOLD", "20"))
ZWAVE_SLUG = os.environ.get("ZWAVE_ADDON_SLUG", "core_zwave_js")

# Cooldown: track which alert keys have already been sent (key → timestamp)
# An alert is re-sent only after COOLDOWN_HOURS hours of silence.
COOLDOWN_HOURS = 4
_sent_alerts: dict[str, datetime] = {}


def _cooldown_key(category: str, detail: str) -> str:
    return f"{category}::{detail}"


def _should_send(key: str) -> bool:
    """Return True if this alert hasn't been sent within the cooldown window."""
    last = _sent_alerts.get(key)
    if last is None:
        return True
    return datetime.now(timezone.utc) - last > timedelta(hours=COOLDOWN_HOURS)


def _mark_sent(key: str):
    _sent_alerts[key] = datetime.now(timezone.utc)


async def _notify(title: str, message: str, key: str):
    """Send a push notification if not in cooldown."""
    if not _should_send(key):
        logger.debug(f"Skipping notification (cooldown): {key}")
        return
    service_suffix = NOTIFY_SERVICE.removeprefix("notify.")
    try:
        await ha_post(
            f"services/notify/{service_suffix}",
            {
                "title": f"🤖 Claude Bridge: {title}",
                "message": message,
                "data": {"tag": key},  # HA mobile app deduplication tag
            },
        )
        _mark_sent(key)
        logger.info(f"Notification sent: [{title}] {message[:60]}")
    except Exception as exc:
        logger.error(f"Failed to send notification '{title}': {exc}")


# ── Individual checks ─────────────────────────────────────────────────────────

async def check_addon_health():
    """Alert on add-ons that should be running but aren't."""
    try:
        data = await supervisor_get("addons")
        addons = data.get("data", {}).get("addons", [])
        for addon in addons:
            if addon.get("boot") == "auto" and addon.get("state") != "started":
                key = _cooldown_key("addon_down", addon["slug"])
                await _notify(
                    "Add-on Stopped",
                    f"⚠️ {addon['name']} ({addon['slug']}) is {addon.get('state', 'unknown')}.\n"
                    f"Ask Claude to investigate or restart it.",
                    key=key,
                )
    except Exception as exc:
        logger.error(f"Addon health check failed: {exc}")


async def check_zwave_nodes():
    """Alert when Z-Wave nodes go unavailable."""
    try:
        states = await ha_get("states")
        for s in states:
            attrs = s.get("attributes", {})
            if attrs.get("node_id") is not None and s["state"] == "unavailable":
                name = attrs.get("friendly_name", s["entity_id"])
                node_id = attrs.get("node_id")
                key = _cooldown_key("zwave_unavailable", s["entity_id"])
                await _notify(
                    "Z-Wave Node Unavailable",
                    f"📡 Node {node_id} ({name}) is unavailable.\n"
                    f"Ask Claude to run a Z-Wave diagnostic.",
                    key=key,
                )
    except Exception as exc:
        logger.error(f"Z-Wave check failed: {exc}")


async def check_battery_levels():
    """Alert on devices below the battery threshold."""
    try:
        states = await ha_get("states")
        for s in states:
            if s.get("attributes", {}).get("device_class") != "battery":
                continue
            try:
                level = float(s["state"])
            except (ValueError, TypeError):
                continue
            if level < BATTERY_THRESHOLD:
                name = s.get("attributes", {}).get("friendly_name", s["entity_id"])
                key = _cooldown_key("low_battery", s["entity_id"])
                await _notify(
                    "Low Battery",
                    f"🔋 {name} is at {level:.0f}% — below the {BATTERY_THRESHOLD}% threshold.",
                    key=key,
                )
    except Exception as exc:
        logger.error(f"Battery check failed: {exc}")


async def check_ha_errors():
    """Alert on new CRITICAL errors in the HA log."""
    try:
        log = await get_ha_error_log()
        critical = [
            line for line in log.splitlines()
            if "CRITICAL" in line or ("ERROR" in line and "homeassistant.core" in line)
        ]
        if critical:
            # Use the last critical line as a unique key (with hour granularity)
            hour = datetime.now(timezone.utc).strftime("%Y%m%d%H")
            key = _cooldown_key("ha_critical_error", hour)
            snippet = "\n".join(critical[-3:])[:400]
            await _notify(
                "Home Assistant Error",
                f"🚨 Critical errors detected in HA log:\n{snippet}\n\nAsk Claude to investigate.",
                key=key,
            )
    except Exception as exc:
        logger.error(f"HA error log check failed: {exc}")


async def check_updates_available():
    """Notify once daily if HA or add-on updates are available."""
    # Only alert at the start of the first cycle of each day
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    try:
        data = await supervisor_get("addons")
        addons = data.get("data", {}).get("addons", [])
        updates = [a for a in addons if a.get("update_available")]

        # Check HA core update
        try:
            ha_info = await supervisor_get("core/info")
            if ha_info.get("data", {}).get("update_available"):
                updates.append({"name": "Home Assistant Core", "slug": "core"})
        except Exception:
            pass

        if updates:
            names = ", ".join(u["name"] for u in updates[:5])
            key = _cooldown_key("updates_available", today)
            await _notify(
                "Updates Available",
                f"🆙 {len(updates)} update(s) ready: {names}.\n"
                "Check the HA add-on store to update.",
                key=key,
            )
    except Exception as exc:
        logger.error(f"Update check failed: {exc}")


# ── Main watchdog loop ────────────────────────────────────────────────────────

async def run_watchdog_cycle():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    logger.info(f"Watchdog cycle started at {now}")
    await asyncio.gather(
        check_addon_health(),
        check_zwave_nodes(),
        check_battery_levels(),
        check_ha_errors(),
        check_updates_available(),
        return_exceptions=True,
    )
    logger.info("Watchdog cycle complete")


async def run_watchdog():
    logger.info(
        f"Watchdog starting — interval: {INTERVAL_MINUTES} min, "
        f"battery threshold: {BATTERY_THRESHOLD}%, "
        f"cooldown: {COOLDOWN_HOURS}h"
    )
    # Wait 60s on first boot to let HA fully settle
    await asyncio.sleep(60)
    while True:
        await run_watchdog_cycle()
        await asyncio.sleep(INTERVAL_MINUTES * 60)
