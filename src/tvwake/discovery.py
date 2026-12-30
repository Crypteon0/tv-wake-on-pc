"""Universal Smart TV LAN discovery (Philips, Samsung, LG, Android/Google TV)."""

from __future__ import annotations

import concurrent.futures
import ipaddress
import socket
from dataclasses import dataclass, field
from typing import Callable

import requests
import urllib3

from .network import get_arp_table, get_local_ipv4_networks, normalize_mac

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SCAN_PORTS = (1926, 8001, 3000, 3001, 8008, 6466)


@dataclass
class DiscoveredTV:
    ip: str
    name: str
    driver: str
    brand: str
    mac: str = ""
    open_ports: list[int] = field(default_factory=list)
    details: str = ""

    def to_dict(self) -> dict:
        return {
            "ip": self.ip,
            "name": self.name,
            "driver": self.driver,
            "brand": self.brand,
            "mac": self.mac,
            "open_ports": self.open_ports,
            "details": self.details,
        }


def _check_port(ip: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_philips(ip: str) -> tuple[str, str] | None:
    try:
        r = requests.get(f"https://{ip}:1926/6/system", verify=False, timeout=1.5)
        if r.ok:
            data = r.json()
            name = data.get("name") or "Philips TV"
            api = data.get("api_version", {})
            ver = f"v{api.get('Major', 6)}.{api.get('Minor', 0)}" if isinstance(api, dict) else "v6"
            return name, f"JointSpace {ver} (PIN pairing supported)"
    except Exception:
        return None
    return None


def _probe_samsung(ip: str) -> tuple[str, str, str] | None:
    try:
        r = requests.get(f"http://{ip}:8001/api/v2/", timeout=1.5)
        if r.ok:
            data = r.json()
            dev = data.get("device", {})
            name = dev.get("name") or data.get("name") or "Samsung Smart TV"
            model = dev.get("modelName") or ""
            wifi_mac = dev.get("wifiMac") or ""
            details = f"Samsung Tizen ({model})" if model else "Samsung Tizen"
            return name, details, wifi_mac
    except Exception:
        return None
    return None


def _probe_cast(ip: str) -> tuple[str, str] | None:
    try:
        r = requests.get(f"http://{ip}:8008/setup/eureka_info", timeout=1.5)
        if r.ok:
            data = r.json()
            name = data.get("name") or "Android / Google TV"
            mac = data.get("mac_address") or ""
            return name, mac
    except Exception:
        return None
    return None


def _probe_lg(ip: str) -> bool:
    try:
        r = requests.get(f"http://{ip}:3000", timeout=1.2)
        server = (r.headers.get("Server") or "").lower()
        return "webos" in server or "lge" in server or r.status_code in (200, 400, 404, 426)
    except Exception:
        return True  # Port 3000/3001 open is still a strong webOS signal


def probe_host(ip: str) -> DiscoveredTV | None:
    open_ports = [p for p in SCAN_PORTS if _check_port(ip, p)]
    if not open_ports:
        return None

    # 1. Philips JointSpace v6 (highest specificity & full paired control)
    if 1926 in open_ports:
        res = _probe_philips(ip)
        if res:
            name, details = res
            return DiscoveredTV(
                ip=ip,
                name=name,
                driver="philips_jointspace",
                brand="Philips",
                open_ports=open_ports,
                details=details,
            )

    # 2. Samsung Tizen
    if 8001 in open_ports:
        res = _probe_samsung(ip)
        if res:
            name, details, wifi_mac = res
            mac = ""
            if wifi_mac:
                try:
                    mac = normalize_mac(wifi_mac)
                except ValueError:
                    pass
            return DiscoveredTV(
                ip=ip,
                name=name,
                driver="samsung_tizen",
                brand="Samsung",
                mac=mac,
                open_ports=open_ports,
                details=details,
            )

    # 3. LG webOS
    if 3000 in open_ports or 3001 in open_ports:
        if _probe_lg(ip):
            return DiscoveredTV(
                ip=ip,
                name="LG webOS TV",
                driver="lg_webos",
                brand="LG",
                open_ports=open_ports,
                details="LG webOS (WoL + network status)",
            )

    # 4. Android TV / Google TV
    if 6466 in open_ports or 8008 in open_ports:
        name = "Android / Google TV"
        mac = ""
        if 8008 in open_ports:
            cast = _probe_cast(ip)
            if cast:
                name, raw_mac = cast
                if raw_mac:
                    try:
                        mac = normalize_mac(raw_mac)
                    except ValueError:
                        pass
        details = "Android TV / Google TV (WoL + Remote/Cast detected)"
        return DiscoveredTV(
            ip=ip,
            name=name,
            driver="android_tv",
            brand="Android / Google TV",
            mac=mac,
            open_ports=open_ports,
            details=details,
        )

    return None


def _candidate_ips(subnet_cidr: str | None = None) -> list[str]:
    ips: list[str] = []
    local_ips: set[str] = set()

    if subnet_cidr:
        net = ipaddress.IPv4Network(subnet_cidr, strict=False)
        hosts = list(net.hosts())
        return [str(h) for h in hosts[:254]]

    interfaces = get_local_ipv4_networks()
    for iface in interfaces:
        local_ips.add(str(iface.ip))

    for iface in interfaces:
        # Cap scan to the /24 around the local IP to stay fast even on /16 networks
        net = ipaddress.IPv4Network(f"{iface.ip}/24", strict=False)
        for host in net.hosts():
            s = str(host)
            if s not in local_ips and s not in ips:
                ips.append(s)
        # Scan primary private LAN first; avoid scanning huge VPN ranges if we found a private LAN
        if iface.ip.is_private:
            break

    return ips


def discover_tvs(
    subnet_cidr: str | None = None,
    target_mac: str | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
) -> list[DiscoveredTV]:
    """Scan local subnet for smart TVs and enrich them with ARP MAC addresses."""
    ips = _candidate_ips(subnet_cidr)
    if not ips:
        return []

    found: list[DiscoveredTV] = []
    total = len(ips)
    completed = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        futures = {ex.submit(probe_host, ip): ip for ip in ips}
        for fut in concurrent.futures.as_completed(futures):
            completed += 1
            if progress_cb and (completed % 16 == 0 or completed == total):
                progress_cb(completed, total)
            try:
                res = fut.result()
                if res:
                    found.append(res)
            except Exception:
                continue

    arp = get_arp_table()
    for tv in found:
        if not tv.mac and tv.ip in arp:
            tv.mac = arp[tv.ip]

    norm_target: str | None = None
    if target_mac:
        try:
            norm_target = normalize_mac(target_mac)
        except ValueError:
            pass

    found.sort(key=lambda t: (0 if norm_target and t.mac == norm_target else 1, t.ip))
    return found
