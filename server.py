# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "mcp[cli]>=1.9",
#     "httpx>=0.27",
# ]
# ///
"""UniFi Network MCP server — full coverage.

Two underlying APIs:
  Integration v1  https://{host}:{port}/proxy/network/integration/v1/
  Legacy          https://{host}:{port}/proxy/network/api/s/{site}/

Both authenticated with X-API-KEY (Settings → Control Plane → Integrations).

Env vars:
  UNIFI_HOST     Controller IP or hostname  (default: 127.0.0.1)
  UNIFI_PORT     HTTPS port                 (default: 11443)
  UNIFI_API_KEY  API key
"""

from __future__ import annotations

import os
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_host = os.getenv("UNIFI_HOST", "127.0.0.1").split(":")[0]
_port = os.getenv("UNIFI_PORT", "11443")
_api_key = os.getenv("UNIFI_API_KEY", "")

_INT_BASE = f"https://{_host}:{_port}/proxy/network/integration/v1"
_LEG_BASE = f"https://{_host}:{_port}/proxy/network/api/s"

server = FastMCP(name="unifi-network")

# Cache: display-name/uuid/internalRef → uuid (integration) or internalRef (legacy)
_uuid_cache: dict[str, str] = {}
_ref_cache: dict[str, str] = {}


def _client(base: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base,
        headers={"X-API-KEY": _api_key, "Accept": "application/json"},
        verify=False,
        timeout=15.0,
    )


async def _resolve_uuid(site_id: str, c: httpx.AsyncClient) -> str:
    """Resolve site_id → UUID for Integration API."""
    if site_id in _uuid_cache:
        return _uuid_cache[site_id]
    r = await c.get("/sites")
    r.raise_for_status()
    for s in r.json().get("data", []):
        if site_id in (s.get("id"), s.get("internalReference"), s.get("name")):
            _uuid_cache[site_id] = s["id"]
            return s["id"]
    return site_id


async def _resolve_ref(site_id: str, c: httpx.AsyncClient) -> str:
    """Resolve site_id → internalReference for Legacy API (e.g. 'default')."""
    if site_id in _ref_cache:
        return _ref_cache[site_id]
    r = await c.get("/sites")
    r.raise_for_status()
    for s in r.json().get("data", []):
        if site_id in (s.get("id"), s.get("internalReference"), s.get("name")):
            _ref_cache[site_id] = s["internalReference"]
            return s["internalReference"]
    return site_id


# ===========================================================================
# INTEGRATION API v1 — Sites / Devices / Clients / Networks / RADIUS
# ===========================================================================


# ── Sites ──────────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_sites",
    description="List all UniFi sites on this controller. Returns site UUIDs, names, and internal references.",
)
async def list_sites() -> dict:
    async with _client(_INT_BASE) as c:
        r = await c.get("/sites")
        r.raise_for_status()
        return r.json()


# ── Devices ────────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_devices",
    description=(
        "List adopted devices (APs, switches, gateways) for a site via Integration API. "
        "Returns name, MAC, model, state (ONLINE/OFFLINE), IP, firmware version. "
        "Filters: only_online=True, model string (e.g. 'U7Pro'). "
        "site_id accepts 'default', UUID, or display name."
    ),
)
async def list_devices(
    site_id: str = "default",
    only_online: bool = False,
    model: str | None = None,
) -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        params: dict = {}
        if only_online:
            params["onlyOnline"] = "true"
        if model:
            params["model"] = model
        r = await c.get(f"/sites/{uuid}/devices", params=params)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_device",
    description="Get full details for a single device by its ID (Integration API).",
)
async def get_device(device_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/devices/{device_id}")
        r.raise_for_status()
        return r.json()


# ── Clients ────────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_clients",
    description=(
        "List connected clients for a site (Integration API). "
        "Returns name, MAC, IP, type, connected-at, uplink device. "
        "Filters: type='WIRELESS'|'WIRED', uplink_device_id. "
        "Pagination: offset, limit (default 25)."
    ),
)
async def list_clients(
    site_id: str = "default",
    type: Literal["WIRELESS", "WIRED"] | None = None,
    uplink_device_id: str | None = None,
    offset: int = 0,
    limit: int = 25,
) -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        params: dict = {"offset": offset, "limit": limit}
        if type:
            params["type"] = type
        if uplink_device_id:
            params["uplinkDeviceId"] = uplink_device_id
        r = await c.get(f"/sites/{uuid}/clients", params=params)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_client",
    description="Get details for a single client by client ID (Integration API).",
)
async def get_client(client_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/clients/{client_id}")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_client_action",
    description=(
        "Perform a guest-access action on a client. "
        "action: 'AUTHORIZE_GUEST_ACCESS' or 'UNAUTHORIZE_GUEST_ACCESS'."
    ),
)
async def client_action(
    client_id: str,
    action: Literal["AUTHORIZE_GUEST_ACCESS", "UNAUTHORIZE_GUEST_ACCESS"],
    site_id: str = "default",
) -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.post(
            f"/sites/{uuid}/clients/{client_id}/actions",
            json={"action": action},
        )
        r.raise_for_status()
        return r.json() if r.content else {"status": "ok"}


# ── Networks ───────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_networks",
    description="List all networks (VLANs) for a site. Returns id, name, VLAN ID, management type, enabled state.",
)
async def list_networks(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/networks")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_network",
    description=(
        "Get full details for a single network. "
        "Returns VLAN ID, isolation, internet access, mDNS, IPv4 config (subnet, DHCP range, lease time)."
    ),
)
async def get_network(network_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/networks/{network_id}")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_create_network",
    description=(
        "Create a new network (VLAN). management must be 'GATEWAY' or 'VLAN_ONLY'. "
        "Example ipv4_configuration: {'hostIpAddress':'10.10.20.1','prefixLength':24,"
        "'dhcpConfiguration':{'mode':'SERVER','ipAddressRange':{'start':'10.10.20.100','stop':'10.10.20.200'},'leaseTimeSeconds':86400}}."
    ),
)
async def create_network(
    name: str,
    management: Literal["GATEWAY", "VLAN_ONLY"],
    site_id: str = "default",
    vlan_id: int | None = None,
    enabled: bool = True,
    isolation_enabled: bool = False,
    internet_access_enabled: bool = True,
    mdns_forwarding_enabled: bool = True,
    cellular_backup_enabled: bool = False,
    ipv4_configuration: dict | None = None,
) -> dict:
    body: dict = {
        "management": management,
        "name": name,
        "enabled": enabled,
        "isolationEnabled": isolation_enabled,
        "internetAccessEnabled": internet_access_enabled,
        "mdnsForwardingEnabled": mdns_forwarding_enabled,
        "cellularBackupEnabled": cellular_backup_enabled,
    }
    if vlan_id is not None:
        body["vlanId"] = vlan_id
    if ipv4_configuration:
        body["ipv4Configuration"] = ipv4_configuration
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.post(f"/sites/{uuid}/networks", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_network",
    description=(
        "Update an existing network. Fetches current state, merges your changes, and PUTs back. "
        "management is required ('GATEWAY' or 'VLAN_ONLY'). "
        "System-defined networks can be updated but not deleted."
    ),
)
async def update_network(
    network_id: str,
    management: Literal["GATEWAY", "VLAN_ONLY"],
    site_id: str = "default",
    name: str | None = None,
    vlan_id: int | None = None,
    enabled: bool | None = None,
    isolation_enabled: bool | None = None,
    internet_access_enabled: bool | None = None,
    mdns_forwarding_enabled: bool | None = None,
    cellular_backup_enabled: bool | None = None,
    ipv4_configuration: dict | None = None,
) -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/networks/{network_id}")
        r.raise_for_status()
        body = r.json()
        body["management"] = management
        if name is not None:
            body["name"] = name
        if vlan_id is not None:
            body["vlanId"] = vlan_id
        if enabled is not None:
            body["enabled"] = enabled
        if isolation_enabled is not None:
            body["isolationEnabled"] = isolation_enabled
        if internet_access_enabled is not None:
            body["internetAccessEnabled"] = internet_access_enabled
        if mdns_forwarding_enabled is not None:
            body["mdnsForwardingEnabled"] = mdns_forwarding_enabled
        if cellular_backup_enabled is not None:
            body["cellularBackupEnabled"] = cellular_backup_enabled
        if ipv4_configuration is not None:
            body["ipv4Configuration"] = ipv4_configuration
        for key in ("metadata", "default", "id"):
            body.pop(key, None)
        r2 = await c.put(f"/sites/{uuid}/networks/{network_id}", json=body)
        r2.raise_for_status()
        return r2.json()


@server.tool(
    name="unifi_delete_network",
    description="Delete a network by ID. System-defined networks cannot be deleted.",
)
async def delete_network(network_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.delete(f"/sites/{uuid}/networks/{network_id}")
        r.raise_for_status()
        return {"status": "deleted", "network_id": network_id}


# ── RADIUS ─────────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_radius_profiles",
    description="List RADIUS profiles for a site (read-only via Integration API).",
)
async def list_radius_profiles(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as c:
        uuid = await _resolve_uuid(site_id, c)
        r = await c.get(f"/sites/{uuid}/radius/profiles")
        r.raise_for_status()
        return r.json()


# ===========================================================================
# LEGACY API — full read + config + commands
# Legacy base: /proxy/network/api/s/{internalRef}/
# ===========================================================================


def _leg(site_ref: str) -> httpx.AsyncClient:
    return _client(f"{_LEG_BASE}/{site_ref}")


# ── System info / Health ───────────────────────────────────────────────────

@server.tool(
    name="unifi_get_sysinfo",
    description=(
        "Get system information for the site: controller version, build, timezone, "
        "data retention settings, update status."
    ),
)
async def get_sysinfo(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/sysinfo")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_health",
    description=(
        "Get health status for all subsystems: wlan, wan, www, lan, vpn. "
        "Returns client counts, AP counts, and per-subsystem status (ok/warning/error)."
    ),
)
async def get_health(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/health")
        r.raise_for_status()
        return r.json()


# ── Device stats (rich) ────────────────────────────────────────────────────

@server.tool(
    name="unifi_get_device_stats",
    description=(
        "Get detailed device statistics from the legacy API. "
        "Richer than unifi_list_devices — includes uptime, load, memory, radio channel/power, "
        "tx/rx bytes, client counts per radio band. "
        "mac: optional filter to a specific device MAC address."
    ),
)
async def get_device_stats(
    site_id: str = "default",
    mac: str | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        params = {}
        if mac:
            params["mac"] = mac.lower()
        r = await c.get("/stat/device", params=params)
        r.raise_for_status()
        return r.json()


# ── Client stats (rich) ────────────────────────────────────────────────────

@server.tool(
    name="unifi_get_client_stats",
    description=(
        "Get detailed stats for currently connected clients (legacy API). "
        "Richer than unifi_list_clients — includes signal strength, tx/rx rate, "
        "channel, SSID, noise, satisfaction score, data usage."
    ),
)
async def get_client_stats(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/sta")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_all_users",
    description=(
        "Get all known clients (connected + historical) for a site. "
        "Includes first-seen/last-seen timestamps, total data usage, hostname, OUI. "
        "within: limit to clients seen in the last N hours (optional)."
    ),
)
async def get_all_users(
    site_id: str = "default",
    within: int | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        params = {}
        if within is not None:
            params["within"] = within
        r = await c.get("/stat/alluser", params=params)
        r.raise_for_status()
        return r.json()


# ── Rogue APs ──────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_get_rogue_aps",
    description=(
        "List rogue / neighboring access points detected by your APs. "
        "Returns SSID, BSSID, channel, signal strength, security type, and detecting AP."
    ),
)
async def get_rogue_aps(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/rogueap")
        r.raise_for_status()
        return r.json()


# ── DPI ────────────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_get_dpi_stats",
    description=(
        "Get Deep Packet Inspection statistics per client. "
        "Returns tx/rx bytes and packet counts broken down by application category."
    ),
)
async def get_dpi_stats(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/dpi")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_site_dpi_stats",
    description="Get site-level DPI statistics aggregated across all clients.",
)
async def get_site_dpi_stats(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/sitedpi")
        r.raise_for_status()
        return r.json()


# ── Traffic reports ────────────────────────────────────────────────────────

@server.tool(
    name="unifi_get_traffic_report",
    description=(
        "Get historical traffic statistics. "
        "report_type: 'daily.site' | 'hourly.site' | 'daily.ap' | 'hourly.ap' | 'daily.user' | 'hourly.user'. "
        "Returns bytes sent/received and number of clients per interval."
    ),
)
async def get_traffic_report(
    report_type: Literal[
        "daily.site", "hourly.site",
        "daily.ap", "hourly.ap",
        "daily.user", "hourly.user",
    ] = "hourly.site",
    site_id: str = "default",
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/stat/report/{report_type}")
        r.raise_for_status()
        return r.json()


# ── WLAN config ────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_wlans",
    description=(
        "List all WLANs (SSIDs) configured on the site. "
        "Returns name, security, enabled state, VLAN, band, guest mode, user-group."
    ),
)
async def list_wlans(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/wlanconf")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_get_wlan",
    description="Get details for a single WLAN by its _id.",
)
async def get_wlan(wlan_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/wlanconf/{wlan_id}")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_create_wlan",
    description=(
        "Create a new WLAN (SSID). "
        "security: 'open' | 'wpapsk' | 'wpa2' | 'wpa3'. "
        "passphrase required unless security='open'. "
        "wlan_band: '2g' | '5g' | 'both'. "
        "vlan_id: tag clients into a specific VLAN. "
        "is_guest: True marks this as a guest network."
    ),
)
async def create_wlan(
    name: str,
    security: Literal["open", "wpapsk", "wpa2", "wpa3"] = "wpapsk",
    passphrase: str | None = None,
    site_id: str = "default",
    enabled: bool = True,
    is_guest: bool = False,
    hide_ssid: bool = False,
    wlan_band: Literal["2g", "5g", "both"] = "both",
    vlan_id: int | None = None,
    usergroup_id: str | None = None,
    networkconf_id: str | None = None,
) -> dict:
    body: dict[str, Any] = {
        "name": name,
        "security": security,
        "enabled": enabled,
        "is_guest": is_guest,
        "hide_ssid": hide_ssid,
        "wlan_band": wlan_band,
    }
    if passphrase:
        body["x_passphrase"] = passphrase
    if vlan_id is not None:
        body["vlan_enabled"] = True
        body["vlan"] = vlan_id
    if usergroup_id:
        body["usergroup_id"] = usergroup_id
    if networkconf_id:
        body["networkconf_id"] = networkconf_id
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/rest/wlanconf", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_wlan",
    description=(
        "Update a WLAN by its _id. Fetches current config and merges your fields. "
        "Common uses: change password, enable/disable SSID, change band, toggle guest mode."
    ),
)
async def update_wlan(
    wlan_id: str,
    site_id: str = "default",
    name: str | None = None,
    enabled: bool | None = None,
    passphrase: str | None = None,
    hide_ssid: bool | None = None,
    is_guest: bool | None = None,
    wlan_band: Literal["2g", "5g", "both"] | None = None,
    vlan_id: int | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/wlanconf/{wlan_id}")
        r.raise_for_status()
        body = r.json()["data"][0] if "data" in r.json() else r.json()
        if name is not None:
            body["name"] = name
        if enabled is not None:
            body["enabled"] = enabled
        if passphrase is not None:
            body["x_passphrase"] = passphrase
        if hide_ssid is not None:
            body["hide_ssid"] = hide_ssid
        if is_guest is not None:
            body["is_guest"] = is_guest
        if wlan_band is not None:
            body["wlan_band"] = wlan_band
        if vlan_id is not None:
            body["vlan_enabled"] = True
            body["vlan"] = vlan_id
        r2 = await c.put(f"/rest/wlanconf/{wlan_id}", json=body)
        r2.raise_for_status()
        return r2.json()


@server.tool(
    name="unifi_delete_wlan",
    description="Delete a WLAN by its _id. This removes the SSID from all APs.",
)
async def delete_wlan(wlan_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.delete(f"/rest/wlanconf/{wlan_id}")
        r.raise_for_status()
        return {"status": "deleted", "wlan_id": wlan_id}


# ── Firewall rules ─────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_firewall_rules",
    description="List all firewall rules on the site.",
)
async def list_firewall_rules(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/firewallrule")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_create_firewall_rule",
    description=(
        "Create a firewall rule. "
        "ruleset: 'WAN_IN'|'WAN_OUT'|'WAN_LOCAL'|'LAN_IN'|'LAN_OUT'|'LAN_LOCAL'|'GUEST_IN'|'GUEST_OUT'|'GUEST_LOCAL'. "
        "action: 'accept'|'drop'|'reject'. "
        "protocol: 'all'|'tcp'|'udp'|'tcp_udp'|'icmp'. "
        "src/dst: optional IP or network address. "
        "src_port/dst_port: optional port or range (e.g. '80' or '8080:8090')."
    ),
)
async def create_firewall_rule(
    name: str,
    ruleset: Literal[
        "WAN_IN", "WAN_OUT", "WAN_LOCAL",
        "LAN_IN", "LAN_OUT", "LAN_LOCAL",
        "GUEST_IN", "GUEST_OUT", "GUEST_LOCAL",
    ],
    action: Literal["accept", "drop", "reject"] = "drop",
    protocol: Literal["all", "tcp", "udp", "tcp_udp", "icmp"] = "all",
    site_id: str = "default",
    enabled: bool = True,
    src_address: str | None = None,
    src_port: str | None = None,
    dst_address: str | None = None,
    dst_port: str | None = None,
    src_firewallgroup_ids: list[str] | None = None,
    dst_firewallgroup_ids: list[str] | None = None,
    logging: bool = False,
) -> dict:
    body: dict[str, Any] = {
        "name": name,
        "ruleset": ruleset,
        "action": action,
        "protocol": protocol,
        "enabled": enabled,
        "logging": logging,
        "src_firewallgroup_ids": src_firewallgroup_ids or [],
        "dst_firewallgroup_ids": dst_firewallgroup_ids or [],
    }
    if src_address:
        body["src_address"] = src_address
    if src_port:
        body["src_port"] = src_port
    if dst_address:
        body["dst_address"] = dst_address
    if dst_port:
        body["dst_port"] = dst_port
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/rest/firewallrule", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_firewall_rule",
    description="Update a firewall rule by its _id. Fetches current state and merges your changes.",
)
async def update_firewall_rule(
    rule_id: str,
    site_id: str = "default",
    enabled: bool | None = None,
    action: Literal["accept", "drop", "reject"] | None = None,
    name: str | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/firewallrule/{rule_id}")
        r.raise_for_status()
        body = r.json()["data"][0] if "data" in r.json() else r.json()
        if enabled is not None:
            body["enabled"] = enabled
        if action is not None:
            body["action"] = action
        if name is not None:
            body["name"] = name
        r2 = await c.put(f"/rest/firewallrule/{rule_id}", json=body)
        r2.raise_for_status()
        return r2.json()


@server.tool(
    name="unifi_delete_firewall_rule",
    description="Delete a firewall rule by its _id.",
)
async def delete_firewall_rule(rule_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.delete(f"/rest/firewallrule/{rule_id}")
        r.raise_for_status()
        return {"status": "deleted", "rule_id": rule_id}


# ── Firewall groups ────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_firewall_groups",
    description="List firewall groups (address/port sets used in firewall rules).",
)
async def list_firewall_groups(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/firewallgroup")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_create_firewall_group",
    description=(
        "Create a firewall group. "
        "group_type: 'address-group' | 'port-group' | 'ipv6-address-group'. "
        "group_members: list of IPs/CIDRs (address-group) or ports/ranges (port-group)."
    ),
)
async def create_firewall_group(
    name: str,
    group_type: Literal["address-group", "port-group", "ipv6-address-group"],
    group_members: list[str],
    site_id: str = "default",
) -> dict:
    body = {"name": name, "group_type": group_type, "group_members": group_members}
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/rest/firewallgroup", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_firewall_group",
    description="Update a firewall group by its _id (add/remove members).",
)
async def update_firewall_group(
    group_id: str,
    group_members: list[str],
    site_id: str = "default",
    name: str | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/firewallgroup/{group_id}")
        r.raise_for_status()
        body = r.json()["data"][0] if "data" in r.json() else r.json()
        body["group_members"] = group_members
        if name:
            body["name"] = name
        r2 = await c.put(f"/rest/firewallgroup/{group_id}", json=body)
        r2.raise_for_status()
        return r2.json()


@server.tool(
    name="unifi_delete_firewall_group",
    description="Delete a firewall group by its _id.",
)
async def delete_firewall_group(group_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.delete(f"/rest/firewallgroup/{group_id}")
        r.raise_for_status()
        return {"status": "deleted", "group_id": group_id}


# ── Port forwards ──────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_port_forwards",
    description="List all port forwarding rules on the site.",
)
async def list_port_forwards(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/portforward")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_create_port_forward",
    description=(
        "Create a port forwarding rule. "
        "protocol: 'tcp'|'udp'|'tcp_udp'. "
        "src_port / fwd_port: port numbers or ranges (e.g. '80', '8080:8090'). "
        "fwd: destination LAN IP address."
    ),
)
async def create_port_forward(
    name: str,
    fwd: str,
    fwd_port: str,
    src_port: str,
    protocol: Literal["tcp", "udp", "tcp_udp"] = "tcp",
    site_id: str = "default",
    enabled: bool = True,
    dst_port: str | None = None,
) -> dict:
    body: dict[str, Any] = {
        "name": name,
        "fwd": fwd,
        "fwd_port": fwd_port,
        "src_port": src_port,
        "proto": protocol,
        "enabled": enabled,
    }
    if dst_port:
        body["dst_port"] = dst_port
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/rest/portforward", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_port_forward",
    description="Update a port forwarding rule by its _id.",
)
async def update_port_forward(
    forward_id: str,
    site_id: str = "default",
    enabled: bool | None = None,
    fwd: str | None = None,
    fwd_port: str | None = None,
    src_port: str | None = None,
    name: str | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/portforward/{forward_id}")
        r.raise_for_status()
        body = r.json()["data"][0] if "data" in r.json() else r.json()
        if enabled is not None:
            body["enabled"] = enabled
        if fwd:
            body["fwd"] = fwd
        if fwd_port:
            body["fwd_port"] = fwd_port
        if src_port:
            body["src_port"] = src_port
        if name:
            body["name"] = name
        r2 = await c.put(f"/rest/portforward/{forward_id}", json=body)
        r2.raise_for_status()
        return r2.json()


@server.tool(
    name="unifi_delete_port_forward",
    description="Delete a port forwarding rule by its _id.",
)
async def delete_port_forward(forward_id: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.delete(f"/rest/portforward/{forward_id}")
        r.raise_for_status()
        return {"status": "deleted", "forward_id": forward_id}


# ── Port profiles ──────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_port_profiles",
    description="List switch port profiles (port configs) for the site.",
)
async def list_port_profiles(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/portconf")
        r.raise_for_status()
        return r.json()


# ── Known clients (user records) ───────────────────────────────────────────

@server.tool(
    name="unifi_list_known_clients",
    description=(
        "List all known client records (persistent user database). "
        "Returns hostname, MAC, IP, notes, is_blocked, is_guest, first_seen, last_seen, data usage. "
        "This is different from unifi_get_client_stats which shows only currently connected clients."
    ),
)
async def list_known_clients(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/user")
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_update_known_client",
    description=(
        "Update a known client record by its _id. "
        "Common uses: set a friendly name (note), block/unblock, assign fixed IP. "
        "blocked: True to block the client at the network level."
    ),
)
async def update_known_client(
    client_id: str,
    site_id: str = "default",
    name: str | None = None,
    note: str | None = None,
    blocked: bool | None = None,
    fixed_ip: str | None = None,
    use_fixedip: bool | None = None,
) -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get(f"/rest/user/{client_id}")
        r.raise_for_status()
        body = r.json()["data"][0] if "data" in r.json() else r.json()
        if name is not None:
            body["name"] = name
        if note is not None:
            body["noted"] = True
            body["note"] = note
        if blocked is not None:
            body["blocked"] = blocked
        if fixed_ip is not None:
            body["fixed_ip"] = fixed_ip
        if use_fixedip is not None:
            body["use_fixedip"] = use_fixedip
        r2 = await c.put(f"/rest/user/{client_id}", json=body)
        r2.raise_for_status()
        return r2.json()


# ── Static routes ──────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_routes",
    description="List static routes configured on the site.",
)
async def list_routes(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/routing")
        r.raise_for_status()
        return r.json()


# ── Settings ───────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_settings",
    description=(
        "List all site settings grouped by key (super_identity, country, locale, mgmt, "
        "connectivity, guest_access, ntp, radius, rsyslog, snmp, etc.)."
    ),
)
async def list_settings(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/rest/setting")
        r.raise_for_status()
        return r.json()


# ── Vouchers ───────────────────────────────────────────────────────────────

@server.tool(
    name="unifi_list_vouchers",
    description="List hotspot vouchers on the site.",
)
async def list_vouchers(site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.get("/stat/voucher")
        r.raise_for_status()
        return r.json()


# ── Commands — station manager ─────────────────────────────────────────────

@server.tool(
    name="unifi_kick_client",
    description=(
        "Force-disconnect (kick) a wireless client by MAC address. "
        "The client will attempt to reconnect immediately. "
        "mac: client MAC address (e.g. 'aa:bb:cc:dd:ee:ff')."
    ),
)
async def kick_client(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/stamgr", json={"cmd": "kick-sta", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_block_client",
    description=(
        "Block a client by MAC address — prevents it from connecting to any SSID on the site. "
        "Use unifi_unblock_client to reverse."
    ),
)
async def block_client(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/stamgr", json={"cmd": "block-sta", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_unblock_client",
    description="Unblock a previously blocked client by MAC address.",
)
async def unblock_client(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/stamgr", json={"cmd": "unblock-sta", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_authorize_guest",
    description=(
        "Authorize a client for guest portal access by MAC address. "
        "minutes: duration in minutes (default 60). "
        "up_kbps / down_kbps: optional bandwidth limits. "
        "mb_limit: optional data cap in MB."
    ),
)
async def authorize_guest(
    mac: str,
    site_id: str = "default",
    minutes: int = 60,
    up_kbps: int | None = None,
    down_kbps: int | None = None,
    mb_limit: int | None = None,
) -> dict:
    body: dict[str, Any] = {"cmd": "authorize-guest", "mac": mac.lower(), "minutes": minutes}
    if up_kbps:
        body["up"] = up_kbps
    if down_kbps:
        body["down"] = down_kbps
    if mb_limit:
        body["bytes"] = mb_limit * 1024 * 1024
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/stamgr", json=body)
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_unauthorize_guest",
    description="Revoke guest portal authorization for a client by MAC address.",
)
async def unauthorize_guest(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/stamgr", json={"cmd": "unauthorize-guest", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


# ── Commands — device manager ──────────────────────────────────────────────

@server.tool(
    name="unifi_restart_device",
    description=(
        "Restart (reboot) an AP or switch by its MAC address. "
        "The device will be offline for ~60 seconds while rebooting."
    ),
)
async def restart_device(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/devmgr", json={"cmd": "restart", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


@server.tool(
    name="unifi_upgrade_device",
    description=(
        "Trigger a firmware upgrade on an AP or switch by its MAC address. "
        "Only upgrades if a newer firmware is available. Device will reboot after upgrade."
    ),
)
async def upgrade_device(mac: str, site_id: str = "default") -> dict:
    async with _client(_INT_BASE) as ic:
        ref = await _resolve_ref(site_id, ic)
    async with _leg(ref) as c:
        r = await c.post("/cmd/devmgr", json={"cmd": "upgrade", "mac": mac.lower()})
        r.raise_for_status()
        return r.json()


# ===========================================================================
# Entry point
# ===========================================================================


def main():
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    if transport in ("sse", "streamable-http"):
        server.settings.host = "0.0.0.0"
        server.settings.port = int(os.getenv("MCP_PORT", "8000"))
        server.run(transport=transport)
    else:
        server.run()


if __name__ == "__main__":
    main()
