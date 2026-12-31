#!/usr/bin/env python3
"""PCStats Agent — coleta leve em background de CPU/RAM/Disco/Rede/GPU NVIDIA/Processos."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
import psutil

try:
    import pynvml  # provided by nvidia-ml-py

    _HAS_PYNVML = True
except Exception:
    pynvml = None  # type: ignore
    _HAS_PYNVML = False

try:
    from cpu_sensors import CpuSensorReader, SENSOR_MODES
except ImportError:
    from agent.cpu_sensors import CpuSensorReader, SENSOR_MODES

try:
    from system_cleaner import scan_reclaimable_space
except ImportError:
    from agent.system_cleaner import scan_reclaimable_space

try:
    from hardware_health import (
        collect_battery,
        collect_linux_drm_gpus,
        collect_storage_health,
        collect_windows_wmi_gpu,
        read_lhm_web_gpus,
    )
except ImportError:
    from agent.hardware_health import (
        collect_battery,
        collect_linux_drm_gpus,
        collect_storage_health,
        collect_windows_wmi_gpu,
        read_lhm_web_gpus,
    )


DEFAULT_SERVER_URL = "https://pcstats.tail2f40a5.ts.net"
AGENT_VERSION = "0.6.0"
CLEANUP_SCAN_INTERVAL_S = 300.0

_WIN_USER_PATH_RE = re.compile(r"(?i)([A-Z]:\\Users\\)([^\\/:*?\"<>|\s]+)")
_POSIX_USER_PATH_RE = re.compile(r"(/(?:Users|home)/)([^/\s]+)")
_NON_PERSONAL_USERS = {"public", "default", "default user", "all users", "shared", "<user>"}


def redact_user_paths(text: str | None) -> str | None:
    if not text:
        return text

    def _sub_win(m: re.Match[str]) -> str:
        name = m.group(2)
        if name.lower() in _NON_PERSONAL_USERS:
            return m.group(0)
        return f"{m.group(1)}<user>"

    def _sub_posix(m: re.Match[str]) -> str:
        name = m.group(2)
        if name.lower() in _NON_PERSONAL_USERS:
            return m.group(0)
        return f"{m.group(1)}<user>"

    out = _WIN_USER_PATH_RE.sub(_sub_win, text)
    out = _POSIX_USER_PATH_RE.sub(_sub_posix, out)
    # Also scrub exact USERPROFILE path if it lives outside C:\Users\<name>
    userprofile = os.getenv("USERPROFILE")
    if userprofile and len(userprofile) > 6:
        out = re.sub(re.escape(userprofile), r"C:\\Users\\<user>", out, flags=re.IGNORECASE)
    return out


def get_config_dir() -> Path:
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / "PCStats"
    return Path.home() / ".config" / "pcstats"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def forget_device_files() -> None:
    """Remove all local agent configuration, cached data, and logs."""
    cfg_dir = get_config_dir()
    if cfg_dir.exists():
        shutil.rmtree(cfg_dir, ignore_errors=True)


def _parse_simple_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return values


def load_agent_config(allow_dotenv: bool = True) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "server": DEFAULT_SERVER_URL,
        "api_key": "",
        "interval": 2.0,
        "process_interval": 15.0,
        "cpu_sensor_mode": "app_only",
    }
    cfg_path = get_config_path()
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update({k: v for k, v in loaded.items() if v is not None})
        except Exception:
            pass

    if cfg.get("cpu_sensor_mode") not in SENSOR_MODES:
        cfg["cpu_sensor_mode"] = "app_only"

    if allow_dotenv:
        # Fallback to local .env (PCSTATS_API_KEY / myKey and PCSTATS_SERVER / APP_BASE_URL)
        for env_candidate in (Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"):
            env_vals = _parse_simple_dotenv(env_candidate)
            if env_vals:
                if not cfg["api_key"]:
                    cfg["api_key"] = env_vals.get("PCSTATS_API_KEY") or env_vals.get("myKey") or ""
                if cfg["server"] == DEFAULT_SERVER_URL:
                    server_env = env_vals.get("PCSTATS_SERVER") or env_vals.get("APP_BASE_URL")
                    if server_env:
                        cfg["server"] = server_env
                break

    # Env vars take precedence over file defaults
    if os.getenv("PCSTATS_SERVER"):
        cfg["server"] = os.environ["PCSTATS_SERVER"]
    if os.getenv("PCSTATS_API_KEY") or os.getenv("myKey"):
        cfg["api_key"] = os.getenv("PCSTATS_API_KEY") or os.getenv("myKey") or ""
    return cfg


def save_agent_config(
    server: str = DEFAULT_SERVER_URL,
    api_key: str = "",
    interval: float = 2.0,
    process_interval: float = 15.0,
    cpu_sensor_mode: str = "app_only",
) -> Path:
    mode = cpu_sensor_mode if cpu_sensor_mode in SENSOR_MODES else "app_only"
    cfg_path = get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(
            {
                "server": server.strip().rstrip("/"),
                "api_key": api_key.strip(),
                "interval": float(interval),
                "process_interval": float(process_interval),
                "cpu_sensor_mode": mode,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return cfg_path


def set_low_priority() -> None:
    """Keep the agent imperceptible by lowering its OS scheduling priority."""
    try:
        proc = psutil.Process()
        if platform.system() == "Windows":
            proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            proc.nice(10)
    except Exception:
        pass


class GpuCollector:
    def __init__(self) -> None:
        self.available = False
        self.handles: list[Any] = []
        if not _HAS_PYNVML:
            return
        try:
            pynvml.nvmlInit()
            count = pynvml.nvmlDeviceGetCount()
            self.handles = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(count)]
            self.available = len(self.handles) > 0
        except Exception:
            self.available = False
            self.handles = []

    def close(self) -> None:
        if self.available and _HAS_PYNVML:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass

    def collect(self, cpu_sensor_mode: str = "app_only") -> list[dict[str, Any]]:
        if not self.available:
            linux_gpus = collect_linux_drm_gpus()
            if linux_gpus:
                return linux_gpus
            if cpu_sensor_mode == "lhm_web":
                lhm_gpus = read_lhm_web_gpus()
                if lhm_gpus:
                    return lhm_gpus
            return collect_windows_wmi_gpu()
        results: list[dict[str, Any]] = []
        for idx, handle in enumerate(self.handles):
            try:
                name = pynvml.nvmlDeviceGetName(handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")
                util = pynvml.nvmlDeviceGetUtilizationRates(handle)
                mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
                temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
                try:
                    power_w = round(pynvml.nvmlDeviceGetPowerUsage(handle) / 1000.0, 1)
                except Exception:
                    power_w = None
                try:
                    fan_pct = float(pynvml.nvmlDeviceGetFanSpeed(handle))
                except Exception:
                    fan_pct = None
                results.append(
                    {
                        "id": idx,
                        "name": name,
                        "load": float(util.gpu),
                        "temperature": float(temp),
                        "vram_used_mb": round(mem.used / (1024 * 1024), 1),
                        "vram_total_mb": round(mem.total / (1024 * 1024), 1),
                        "power_w": power_w,
                        "fan_percent": fan_pct,
                    }
                )
            except Exception:
                continue
        return results


def _get_cpu_model() -> str:
    proc = platform.processor()
    if proc:
        return proc
    return platform.machine() or "Unknown CPU"


_SHA256_CACHE: dict[tuple[str, int, int], str] = {}
_MAX_HASH_BYTES = 150 * 1024 * 1024  # 150 MB
_MAX_HASH_CACHE = 1024


def _hash_exe_cached(exe_path: str | None) -> str | None:
    if not exe_path:
        return None
    try:
        st = os.stat(exe_path)
        if not os.path.isfile(exe_path) or st.st_size <= 0 or st.st_size > _MAX_HASH_BYTES:
            return None
        cache_key = (exe_path, st.st_mtime_ns, st.st_size)
        cached = _SHA256_CACHE.get(cache_key)
        if cached is not None:
            return cached
        h = hashlib.sha256()
        with open(exe_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        digest = h.hexdigest()
        if len(_SHA256_CACHE) >= _MAX_HASH_CACHE:
            _SHA256_CACHE.clear()
        _SHA256_CACHE[cache_key] = digest
        return digest
    except Exception:
        return None


def _collect_net_conns_by_pid() -> dict[int, list[str]]:
    conns_by_pid: dict[int, list[str]] = {}
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError, OSError):
        return conns_by_pid
    except Exception:
        return conns_by_pid

    for c in conns:
        pid = c.pid
        raddr = getattr(c, "raddr", None)
        if not pid or not raddr:
            continue
        ip = getattr(raddr, "ip", "") or ""
        port = getattr(raddr, "port", "")
        if not ip or ip in ("127.0.0.1", "::1", "0.0.0.0", "::"):
            continue
        bucket = conns_by_pid.setdefault(int(pid), [])
        endpoint = f"{ip}:{port}"
        if endpoint not in bucket and len(bucket) < 5:
            bucket.append(endpoint)
    return conns_by_pid


def collect_processes(max_top: int | None = None) -> list[dict[str, Any]]:
    by_pid: dict[int, dict[str, Any]] = {}
    net_by_pid = _collect_net_conns_by_pid()
    attrs = [
        "pid",
        "ppid",
        "name",
        "exe",
        "cmdline",
        "cpu_percent",
        "memory_info",
        "status",
        "create_time",
    ]
    for proc in psutil.process_iter(attrs=attrs):
        try:
            info = proc.info
            pid = int(info["pid"])
            mem_info = info.get("memory_info")
            mem_mb = round(mem_info.rss / (1024 * 1024), 1) if mem_info else 0.0
            cmdline_list = info.get("cmdline") or []
            cmdline = " ".join(cmdline_list)[:512] if cmdline_list else None
            raw_exe = info.get("exe") or None
            by_pid[pid] = {
                "pid": pid,
                "ppid": int(info.get("ppid") or 0),
                "name": info.get("name") or "",
                "exe": redact_user_paths(raw_exe),
                "cmdline": redact_user_paths(cmdline),
                "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                "memory_mb": mem_mb,
                "status": info.get("status") or None,
                "create_time": info.get("create_time"),
                "sha256": _hash_exe_cached(raw_exe),
                "net_conns": net_by_pid.get(pid) or [],
            }
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        except Exception:
            continue

    if not by_pid:
        return []

    ranked = sorted(
        by_pid.values(),
        key=lambda p: (p["cpu_percent"], p["memory_mb"]),
        reverse=True,
    )
    if max_top is None:
        return ranked
    selected_pids = {p["pid"] for p in ranked[:max_top]}

    # Keep ancestor chain so the parent -> child process tree stays intact
    queue = list(selected_pids)
    while queue:
        pid = queue.pop()
        proc_item = by_pid.get(pid)
        if not proc_item:
            continue
        ppid = proc_item["ppid"]
        if ppid and ppid in by_pid and ppid not in selected_pids:
            selected_pids.add(ppid)
            queue.append(ppid)

    return [by_pid[pid] for pid in selected_pids]


class MetricsCollector:
    def __init__(self, cpu_sensor_mode: str = "app_only") -> None:
        self.gpu = GpuCollector()
        self.cpu_sensors = CpuSensorReader(mode=cpu_sensor_mode)
        self.os_info = f"{platform.system()} {platform.release()}"
        self.cpu_model = _get_cpu_model()
        self._last_net = psutil.net_io_counters()
        self._last_disk = psutil.disk_io_counters()
        self._last_time = time.monotonic()
        self._last_cleanup_scan = 0.0
        self._cached_cleanup: dict[str, Any] | None = None
        self._last_smart_scan = 0.0
        self._cached_storage_health: list[dict[str, Any]] = []
        # Prime psutil CPU counters
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(percpu=True, interval=None)
        for p in psutil.process_iter():
            try:
                p.cpu_percent(interval=None)
            except Exception:
                pass

    def set_cpu_sensor_mode(self, mode: str) -> None:
        if mode != self.cpu_sensors.mode:
            self.cpu_sensors.close()
            self.cpu_sensors = CpuSensorReader(mode=mode)

    def close(self) -> None:
        self.gpu.close()
        self.cpu_sensors.close()

    def collect_payload(self, include_processes: bool = True) -> dict[str, Any]:
        now_mono = time.monotonic()
        elapsed = max(0.001, now_mono - self._last_time)

        cpu_total = round(float(psutil.cpu_percent(interval=None)), 1)
        per_core = [round(float(x), 1) for x in psutil.cpu_percent(percpu=True, interval=None)]
        freq = psutil.cpu_freq()
        cpu_freq_mhz = round(float(freq.current), 1) if freq and freq.current else None

        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()

        net_now = psutil.net_io_counters()
        net_rx_bps = 0.0
        net_tx_bps = 0.0
        if net_now and self._last_net:
            net_rx_bps = max(0.0, (net_now.bytes_recv - self._last_net.bytes_recv) / elapsed)
            net_tx_bps = max(0.0, (net_now.bytes_sent - self._last_net.bytes_sent) / elapsed)
        self._last_net = net_now

        disk_now = psutil.disk_io_counters()
        disk_read_bps = 0.0
        disk_write_bps = 0.0
        if disk_now and self._last_disk:
            disk_read_bps = max(0.0, (disk_now.read_bytes - self._last_disk.read_bytes) / elapsed)
            disk_write_bps = max(0.0, (disk_now.write_bytes - self._last_disk.write_bytes) / elapsed)
        self._last_disk = disk_now
        self._last_time = now_mono

        partitions = []
        for part in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(part.mountpoint)
                partitions.append(
                    {
                        "device": part.device,
                        "mountpoint": part.mountpoint,
                        "fstype": part.fstype,
                        "total": usage.total,
                        "used": usage.used,
                        "percent": round(float(usage.percent), 1),
                    }
                )
            except (PermissionError, OSError):
                continue

        gpus = self.gpu.collect(self.cpu_sensors.mode)
        primary_gpu = gpus[0] if gpus else None
        cpu_temp_c, cpu_power_w = self.cpu_sensors.read()

        if self._cached_cleanup is None or (now_mono - self._last_cleanup_scan) >= CLEANUP_SCAN_INTERVAL_S:
            try:
                self._cached_cleanup = scan_reclaimable_space()
            except Exception:
                self._cached_cleanup = None
            self._last_cleanup_scan = now_mono

        if self._last_smart_scan == 0.0 or (now_mono - self._last_smart_scan) >= CLEANUP_SCAN_INTERVAL_S:
            try:
                self._cached_storage_health = collect_storage_health()
            except Exception:
                self._cached_storage_health = []
            self._last_smart_scan = now_mono

        battery = collect_battery()

        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "system": {
                "os_info": self.os_info,
                "cpu_model": self.cpu_model,
                "gpu_model": primary_gpu["name"] if primary_gpu else None,
            },
            "cpu_percent": cpu_total,
            "cpu_freq_mhz": cpu_freq_mhz,
            "cpu_temp_c": cpu_temp_c,
            "ram_percent": round(float(mem.percent), 1),
            "ram_used_gb": round(mem.used / (1024 ** 3), 2),
            "ram_total_gb": round(mem.total / (1024 ** 3), 2),
            "gpu_percent": primary_gpu["load"] if primary_gpu else None,
            "gpu_temp_c": primary_gpu["temperature"] if primary_gpu else None,
            "gpu_vram_used_mb": primary_gpu["vram_used_mb"] if primary_gpu else None,
            "gpu_vram_total_mb": primary_gpu["vram_total_mb"] if primary_gpu else None,
            "gpu_power_w": primary_gpu["power_w"] if primary_gpu else None,
            "gpu_fan_percent": primary_gpu["fan_percent"] if primary_gpu else None,
            "net_rx_bps": round(net_rx_bps, 1),
            "net_tx_bps": round(net_tx_bps, 1),
            "disk_read_bps": round(disk_read_bps, 1),
            "disk_write_bps": round(disk_write_bps, 1),
            "details": {
                "agent_version": AGENT_VERSION,
                "per_core_cpu": per_core,
                "cpu_power_w": cpu_power_w,
                "swap": {
                    "percent": round(float(swap.percent), 1),
                    "used_gb": round(swap.used / (1024 ** 3), 2),
                    "total_gb": round(swap.total / (1024 ** 3), 2),
                },
                "partitions": partitions,
                "gpus": gpus,
                "battery": battery,
                "storage_health": self._cached_storage_health,
                "cleanup_scan": self._cached_cleanup,
            },
        }
        if include_processes:
            payload["processes"] = collect_processes()
        return payload


def summarize_payload(payload: dict[str, Any]) -> str:
    gpu_str = "N/A"
    if payload.get("gpu_percent") is not None:
        gpu_str = (
            f"{payload['gpu_percent']:.0f}% | {payload.get('gpu_temp_c', '?')}°C | "
            f"{payload.get('gpu_vram_used_mb', 0):.0f}/{payload.get('gpu_vram_total_mb', 0):.0f}MB | "
            f"{payload.get('gpu_power_w', '?')}W"
        )
    procs = len(payload.get("processes") or [])
    proc_part = f" | Procs: {procs}" if procs else ""
    return (
        f"[{payload['timestamp']}] "
        f"CPU: {payload['cpu_percent']:.1f}% | "
        f"RAM: {payload['ram_percent']:.1f}% ({payload['ram_used_gb']:.1f}/{payload['ram_total_gb']:.1f}GB) | "
        f"GPU: {gpu_str}{proc_part}"
    )


class AgentWorker:
    """Reusable low-overhead background sender for both CLI and System Tray."""

    def __init__(
        self,
        server: str,
        api_key: str,
        interval: float = 2.0,
        process_interval: float = 15.0,
        cpu_sensor_mode: str = "app_only",
        include_processes: bool = True,
        on_status: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.server = server.rstrip("/")
        self.api_key = api_key
        self.interval = max(0.5, float(interval))
        self.process_interval = max(2.0, float(process_interval))
        self.cpu_sensor_mode = cpu_sensor_mode if cpu_sensor_mode in SENSOR_MODES else "app_only"
        self.include_processes = include_processes
        self.on_status = on_status

        self._stop_event = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None
        self.status: dict[str, Any] = {
            "state": "starting",  # starting | online | error | paused | stopped
            "summary": "Iniciando...",
            "sensor_status": "Desligado" if self.cpu_sensor_mode == "app_only" else "Iniciando...",
            "last_ok": None,
        }

    def update_credentials(self, server: str, api_key: str) -> None:
        self.server = server.rstrip("/")
        self.api_key = api_key

    def update_settings(self, server: str, api_key: str, cpu_sensor_mode: str) -> None:
        self.server = server.rstrip("/")
        self.api_key = api_key
        self.cpu_sensor_mode = cpu_sensor_mode if cpu_sensor_mode in SENSOR_MODES else "app_only"

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._emit(
            "paused" if self._paused else "starting",
            "Pausado" if self._paused else "Retomando...",
        )

    @property
    def paused(self) -> bool:
        return self._paused

    def _emit(self, state: str, summary: str, sensor_status: str | None = None) -> None:
        self.status["state"] = state
        self.status["summary"] = summary
        if sensor_status is not None:
            self.status["sensor_status"] = sensor_status
        if state == "online":
            self.status["last_ok"] = time.time()
        if self.on_status:
            try:
                self.on_status(dict(self.status))
            except Exception:
                pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="PCStatsAgentWorker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._emit("stopped", "Parado")

    def _run(self) -> None:
        set_low_priority()
        collector = MetricsCollector(cpu_sensor_mode=self.cpu_sensor_mode)
        last_proc_sent = 0.0
        try:
            # Brief warmup for delta counters
            self._stop_event.wait(0.6)
            with httpx.Client(timeout=10.0) as client:
                while not self._stop_event.is_set():
                    if self._paused:
                        self._stop_event.wait(0.5)
                        continue
                    collector.set_cpu_sensor_mode(self.cpu_sensor_mode)
                    now_mono = time.monotonic()
                    send_procs = self.include_processes and (
                        last_proc_sent == 0.0 or (now_mono - last_proc_sent) >= self.process_interval
                    )
                    payload = collector.collect_payload(include_processes=send_procs)
                    if send_procs:
                        last_proc_sent = now_mono

                    endpoint = self.server + "/api/ingest"
                    try:
                        resp = client.post(
                            endpoint,
                            json=payload,
                            headers={"X-API-Key": self.api_key},
                        )
                        if resp.status_code in (200, 201, 202):
                            cpu_t = f" {payload['cpu_temp_c']:.0f}°C" if payload.get("cpu_temp_c") is not None else ""
                            gpu_lbl = (
                                f" | GPU {payload['gpu_percent']:.0f}% {payload.get('gpu_temp_c', '?')}°C"
                                if payload.get("gpu_percent") is not None
                                else ""
                            )
                            if self.cpu_sensor_mode == "app_only":
                                s_status = "Desligado"
                            elif payload.get("cpu_temp_c") is not None:
                                s_status = f"Ativo ({payload['cpu_temp_c']:.0f}°C)"
                            else:
                                s_status = collector.cpu_sensors.last_error or "Sem leitura"
                            self._emit("online", f"CPU {payload['cpu_percent']:.0f}%{cpu_t}{gpu_lbl}", s_status)
                        else:
                            self._emit("error", f"HTTP {resp.status_code}")
                    except Exception as exc:
                        self._emit("error", f"Sem conexão ({exc.__class__.__name__})")

                    self._stop_event.wait(self.interval)
        finally:
            collector.close()


def main() -> int:
    set_low_priority()
    cfg = load_agent_config()

    parser = argparse.ArgumentParser(description="PCStats CLI Agent")
    parser.add_argument(
        "--server",
        default=cfg["server"],
        help="URL base da API PCStats (default: config/.env ou http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--api-key",
        default=cfg["api_key"],
        help="API Key da máquina (ou defina PCSTATS_API_KEY / myKey no .env)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(cfg.get("interval", 2.0)),
        help="Intervalo de métricas leves em segundos (default: 2.0)",
    )
    parser.add_argument(
        "--process-interval",
        type=float,
        default=float(cfg.get("process_interval", 15.0)),
        help="Intervalo de coleta de processos em segundos (default: 15.0)",
    )
    parser.add_argument(
        "--cpu-sensor-mode",
        choices=SENSOR_MODES,
        default=cfg.get("cpu_sensor_mode", "app_only"),
        help="Modo de leitura de temperatura da CPU (app_only | lhm_web | lhm_admin)",
    )
    parser.add_argument("--once", action="store_true", help="Coleta/envia uma única vez e encerra")
    parser.add_argument("--dry-run", action="store_true", help="Não envia para a API; imprime o resumo JSON")
    parser.add_argument("--no-processes", action="store_true", help="Não envia snapshot de processos")
    args = parser.parse_args()

    if not args.dry_run and not args.api_key:
        print("Erro: informe --api-key (ou defina PCSTATS_API_KEY / myKey no .env) — ou use --dry-run.")
        return 1

    collector = MetricsCollector(cpu_sensor_mode=args.cpu_sensor_mode)
    endpoint = args.server.rstrip("/") + "/api/ingest"
    interval = max(0.5, args.interval)
    proc_interval = max(2.0, args.process_interval)
    last_proc_sent = 0.0

    try:
        time.sleep(0.6)
        with httpx.Client(timeout=10.0) as client:
            while True:
                now_mono = time.monotonic()
                send_procs = (not args.no_processes) and (
                    last_proc_sent == 0.0 or (now_mono - last_proc_sent) >= proc_interval
                )
                payload = collector.collect_payload(include_processes=send_procs)
                if send_procs:
                    last_proc_sent = now_mono

                if args.dry_run:
                    print(summarize_payload(payload))
                    if args.once:
                        summary = {
                            k: v for k, v in payload.items() if k not in ("processes", "details")
                        }
                        summary["process_count"] = len(payload.get("processes") or [])
                        summary["gpu_count"] = len((payload.get("details") or {}).get("gpus") or [])
                        print(json.dumps(summary, indent=2, ensure_ascii=False))
                        break
                else:
                    try:
                        resp = client.post(
                            endpoint,
                            json=payload,
                            headers={"X-API-Key": args.api_key},
                        )
                        if resp.status_code in (200, 201, 202):
                            print(f"OK {summarize_payload(payload)}")
                        else:
                            print(f"ERRO HTTP {resp.status_code}: {resp.text[:200]}")
                    except Exception as exc:
                        print(f"ERRO de conexão: {exc}")
                    if args.once:
                        break
                time.sleep(interval)
    except KeyboardInterrupt:
        print("\nAgente encerrado.")
    finally:
        collector.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
