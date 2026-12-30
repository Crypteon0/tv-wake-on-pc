"""Modern dark-mode Windows Desktop GUI for TV Wake on PC (zero extra GUI deps)."""

from __future__ import annotations

import logging
import os
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any

from . import __app_name__, __version__
from .config import get_data_dir, load_config, save_config, setup_logging
from .discovery import DiscoveredTV, discover_tvs
from .drivers import DRIVERS, PhilipsJointSpaceDriver
from .engine import get_tv_status, sleep_tv, wake_tv
from .network import normalize_mac
from .scheduler import get_task_status, install_task, is_windows, uninstall_task

# Modern dark palette
BG = "#11141a"
CARD = "#1a1f29"
CARD_ALT = "#232a36"
BORDER = "#2d3646"
FG = "#eef2f8"
MUTED = "#9aa5b8"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
DANGER = "#ef4444"


class _GUILogHandler(logging.Handler):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.callback(self.format(record))
        except Exception:
            pass


class TVWakeApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{__app_name__} v{__version__}")
        self.geometry("860x740")
        self.minsize(780, 660)
        self.configure(bg=BG)

        self.cfg: dict[str, Any] = load_config()
        self.discovered: list[DiscoveredTV] = []
        self.logger = setup_logging(verbose=False, stream=False)
        self.logger.addHandler(_GUILogHandler(self._append_log_threadsafe))

        self._init_style()
        self._build_ui()
        self._load_into_form()
        self._refresh_task_badge()

        # Automatically start a non-blocking network scan if no TV is configured yet
        if not self.cfg.get("tv_mac") and not self.cfg.get("tv_ip"):
            self.after(300, self.on_scan)

    def _init_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Card.TFrame", background=CARD)
        style.configure("CardTitle.TLabel", background=CARD, foreground=FG, font=("Segoe UI Semibold", 11))
        style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Hint.TLabel", background=CARD_ALT, foreground="#cbd5e1", font=("Segoe UI", 9))
        style.configure("TLabel", background=CARD, foreground=FG)
        style.configure(
            "TCheckbutton",
            background=CARD,
            foreground=FG,
            font=("Segoe UI", 10),
        )
        style.map("TCheckbutton", background=[("active", CARD)])

        style.configure(
            "Dark.TEntry",
            fieldbackground=CARD_ALT,
            foreground=FG,
            insertcolor=FG,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=6,
        )
        style.configure(
            "Dark.TCombobox",
            fieldbackground=CARD_ALT,
            background=CARD_ALT,
            foreground=FG,
            arrowcolor=FG,
            bordercolor=BORDER,
            padding=5,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", CARD_ALT)],
            foreground=[("readonly", FG)],
            selectbackground=[("readonly", ACCENT)],
            selectforeground=[("readonly", "#ffffff")],
        )

        style.configure(
            "Primary.TButton",
            background=ACCENT,
            foreground="#ffffff",
            font=("Segoe UI Semibold", 9),
            borderwidth=0,
            padding=(14, 7),
        )
        style.map("Primary.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#334155")])

        style.configure(
            "Secondary.TButton",
            background=CARD_ALT,
            foreground=FG,
            font=("Segoe UI", 9),
            bordercolor=BORDER,
            padding=(12, 7),
        )
        style.map("Secondary.TButton", background=[("active", "#303a4b")])

        style.configure(
            "Danger.TButton",
            background="#3b1d24",
            foreground="#fca5a5",
            font=("Segoe UI", 9),
            borderwidth=0,
            padding=(12, 7),
        )
        style.map("Danger.TButton", background=[("active", "#572530")])

        style.configure(
            "Treeview",
            background=CARD_ALT,
            fieldbackground=CARD_ALT,
            foreground=FG,
            borderwidth=0,
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=CARD,
            foreground=MUTED,
            borderwidth=0,
            font=("Segoe UI Semibold", 9),
        )
        style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])

    def _build_ui(self) -> None:
        # Header
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=20, pady=(16, 10))

        title_col = tk.Frame(header, bg=BG)
        title_col.pack(side="left")
        tk.Label(title_col, text=__app_name__, bg=BG, fg=FG, font=("Segoe UI Bold", 16)).pack(anchor="w")
        tk.Label(
            title_col,
            text="Software HDMI-CEC alternative for Windows — auto-wake your Smart TV on PC boot & sleep resume",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        self.status_pill = tk.Label(
            header,
            text="● Ready",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI Semibold", 9),
            padx=12,
            pady=5,
        )
        self.status_pill.pack(side="right", anchor="center")

        # Main scrollable/packed container
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 14))

        # --- Card 1: Discovery ---
        c1 = self._make_card(body, "1. Discover Smart TVs on Your Network")
        c1_top = tk.Frame(c1, bg=CARD)
        c1_top.pack(fill="x", pady=(0, 8))
        ttk.Label(
            c1_top,
            text="Turn your TV on, then click Scan Network. Click a detected TV to auto-fill its details.",
            style="CardMuted.TLabel",
        ).pack(side="left")
        self.btn_scan = ttk.Button(c1_top, text="Scan Network", style="Primary.TButton", command=self.on_scan)
        self.btn_scan.pack(side="right")

        cols = ("name", "brand", "ip", "mac", "details")
        self.tree = ttk.Treeview(c1, columns=cols, show="headings", height=4)
        self.tree.heading("name", text="TV Name")
        self.tree.heading("brand", text="Brand")
        self.tree.heading("ip", text="IP Address")
        self.tree.heading("mac", text="MAC Address")
        self.tree.heading("details", text="Detected Protocol")
        self.tree.column("name", width=155)
        self.tree.column("brand", width=110)
        self.tree.column("ip", width=110)
        self.tree.column("mac", width=130)
        self.tree.column("details", width=240)
        self.tree.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.on_select_tv)

        # --- Card 2: TV Settings & Pairing ---
        c2 = self._make_card(body, "2. TV Configuration & Pairing")
        grid = tk.Frame(c2, bg=CARD)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        self.var_driver = tk.StringVar()
        self.var_name = tk.StringVar()
        self.var_ip = tk.StringVar()
        self.var_mac = tk.StringVar()

        self._driver_display_to_id = {cls.display_name: did for did, cls in DRIVERS.items()}
        self._driver_id_to_display = {did: cls.display_name for did, cls in DRIVERS.items()}

        ttk.Label(grid, text="TV Driver").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 8))
        self.cmb_driver = ttk.Combobox(
            grid,
            textvariable=self.var_driver,
            values=list(self._driver_display_to_id.keys()),
            state="readonly",
            style="Dark.TCombobox",
        )
        self.cmb_driver.grid(row=0, column=1, sticky="ew", pady=4, padx=(0, 14))
        self.cmb_driver.bind("<<ComboboxSelected>>", lambda _e: self._update_driver_ui())

        ttk.Label(grid, text="TV Name").grid(row=0, column=2, sticky="w", pady=4, padx=(0, 8))
        ttk.Entry(grid, textvariable=self.var_name, style="Dark.TEntry").grid(row=0, column=3, sticky="ew", pady=4)

        ttk.Label(grid, text="IP Address").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 8))
        ttk.Entry(grid, textvariable=self.var_ip, style="Dark.TEntry").grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 14))

        ttk.Label(grid, text="MAC Address").grid(row=1, column=2, sticky="w", pady=4, padx=(0, 8))
        ttk.Entry(grid, textvariable=self.var_mac, style="Dark.TEntry").grid(row=1, column=3, sticky="ew", pady=4)

        # Contextual hint box
        self.hint_label = tk.Label(
            c2,
            text="",
            bg=CARD_ALT,
            fg="#cbd5e1",
            font=("Segoe UI", 9),
            justify="left",
            wraplength=780,
            anchor="w",
            padx=10,
            pady=7,
        )
        self.hint_label.pack(fill="x", pady=(8, 8))

        btn_row = tk.Frame(c2, bg=CARD)
        btn_row.pack(fill="x")
        self.btn_save = ttk.Button(btn_row, text="Save Settings", style="Primary.TButton", command=self.on_save)
        self.btn_save.pack(side="left", padx=(0, 8))

        self.btn_pair = ttk.Button(btn_row, text="Pair with TV (4-Digit PIN)", style="Secondary.TButton", command=self.on_pair)
        self.btn_pair.pack(side="left", padx=(0, 8))

        self.pair_badge = tk.Label(btn_row, text="", bg=CARD, fg=MUTED, font=("Segoe UI Semibold", 9))
        self.pair_badge.pack(side="left", padx=6)

        ttk.Button(btn_row, text="Put TV to Sleep", style="Secondary.TButton", command=self.on_sleep).pack(side="right")
        ttk.Button(btn_row, text="Check Status", style="Secondary.TButton", command=self.on_status).pack(side="right", padx=(0, 8))
        ttk.Button(btn_row, text="Test Wake Now", style="Primary.TButton", command=self.on_wake).pack(side="right", padx=(0, 8))

        # --- Card 3: Windows Automation ---
        c3 = self._make_card(body, "3. Automatic Windows Triggers")
        t_row = tk.Frame(c3, bg=CARD)
        t_row.pack(fill="x", pady=(0, 8))

        self.var_trig_logon = tk.BooleanVar(value=True)
        self.var_trig_sleep = tk.BooleanVar(value=True)
        self.var_trig_boot = tk.BooleanVar(value=False)

        ttk.Checkbutton(t_row, text="Wake on Windows Logon", variable=self.var_trig_logon).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(t_row, text="Wake on Resume from Sleep / Hibernate", variable=self.var_trig_sleep).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(t_row, text="Wake on Cold Boot before Login (Admin UAC)", variable=self.var_trig_boot).pack(side="left")

        a_row = tk.Frame(c3, bg=CARD)
        a_row.pack(fill="x")
        ttk.Button(a_row, text="Install / Update Windows Task", style="Primary.TButton", command=self.on_install_task).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(a_row, text="Uninstall Task", style="Danger.TButton", command=self.on_uninstall_task).pack(side="left", padx=(0, 12))
        self.task_badge = tk.Label(a_row, text="Checking...", bg=CARD, fg=MUTED, font=("Segoe UI Semibold", 9))
        self.task_badge.pack(side="left")

        ttk.Button(a_row, text="Open Config Folder", style="Secondary.TButton", command=self.on_open_folder).pack(side="right")

        # --- Activity Log ---
        c4 = self._make_card(body, "Activity Log", expand=True)
        self.log_box = tk.Text(
            c4,
            height=6,
            bg="#0b0e13",
            fg="#cbd5e1",
            insertbackground=FG,
            relief="flat",
            font=("Consolas", 9),
            state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)

    def _make_card(self, parent: tk.Widget, title: str, expand: bool = False) -> tk.Frame:
        outer = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 10))
        tk.Label(outer, text=title, bg=CARD, fg=FG, font=("Segoe UI Semibold", 10)).pack(
            anchor="w", padx=14, pady=(10, 6)
        )
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="both", expand=expand, padx=14, pady=(0, 12))
        return inner

    def _selected_driver_id(self) -> str:
        return self._driver_display_to_id.get(self.var_driver.get(), "generic_wol")

    def _load_into_form(self) -> None:
        did = self.cfg.get("driver") or "generic_wol"
        self.var_driver.set(self._driver_id_to_display.get(did, self._driver_id_to_display["generic_wol"]))
        self.var_name.set(self.cfg.get("tv_name", ""))
        self.var_ip.set(self.cfg.get("tv_ip", ""))
        self.var_mac.set(self.cfg.get("tv_mac", ""))

        trigs = self.cfg.get("triggers") or {}
        self.var_trig_logon.set(bool(trigs.get("logon", True)))
        self.var_trig_sleep.set(bool(trigs.get("sleep_resume", True)))
        self.var_trig_boot.set(bool(trigs.get("boot", False)))
        self._update_driver_ui()

    def _update_driver_ui(self) -> None:
        did = self._selected_driver_id()
        cls = DRIVERS.get(did, DRIVERS["generic_wol"])
        self.hint_label.configure(text=f"TV Setting Tip: {cls.tv_setting_hint}")

        if cls.supports_pairing:
            self.btn_pair.configure(state="normal")
            creds = self.cfg.get("credentials") or {}
            if creds.get("username") and creds.get("password"):
                self.pair_badge.configure(text="● Paired", fg=SUCCESS)
            else:
                self.pair_badge.configure(text="● Not Paired (Click Pair)", fg=WARNING)
        else:
            self.btn_pair.configure(state="disabled")
            self.pair_badge.configure(text="No PIN pairing needed", fg=MUTED)

    def _collect_form_to_cfg(self) -> dict[str, Any]:
        mac = self.var_mac.get().strip()
        if mac:
            mac = normalize_mac(mac)
            self.var_mac.set(mac)
        self.cfg["driver"] = self._selected_driver_id()
        self.cfg["tv_name"] = self.var_name.get().strip() or "My Smart TV"
        self.cfg["tv_ip"] = self.var_ip.get().strip()
        self.cfg["tv_mac"] = mac
        self.cfg["triggers"] = {
            "boot": self.var_trig_boot.get(),
            "logon": self.var_trig_logon.get(),
            "sleep_resume": self.var_trig_sleep.get(),
        }
        return self.cfg

    def _set_pill(self, text: str, color: str = MUTED) -> None:
        self.after(0, lambda: self.status_pill.configure(text=f"● {text}", fg=color))

    def _append_log_threadsafe(self, msg: str) -> None:
        def _do() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", msg + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _do)

    def _run_bg(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def on_scan(self) -> None:
        self.btn_scan.configure(state="disabled")
        self._set_pill("Scanning LAN...", WARNING)
        self.logger.info("Scanning local network for Smart TVs...")

        def work() -> None:
            try:
                tvs = discover_tvs()
                self.discovered = tvs

                def update_tree() -> None:
                    for item in self.tree.get_children():
                        self.tree.delete(item)
                    for idx, tv in enumerate(tvs):
                        self.tree.insert("", "end", iid=str(idx), values=(tv.name, tv.brand, tv.ip, tv.mac or "—", tv.details))
                    if tvs:
                        self.logger.info("Found %d Smart TV(s) on your network.", len(tvs))
                        self._set_pill(f"Found {len(tvs)} TV(s)", SUCCESS)
                    else:
                        self.logger.info("No Smart TVs found. Make sure your TV is ON and on the same network.")
                        self._set_pill("No TVs found", WARNING)
                    self.btn_scan.configure(state="normal")

                self.after(0, update_tree)
            except Exception as exc:
                self.logger.error("Scan failed: %s", exc)
                self._set_pill("Scan failed", DANGER)
                self.after(0, lambda: self.btn_scan.configure(state="normal"))

        self._run_bg(work)

    def on_select_tv(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        tv = self.discovered[int(sel[0])]
        self.var_driver.set(self._driver_id_to_display.get(tv.driver, self._driver_id_to_display["generic_wol"]))
        self.var_name.set(tv.name)
        self.var_ip.set(tv.ip)
        if tv.mac:
            self.var_mac.set(tv.mac)
        self._update_driver_ui()
        self.logger.info("Selected %s (%s | %s | MAC: %s)", tv.name, tv.brand, tv.ip, tv.mac or "unknown")

    def on_save(self) -> None:
        try:
            cfg = self._collect_form_to_cfg()
            path = save_config(cfg)
            self._update_driver_ui()
            self.logger.info("Saved configuration to %s", path)
            self._set_pill("Settings saved", SUCCESS)
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc))

    def on_pair(self) -> None:
        ip = self.var_ip.get().strip()
        if not ip:
            messagebox.showwarning("Missing TV IP", "Scan your network or enter your Philips TV's IP address first.")
            return
        mac = self.var_mac.get().strip()
        self._set_pill("Requesting TV PIN...", WARNING)
        self.logger.info("Starting Philips JointSpace v6 pairing with %s...", ip)

        def work() -> None:
            try:
                pending = PhilipsJointSpaceDriver.start_pairing(ip, mac)

                def ask_pin() -> None:
                    self._set_pill("Waiting for PIN", WARNING)
                    pin = simpledialog.askstring(
                        "Philips TV Pairing",
                        f"A 4-digit PIN is now displayed on your Philips TV ({ip}).\n\nEnter the 4-digit PIN:",
                        parent=self,
                    )
                    if not pin:
                        self.logger.info("Pairing cancelled.")
                        self._set_pill("Pairing cancelled", MUTED)
                        return

                    def finish() -> None:
                        try:
                            paired = PhilipsJointSpaceDriver.finish_pairing(pin, pending)
                            self.cfg["driver"] = "philips_jointspace"
                            self.cfg.update(paired)
                            save_config(self.cfg)
                            self.logger.info("Successfully paired with %s (%s)!", self.cfg["tv_name"], ip)
                            self.after(0, self._load_into_form)
                            self._set_pill("Paired!", SUCCESS)
                        except Exception as exc:
                            self.logger.error("Pairing failed: %s", exc)
                            self._set_pill("Pairing failed", DANGER)
                            self.after(0, lambda: messagebox.showerror("Pairing Failed", str(exc)))

                    self._run_bg(finish)

                self.after(0, ask_pin)
            except Exception as exc:
                self.logger.error("Could not start pairing: %s", exc)
                self._set_pill("Pair error", DANGER)
                self.after(0, lambda: messagebox.showerror("Pairing Error", str(exc)))

        self._run_bg(work)

    def on_wake(self) -> None:
        try:
            cfg = self._collect_form_to_cfg()
            save_config(cfg)
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc))
            return

        self._set_pill("Waking TV...", WARNING)

        def work() -> None:
            ok, msg = wake_tv(cfg=cfg, timeout_sec=15.0, logger=self.logger)
            self._set_pill("TV Awake" if ok else "Wake Timeout", SUCCESS if ok else WARNING)
            if not ok:
                self.logger.warning(msg)

        self._run_bg(work)

    def on_status(self) -> None:
        try:
            cfg = self._collect_form_to_cfg()
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc))
            return

        self._set_pill("Checking...", WARNING)

        def work() -> None:
            label, st = get_tv_status(cfg)
            self.logger.info("Status: %s -> %s", label, st)
            color = SUCCESS if st in ("On", "Reachable") else (WARNING if st == "Standby" else DANGER)
            self._set_pill(st, color)

        self._run_bg(work)

    def on_sleep(self) -> None:
        try:
            cfg = self._collect_form_to_cfg()
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc))
            return

        def work() -> None:
            ok, msg = sleep_tv(cfg)
            self.logger.info(msg)
            self._set_pill("Standby sent" if ok else "Unsupported", SUCCESS if ok else WARNING)

        self._run_bg(work)

    def _refresh_task_badge(self) -> None:
        def work() -> None:
            st = get_task_status()
            text = st["summary"]
            color = SUCCESS if st["installed"] else MUTED
            self.after(0, lambda: self.task_badge.configure(text=f"● {text}", fg=color))

        self._run_bg(work)

    def on_install_task(self) -> None:
        try:
            cfg = self._collect_form_to_cfg()
            save_config(cfg)
        except ValueError as exc:
            messagebox.showerror("Invalid Input", str(exc))
            return

        boot = self.var_trig_boot.get()
        logon = self.var_trig_logon.get()
        sleep_resume = self.var_trig_sleep.get()
        if not (boot or logon or sleep_resume):
            messagebox.showwarning("No Trigger Selected", "Select at least one Windows trigger.")
            return

        def work() -> None:
            ok, msg = install_task(boot=boot, logon=logon, sleep_resume=sleep_resume, elevate_if_needed=True)
            self.logger.info(msg)
            self._set_pill("Task Installed" if ok else "Install Failed", SUCCESS if ok else DANGER)
            self._refresh_task_badge()
            if not ok:
                self.after(0, lambda: messagebox.showerror("Task Install Failed", msg))

        self._run_bg(work)

    def on_uninstall_task(self) -> None:
        def work() -> None:
            ok, msg = uninstall_task(elevate_if_needed=True)
            self.logger.info(msg)
            self._set_pill("Task Removed" if ok else "Remove Failed", MUTED if ok else DANGER)
            self._refresh_task_badge()

        self._run_bg(work)

    def on_open_folder(self) -> None:
        folder = str(get_data_dir())
        if is_windows():
            os.startfile(folder)
        else:
            self.logger.info("Data directory: %s", folder)


def launch_gui() -> int:
    app = TVWakeApp()
    app.mainloop()
    return 0
