# TV Wake on PC

**A universal, software-only HDMI-CEC alternative for Windows.**  
Standard desktop GPUs (NVIDIA, AMD, Intel) don't connect the HDMI-CEC pin (Pin 13), so your Smart TV won't automatically wake up when your PC boots or resumes from sleep.

**TV Wake on PC** solves this over your local Wi-Fi/Ethernet network—with **zero extra hardware**. It auto-discovers your Smart TV on your LAN, learns its protocol, IP, and MAC address, walks you through any required PIN pairing, and installs silent Windows startup & sleep-resume triggers.

---

## Features

- **Auto-Discovery:** Scans your local subnet and automatically detects your TV's brand, model, IP, MAC address, and best wake driver.
- **Multi-Brand Support:**
  | Brand / Platform | Discovery | Wake Method | Extra Controls |
  |---|---|---|---|
  | **Philips Android / Google TV** | JointSpace v6 (`:1926`) | Wake-on-LAN + Idempotent JointSpace `powerstate: On` | 4-digit PIN pairing, Live Power State, Sleep/Standby |
  | **Samsung Smart TV (Tizen)** | Tizen REST (`:8001`) | Wake-on-LAN | Live Power State check |
  | **LG webOS TV** | webOS (`:3000/:3001`) | Wake-on-LAN | Reachability check |
  | **Android TV / Google TV** (Sony, TCL, Hisense, etc.) | Remote/Cast (`:6466/:8008`) | Wake-on-LAN | Reachability check |
  | **Any Generic Smart TV** | Manual IP / MAC | Wake-on-LAN | Works with any WoL-capable TV |
- **Zero-Hardcoded Config:** All personal settings, credentials, and logs live in `%APPDATA%\TVWakeOnPC\`.
- **Smart Boot Resilience:** Waits for Windows networking to come online after boot/resume, retries WoL packets for deep standby, and **auto-rediscovers your TV by MAC address** if your router changes its IP over DHCP.
- **Silent Windows Triggers:** Installs a single Windows Scheduled Task (`TVWakeOnPC`) that runs silently with no flashing terminal window on:
  - **Windows Logon**
  - **Resume from Sleep / Hibernate** (classic S3 `EventID 1` + Modern Standby `EventID 507`)
  - **Pre-Login Cold Boot (+3s)** *(optional, uses UAC Admin once so the TV wakes even on the lock screen)*
- **Desktop GUI + Full CLI + Standalone `.exe`:** Use the dark-mode Windows GUI, automate from the command line, or grab a single-file `.exe` from Releases.

---

## Quick Start

### Option 1: Standalone Windows `.exe` (No Python Needed)
1. Download `TVWakeOnPC.exe` from the [Releases](../../releases) page (or build it locally with `.\build.ps1`).
2. Double-click **`TVWakeOnPC.exe`** — it opens the setup GUI and scans your network.
3. Click your TV in the list (for Philips TVs, click **Pair with TV (4-Digit PIN)**).
4. Click **Test Wake Now**, then click **Install / Update Windows Task**.

### Option 2: Run from Python Source
Requires Python 3.10+.
```powershell
git clone https://github.com/Crypteon0/tv-wake-on-pc.git
cd tv-wake-on-pc
pip install -r requirements.txt

# Launch the desktop GUI
python run.py
```

---

## Required TV Setting (One-Time)

For your TV to wake from **deep standby** (e.g., after being off overnight), enable network wake in your TV's settings:

- **Philips (Android / Google TV):** `Settings → Wireless & Networks → Wired or Wi-Fi → Switch on with Wi-Fi (WoWLAN) → On`
- **LG (webOS):** `Settings → General → External Devices → TV On With Mobile → Turn on via Wi-Fi`
- **Samsung (Tizen):** `Settings → General → Network → Expert Settings → Power On with Mobile → On`
- **Sony / TCL / Hisense (Google TV):** `Settings → Network & Internet → Remote Start / Networked Standby → On`

---

## CLI Usage

Every feature is also scriptable from PowerShell / Command Prompt:

```powershell
# Interactive guided setup wizard
python run.py setup

# Discover TVs on your LAN (outputs JSON)
python run.py discover

# Pair with a Philips JointSpace v6 TV
python run.py pair

# Wake / Check Status / Sleep
python run.py wake
python run.py status
python run.py sleep

# Install / remove Windows scheduled task
python run.py install-task                  # Logon + Sleep Resume
python run.py install-task --boot --elevate # Also wake on cold boot before login
python run.py uninstall-task
```

Logs and config are saved in `%APPDATA%\TVWakeOnPC\`.

---

## Building the `.exe` Locally

```powershell
.\build.ps1
```
Produces a single standalone executable at `dist\TVWakeOnPC.exe`. Pushing a version tag (e.g. `v1.0.0`) automatically builds and publishes `TVWakeOnPC.exe` via GitHub Actions.

---

## License

[MIT](LICENSE)
