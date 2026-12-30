"""Pluggable Smart TV drivers for wake, sleep, status, and pairing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import socket
import string
import time
from abc import ABC, abstractmethod
from typing import Any

import requests
import urllib3
from requests.auth import HTTPDigestAuth

from .config import get_pending_pair_path
from .network import get_arp_table, normalize_mac

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

JOINTSPACE_SECRET_B64 = (
    "ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA=="
)


class TVDriver(ABC):
    driver_id: str = "base"
    display_name: str = "Base TV"
    supports_pairing: bool = False
    supports_sleep: bool = False
    supports_powerstate: bool = False
    tv_setting_hint: str = "Enable Wake-on-LAN / Networked Standby in your TV's Network settings."

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.ip: str = cfg.get("tv_ip", "")

    @abstractmethod
    def get_status(self, timeout: float = 2.5) -> str:
        """Return 'On', 'Standby', 'Reachable', or 'Unreachable'."""

    def wake_after_wol(self, logger: logging.Logger) -> tuple[bool, str]:
        """Run driver-specific wake logic after WoL packets have been sent.

        Returns (done, status_message).
        """
        status = self.get_status(timeout=2.0)
        if status in ("On", "Reachable"):
            return True, status
        return False, status

    def sleep(self) -> tuple[bool, str]:
        return False, f"{self.display_name} does not support network standby via this driver."


class PhilipsJointSpaceDriver(TVDriver):
    driver_id = "philips_jointspace"
    display_name = "Philips Android / Google TV (JointSpace v6)"
    supports_pairing = True
    supports_sleep = True
    supports_powerstate = True
    tv_setting_hint = (
        "On your Philips TV, enable: Settings -> Wireless & Networks -> Wired or Wi-Fi -> "
        "Switch on with Wi-Fi (WoWLAN) -> On."
    )

    def __init__(self, cfg: dict[str, Any]) -> None:
        super().__init__(cfg)
        self.port = int(cfg.get("port") or 1926)
        self.api_version = int(cfg.get("api_version") or 6)
        creds = cfg.get("credentials") or {}
        self.username = creds.get("username", "")
        self.password = creds.get("password", "")
        self.session = requests.Session()
        self._power_on_attempted = False

    @property
    def is_paired(self) -> bool:
        return bool(self.username and self.password)

    def _auth(self) -> HTTPDigestAuth:
        return HTTPDigestAuth(self.username, self.password)

    def _url(self, path: str) -> str:
        return f"https://{self.ip}:{self.port}/{self.api_version}/{path.lstrip('/')}"

    @staticmethod
    def create_signature(timestamp: Any, pin: str) -> str:
        secret_bytes = base64.b64decode(JOINTSPACE_SECRET_B64)
        to_sign = f"{timestamp}{pin}".encode("utf-8")
        digest_hex = hmac.new(secret_bytes, to_sign, hashlib.sha1).hexdigest().encode("utf-8")
        return base64.b64encode(digest_hex).decode("ascii")

    @staticmethod
    def make_device_payload(device_id: str) -> dict[str, str]:
        return {
            "device_name": socket.gethostname() or "WindowsPC",
            "device_os": "Android",
            "app_id": "com.tvwakeonpc.app",
            "app_name": "TV Wake on PC",
            "type": "native",
            "id": device_id,
        }

    @classmethod
    def start_pairing(cls, tv_ip: str, tv_mac: str = "", port: int = 1926, api_version: int = 6) -> dict[str, Any]:
        alphabet = string.ascii_letters + string.digits
        device_id = "".join(secrets.choice(alphabet) for _ in range(16))
        device = cls.make_device_payload(device_id)

        url = f"https://{tv_ip}:{port}/{api_version}/pair/request"
        resp = requests.post(
            url,
            json={"scope": ["read", "write", "control"], "device": device},
            verify=False,
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error_id") not in (None, "SUCCESS"):
            raise RuntimeError(f"TV rejected pair request: {data}")

        resolved_mac = tv_mac
        if not resolved_mac:
            resolved_mac = get_arp_table().get(tv_ip, "")
        if resolved_mac:
            try:
                resolved_mac = normalize_mac(resolved_mac)
            except ValueError:
                resolved_mac = ""

        pending = {
            "tv_ip": tv_ip,
            "tv_mac": resolved_mac,
            "port": port,
            "api_version": api_version,
            "device_id": device_id,
            "device": device,
            "auth_key": data["auth_key"],
            "timestamp": data["timestamp"],
            "timeout": data.get("timeout", 60),
        }
        get_pending_pair_path().write_text(json.dumps(pending, indent=2) + "\n", encoding="utf-8")
        return pending

    @classmethod
    def finish_pairing(cls, pin: str, pending: dict[str, Any] | None = None) -> dict[str, Any]:
        pending_path = get_pending_pair_path()
        if pending is None:
            if not pending_path.exists():
                raise RuntimeError("No pending pairing session. Start pairing first.")
            pending = json.loads(pending_path.read_text(encoding="utf-8"))

        pin = pin.strip()
        tv_ip = pending["tv_ip"]
        port = int(pending.get("port", 1926))
        api_version = int(pending.get("api_version", 6))
        device_id = pending["device_id"]
        auth_key = pending["auth_key"]
        timestamp = pending["timestamp"]
        device = pending["device"]

        signature = cls.create_signature(timestamp, pin)
        url = f"https://{tv_ip}:{port}/{api_version}/pair/grant"
        payload = {
            "auth": {
                "auth_AppId": "1",
                "pin": pin,
                "auth_timestamp": timestamp,
                "auth_signature": signature,
            },
            "device": device,
        }
        resp = requests.post(
            url,
            json=payload,
            auth=HTTPDigestAuth(device_id, auth_key),
            verify=False,
            timeout=8,
        )
        resp.raise_for_status()
        result = resp.json()
        if result.get("error_id") not in (None, "SUCCESS"):
            raise RuntimeError(f"Pairing grant failed: {result}")

        tv_name = "Philips TV"
        try:
            sys_resp = requests.get(f"https://{tv_ip}:{port}/{api_version}/system", verify=False, timeout=2.5)
            if sys_resp.ok:
                tv_name = sys_resp.json().get("name") or tv_name
        except Exception:
            pass

        if pending_path.exists():
            pending_path.unlink()

        return {
            "tv_ip": tv_ip,
            "tv_mac": pending.get("tv_mac") or get_arp_table().get(tv_ip, ""),
            "tv_name": tv_name,
            "port": port,
            "api_version": api_version,
            "credentials": {
                "username": device_id,
                "password": auth_key,
            },
        }

    def get_status(self, timeout: float = 2.5) -> str:
        if not self.ip:
            return "Unreachable"
        if not self.is_paired:
            try:
                r = self.session.get(self._url("system"), verify=False, timeout=timeout)
                return "Reachable (Not Paired)" if r.ok else "Unreachable"
            except Exception:
                return "Unreachable"
        try:
            r = self.session.get(self._url("powerstate"), auth=self._auth(), verify=False, timeout=timeout)
            if r.status_code == 401:
                return "Auth Error (Re-pair needed)"
            r.raise_for_status()
            return str(r.json().get("powerstate", "Unknown"))
        except Exception:
            return "Unreachable"

    def wake_after_wol(self, logger: logging.Logger) -> tuple[bool, str]:
        if not self.is_paired:
            status = self.get_status(timeout=2.0)
            return (status != "Unreachable"), status

        r = self.session.get(self._url("powerstate"), auth=self._auth(), verify=False, timeout=2.0)
        if r.status_code == 401:
            raise PermissionError("JointSpace returned 401 Unauthorized. Please re-pair with your TV.")
        r.raise_for_status()
        state = str(r.json().get("powerstate", "Unknown"))
        logger.info("Philips TV powerstate: %s", state)

        if state == "On":
            return True, "On"

        if not self._power_on_attempted:
            logger.info("Sending powerstate=On to %s...", self.ip)
            try:
                resp = self.session.post(
                    self._url("powerstate"),
                    json={"powerstate": "On"},
                    auth=self._auth(),
                    verify=False,
                    timeout=3.0,
                )
                resp.raise_for_status()
            except Exception as exc:
                logger.warning("POST /powerstate failed (%s); falling back to Standby key", exc)
                self.session.post(
                    self._url("input/key"),
                    json={"key": "Standby"},
                    auth=self._auth(),
                    verify=False,
                    timeout=3.0,
                ).raise_for_status()
            self._power_on_attempted = True
            time.sleep(1.5)
            return False, state

        # Fallback if TV remained in Standby after powerstate=On
        logger.info("TV still in %s; sending Standby key fallback...", state)
        self.session.post(
            self._url("input/key"),
            json={"key": "Standby"},
            auth=self._auth(),
            verify=False,
            timeout=3.0,
        ).raise_for_status()
        time.sleep(1.5)
        final_state = self.get_status(timeout=2.0)
        return (final_state == "On"), final_state

    def sleep(self) -> tuple[bool, str]:
        if not self.is_paired:
            return False, "Pair with your Philips TV first to use Sleep."
        state = self.get_status(timeout=3.0)
        if state != "On":
            return True, f"TV is already {state}."
        r = self.session.post(
            self._url("powerstate"),
            json={"powerstate": "Standby"},
            auth=self._auth(),
            verify=False,
            timeout=3.0,
        )
        r.raise_for_status()
        return True, "Sent Standby command to Philips TV."


class SamsungTizenDriver(TVDriver):
    driver_id = "samsung_tizen"
    display_name = "Samsung Smart TV (Tizen / WoL)"
    supports_powerstate = True
    tv_setting_hint = (
        "On your Samsung TV, enable: Settings -> General -> Network -> Expert Settings -> "
        "Power On with Mobile -> On."
    )

    def get_status(self, timeout: float = 2.5) -> str:
        if not self.ip:
            return "Unreachable"
        try:
            r = requests.get(f"http://{self.ip}:8001/api/v2/", timeout=timeout)
            if r.ok:
                ps = str(r.json().get("device", {}).get("PowerState", "")).lower()
                if ps == "on":
                    return "On"
                if ps == "standby":
                    return "Standby"
                return "Reachable"
        except Exception:
            pass
        return "Unreachable"


class LGWebOSDriver(TVDriver):
    driver_id = "lg_webos"
    display_name = "LG webOS TV (WoL)"
    tv_setting_hint = (
        "On your LG TV, enable: Settings -> General -> External Devices -> TV On With Mobile -> "
        "Turn on via Wi-Fi (and/or Bluetooth)."
    )

    def get_status(self, timeout: float = 2.0) -> str:
        if not self.ip:
            return "Unreachable"
        for port in (3000, 3001):
            try:
                with socket.create_connection((self.ip, port), timeout=timeout):
                    return "On"
            except OSError:
                continue
        return "Unreachable"


class AndroidTVDriver(TVDriver):
    driver_id = "android_tv"
    display_name = "Android TV / Google TV (WoL)"
    tv_setting_hint = (
        "On your Android/Google TV (Sony, TCL, Hisense, etc.), enable Wake-on-LAN / "
        "Networked Standby / Remote Start in Network settings."
    )

    def get_status(self, timeout: float = 2.0) -> str:
        if not self.ip:
            return "Unreachable"
        for port in (6466, 8008):
            try:
                with socket.create_connection((self.ip, port), timeout=timeout):
                    return "Reachable"
            except OSError:
                continue
        return "Unreachable"


class GenericWoLDriver(TVDriver):
    driver_id = "generic_wol"
    display_name = "Generic Smart TV (Wake-on-LAN)"
    tv_setting_hint = (
        "Enable Wake-on-LAN (WoL / WoWLAN / Power On with Mobile) in your TV's Network settings."
    )

    def get_status(self, timeout: float = 2.0) -> str:
        if not self.ip:
            return "WoL Only (No IP)"
        for port in (80, 443, 8008, 8001, 3000, 1926):
            try:
                with socket.create_connection((self.ip, port), timeout=min(timeout, 0.8)):
                    return "Reachable"
            except OSError:
                continue
        return "Unreachable"


DRIVERS: dict[str, type[TVDriver]] = {
    PhilipsJointSpaceDriver.driver_id: PhilipsJointSpaceDriver,
    SamsungTizenDriver.driver_id: SamsungTizenDriver,
    LGWebOSDriver.driver_id: LGWebOSDriver,
    AndroidTVDriver.driver_id: AndroidTVDriver,
    GenericWoLDriver.driver_id: GenericWoLDriver,
}


def create_driver(cfg: dict[str, Any]) -> TVDriver:
    driver_id = cfg.get("driver") or "generic_wol"
    cls = DRIVERS.get(driver_id, GenericWoLDriver)
    return cls(cfg)
