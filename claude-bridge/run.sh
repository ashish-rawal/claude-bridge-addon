#!/usr/bin/env bash
set -e

# Read options from HA supervisor config
export API_KEY=$(jq -r '.api_key' /data/options.json)
export NOTIFY_SERVICE=$(jq -r '.notify_service' /data/options.json)
export WATCHDOG_INTERVAL=$(jq -r '.watchdog_interval_minutes' /data/options.json)
export BATTERY_THRESHOLD=$(jq -r '.battery_threshold_pct' /data/options.json)
export ZWAVE_ADDON_SLUG=$(jq -r '.zwave_addon_slug' /data/options.json)

echo "[Claude Bridge] Starting MCP server and watchdog..."
echo "[Claude Bridge] Watchdog interval: ${WATCHDOG_INTERVAL} min | Battery threshold: ${BATTERY_THRESHOLD}%"
echo "[Claude Bridge] Notify service: ${NOTIFY_SERVICE}"

cd /app
exec python src/main.py
