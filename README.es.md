<h1 align="center">PCStats Agent</h1>
<p align="center"><strong>Tu PC en tiempo real, en la palma de tu mano.</strong></p>

<p align="center">
  <a href="README.md">🇧🇷 Português (BR)</a> ·
  <a href="README.en.md">🇺🇸 English</a> ·
  <a href="README.es.md">🇪🇸 Español</a>
</p>

---

Código **100% abierto para auditoría** del agente ligero de **PCStats** para **Windows** (`.exe` en la bandeja del sistema con el logo **Dual Screen Sync**) y **Linux** (`systemd --user`).

- **Descarga directa (Windows):** https://github.com/arkhanlk/pcstats-agent/releases/latest/download/PCStatsAgent_Main.exe
- **Panel Web (Tailscale Funnel):** `https://pcstats.tail2f40a5.ts.net`
- **Coautores:** [arkhanlk](https://github.com/arkhanlk/pcstats-agent) y [RaPoZaUm](https://github.com/RaPoZaUm/fox-pc-panel)

---

## 🚀 Instalación Rápida

### Windows (`PCStatsAgent_Main.exe`)
1. Descarga la última versión en [Releases](https://github.com/arkhanlk/pcstats-agent/releases/latest).
2. Ejecútalo — permanece ligero y silencioso en la bandeja del sistema.
3. Clic derecho en el icono → **Configurar**, pega tu **API Key** (`pcs_...`) y elige el modo de sensor de CPU.
4. Opcional: activa **Iniciar con Windows**, o limpia todo localmente con **Olvidar este dispositivo**.

### Linux (1 línea, sin `sudo`)
```bash
curl -fsSL https://raw.githubusercontent.com/arkhanlk/pcstats-agent/main/install-linux.sh | bash
```
- Instala `~/.config/systemd/user/pcstats-agent.service`.
- Lee la temperatura nativa de la CPU con `psutil.sensors_temperatures()`.
- Para desinstalar: `bash uninstall-linux.sh`.

---

## 🌡️ 3 Modos de Sensor de CPU en Windows

1. **Solo la App (predeterminado):** más ligero, sin administrador (`CPU temp = N/D`).
2. **LibreHardwareMonitor abierto:** lee el JSON local de LHM sin elevar PCStats. ([Descargar LHM](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest))
3. **Modo Admin directo:** usa `LibreHardwareMonitorLib.dll` (.NET Framework 4.7.2) + driver `PawnIO` mediante worker PowerShell persistente (requiere UAC; puede alertar algunos anti-cheats/antivirus).

---

## 🔒 Garantías de Privacidad y Auditoría

- **No rastrea sitios web, pulsaciones, pantalla ni contenido de archivos.**
- **Oculta usuarios del sistema:** elimina el campo `username` y enmascara rutas personales (`C:\Users\Nombre\...` → `C:\Users\<user>\...`).
- **Análisis 100% de solo lectura:** `system_cleaner.py` solo mide tamaños de carpetas conocidas y **nunca borra archivos**.
- **Bajo impacto:** prioridad `BELOW_NORMAL_PRIORITY_CLASS`, métricas cada `2s`, procesos cada `15s`, limpieza cada `5 min`.
- **Solo HTTPS:** `POST /api/ingest` autenticado únicamente mediante `X-API-Key`.

---

## 🛠️ Compilar desde el código fuente

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
