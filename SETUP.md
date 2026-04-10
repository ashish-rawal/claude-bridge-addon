# Claude Bridge — Setup Guide

## What this installs

A Home Assistant add-on that runs two things simultaneously:

| Component | What it does |
|---|---|
| **MCP Server** (port 8080) | Connects Claude.ai to your HA so Claude can read logs, inspect states, diagnose Z-Wave, and apply fixes with your confirmation |
| **Watchdog** (background) | Checks every 15 min for dead add-ons, unavailable Z-Wave nodes, low batteries, HA errors, and available updates — sends mobile push notifications |

---

```
claude-bridge-addon/          ← repo root
├── repository.yaml
├── README.md
└── claude-bridge/
    ├── config.yaml
    ├── build.yaml
    ├── Dockerfile
    ├── run.sh
    ├── requirements.txt
    └── src/
        ├── main.py
        ├── ha_client.py
        ├── mcp_server.py
        └── watchdog.py
```

---

## Step 1 — Add the repository to Home Assistant

1. In HA: **Settings → Add-ons → Add-on Store**
2. Click the **⋮** menu (top right) → **Repositories**
3. Add: `https://github.com/ashish-rawal/claude-bridge-addon`
4. Click **Add**, then close the dialog
5. Refresh the page — you should see **"Claude Bridge"** in the store

---

## Step 3 — Install and configure the add-on

1. Click **Claude Bridge** → **Install** (build takes ~2 min on RPi 4B)
2. Go to the **Configuration** tab and set:

```yaml
api_key: "generate-a-strong-random-secret-here"   # e.g. use: openssl rand -hex 32
notify_service: "notify.mobile_app_YOUR_PHONE"     # see Step 3a below
watchdog_interval_minutes: 15
battery_threshold_pct: 20
zwave_addon_slug: "core_zwave_js"                  # or your actual Z-Wave add-on slug
```

### Step 3a — Find your mobile app notify service name

In HA: **Developer Tools → Services → Search "notify"**
Look for `notify.mobile_app_xxxxxx` — that's your phone's service name.
Use that exact string in the config above.

3. Click **Save**
4. Go to **Info** tab → click **Start**
5. Check **Log** tab — you should see:

```
[Claude Bridge] Starting MCP server and watchdog...
MCP server starting on 0.0.0.0:8080
Watchdog starting — interval: 15 min...
```

---

## Step 4 — Verify network access via Twingate

Since your Twingate connector already exposes your local network, the add-on
is reachable at:

```
http://<HA-IP-address>:8080/sse
```

Verify by opening this in a browser while on Twingate:
```
http://<HA-IP-address>:8080/health
```
You should see: `{"status": "ok", "service": "claude-ha-bridge"}`

---

## Step 5 — Add as remote MCP connector in Claude.ai

1. Go to [claude.ai](https://claude.ai) → **Settings** → **Integrations** (or MCP / Connectors)
2. Add a new **Remote MCP Server**:
   - **Name:** `Home Assistant`
   - **URL:** `http://<HA-IP-address>:8080/sse`
   - **Auth type:** Bearer Token
   - **Token:** *(the `api_key` you set in Step 3)*
3. Save — Claude.ai will connect and discover the tools

---

## Step 6 — Test it

In a new Claude.ai conversation, try:

> "Use the Home Assistant tools to check system health"
> "Get the Z-Wave network status"
> "Check all battery levels"
> "Fetch the last 100 lines of Z-Wave JS logs"

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Add-on won't build | Check HA Log for pip errors; ensure internet access |
| Port 8080 unreachable | Check HA → Add-on → Network tab; ensure 8080 is mapped |
| Claude.ai can't connect | Verify the Twingate route and the Bearer token |
| Notifications not arriving | Check `notify_service` name matches exactly; test via Developer Tools → Services |
| Z-Wave slug wrong | Run `list_addons` tool to find the correct slug |

---

## Security notes

- The `api_key` is the only authentication between Claude.ai and your HA. Make it long and random.
- All write operations (restart, service calls) require `confirmed=true` — Claude will always show you what it plans to do before executing.
- Traffic is protected by Twingate's network-level authentication.
- The add-on has read-only access to `/config` (no write access to config files).
