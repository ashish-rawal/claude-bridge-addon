"""
mcp_server.py — MCP server exposing Home Assistant tools to Claude.ai.

All write operations (restart_addon, call_ha_service) are dry-run by default
and require confirmed=true to actually execute, giving the user control.

SSE endpoint:  GET  /sse          (Claude.ai connects here)
Message relay: POST /messages/    (MCP protocol internal)
Health check:  GET  /health
"""
import json
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Any

from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp.types import Tool, TextContent
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from ha_client import (
    get_addon_logs,
    get_ha_error_log,
    ha_get,
    ha_post,
    supervisor_get,
    supervisor_post,
)

logger = logging.getLogger("mcp_server")
API_KEY = os.environ.get("API_KEY", "")
ZWAVE_SLUG = os.environ.get("ZWAVE_ADDON_SLUG", "core_zwave_js")

# ── MCP server instance ───────────────────────────────────────────────────────

mcp = Server("claude-ha-bridge")


# ── Tool definitions ──────────────────────────────────────────────────────────

@mcp.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="get_system_health",
            description=(
                "Get a full Home Assistant system health snapshot: HA version, "
                "supervisor version, host OS info, and a count of running vs stopped add-ons."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_ha_logs",
            description="Fetch the Home Assistant core error log. Returns the last N lines.",
            inputSchema={
                "type": "object",
                "properties": {
                    "lines": {
                        "type": "integer",
                        "description": "Number of log lines to return (default: 150)",
                        "default": 150,
                    }
                },
                "required": [],
            },
        ),
        Tool(
            name="get_addon_logs",
            description=(
                "Fetch logs for a specific add-on by its slug. "
                "Common slugs: core_zwave_js, core_mosquitto, a0d7b954_zwavejs2mqtt. "
                "Use list_addons to find the correct slug."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "slug": {"type": "string", "description": "Add-on slug"},
                    "chars": {
                        "type": "integer",
                        "description": "Max characters to return from end of log (default: 8000)",
                        "default": 8000,
                    },
                },
                "required": ["slug"],
            },
        ),
        Tool(
            name="list_addons",
            description=(
                "List all installed HA add-ons with name, slug, state, version, "
                "and whether an update is available."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_entity_states",
            description=(
                "Get current states of HA entities. Optionally filter by domain "
                "(e.g. light, switch, sensor, binary_sensor, climate, lock, zwave_js). "
                "Returns entity_id, state, key attributes, and last_changed."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "description": "Optional domain filter (e.g. 'sensor', 'light')",
                    },
                    "filter": {
                        "type": "string",
                        "description": "Optional substring filter on entity_id",
                    },
                },
                "required": [],
            },
        ),
        Tool(
            name="get_zwave_network",
            description=(
                "Get Z-Wave network status: add-on state, node count, and per-node "
                "status, readiness, interview state, and last seen. "
                "Useful for diagnosing dead or unresponsive Z-Wave devices."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_battery_levels",
            description=(
                "Get battery levels of all battery-powered devices. "
                "Flags any devices below the configured threshold."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_logbook",
            description=(
                "Get HA logbook entries for the past N hours. "
                "Optionally filter by entity_id to trace a specific device."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "entity_id": {
                        "type": "string",
                        "description": "Optional entity_id to filter by",
                    },
                    "hours": {
                        "type": "integer",
                        "description": "How many hours back to fetch (default: 24)",
                        "default": 24,
                    },
                },
                "required": [],
            },
        ),
        Tool(
            name="get_config_file",
            description=(
                "Read a file from the HA config directory. "
                "Examples: configuration.yaml, automations.yaml, scripts.yaml, "
                "custom_components/some_integration/config.yaml"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "Path relative to /config/ (e.g. 'automations.yaml')",
                    }
                },
                "required": ["filename"],
            },
        ),
        Tool(
            name="list_notify_services",
            description=(
                "List all available HA notification services. "
                "Use this to find the correct mobile_app service name for your phone."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="restart_addon",
            description=(
                "Restart a HA add-on. "
                "SAFETY: defaults to dry_run mode — set confirmed=true to actually restart. "
                "Always show the dry-run result to the user before confirming."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "slug": {"type": "string", "description": "Add-on slug to restart"},
                    "confirmed": {
                        "type": "boolean",
                        "description": "Set to true to actually restart (default: false = dry run)",
                        "default": False,
                    },
                },
                "required": ["slug"],
            },
        ),
        Tool(
            name="call_ha_service",
            description=(
                "Call any Home Assistant service (e.g. zwave_js.refresh_node_info, "
                "homeassistant.reload_config_entry, light.turn_on). "
                "SAFETY: defaults to dry_run — set confirmed=true to actually execute. "
                "Always show the dry-run result to the user before confirming."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "domain": {"type": "string", "description": "Service domain"},
                    "service": {"type": "string", "description": "Service name"},
                    "service_data": {
                        "type": "object",
                        "description": "Optional service call data",
                    },
                    "confirmed": {
                        "type": "boolean",
                        "description": "Set to true to actually execute (default: false = dry run)",
                        "default": False,
                    },
                },
                "required": ["domain", "service"],
            },
        ),
    ]


# ── Tool dispatch ─────────────────────────────────────────────────────────────

@mcp.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = await _dispatch(name, arguments or {})
        return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]
    except Exception as exc:
        logger.exception(f"Tool error: {name}")
        return [TextContent(type="text", text=json.dumps({"error": str(exc)}, indent=2))]


async def _dispatch(name: str, args: dict) -> Any:  # noqa: C901

    # ── get_system_health ─────────────────────────────────────────────────────
    if name == "get_system_health":
        info = await supervisor_get("info")
        host = await supervisor_get("host/info")
        addons = (await supervisor_get("addons")).get("data", {}).get("addons", [])
        d = info.get("data", {})
        h = host.get("data", {})
        return {
            "ha_version": d.get("homeassistant"),
            "supervisor_version": d.get("supervisor"),
            "channel": d.get("channel"),
            "host": {
                "hostname": h.get("hostname"),
                "os": h.get("operating_system"),
                "kernel": h.get("kernel"),
                "arch": h.get("chassis"),
            },
            "addons": {
                "total": len(addons),
                "running": sum(1 for a in addons if a.get("state") == "started"),
                "stopped": [
                    {"name": a["name"], "slug": a["slug"]}
                    for a in addons
                    if a.get("state") != "started" and a.get("boot") == "auto"
                ],
                "updates_available": [
                    {"name": a["name"], "slug": a["slug"], "version": a.get("version"), "latest": a.get("version_latest")}
                    for a in addons
                    if a.get("update_available")
                ],
            },
        }

    # ── get_ha_logs ───────────────────────────────────────────────────────────
    elif name == "get_ha_logs":
        lines = int(args.get("lines", 150))
        log = await get_ha_error_log()
        tail = "\n".join(log.splitlines()[-lines:])
        return {"source": "ha_error_log", "lines_returned": len(tail.splitlines()), "log": tail}

    # ── get_addon_logs ────────────────────────────────────────────────────────
    elif name == "get_addon_logs":
        slug = args["slug"]
        chars = int(args.get("chars", 8000))
        log = await get_addon_logs(slug)
        return {"slug": slug, "chars_returned": min(chars, len(log)), "log": log[-chars:]}

    # ── list_addons ───────────────────────────────────────────────────────────
    elif name == "list_addons":
        data = await supervisor_get("addons")
        addons = data.get("data", {}).get("addons", [])
        return [
            {
                "name": a.get("name"),
                "slug": a.get("slug"),
                "state": a.get("state"),
                "version": a.get("version"),
                "update_available": a.get("update_available", False),
                "boot": a.get("boot"),
            }
            for a in sorted(addons, key=lambda x: x.get("name", ""))
        ]

    # ── get_entity_states ─────────────────────────────────────────────────────
    elif name == "get_entity_states":
        states = await ha_get("states")
        domain = args.get("domain", "").strip()
        filt = args.get("filter", "").strip().lower()
        if domain:
            states = [s for s in states if s["entity_id"].startswith(f"{domain}.")]
        if filt:
            states = [s for s in states if filt in s["entity_id"].lower()]
        return [
            {
                "entity_id": s["entity_id"],
                "state": s["state"],
                "friendly_name": s.get("attributes", {}).get("friendly_name"),
                "attributes": s.get("attributes", {}),
                "last_changed": s.get("last_changed"),
                "last_updated": s.get("last_updated"),
            }
            for s in states
        ]

    # ── get_zwave_network ─────────────────────────────────────────────────────
    elif name == "get_zwave_network":
        # Add-on status
        addon_state = "unknown"
        try:
            info = await supervisor_get(f"addons/{ZWAVE_SLUG}/info")
            addon_state = info.get("data", {}).get("state", "unknown")
        except Exception as e:
            addon_state = f"error querying {ZWAVE_SLUG}: {e}"

        # Z-Wave entities from HA states
        states = await ha_get("states")
        zwave = [s for s in states if "zwave_js" in s["entity_id"] or s.get("attributes", {}).get("node_id") is not None]

        # Summarise node health
        unavailable = [s for s in zwave if s["state"] == "unavailable"]
        nodes = {}
        for s in zwave:
            attrs = s.get("attributes", {})
            nid = attrs.get("node_id")
            if nid is not None and nid not in nodes:
                nodes[nid] = {
                    "node_id": nid,
                    "node_status": attrs.get("node_status"),
                    "ready": attrs.get("ready"),
                    "zwave_plus_node_type": attrs.get("zwave_plus_node_type"),
                    "primary_value": s["entity_id"],
                    "state": s["state"],
                    "last_changed": s.get("last_changed"),
                }

        return {
            "addon_slug": ZWAVE_SLUG,
            "addon_state": addon_state,
            "total_zwave_entities": len(zwave),
            "unavailable_entities": len(unavailable),
            "unique_nodes": len(nodes),
            "nodes": list(nodes.values()),
            "unavailable_entities_list": [s["entity_id"] for s in unavailable],
        }

    # ── get_battery_levels ────────────────────────────────────────────────────
    elif name == "get_battery_levels":
        threshold = int(os.environ.get("BATTERY_THRESHOLD", "20"))
        states = await ha_get("states")
        batteries = [
            s for s in states
            if s.get("attributes", {}).get("device_class") == "battery"
        ]
        result = []
        for s in batteries:
            try:
                level = float(s["state"])
            except (ValueError, TypeError):
                level = None
            result.append({
                "entity_id": s["entity_id"],
                "friendly_name": s.get("attributes", {}).get("friendly_name", s["entity_id"]),
                "level_pct": level,
                "low": level is not None and level < threshold,
                "last_updated": s.get("last_updated"),
            })
        result.sort(key=lambda x: (x["level_pct"] is None, x["level_pct"] or 999))
        return {
            "threshold_pct": threshold,
            "total_battery_devices": len(result),
            "low_battery_count": sum(1 for r in result if r["low"]),
            "devices": result,
        }

    # ── get_logbook ───────────────────────────────────────────────────────────
    elif name == "get_logbook":
        hours = int(args.get("hours", 24))
        entity_id = args.get("entity_id", "")
        start = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        path = f"logbook/{start}"
        if entity_id:
            path += f"?entity={entity_id}"
        entries = await ha_get(path)
        # Limit to last 200 entries to avoid huge payloads
        return {"hours": hours, "entry_count": len(entries), "entries": entries[-200:]}

    # ── get_config_file ───────────────────────────────────────────────────────
    elif name == "get_config_file":
        filename = args["filename"]
        # Sanitise: prevent path traversal
        safe_parts = [p for p in filename.replace("\\", "/").split("/") if p and p != ".."]
        safe_path = "/config/" + "/".join(safe_parts)
        try:
            with open(safe_path) as f:
                content = f.read()
            return {"filename": safe_path, "size_bytes": len(content), "content": content}
        except FileNotFoundError:
            return {"error": f"File not found: {safe_path}"}
        except PermissionError:
            return {"error": f"Permission denied: {safe_path}"}

    # ── list_notify_services ──────────────────────────────────────────────────
    elif name == "list_notify_services":
        services = await ha_get("services")
        notify = next((s for s in services if s.get("domain") == "notify"), None)
        if not notify:
            return {"notify_services": []}
        return {
            "notify_services": [
                f"notify.{svc}"
                for svc in sorted(notify.get("services", {}).keys())
            ]
        }

    # ── restart_addon ─────────────────────────────────────────────────────────
    elif name == "restart_addon":
        slug = args["slug"]
        confirmed = args.get("confirmed", False)
        if not confirmed:
            return {
                "dry_run": True,
                "action": f"RESTART add-on: {slug}",
                "impact": "The add-on will be stopped and started. Any active sessions will be interrupted.",
                "next_step": "Call restart_addon again with confirmed=true to proceed.",
            }
        await supervisor_post(f"addons/{slug}/restart")
        return {"success": True, "action": f"Restart initiated for add-on: {slug}"}

    # ── call_ha_service ───────────────────────────────────────────────────────
    elif name == "call_ha_service":
        domain = args["domain"]
        service = args["service"]
        service_data = args.get("service_data") or {}
        confirmed = args.get("confirmed", False)
        if not confirmed:
            return {
                "dry_run": True,
                "action": f"CALL service: {domain}.{service}",
                "service_data": service_data,
                "next_step": "Call call_ha_service again with confirmed=true to proceed.",
            }
        result = await ha_post(f"services/{domain}/{service}", service_data)
        return {"success": True, "action": f"{domain}.{service}", "result": result}

    else:
        return {"error": f"Unknown tool: {name}"}


# ── SSE / Starlette app ───────────────────────────────────────────────────────

sse_transport = SseServerTransport("/messages/")


async def handle_sse(request: Request):
    auth = request.headers.get("authorization", "")
    if not API_KEY or auth != f"Bearer {API_KEY}":
        logger.warning(f"Unauthorized SSE connection attempt from {request.client}")
        return Response("Unauthorized", status_code=401)
    logger.info(f"Claude.ai connected via SSE from {request.client}")
    async with sse_transport.connect_sse(
        request.scope, request.receive, request._send
    ) as streams:
        await mcp.run(streams[0], streams[1], mcp.create_initialization_options())


async def health(request: Request):
    return JSONResponse({"status": "ok", "service": "claude-ha-bridge", "tools": 12})


def create_starlette_app() -> Starlette:
    return Starlette(
        routes=[
            Route("/health", endpoint=health),
            Route("/sse", endpoint=handle_sse),
            Mount("/messages/", app=sse_transport.handle_post_message),
        ]
    )


async def run_server():
    import uvicorn
    app = create_starlette_app()
    config = uvicorn.Config(app, host="0.0.0.0", port=8080, log_level="info")
    server = uvicorn.Server(config)
    logger.info("MCP server starting on 0.0.0.0:8080")
    await server.serve()
