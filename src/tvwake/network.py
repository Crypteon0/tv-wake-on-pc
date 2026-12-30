"""Network utilities: interface detection, ARP lookup, and Wake-on-LAN."""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import subprocess
import time


def normalize_mac(mac: str) -> str:
    """Normalize a MAC address to lowercase colon-separated format."""
    cleaned = "".join(ch for ch in mac.strip().lower() if ch in "0123456789abcdef")
    if len(cleaned) != 12:
        raise ValueError(f"Invalid MAC address: {mac!r}")
    if cleaned == "000000000000":
        raise ValueError("Zero MAC address is not valid for Wake-on-LAN")
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))


def build_wol_packet(mac: str) -> bytes:
    """Build a 102-byte Wake-on-LAN magic packet."""
    norm = normalize_mac(mac)
    mac_bytes = bytes.fromhex(norm.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def get_local_ipv4_networks() -> list[ipaddress.IPv4Interface]:
    """Return active non-loopback, non-link-local IPv4 interfaces on this machine."""
    interfaces: list[ipaddress.IPv4Interface] = []

    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["ipconfig"],
                text=True,
                errors="replace",
                creationflags=_no_window_flags(),
            )
            current_ip: str | None = None
            for line in out.splitlines():
                m_ip = re.search(r"IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", line)
                if m_ip:
                    current_ip = m_ip.group(1)
                    continue
                m_mask = re.search(r"(?:Subnet Mask|Alt A.{1,3} Maskesi|Mask)[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", line, re.IGNORECASE)
                if m_mask and current_ip:
                    mask = m_mask.group(1)
                    try:
                        iface = ipaddress.IPv4Interface(f"{current_ip}/{mask}")
                        if not iface.ip.is_loopback and not iface.ip.is_link_local:
                            interfaces.append(iface)
                    except ValueError:
                        pass
                    current_ip = None
        except Exception:
            pass

    if not interfaces:
        ip = get_primary_ipv4()
        if ip:
            try:
                interfaces.append(ipaddress.IPv4Interface(f"{ip}/24"))
            except ValueError:
                pass

    # Prefer RFC1918 private LANs first (192.168.x.x, 10.x.x.x, 172.16-31.x.x)
    interfaces.sort(key=lambda i: (0 if i.ip.is_private else 1, str(i.ip)))
    return interfaces


def get_primary_ipv4() -> str | None:
    """Return the primary outbound local IPv4 address if network is up."""
    for probe in ("1.1.1.1", "8.8.8.8", "192.168.0.1", "192.168.1.1", "10.0.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 80))
                ip = s.getsockname()[0]
                addr = ipaddress.IPv4Address(ip)
                if not addr.is_loopback and not addr.is_link_local:
                    return ip
        except OSError:
            continue
    return None


def wait_for_network(timeout_sec: float, logger: logging.Logger | None = None) -> str | None:
    """Wait until a valid local IPv4 route exists (important right after boot/resume)."""
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        ip = get_primary_ipv4()
        if ip:
            return ip
        if logger:
            logger.debug("Waiting for network interface to come online...")
        time.sleep(0.5)
    return get_primary_ipv4()


def get_arp_table() -> dict[str, str]:
    """Read local ARP cache mapping IPv4 -> normalized MAC address."""
    try:
        out = subprocess.check_output(
            ["arp", "-a"],
            text=True,
            errors="replace",
            creationflags=_no_window_flags(),
        )
    except Exception:
        return {}

    mapping: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].count(".") == 3:
            try:
                ipaddress.IPv4Address(parts[0])
                mapping[parts[0]] = normalize_mac(parts[1])
            except ValueError:
                continue
    return mapping


def send_wol(mac: str, tv_ip: str | None = None, logger: logging.Logger | None = None) -> list[str]:
    """Send Wake-on-LAN magic packets to broadcast and unicast targets."""
    packet = build_wol_packet(mac)
    norm = normalize_mac(mac)

    targets: list[str] = ["255.255.255.255"]
    if tv_ip:
        targets.append(tv_ip)
        try:
            net = ipaddress.IPv4Network(f"{tv_ip}/24", strict=False)
            targets.append(str(net.broadcast_address))
        except ValueError:
            pass

    for iface in get_local_ipv4_networks():
        bcast = str(iface.network.broadcast_address)
        if bcast not in targets:
            targets.append(bcast)

    sent_targets: list[str] = []
    for target in dict.fromkeys(targets):
        sent_ok = False
        for port in (9, 7):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.sendto(packet, (target, port))
                    sent_ok = True
            except OSError as exc:
                if logger:
                    logger.debug("WoL send to %s:%d failed: %s", target, port, exc)
        if sent_ok:
            sent_targets.append(target)

    if logger:
        logger.info("Sent Wake-on-LAN magic packet for %s -> %s", norm, ", ".join(sent_targets))
    return sent_targets
