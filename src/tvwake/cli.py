"""Command-line interface for TV Wake on PC."""

from __future__ import annotations

import argparse
import json
import sys

from . import __app_name__, __version__
from .config import load_config, save_config, setup_logging
from .discovery import discover_tvs
from .drivers import DRIVERS, PhilipsJointSpaceDriver
from .engine import get_tv_status, sleep_tv, wake_tv
from .network import normalize_mac
from .scheduler import get_task_status, install_task, uninstall_task


def cmd_setup(args: argparse.Namespace) -> int:
    print(f"=== {__app_name__} v{__version__} — Interactive Setup ===\n")
    print("Scanning your local network for Smart TVs...")
    tvs = discover_tvs(subnet_cidr=args.subnet)

    cfg = load_config()
    if tvs:
        print(f"\nFound {len(tvs)} TV(s):")
        for idx, tv in enumerate(tvs, 1):
            print(f"  [{idx}] {tv.name} — {tv.brand} ({tv.ip}, MAC: {tv.mac or 'unknown'}) [{tv.details}]")
        print(f"  [0] Enter TV details manually")
        choice = input("\nSelect your TV number [1]: ").strip() or "1"
        if choice.isdigit() and 1 <= int(choice) <= len(tvs):
            sel = tvs[int(choice) - 1]
            cfg["driver"] = sel.driver
            cfg["tv_name"] = sel.name
            cfg["tv_ip"] = sel.ip
            cfg["tv_mac"] = sel.mac
        else:
            _manual_prompt(cfg)
    else:
        print("No Smart TVs auto-detected (make sure the TV is currently ON and on the same LAN).")
        _manual_prompt(cfg)

    if cfg.get("tv_mac"):
        try:
            cfg["tv_mac"] = normalize_mac(cfg["tv_mac"])
        except ValueError:
            pass

    driver_cls = DRIVERS.get(cfg["driver"], DRIVERS["generic_wol"])
    print(f"\nSelected driver: {driver_cls.display_name}")
    print(f"TV setting required: {driver_cls.tv_setting_hint}\n")

    if cfg["driver"] == "philips_jointspace" and cfg.get("tv_ip"):
        do_pair = input("Pair with your Philips TV now via 4-digit on-screen PIN? [Y/n]: ").strip().lower()
        if do_pair in ("", "y", "yes"):
            pending = PhilipsJointSpaceDriver.start_pairing(cfg["tv_ip"], cfg.get("tv_mac", ""))
            print("A 4-digit PIN should now be displayed on your Philips TV.")
            pin = input("Enter the 4-digit PIN: ").strip()
            paired = PhilipsJointSpaceDriver.finish_pairing(pin, pending)
            cfg.update(paired)
            print(f"Paired successfully with {cfg['tv_name']}!")

    path = save_config(cfg)
    print(f"\nSaved config to {path}")

    do_task = input("Install Windows auto-wake task (Logon + Sleep Resume)? [Y/n]: ").strip().lower()
    if do_task in ("", "y", "yes"):
        ok, msg = install_task(boot=False, logon=True, sleep_resume=True)
        print(msg)
        if not ok:
            return 1

    print("\nSetup complete! Test anytime with: tvwake wake")
    return 0


def _manual_prompt(cfg: dict) -> None:
    print("\nAvailable drivers:")
    keys = list(DRIVERS.keys())
    for i, k in enumerate(keys, 1):
        print(f"  [{i}] {DRIVERS[k].display_name} ({k})")
    d_choice = input("Choose driver [1]: ").strip() or "1"
    if d_choice.isdigit() and 1 <= int(d_choice) <= len(keys):
        cfg["driver"] = keys[int(d_choice) - 1]
    cfg["tv_name"] = input(f"TV Name [{cfg.get('tv_name') or 'Living Room TV'}]: ").strip() or cfg.get("tv_name") or "Living Room TV"
    cfg["tv_ip"] = input(f"TV IP Address [{cfg.get('tv_ip', '')}]: ").strip() or cfg.get("tv_ip", "")
    cfg["tv_mac"] = input(f"TV MAC Address (for WoL) [{cfg.get('tv_mac', '')}]: ").strip() or cfg.get("tv_mac", "")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Default to GUI when launched with no arguments (e.g. double-clicking the .exe)
    if not argv:
        from .gui import launch_gui

        return launch_gui()

    parser = argparse.ArgumentParser(
        prog="tvwake",
        description=f"{__app_name__} v{__version__} — Wake your Smart TV when your Windows PC boots or wakes.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("gui", help="Launch the desktop setup & control GUI")

    p_disc = sub.add_parser("discover", help="Scan your local network for compatible Smart TVs")
    p_disc.add_argument("--subnet", help="Optional CIDR subnet (e.g. 192.168.1.0/24)")

    p_setup = sub.add_parser("setup", help="Interactive CLI wizard to discover, pair, and configure your TV")
    p_setup.add_argument("--subnet", help="Optional CIDR subnet")

    p_pair = sub.add_parser("pair", help="Pair with a Philips JointSpace v6 TV")
    p_pair.add_argument("--ip", help="TV IP address")
    p_pair.add_argument("--mac", help="TV MAC address")
    p_pair.add_argument("--start", action="store_true", help="Trigger PIN on TV and exit")
    p_pair.add_argument("--pin", help="Finish pairing with 4-digit PIN")

    p_wake = sub.add_parser("wake", help="Wake the configured TV")
    p_wake.add_argument("--timeout", type=float, default=None, help="Timeout in seconds")

    sub.add_parser("status", help="Check current status of the configured TV")
    sub.add_parser("sleep", help="Put the configured TV into standby (if supported)")

    p_inst = sub.add_parser("install-task", help="Install Windows boot/logon/sleep-resume scheduled task")
    p_inst.add_argument("--boot", action="store_true", help="Include pre-login System Boot trigger (requires Admin)")
    p_inst.add_argument("--no-logon", action="store_true", help="Disable User Logon trigger")
    p_inst.add_argument("--no-sleep-resume", action="store_true", help="Disable Sleep/Hibernate Resume trigger")
    p_inst.add_argument("--elevate", action="store_true", help="Prompt UAC if Admin is required")

    p_uninst = sub.add_parser("uninstall-task", help="Remove Windows scheduled task")
    p_uninst.add_argument("--elevate", action="store_true", help="Prompt UAC if needed")

    sub.add_parser("task-status", help="Show Windows scheduled task installation status")

    args = parser.parse_args(argv)
    logger = setup_logging(verbose=args.verbose, stream=(args.command != "gui"))

    if args.command == "gui":
        from .gui import launch_gui

        return launch_gui()

    if args.command == "discover":
        tvs = discover_tvs(subnet_cidr=args.subnet)
        print(json.dumps([t.to_dict() for t in tvs], indent=2))
        return 0 if tvs else 1

    if args.command == "setup":
        return cmd_setup(args)

    if args.command == "pair":
        cfg = load_config()
        if args.pin and not args.start:
            paired = PhilipsJointSpaceDriver.finish_pairing(args.pin)
            cfg["driver"] = "philips_jointspace"
            cfg.update(paired)
            save_config(cfg)
            print(f"Paired with {cfg['tv_name']} ({cfg['tv_ip']}).")
            return 0

        ip = args.ip or cfg.get("tv_ip")
        mac = args.mac or cfg.get("tv_mac", "")
        if not ip:
            tvs = [t for t in discover_tvs() if t.driver == "philips_jointspace"]
            if not tvs:
                print("No Philips JointSpace TV found on LAN. Pass --ip.", file=sys.stderr)
                return 1
            ip = tvs[0].ip
            mac = mac or tvs[0].mac
        pending = PhilipsJointSpaceDriver.start_pairing(ip, mac)
        print(f"PIN displayed on TV ({ip}). Valid for ~{pending['timeout']}s.")
        if args.start:
            return 0
        pin = input("Enter 4-digit PIN: ").strip()
        paired = PhilipsJointSpaceDriver.finish_pairing(pin, pending)
        cfg["driver"] = "philips_jointspace"
        cfg.update(paired)
        save_config(cfg)
        print(f"Paired with {cfg['tv_name']} ({cfg['tv_ip']}).")
        return 0

    if args.command == "wake":
        ok, msg = wake_tv(timeout_sec=args.timeout, logger=logger)
        print(msg)
        return 0 if ok else 1

    if args.command == "status":
        label, st = get_tv_status()
        print(f"{label} | Status: {st}")
        return 0 if st != "Unreachable" else 1

    if args.command == "sleep":
        ok, msg = sleep_tv()
        print(msg)
        return 0 if ok else 1

    if args.command == "install-task":
        ok, msg = install_task(
            boot=args.boot,
            logon=not args.no_logon,
            sleep_resume=not args.no_sleep_resume,
            elevate_if_needed=args.elevate,
        )
        print(msg)
        return 0 if ok else 1

    if args.command == "uninstall-task":
        ok, msg = uninstall_task(elevate_if_needed=args.elevate)
        print(msg)
        return 0 if ok else 1

    if args.command == "task-status":
        print(json.dumps(get_task_status(), indent=2))
        return 0

    return 0
