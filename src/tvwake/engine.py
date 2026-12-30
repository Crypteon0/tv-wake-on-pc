"""Core wake/sleep orchestration engine with retries and MAC-based IP rediscovery."""

from __future__ import annotations

import logging
import time
from typing import Any

from .config import load_config, save_config
from .discovery import discover_tvs
from .drivers import create_driver
from .network import send_wol, wait_for_network


def wake_tv(
    cfg: dict[str, Any] | None = None,
    timeout_sec: float | None = None,
    logger: logging.Logger | None = None,
) -> tuple[bool, str]:
    """Wake the configured TV using WoL + driver protocol, with auto-IP recovery."""
    logger = logger or logging.getLogger("tvwake")
    cfg = cfg if cfg is not None else load_config()
    timeout = float(timeout_sec if timeout_sec is not None else cfg.get("wake_timeout_sec", 25))

    tv_ip = (cfg.get("tv_ip") or "").strip()
    tv_mac = (cfg.get("tv_mac") or "").strip()
    if not tv_ip and not tv_mac:
        msg = "No TV configured yet. Run the setup app or 'tvwake setup' first."
        logger.error(msg)
        return False, msg

    local_ip = wait_for_network(min(15.0, timeout), logger)
    driver = create_driver(cfg)
    logger.info(
        "Starting wake sequence | driver=%s tv=%s (%s / %s) local_ip=%s",
        driver.driver_id,
        cfg.get("tv_name") or "TV",
        tv_ip or "no-ip",
        tv_mac or "no-mac",
        local_ip or "unknown",
    )

    if tv_mac:
        send_wol(tv_mac, tv_ip or None, logger)

    # Pure WoL with no IP or generic WoL without API feedback: send a short burst and finish
    if driver.driver_id == "generic_wol" and not tv_ip:
        time.sleep(1.0)
        if tv_mac:
            send_wol(tv_mac, None, logger)
        return True, "Wake-on-LAN magic packets sent."

    deadline = time.monotonic() + timeout
    last_wol = time.monotonic()
    rediscovered = False

    while time.monotonic() < deadline:
        try:
            done, state = driver.wake_after_wol(logger)
            if done:
                msg = f"TV is awake ({state})."
                logger.info(msg)
                return True, msg
        except PermissionError as exc:
            logger.error("%s", exc)
            return False, str(exc)
        except Exception as exc:
            logger.debug("TV not reachable yet at %s: %s", driver.ip, exc)

        # Periodically resend WoL while TV NIC wakes from deep standby
        if tv_mac and (time.monotonic() - last_wol) >= 3.0:
            send_wol(tv_mac, driver.ip or None, logger)
            last_wol = time.monotonic()

        # Halfway through timeout, scan LAN in case DHCP reassigned the TV's IP
        if (
            cfg.get("auto_rediscover_ip", True)
            and tv_mac
            and not rediscovered
            and (deadline - time.monotonic()) < (timeout * 0.5)
        ):
            rediscovered = True
            logger.info("TV unreachable at %s; scanning subnet for MAC %s...", driver.ip, tv_mac)
            found = discover_tvs(target_mac=tv_mac)
            matched = [t for t in found if t.mac and t.mac.lower() == tv_mac.lower()]
            if matched and matched[0].ip != driver.ip:
                new_ip = matched[0].ip
                logger.info("TV moved to new IP %s (was %s). Updating config.", new_ip, driver.ip)
                cfg["tv_ip"] = new_ip
                save_config(cfg)
                driver.ip = new_ip
                continue

        # For WoL-only drivers where TV may stay quiet briefly after waking
        if driver.driver_id in ("generic_wol", "lg_webos", "android_tv") and (time.monotonic() - (deadline - timeout)) > 8.0:
            if tv_mac:
                send_wol(tv_mac, driver.ip or None, logger)
            msg = f"Sent Wake-on-LAN burst to {tv_mac or driver.ip} (driver: {driver.display_name})."
            logger.info(msg)
            return True, msg

        time.sleep(1.0)

    msg = f"Timed out after {int(timeout)}s waiting for TV at {driver.ip or tv_mac} (WoL packets were sent)."
    logger.warning(msg)
    return False, msg


def get_tv_status(cfg: dict[str, Any] | None = None) -> tuple[str, str]:
    cfg = cfg if cfg is not None else load_config()
    driver = create_driver(cfg)
    status = driver.get_status(timeout=2.5)
    label = f"{cfg.get('tv_name') or driver.display_name} ({cfg.get('tv_ip') or 'No IP'})"
    return label, status


def sleep_tv(cfg: dict[str, Any] | None = None) -> tuple[bool, str]:
    cfg = cfg if cfg is not None else load_config()
    driver = create_driver(cfg)
    return driver.sleep()
