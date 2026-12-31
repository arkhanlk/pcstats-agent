#!/usr/bin/env python3
"""Optional CPU temperature & power readers for Windows (3 modes).

Modes:
  - app_only:  No CPU temp/power collection (lightest, no admin, default).
  - lhm_web:   Reads LibreHardwareMonitor's local Remote Web Server (127.0.0.1:8085/data.json).
  - lhm_admin: Loads LibreHardwareMonitorLib.dll directly in a persistent low-overhead
               PowerShell helper process (requires Administrator / WinRing0 driver).
"""
from __future__ import annotations

import ctypes
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx

LHM_DOWNLOAD_URL = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest"
LHM_LATEST_API = "https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest"
LHM_WEB_URL = "http://127.0.0.1:8085/data.json"

SENSOR_MODES = ("app_only", "lhm_web", "lhm_admin")

_TEMP_PRIORITY = (
    "cpu package",
    "core (tctl/tdie)",
    "tctl/tdie",
    "cpu die",
    "core max",
    "core average",
)

_VALUE_NUM_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)")
_LINUX_CHIP_PRIORITY = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")


def parse_psutil_temps(temps: dict[str, list[Any]]) -> float | None:
    """Extract CPU temperature (C) from psutil.sensors_temperatures() output."""
    if not temps:
        return None
    keys_ordered = [k for k in _LINUX_CHIP_PRIORITY if k in temps]
    keys_ordered += [k for k in temps if k not in keys_ordered]

    for key in keys_ordered:
        entries = temps.get(key) or []
        best_priority = 99
        best_val: float | None = None
        fallback: float | None = None
        for entry in entries:
            val = getattr(entry, "current", None)
            if val is None and isinstance(entry, dict):
                val = entry.get("current")
            if not isinstance(val, (int, float)) or not (0.0 < float(val) < 130.0):
                continue
            label = str(getattr(entry, "label", "") or (entry.get("label", "") if isinstance(entry, dict) else "")).lower()
            v = float(val)
            prio = 99
            if "package" in label:
                prio = 0
            elif "tctl" in label or "tdie" in label:
                prio = 1
            elif "core 0" in label:
                prio = 2
            if prio < best_priority:
                best_priority = prio
                best_val = v
            if fallback is None or v > fallback:
                fallback = v
        if best_val is not None:
            return round(best_val, 1)
        if fallback is not None:
            return round(fallback, 1)
    return None


def read_linux_cpu_temp() -> float | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        import psutil

        if not hasattr(psutil, "sensors_temperatures"):
            return None
        return parse_psutil_temps(psutil.sensors_temperatures())
    except Exception:
        return None


def is_windows_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_lhm_dir() -> Path:
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / "PCStats" / "lhm"
    return Path.home() / ".config" / "pcstats" / "lhm"


def find_lhm_dll() -> Path | None:
    candidates: list[Path] = [
        get_lhm_dir() / "LibreHardwareMonitorLib.dll",
        Path(r"C:\Program Files\LibreHardwareMonitor\LibreHardwareMonitorLib.dll"),
        Path(r"C:\Program Files (x86)\LibreHardwareMonitor\LibreHardwareMonitorLib.dll"),
    ]
    local_appdata = os.getenv("LOCALAPPDATA")
    if local_appdata:
        wg = Path(local_appdata) / "Microsoft" / "WinGet" / "Packages"
        if wg.is_dir():
            for match in wg.glob("*LibreHardwareMonitor*"):
                dll = match / "LibreHardwareMonitorLib.dll"
                if dll.is_file():
                    candidates.append(dll)
                for nested in match.glob("*/LibreHardwareMonitorLib.dll"):
                    candidates.append(nested)

    for path in candidates:
        if path.is_file():
            return path
    return None


def ensure_lhm_dll() -> Path:
    """Return path to .NET Framework 4.7.2 LibreHardwareMonitorLib.dll.

    Replaces any previously downloaded .NET 10 DLLs in %APPDATA%\\PCStats\\lhm
    by tracking a .net472_ok marker file.
    """
    target_dir = get_lhm_dir()
    marker = target_dir / ".net472_ok"
    cached_dll = target_dir / "LibreHardwareMonitorLib.dll"

    # Reuse external installation if present (e.g. WinGet / Program Files)
    existing = find_lhm_dll()
    if existing and existing != cached_dll:
        return existing

    # Reuse our own cached DLL only if it came from the .NET Framework zip
    if cached_dll.is_file() and marker.is_file():
        return cached_dll

    target_dir.mkdir(parents=True, exist_ok=True)
    # Remove any incompatible DLLs (such as previous .NET 10 extraction)
    for old_dll in target_dir.glob("*.dll"):
        try:
            old_dll.unlink()
        except OSError:
            pass

    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        rel_resp = client.get(
            LHM_LATEST_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "PCStatsAgent"},
        )
        rel_resp.raise_for_status()
        assets = rel_resp.json().get("assets", [])

        def _is_netfx_zip(asset: dict[str, Any]) -> bool:
            name = str(asset.get("name", "")).lower()
            if not name.endswith(".zip"):
                return False
            return name == "librehardwaremonitor.zip" or (
                ".net." not in name and "net8" not in name and "net9" not in name and "net10" not in name
            )

        zip_asset = next((a for a in assets if _is_netfx_zip(a)), None)
        if not zip_asset:
            raise RuntimeError("Não foi encontrado pacote .NET Framework (.zip) na release do LibreHardwareMonitor.")

        dl_resp = client.get(
            zip_asset["browser_download_url"],
            headers={"User-Agent": "PCStatsAgent"},
        )
        dl_resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(dl_resp.content)) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            fname = Path(member.filename).name
            if fname.lower().endswith(".dll"):
                dest = target_dir / fname
                with zf.open(member) as src, dest.open("wb") as out:
                    out.write(src.read())

    if not cached_dll.is_file():
        raise RuntimeError("LibreHardwareMonitorLib.dll não encontrada após extração.")
    marker.write_text("net472\n", encoding="utf-8")
    return cached_dll


def _parse_sensor_number(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    m = _VALUE_NUM_RE.search(str(raw))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def parse_lhm_web_json(data: dict[str, Any]) -> tuple[float | None, float | None]:
    """Extract (cpu_temp_c, cpu_power_w) from LibreHardwareMonitor /data.json tree."""
    temps_by_name: dict[str, float] = {}
    first_temp: float | None = None
    cpu_power: float | None = None

    def _is_cpu_hardware(node: dict[str, Any]) -> bool:
        img = str(node.get("ImageURL", "")).lower()
        text = str(node.get("Text", "")).lower()
        if "cpu" in img:
            return True
        if any(tok in text for tok in ("intel core", "amd ryzen", "cpu ", "xeon", "athlon", "pentium", "celeron")):
            return True
        return False

    def _scan_sensors(node: dict[str, Any], section: str = "") -> None:
        nonlocal first_temp, cpu_power
        text = str(node.get("Text", "")).strip()
        text_low = text.lower()
        val_raw = node.get("Value")

        cur_section = section
        if text_low in ("temperatures", "powers", "clocks", "load", "voltages"):
            cur_section = text_low

        if cur_section == "temperatures" and val_raw and "°" in str(val_raw):
            num = _parse_sensor_number(val_raw)
            if num is not None and 0.0 < num < 130.0:
                temps_by_name[text_low] = num
                if first_temp is None:
                    first_temp = num
        elif cur_section == "powers" and val_raw and "w" in str(val_raw).lower():
            num = _parse_sensor_number(val_raw)
            if num is not None and 0.0 <= num < 1000.0:
                if "cpu package" in text_low or "package" in text_low:
                    cpu_power = num
                elif cpu_power is None:
                    cpu_power = num

        for child in node.get("Children") or []:
            if isinstance(child, dict):
                _scan_sensors(child, cur_section)

    def _find_cpu(node: dict[str, Any]) -> bool:
        if _is_cpu_hardware(node):
            _scan_sensors(node)
            return True
        for child in node.get("Children") or []:
            if isinstance(child, dict) and _find_cpu(child):
                return True
        return False

    if isinstance(data, dict):
        _find_cpu(data)

    cpu_temp: float | None = None
    for preferred in _TEMP_PRIORITY:
        for name, val in temps_by_name.items():
            if preferred in name:
                cpu_temp = val
                break
        if cpu_temp is not None:
            break
    if cpu_temp is None:
        cpu_temp = first_temp

    return (
        round(cpu_temp, 1) if cpu_temp is not None else None,
        round(cpu_power, 1) if cpu_power is not None else None,
    )


_PS_WORKER_SCRIPT = r"""
$DllPath = $env:PCSTATS_LHM_DLL
$ErrorActionPreference = 'Stop'
try {
    if (-not $DllPath -or -not (Test-Path $DllPath)) {
        throw "DLL path missing: $DllPath"
    }
    $dir = Split-Path -Parent $DllPath
    Get-ChildItem -Path $dir -Filter '*.dll' -ErrorAction SilentlyContinue | ForEach-Object {
        Unblock-File -Path $_.FullName -ErrorAction SilentlyContinue
    }
    Add-Type -Path $DllPath
    $computer = New-Object LibreHardwareMonitor.Hardware.Computer
    $computer.IsCpuEnabled = $true
    $computer.Open()
    [Console]::Out.WriteLine('READY')
    [Console]::Out.Flush()

    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line -or $line -eq 'QUIT') { break }
        $temp = $null
        $fallbackTemp = $null
        $power = $null
        foreach ($hw in $computer.Hardware) {
            if ($hw.HardwareType -ne [LibreHardwareMonitor.Hardware.HardwareType]::Cpu) { continue }
            $hw.Update()
            foreach ($s in $hw.Sensors) {
                if ($null -eq $s.Value) { continue }
                if ($s.SensorType -eq [LibreHardwareMonitor.Hardware.SensorType]::Temperature) {
                    $v = [double]$s.Value
                    if ($v -gt 0 -and $v -lt 130) {
                        $n = $s.Name.ToLower()
                        if ($n -like '*package*' -or $n -like '*tctl*' -or $n -like '*tdie*') {
                            $temp = [math]::Round($v, 1)
                        } elseif ($null -eq $fallbackTemp -and ($n -like '*core average*' -or $n -like '*core max*' -or $n -like '*core*' -or $n -like '*cpu*')) {
                            $fallbackTemp = [math]::Round($v, 1)
                        }
                    }
                } elseif ($s.SensorType -eq [LibreHardwareMonitor.Hardware.SensorType]::Power) {
                    $v = [double]$s.Value
                    if ($v -ge 0 -and $v -lt 1000) {
                        $n = $s.Name.ToLower()
                        if ($n -like '*package*') {
                            $power = [math]::Round($v, 1)
                        } elseif ($null -eq $power) {
                            $power = [math]::Round($v, 1)
                        }
                    }
                }
            }
        }
        if ($null -eq $temp) { $temp = $fallbackTemp }
        $out = @{ cpu_temp_c = $temp; cpu_power_w = $power } | ConvertTo-Json -Compress
        [Console]::Out.WriteLine($out)
        [Console]::Out.Flush()
    }
    $computer.Close()
} catch {
    $msg = ($_.Exception.Message -replace '[\r\n]+', ' ')
    [Console]::Out.WriteLine("ERR:$msg")
    [Console]::Out.Flush()
    exit 1
}
"""


def _log_sensor(message: str) -> None:
    try:
        log_path = get_lhm_dir().parent / "sensor.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{message}\n")
    except Exception:
        pass


class CpuSensorReader:
    def __init__(self, mode: str = "app_only") -> None:
        self.mode = mode if mode in SENSOR_MODES else "app_only"
        self.last_error: str | None = None
        self._http: httpx.Client | None = None
        self._ps_proc: subprocess.Popen[str] | None = None
        self._admin_init_attempted = False

    def _init_web(self) -> None:
        if self._http is None:
            self._http = httpx.Client(timeout=0.8)

    def _init_admin_worker(self) -> bool:
        if self._ps_proc is not None and self._ps_proc.poll() is None:
            return True
        if self._admin_init_attempted:
            return False
        self._admin_init_attempted = True

        if os.name != "nt":
            self.last_error = "Modo Admin suportado apenas no Windows."
            return False
        if not is_windows_admin():
            self.last_error = "Aguardando admin (UAC)"
            _log_sensor(f"ERR: {self.last_error}")
            return False

        try:
            dll_path = ensure_lhm_dll()
        except Exception as exc:
            self.last_error = f"Falha ao obter DLL: {exc}"
            _log_sensor(f"ERR: {self.last_error}")
            return False

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        child_env = {**os.environ, "PCSTATS_LHM_DLL": str(dll_path)}
        try:
            self._ps_proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _PS_WORKER_SCRIPT,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=child_env,
                creationflags=creationflags,
            )
            line = self._ps_proc.stdout.readline().strip() if self._ps_proc.stdout else ""
            if line != "READY":
                self.last_error = line[4:] if line.startswith("ERR:") else "Helper LHM não respondeu."
                _log_sensor(f"ERR: {self.last_error}")
                self.close_admin()
                return False
            self.last_error = None
            _log_sensor(f"READY: {dll_path}")
            return True
        except Exception as exc:
            self.last_error = f"Erro ao iniciar helper LHM: {exc}"
            _log_sensor(f"ERR: {self.last_error}")
            self.close_admin()
            return False

    def read(self) -> tuple[float | None, float | None]:
        # On Linux, read native hwmon CPU temp directly without root/drivers
        if sys.platform.startswith("linux"):
            t = read_linux_cpu_temp()
            self.last_error = None if t is not None else "Sensores Linux não encontrados"
            return t, None

        if self.mode == "app_only":
            return None, None

        if self.mode == "lhm_web":
            try:
                self._init_web()
                assert self._http is not None
                resp = self._http.get(LHM_WEB_URL)
                resp.raise_for_status()
                self.last_error = None
                return parse_lhm_web_json(resp.json())
            except Exception:
                self.last_error = "LibreHardwareMonitor Web Server (8085) offline."
                return None, None

        if self.mode == "lhm_admin":
            if not self._init_admin_worker():
                return None, None
            proc = self._ps_proc
            if not proc or not proc.stdin or not proc.stdout:
                return None, None
            try:
                proc.stdin.write("READ\n")
                proc.stdin.flush()
                line = proc.stdout.readline().strip()
                if not line or line.startswith("ERR:"):
                    return None, None
                data = json.loads(line)
                temp = data.get("cpu_temp_c")
                power = data.get("cpu_power_w")
                return (
                    float(temp) if isinstance(temp, (int, float)) else None,
                    float(power) if isinstance(power, (int, float)) else None,
                )
            except Exception:
                self.close_admin()
                return None, None

        return None, None

    def close_admin(self) -> None:
        proc = self._ps_proc
        self._ps_proc = None
        if proc is None:
            return
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write("QUIT\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        self.close_admin()
        if self._http is not None:
            try:
                self._http.close()
            except Exception:
                pass
            self._http = None
