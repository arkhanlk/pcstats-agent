"""Battery, Storage S.M.A.R.T. health (SSD/NVMe/HDD), and AMD/Intel GPU readers."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import psutil

_NUM_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)")
_LHM_WEB_URL = "http://127.0.0.1:8085/data.json"
_WMI_GPU_CACHE: list[dict[str, Any]] | None = None


def collect_battery() -> dict[str, Any] | None:
    """Return battery percentage and charging status, or None on desktops without a battery."""
    try:
        if not hasattr(psutil, "sensors_battery"):
            return None
        bat = psutil.sensors_battery()
        if bat is None:
            return None
        secs_left = None
        if isinstance(bat.secsleft, (int, float)) and bat.secsleft > 0 and bat.secsleft < 86400 * 7:
            secs_left = int(bat.secsleft)
        return {
            "percent": round(float(bat.percent), 1),
            "plugged": bool(bat.power_plugged),
            "secs_left": secs_left,
        }
    except Exception:
        return None


def parse_windows_disks_json(raw_json: str) -> list[dict[str, Any]]:
    """Normalize PowerShell Get-PhysicalDisk + Get-StorageReliabilityCounter JSON."""
    if not raw_json or not raw_json.strip():
        return []
    try:
        data = json.loads(raw_json)
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []

    results: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("FriendlyName") or item.get("name") or "Disco").strip()
        media_type = str(item.get("MediaType") or "Unspecified").strip()
        health = str(item.get("HealthStatus") or "Unknown").strip()
        temp_raw = item.get("Temperature")
        wear_raw = item.get("Wear")
        size_raw = item.get("Size")
        temp_c = float(temp_raw) if isinstance(temp_raw, (int, float)) and 0 < float(temp_raw) < 120 else None
        wear_pct = int(wear_raw) if isinstance(wear_raw, (int, float)) and 0 <= float(wear_raw) <= 100 else None
        size_gb = round(float(size_raw) / (1024 ** 3), 1) if isinstance(size_raw, (int, float)) and float(size_raw) > 0 else None
        results.append(
            {
                "name": name,
                "media_type": media_type,
                "health_status": health,
                "temp_c": round(temp_c, 1) if temp_c is not None else None,
                "wear_percent": wear_pct,
                "size_gb": size_gb,
            }
        )
    return results


def _collect_linux_storage_health() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    # NVMe drives under /sys/class/nvme/nvme*
    nvme_root = Path("/sys/class/nvme")
    if nvme_root.is_dir():
        for ctrl in sorted(nvme_root.glob("nvme*")):
            try:
                model = (ctrl / "model").read_text(encoding="utf-8", errors="ignore").strip() or ctrl.name
                temp_c: float | None = None
                for temp_file in ctrl.glob("hwmon*/temp1_input"):
                    raw = temp_file.read_text(encoding="utf-8", errors="ignore").strip()
                    if raw.isdigit():
                        val = float(raw) / 1000.0
                        if 0 < val < 120:
                            temp_c = round(val, 1)
                            break
                results.append(
                    {
                        "name": model,
                        "media_type": "NVMe",
                        "health_status": "Healthy",
                        "temp_c": temp_c,
                        "wear_percent": None,
                        "size_gb": None,
                    }
                )
            except Exception:
                continue
    return results


def collect_storage_health() -> list[dict[str, Any]]:
    """Collect read-only physical drive S.M.A.R.T. health (temperature, wear, status)."""
    if sys.platform.startswith("linux"):
        return _collect_linux_storage_health()
    if os.name != "nt":
        return []

    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$out = @(Get-PhysicalDisk | ForEach-Object {"
        "  $rel = $_ | Get-StorageReliabilityCounter;"
        "  [PSCustomObject]@{"
        "    FriendlyName = $_.FriendlyName;"
        "    MediaType = [string]$_.MediaType;"
        "    HealthStatus = [string]$_.HealthStatus;"
        "    Size = $_.Size;"
        "    Temperature = if ($rel) { $rel.Temperature } else { $null };"
        "    Wear = if ($rel) { $rel.Wear } else { $null };"
        "  }"
        "});"
        "$out | ConvertTo-Json -Compress"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return parse_windows_disks_json(proc.stdout)
    except Exception:
        pass
    return []


def _parse_num(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    if not isinstance(val, str):
        return None
    m = _NUM_RE.search(val.replace(",", "."))
    return float(m.group(1)) if m else None


def parse_lhm_gpu_json(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract AMD/Intel/NVIDIA GPUs from LibreHardwareMonitor Remote Web Server data.json."""
    gpus: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        if not isinstance(node, dict):
            return
        img = str(node.get("ImageURL") or "").lower()
        text = str(node.get("Text") or "")
        is_gpu = (
            "amd" in img
            or "intel" in img
            or "gpu" in img
            or any(tok in text.lower() for tok in ("radeon", "intel(r) arc", "intel(r) uhd", "intel(r) iris", "rx "))
        )
        if is_gpu and node.get("Children"):
            load: float | None = None
            temp: float | None = None
            vram_used: float | None = None
            vram_total: float | None = None
            power_w: float | None = None
            fan_pct: float | None = None

            def walk_sensors(sn: dict[str, Any], section: str = "") -> None:
                nonlocal load, temp, vram_used, vram_total, power_w, fan_pct
                s_text = str(sn.get("Text") or "")
                s_low = s_text.lower()
                cur_sec = s_low if s_low in ("loads", "temperatures", "powers", "fans", "data", "small data") else section
                val = _parse_num(sn.get("Value"))
                if val is not None:
                    if cur_sec == "loads" and "gpu core" in s_low and load is None:
                        load = val
                    elif cur_sec == "temperatures" and ("gpu core" in s_low or "gpu package" in s_low) and temp is None:
                        temp = val
                    elif cur_sec == "powers" and ("gpu package" in s_low or "gpu core" in s_low) and power_w is None:
                        power_w = round(val, 1)
                    elif cur_sec == "fans" and fan_pct is None:
                        fan_pct = val
                    elif "data" in cur_sec and "gpu memory used" in s_low and vram_used is None:
                        vram_used = round(val, 1)
                    elif "data" in cur_sec and "gpu memory total" in s_low and vram_total is None:
                        vram_total = round(val, 1)
                for ch in sn.get("Children") or []:
                    walk_sensors(ch, cur_sec)

            walk_sensors(node)
            if load is not None or temp is not None or power_w is not None:
                gpus.append(
                    {
                        "id": len(gpus),
                        "name": text or "GPU",
                        "load": load if load is not None else 0.0,
                        "temperature": temp,
                        "vram_used_mb": vram_used,
                        "vram_total_mb": vram_total,
                        "power_w": power_w,
                        "fan_percent": fan_pct,
                    }
                )
            return

        for child in node.get("Children") or []:
            walk(child)

    walk(tree)
    return gpus


def read_lhm_web_gpus() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    try:
        with httpx.Client(timeout=1.5) as client:
            resp = client.get(_LHM_WEB_URL)
            if resp.status_code == 200:
                return parse_lhm_gpu_json(resp.json())
    except Exception:
        pass
    return []


def collect_linux_drm_gpus() -> list[dict[str, Any]]:
    """Read AMD/Intel GPUs from Linux /sys/class/drm/card*/device/ (no sudo required)."""
    if not sys.platform.startswith("linux"):
        return []
    drm_root = Path("/sys/class/drm")
    if not drm_root.is_dir():
        return []
    gpus: list[dict[str, Any]] = []
    for card in sorted(drm_root.glob("card[0-9]*")):
        dev = card / "device"
        if not dev.is_dir():
            continue
        try:
            vendor = (dev / "vendor").read_text(encoding="utf-8", errors="ignore").strip().lower()
        except Exception:
            continue
        if vendor not in ("0x1002", "0x8086"):
            continue
        vendor_name = "AMD Radeon GPU" if vendor == "0x1002" else "Intel GPU"
        load: float | None = None
        temp: float | None = None
        vram_used: float | None = None
        vram_total: float | None = None
        power_w: float | None = None

        try:
            busy_p = dev / "gpu_busy_percent"
            if busy_p.is_file():
                load = float(busy_p.read_text(encoding="utf-8").strip())
        except Exception:
            pass
        try:
            vu_p = dev / "mem_info_vram_used"
            vt_p = dev / "mem_info_vram_total"
            if vu_p.is_file() and vt_p.is_file():
                vram_used = round(float(vu_p.read_text(encoding="utf-8").strip()) / (1024 * 1024), 1)
                vram_total = round(float(vt_p.read_text(encoding="utf-8").strip()) / (1024 * 1024), 1)
        except Exception:
            pass
        for tfile in dev.glob("hwmon/hwmon*/temp1_input"):
            try:
                raw = tfile.read_text(encoding="utf-8").strip()
                if raw.isdigit():
                    val = float(raw) / 1000.0
                    if 0 < val < 130:
                        temp = round(val, 1)
                        break
            except Exception:
                continue
        for pfile in dev.glob("hwmon/hwmon*/power1_average"):
            try:
                raw = pfile.read_text(encoding="utf-8").strip()
                if raw.isdigit():
                    power_w = round(float(raw) / 1_000_000.0, 1)
                    break
            except Exception:
                continue

        gpus.append(
            {
                "id": len(gpus),
                "name": vendor_name,
                "load": load if load is not None else 0.0,
                "temperature": temp,
                "vram_used_mb": vram_used,
                "vram_total_mb": vram_total,
                "power_w": power_w,
                "fan_percent": None,
            }
        )
    return gpus


def collect_windows_wmi_gpu() -> list[dict[str, Any]]:
    """Cached fallback returning basic AMD/Intel GPU name and VRAM via CIM/WMI."""
    global _WMI_GPU_CACHE
    if _WMI_GPU_CACHE is not None:
        return _WMI_GPU_CACHE
    if os.name != "nt":
        _WMI_GPU_CACHE = []
        return _WMI_GPU_CACHE

    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "@(Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM) | ConvertTo-Json -Compress"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    results: list[dict[str, Any]] = []
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                name = str(item.get("Name") or "").strip()
                low = name.lower()
                if not name or "basic display" in low or "virtual" in low:
                    continue
                if "amd" in low or "radeon" in low or "intel" in low:
                    ram = item.get("AdapterRAM")
                    vram_mb = round(float(ram) / (1024 * 1024), 1) if isinstance(ram, (int, float)) and ram > 0 else None
                    results.append(
                        {
                            "id": len(results),
                            "name": name,
                            "load": None,
                            "temperature": None,
                            "vram_used_mb": None,
                            "vram_total_mb": vram_mb,
                            "power_w": None,
                            "fan_percent": None,
                        }
                    )
    except Exception:
        pass
    _WMI_GPU_CACHE = results
    return _WMI_GPU_CACHE
