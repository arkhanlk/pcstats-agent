#!/usr/bin/env python3
"""PCStats Agent System Tray — roda invisível em background no Windows com ícone na bandeja."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from PIL import Image, ImageDraw
import pystray

# Support both direct run and PyInstaller frozen executable
if getattr(sys, "frozen", False):
    _BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    if str(_BUNDLE_DIR) not in sys.path:
        sys.path.insert(0, str(_BUNDLE_DIR))
else:
    _AGENT_DIR = Path(__file__).resolve().parent
    if str(_AGENT_DIR) not in sys.path:
        sys.path.insert(0, str(_AGENT_DIR))

from cpu_sensors import LHM_DOWNLOAD_URL, SENSOR_MODES, is_windows_admin  # noqa: E402
from pcstats_agent import (  # noqa: E402
    AGENT_VERSION,
    AgentWorker,
    DEFAULT_SERVER_URL,
    forget_device_files,
    load_agent_config,
    save_agent_config,
    set_low_priority,
)

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "PCStatsAgent"

EXIT_SAVED = 0
EXIT_CANCELLED = 1
EXIT_FORGOTTEN = 2

MODE_LABELS = {
    "app_only": "Só o App",
    "lhm_web": "LibreHardwareMonitor aberto",
    "lhm_admin": "Modo Admin (direto)",
}


def _create_icon_image(color: str, size: int = 64) -> Image.Image:
    """Render Logo C ('Dual Screen Sync') at 4x supersampling for crisp tray & .ico output."""
    scale = 4
    base = 64 * scale
    img = Image.new("RGBA", (base, base), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def s(v: float) -> float:
        return v * scale

    # Monitor stand
    draw.line((s(28), s(42), s(28), s(48)), fill="#bfa48c", width=int(s(3.2)))
    draw.line((s(20), s(48), s(36), s(48)), fill="#bfa48c", width=int(s(3.2)))
    # Monitor body
    draw.rounded_rectangle(
        (s(6), s(11), s(50), s(42)),
        radius=int(s(6)),
        fill="#2b1a14",
        outline="#f08a45",
        width=int(s(3)),
    )
    # Telemetry bars inside monitor
    draw.rounded_rectangle((s(13), s(29), s(18), s(36)), radius=int(s(1.4)), fill="#93bbd1")
    draw.rounded_rectangle((s(21), s(23), s(26), s(36)), radius=int(s(1.4)), fill="#f08a45")
    draw.rounded_rectangle((s(29), s(18), s(34), s(36)), radius=int(s(1.4)), fill="#93bbd1")
    draw.rounded_rectangle((s(37), s(26), s(42), s(36)), radius=int(s(1.4)), fill="#d9b87a")
    # Overlapping mobile screen ("Modo Telinha")
    draw.rounded_rectangle(
        (s(39), s(25), s(58), s(56)),
        radius=int(s(4.5)),
        fill="#20140e",
        outline="#93bbd1",
        width=int(s(2.8)),
    )
    # Pulse line inside phone
    draw.line(
        [(s(44), s(43)), (s(47), s(38)), (s(50), s(45)), (s(53), s(41))],
        fill="#f08a45",
        width=int(s(2.4)),
        joint="curve",
    )
    # Live status dot inside phone
    r = s(2.4)
    cx, cy = s(48.5), s(32)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    return img.resize((size, size), Image.Resampling.LANCZOS)


ICON_COLORS = {
    "online": "#6bd18a",
    "starting": "#f08a45",
    "error": "#ff5449",
    "paused": "#8a7a6e",
    "stopped": "#8a7a6e",
}


def _startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.is_file() else Path(sys.executable)
    script = Path(__file__).resolve()
    return f'"{exe}" "{script}"'


def relaunch_elevated() -> bool:
    """Ask Windows UAC to relaunch this executable/script as Administrator."""
    if os.name != "nt":
        return False
    try:
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = "--elevated"
        else:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pythonw if pythonw.is_file() else Path(sys.executable))
            params = f'"{Path(__file__).resolve()}" --elevated'
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return int(ret) > 32
    except Exception:
        return False


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, RUN_REG_NAME)
            return True
    except (FileNotFoundError, OSError):
        return False


def set_autostart(enabled: bool) -> None:
    if os.name != "nt":
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_REG_NAME, 0, winreg.REG_SZ, _startup_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_REG_NAME)
            except FileNotFoundError:
                pass


def _wipe_device() -> None:
    try:
        set_autostart(False)
    except Exception:
        pass
    forget_device_files()


def confirm_and_forget(parent=None) -> bool:
    import tkinter as tk
    from tkinter import messagebox

    created_root = False
    root = parent
    if root is None:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        created_root = True

    try:
        ok = messagebox.askyesno(
            "Esquecer este dispositivo",
            "Tem certeza que deseja esquecer este dispositivo?\n\n"
            "Isso vai apagar a API Key salva, logs/caches locais "
            "e remover a inicialização automática com o Windows.",
            icon="warning",
            parent=root,
        )
        if ok:
            _wipe_device()
            messagebox.showinfo(
                "Dispositivo removido",
                "Os dados locais deste dispositivo foram apagados e o agente será encerrado.",
                parent=root,
            )
            return True
        return False
    finally:
        if created_root:
            root.destroy()


def prompt_settings(
    default_key: str,
    default_mode: str = "app_only",
    allow_forget: bool = True,
) -> tuple[str, str] | str | None:
    """Run API Key + CPU sensor mode editor on a clean main thread.

    Returns:
      - (api_key, cpu_sensor_mode) if saved
      - "FORGET" if user confirmed forgetting the device
      - None if cancelled
    """
    import tkinter as tk
    from tkinter import messagebox

    result: dict = {"value": None}
    root = tk.Tk()
    root.title(f"PCStats Agent v{AGENT_VERSION} — Configuração")
    root.resizable(False, False)
    root.configure(bg="#20140e")

    start_locked = bool((default_key or "").strip())
    lock_state: dict[str, bool] = {"locked": start_locked}

    header_row = tk.Frame(root, bg="#20140e")
    header_row.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))

    tk.Label(
        header_row,
        text="API Key da Máquina (pcs_...):",
        bg="#20140e",
        fg="#fbeedb",
        font=("Segoe UI", 9, "bold"),
    ).pack(side="left")

    status_badge = tk.Label(
        header_row,
        text="",
        bg="#20140e",
        fg="#facc15",
        font=("Segoe UI", 8, "bold"),
    )
    status_badge.pack(side="right")

    edit_btn = tk.Button(
        header_row,
        text="Editar",
        bg="#facc15",
        fg="#20140e",
        activebackground="#eab308",
        activeforeground="#20140e",
        relief="flat",
        font=("Segoe UI", 8, "bold"),
        padx=10,
        pady=2,
        cursor="hand2",
    )

    key_var = tk.StringVar(value=default_key)
    key_entry = tk.Entry(
        root,
        textvariable=key_var,
        width=54,
        bg="#2b1a14",
        readonlybackground="#241611",
        disabledforeground="#bfa48c",
        fg="#fbeedb",
        insertbackground="#fbeedb",
        relief="flat",
        font=("Segoe UI", 9),
    )
    key_entry.grid(row=1, column=0, padx=18, pady=(0, 14), ipady=5)

    # Sensor mode section
    tk.Label(
        root,
        text="Temperatura da CPU (opcional):",
        bg="#20140e",
        fg="#fbeedb",
        font=("Segoe UI", 9, "bold"),
    ).grid(row=2, column=0, sticky="w", padx=18, pady=(0, 6))

    mode_var = tk.StringVar(value=default_mode if default_mode in SENSOR_MODES else "app_only")
    sensor_box = tk.Frame(root, bg="#2b1a14", padx=12, pady=10, highlightthickness=1, highlightbackground="#3b281d")
    sensor_box.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 14))

    rb1 = tk.Radiobutton(
        sensor_box,
        text="1. Só o App (Padrão — mais leve, sem admin)",
        variable=mode_var,
        value="app_only",
        bg="#2b1a14",
        fg="#fbeedb",
        disabledforeground="#bfa48c",
        selectcolor="#20140e",
        activebackground="#2b1a14",
        activeforeground="#fbeedb",
        font=("Segoe UI", 9, "bold"),
        anchor="w",
    )
    rb1.pack(fill="x", anchor="w")
    tk.Label(
        sensor_box,
        text="    Lê CPU %, RAM, GPU NVIDIA (com temp), Discos, Rede e Processos.",
        bg="#2b1a14",
        fg="#bfa48c",
        font=("Segoe UI", 8),
        anchor="w",
    ).pack(fill="x", anchor="w", pady=(0, 8))

    rb2 = tk.Radiobutton(
        sensor_box,
        text="2. Com LibreHardwareMonitor aberto (sem admin no PCStats)",
        variable=mode_var,
        value="lhm_web",
        bg="#2b1a14",
        fg="#fbeedb",
        disabledforeground="#bfa48c",
        selectcolor="#20140e",
        activebackground="#2b1a14",
        activeforeground="#fbeedb",
        font=("Segoe UI", 9, "bold"),
        anchor="w",
    )
    rb2.pack(fill="x", anchor="w")
    tk.Label(
        sensor_box,
        text="    Ative Options → Remote Web Server no LHM (porta 8085).",
        bg="#2b1a14",
        fg="#bfa48c",
        font=("Segoe UI", 8),
        anchor="w",
    ).pack(fill="x", anchor="w")
    dl_link = tk.Label(
        sensor_box,
        text="    Não possui? Baixe o LibreHardwareMonitor aqui",
        bg="#2b1a14",
        fg="#93bbd1",
        font=("Segoe UI", 8, "underline"),
        cursor="hand2",
        anchor="w",
    )
    dl_link.pack(fill="x", anchor="w", pady=(0, 8))
    dl_link.bind("<Button-1>", lambda _e: webbrowser.open(LHM_DOWNLOAD_URL))

    rb3 = tk.Radiobutton(
        sensor_box,
        text="3. Modo Admin direto (sem precisar abrir o LibreHardwareMonitor)",
        variable=mode_var,
        value="lhm_admin",
        bg="#2b1a14",
        fg="#fbeedb",
        disabledforeground="#bfa48c",
        selectcolor="#20140e",
        activebackground="#2b1a14",
        activeforeground="#fbeedb",
        font=("Segoe UI", 9, "bold"),
        anchor="w",
    )
    rb3.pack(fill="x", anchor="w")
    mode_radios = [rb1, rb2, rb3]

    warn_box = tk.Label(
        sensor_box,
        text=(
            "⚠ ATENÇÃO (WinRing0): exige permissão de Administrador (UAC), baixa automaticamente\n"
            "a DLL oficial do LibreHardwareMonitor se não estiver instalada e usa o driver de\n"
            "kernel WinRing0 — pode gerar alerta em antivírus ou conflitar com anti-cheats\n"
            "(como Riot Vanguard / FACEIT)."
        ),
        bg="#332609",
        fg="#fde047",
        highlightthickness=1,
        highlightbackground="#facc15",
        font=("Segoe UI", 8, "bold"),
        justify="left",
        anchor="w",
        padx=8,
        pady=6,
    )
    warn_box.pack(fill="x", anchor="w", pady=(6, 0))

    def on_save() -> None:
        if lock_state["locked"]:
            return
        key = key_var.get().strip()
        if not key:
            messagebox.showerror("API Key obrigatória", "Informe a API Key gerada no painel web.", parent=root)
            return
        result["value"] = (key, mode_var.get())
        root.destroy()

    def on_forget() -> None:
        if confirm_and_forget(parent=root):
            result["value"] = "FORGET"
            root.destroy()

    btns = tk.Frame(root, bg="#20140e")
    btns.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 10))
    save_btn = tk.Button(
        btns,
        text="Salvar e Aplicar",
        command=on_save,
        bg="#f08a45",
        fg="#20140e",
        activebackground="#e27a34",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        width=18,
        pady=5,
    )
    save_btn.pack(side="left", padx=(0, 8))
    tk.Button(
        btns,
        text="Cancelar",
        command=root.destroy,
        bg="#3b281d",
        fg="#fbeedb",
        relief="flat",
        font=("Segoe UI", 9),
        width=12,
        pady=5,
    ).pack(side="left")

    def set_locked(is_locked: bool) -> None:
        lock_state["locked"] = is_locked
        key_entry.configure(
            state="readonly" if is_locked else "normal",
            fg="#bfa48c" if is_locked else "#fbeedb",
        )
        for rb in mode_radios:
            rb.configure(state="disabled" if is_locked else "normal")
        save_btn.configure(
            state="disabled" if is_locked else "normal",
            bg="#5a4334" if is_locked else "#f08a45",
            fg="#bfa48c" if is_locked else "#20140e",
        )
        if is_locked:
            status_badge.configure(text="🔒 Protegido", fg="#facc15")
            edit_btn.pack(side="right", padx=(0, 8))
        else:
            status_badge.configure(text="🔓 Editando", fg="#6bd18a")
            edit_btn.pack_forget()
            key_entry.focus_force()
            key_entry.icursor("end")

    edit_btn.configure(command=lambda: set_locked(False))
    set_locked(start_locked)

    if allow_forget:
        danger = tk.Frame(root, bg="#20140e")
        danger.grid(row=5, column=0, sticky="ew", padx=18, pady=(2, 16))
        tk.Button(
            danger,
            text="Esquecer este dispositivo",
            command=on_forget,
            bg="#5c1f1a",
            fg="#ffd6d2",
            activebackground="#ff5449",
            activeforeground="#20140e",
            relief="flat",
            font=("Segoe UI", 9),
            pady=5,
        ).pack(fill="x")

    root.update_idletasks()
    w = root.winfo_width()
    h = root.winfo_height()
    x = max(0, (root.winfo_screenwidth() - w) // 2)
    y = max(0, (root.winfo_screenheight() - h) // 2)
    root.geometry(f"+{x}+{y}")
    root.lift()
    root.attributes("-topmost", True)
    root.after(200, lambda: root.attributes("-topmost", False))
    if not start_locked:
        key_entry.focus_force()
        key_entry.icursor("end")

    root.bind("<Return>", lambda _e: on_save())
    root.bind("<Escape>", lambda _e: root.destroy())
    root.mainloop()
    return result["value"]


def _spawn_self_flag(flag: str) -> int:
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, flag]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve()), flag]
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)


def run_configure_mode() -> int:
    cfg = load_agent_config(allow_dotenv=not getattr(sys, "frozen", False))
    res = prompt_settings(
        cfg.get("api_key", ""),
        cfg.get("cpu_sensor_mode", "app_only"),
        allow_forget=True,
    )
    if res == "FORGET":
        return EXIT_FORGOTTEN
    if isinstance(res, tuple):
        key, mode = res
        save_agent_config(
            DEFAULT_SERVER_URL,
            key,
            float(cfg.get("interval", 2.0)),
            float(cfg.get("process_interval", 15.0)),
            cpu_sensor_mode=mode,
        )
        return EXIT_SAVED
    return EXIT_CANCELLED


def run_forget_mode() -> int:
    return EXIT_FORGOTTEN if confirm_and_forget() else EXIT_CANCELLED


def run_tray() -> int:
    set_low_priority()
    is_frozen = getattr(sys, "frozen", False)
    elevated_attempt = "--elevated" in sys.argv
    cfg = load_agent_config(allow_dotenv=not is_frozen)
    server_url = DEFAULT_SERVER_URL if is_frozen else cfg.get("server", DEFAULT_SERVER_URL)

    if not cfg.get("api_key"):
        res = prompt_settings("", cfg.get("cpu_sensor_mode", "app_only"), allow_forget=False)
        if not isinstance(res, tuple):
            return 0
        cfg["api_key"], cfg["cpu_sensor_mode"] = res
        server_url = DEFAULT_SERVER_URL
        save_agent_config(
            server_url,
            cfg["api_key"],
            float(cfg.get("interval", 2.0)),
            float(cfg.get("process_interval", 15.0)),
            cpu_sensor_mode=cfg["cpu_sensor_mode"],
        )
    elif is_frozen and cfg.get("server") != DEFAULT_SERVER_URL:
        save_agent_config(
            DEFAULT_SERVER_URL,
            cfg["api_key"],
            float(cfg.get("interval", 2.0)),
            float(cfg.get("process_interval", 15.0)),
            cpu_sensor_mode=cfg.get("cpu_sensor_mode", "app_only"),
        )
        server_url = DEFAULT_SERVER_URL

    # If user picked Mode 3 (lhm_admin) and process is not yet elevated, request UAC once
    if cfg.get("cpu_sensor_mode") == "lhm_admin" and not is_windows_admin() and not elevated_attempt:
        if relaunch_elevated():
            return 0

    icon_holder: dict[str, pystray.Icon | None] = {"icon": None}
    icons_cache = {k: _create_icon_image(v) for k, v in ICON_COLORS.items()}
    state_label = {
        "text": f"PCStats v{AGENT_VERSION}: Iniciando...",
        "sensor": "Iniciando...",
        "state": "starting",
    }
    dialog_lock = threading.Lock()

    def on_status(status: dict) -> None:
        st = status.get("state", "starting")
        summary = status.get("summary", "")
        s_status = status.get("sensor_status") or ""
        state_label["state"] = st
        state_label["text"] = f"PCStats v{AGENT_VERSION}: {summary}"
        if s_status:
            state_label["sensor"] = s_status
        ic = icon_holder.get("icon")
        if ic:
            ic.icon = icons_cache.get(st, icons_cache["starting"])
            ic.title = state_label["text"][:63]

    worker = AgentWorker(
        server=server_url,
        api_key=cfg["api_key"],
        interval=float(cfg.get("interval", 2.0)),
        process_interval=float(cfg.get("process_interval", 15.0)),
        cpu_sensor_mode=cfg.get("cpu_sensor_mode", "app_only"),
        on_status=on_status,
    )

    def _run_dialog_in_bg(flag: str, icon: pystray.Icon) -> None:
        if not dialog_lock.acquire(blocking=False):
            return
        try:
            code = _spawn_self_flag(flag)
            if code == EXIT_SAVED:
                new_cfg = load_agent_config(allow_dotenv=not is_frozen)
                new_mode = new_cfg.get("cpu_sensor_mode", "app_only")
                if new_mode == "lhm_admin" and not is_windows_admin():
                    if relaunch_elevated():
                        worker.stop()
                        icon.stop()
                        return
                worker.update_settings(DEFAULT_SERVER_URL, new_cfg["api_key"], new_mode)
                worker.set_paused(False)
                icon.update_menu()
            elif code == EXIT_FORGOTTEN:
                worker.stop()
                icon.stop()
        finally:
            dialog_lock.release()

    def on_open_web(icon, item) -> None:
        webbrowser.open(worker.server)

    def on_toggle_pause(icon, item) -> None:
        worker.set_paused(not worker.paused)
        icon.update_menu()

    def on_configure(icon, item) -> None:
        threading.Thread(target=_run_dialog_in_bg, args=("--configure", icon), daemon=True).start()

    def on_forget(icon, item) -> None:
        threading.Thread(target=_run_dialog_in_bg, args=("--forget", icon), daemon=True).start()

    def on_toggle_autostart(icon, item) -> None:
        set_autostart(not is_autostart_enabled())
        icon.update_menu()

    def on_quit(icon, item) -> None:
        worker.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: state_label["text"], None, enabled=False),
        pystray.MenuItem(
            lambda item: f"Sensor CPU: {MODE_LABELS.get(worker.cpu_sensor_mode, worker.cpu_sensor_mode)} ({state_label['sensor']})",
            None,
            enabled=False,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Abrir Painel Web", on_open_web),
        pystray.MenuItem(lambda item: "Retomar" if worker.paused else "Pausar", on_toggle_pause),
        pystray.MenuItem("Configurar API Key / Sensor CPU...", on_configure),
        pystray.MenuItem(
            "Iniciar com o Windows",
            on_toggle_autostart,
            checked=lambda item: is_autostart_enabled(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Esquecer este dispositivo...", on_forget),
        pystray.MenuItem("Sair", on_quit),
    )

    icon = pystray.Icon("PCStatsAgent", icons_cache["starting"], "PCStats Agent", menu)
    icon_holder["icon"] = icon

    worker.start()
    try:
        icon.run()
    finally:
        worker.stop()
    return 0


def main() -> int:
    if "--configure" in sys.argv:
        return run_configure_mode()
    if "--forget" in sys.argv:
        return run_forget_mode()
    return run_tray()


if __name__ == "__main__":
    raise SystemExit(main())
