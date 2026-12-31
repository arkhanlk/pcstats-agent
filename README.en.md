<h1 align="center">PCStats Agent</h1>
<p align="center"><strong>Your PC in real time, in the palm of your hand.</strong></p>

<p align="center">
  <a href="README.md">🇧🇷 Português (BR)</a> ·
  <a href="README.en.md">🇺🇸 English</a> ·
  <a href="README.es.md">🇪🇸 Español</a>
</p>

---

**100% open-source, auditable** collector agent for **PCStats** on **Windows** (system tray `.exe` with **Dual Screen Sync** logo) and **Linux** (`systemd --user`).

- **Direct download (Windows):** https://github.com/arkhanlk/pcstats-agent/releases/latest/download/PCStatsAgent_Main.exe
- **Web Dashboard (Tailscale Funnel):** `https://pcstats.tail2f40a5.ts.net`
- **Co-authors:** [arkhanlk](https://github.com/arkhanlk/pcstats-agent) & [RaPoZaUm](https://github.com/RaPoZaUm/fox-pc-panel)

---

## 🚀 Quick Install

### Windows (`PCStatsAgent_Main.exe`)
1. Download the latest release from [Releases](https://github.com/arkhanlk/pcstats-agent/releases/latest).
2. Run the executable — it stays lightweight and silent in your system tray.
3. Right-click the tray icon → **Configure**, paste your **API Key** (`pcs_...`) from the web dashboard, and pick your CPU sensor mode.
4. Optional: enable **Start with Windows**, or wipe everything locally via **Forget this device**.

### Linux (1-line, no `sudo`)
```bash
curl -fsSL https://raw.githubusercontent.com/arkhanlk/pcstats-agent/main/install-linux.sh | bash
```
- Installs `~/.config/systemd/user/pcstats-agent.service`.
- Reads native CPU temperatures via `psutil.sensors_temperatures()`.
- To remove: `bash uninstall-linux.sh`.

---

## 🌡️ 3 Windows CPU Sensor Modes

1. **App only (default):** lightest, no admin rights (`CPU temp = N/A`).
2. **LibreHardwareMonitor open:** reads local LHM web JSON without elevating PCStats. ([Download LHM](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest))
3. **Direct Admin mode:** uses `LibreHardwareMonitorLib.dll` (.NET Framework 4.7.2) + `PawnIO` driver via persistent PowerShell worker (requires UAC; may trigger some anti-cheats/antivirus).

---

## 🔒 Privacy & Audit Guarantees

- **Never tracks websites, keystrokes, screenshots, or file contents.**
- **Redacts OS usernames:** strips the `username` field and masks personal paths (`C:\Users\Name\...` → `C:\Users\<user>\...`, keeping `Public`/`Default`).
- **Strictly read-only cleanup scanner:** `system_cleaner.py` only measures folder sizes (NVIDIA installers, Temp, Windows Update, shader caches, `~/.cache`, `/tmp`, APT cache) and **never deletes any file**.
- **Minimal footprint:** runs at `BELOW_NORMAL_PRIORITY_CLASS`, sending metrics every `2s`, processes every `15s`, cleanup scan every `5 min`.
- **HTTPS only:** sends metrics via `POST /api/ingest` authenticated only with `X-API-Key`.

---

## 🛠️ Build from source

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
Builds the single-file executable with embedded `pcstats.ico` (**Dual Screen Sync**) and version info (`version_info.txt`).
