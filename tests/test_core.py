"""Unit tests for core TV Wake on PC modules."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tvwake.config import default_config, load_config, save_config
from tvwake.drivers import DRIVERS, PhilipsJointSpaceDriver, create_driver
from tvwake.network import build_wol_packet, normalize_mac
from tvwake.scheduler import build_task_xml


class TestNetwork(unittest.TestCase):
    def test_normalize_mac_formats(self) -> None:
        self.assertEqual(normalize_mac("AA-BB-CC-11-22-33"), "aa:bb:cc:11:22:33")
        self.assertEqual(normalize_mac("aabb.cc11.2233"), "aa:bb:cc:11:22:33")
        self.assertEqual(normalize_mac("  12:34:56:78:9a:bc "), "12:34:56:78:9a:bc")

    def test_normalize_mac_rejects_invalid(self) -> None:
        with self.assertRaises(ValueError):
            normalize_mac("not-a-mac")
        with self.assertRaises(ValueError):
            normalize_mac("00:00:00:00:00:00")

    def test_wol_packet_structure(self) -> None:
        pkt = build_wol_packet("aa:bb:cc:dd:ee:ff")
        self.assertEqual(len(pkt), 102)
        self.assertEqual(pkt[:6], b"\xff" * 6)
        self.assertEqual(pkt[6:], bytes.fromhex("aabbccddeeff") * 16)


class TestDrivers(unittest.TestCase):
    def test_driver_registry(self) -> None:
        for did in ("philips_jointspace", "samsung_tizen", "lg_webos", "android_tv", "generic_wol"):
            self.assertIn(did, DRIVERS)
            drv = create_driver({"driver": did, "tv_ip": "192.0.2.10"})
            self.assertEqual(drv.driver_id, did)
            self.assertTrue(len(drv.tv_setting_hint) > 10)

    def test_philips_hmac_signature_format(self) -> None:
        sig = PhilipsJointSpaceDriver.create_signature(123456789, "1234")
        # Base64 of 40-char hex SHA-1 digest is always 56 chars ending with '=='
        self.assertEqual(len(sig), 56)
        self.assertTrue(sig.endswith("=="))


class TestConfigAndScheduler(unittest.TestCase):
    def test_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("TVWAKE_DATA_DIR")
            os.environ["TVWAKE_DATA_DIR"] = tmp
            try:
                cfg = default_config()
                cfg["driver"] = "philips_jointspace"
                cfg["tv_name"] = "Test TV"
                cfg["tv_ip"] = "192.0.2.20"
                cfg["tv_mac"] = "aa:bb:cc:dd:ee:ff"
                save_config(cfg)

                loaded = load_config()
                self.assertEqual(loaded["tv_name"], "Test TV")
                self.assertEqual(loaded["tv_ip"], "192.0.2.20")
                self.assertTrue(loaded["triggers"]["logon"])
            finally:
                if old is None:
                    os.environ.pop("TVWAKE_DATA_DIR", None)
                else:
                    os.environ["TVWAKE_DATA_DIR"] = old

    def test_task_xml_logon_vs_boot(self) -> None:
        xml_user = build_task_xml(
            r"C:\App\TVWakeOnPC.exe",
            "wake",
            r"C:\App",
            r"PC\User",
            boot=False,
            logon=True,
            sleep_resume=True,
        )
        self.assertIn("<LogonType>InteractiveToken</LogonType>", xml_user)
        self.assertNotIn("<BootTrigger>", xml_user)
        self.assertIn("EventID=1", xml_user)
        self.assertIn("EventID=507", xml_user)

        xml_boot = build_task_xml(
            r"C:\App\TVWakeOnPC.exe",
            "wake",
            r"C:\App",
            r"PC\User",
            boot=True,
            logon=True,
            sleep_resume=True,
        )
        self.assertIn("<LogonType>S4U</LogonType>", xml_boot)
        self.assertIn("<BootTrigger>", xml_boot)


if __name__ == "__main__":
    unittest.main()
