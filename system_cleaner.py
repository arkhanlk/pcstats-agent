"""Read-only Windows reclaimable/unnecessary files scanner (NVIDIA installers, temp, caches).

Strictly read-only: uses os.scandir only, never deletes or modifies any file.
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_FILES_PER_TARGET = 5000
_WIN_USER_PATH_RE = re.compile(r"(?i)([A-Z]:\\Users\\)([^\\/:*?\"<>|\s]+)")
_POSIX_USER_PATH_RE = re.compile(r"(/(?:Users|home)/)([^/\s]+)")
_NON_PERSONAL_USERS = {"public", "default", "default user", "all users", "shared", "<user>"}


def _redact_path(path_str: str) -> str:
    def _sub_win(m: re.Match[str]) -> str:
        return m.group(0) if m.group(2).lower() in _NON_PERSONAL_USERS else f"{m.group(1)}<user>"

    def _sub_posix(m: re.Match[str]) -> str:
        return m.group(0) if m.group(2).lower() in _NON_PERSONAL_USERS else f"{m.group(1)}<user>"

    out = _WIN_USER_PATH_RE.sub(_sub_win, path_str)
    return _POSIX_USER_PATH_RE.sub(_sub_posix, out)


def _dir_size_fast(root: Path, max_files: int = MAX_FILES_PER_TARGET) -> tuple[int, int]:
    total_bytes = 0
    file_count = 0
    stack = [str(root)]
    while stack and file_count < max_files:
        cur = stack.pop()
        try:
            with os.scandir(cur) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                            file_count += 1
                            if file_count >= max_files:
                                break
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes, file_count


def get_cleanup_targets() -> list[tuple[str, Path, str]]:
    if sys.platform.startswith("linux"):
        return [
            (
                "Cache do usuário (~/.cache)",
                Path.home() / ".cache",
                "Caches de navegadores, miniaturas e apps; recriados quando necessário.",
            ),
            (
                "Temporários do sistema (/tmp)",
                Path("/tmp"),
                "Arquivos temporários que não estão em uso podem ser limpos.",
            ),
            (
                "Cache de pacotes APT",
                Path("/var/cache/apt/archives"),
                "Pacotes .deb já instalados (use 'sudo apt clean' para limpar com segurança).",
            ),
            (
                "Logs do systemd journal",
                Path("/var/log/journal"),
                "Logs antigos do sistema (use 'sudo journalctl --vacuum-time=7d').",
            ),
        ]
    if os.name != "nt":
        return []
    local_app = os.getenv("LOCALAPPDATA", "")
    temp_dir = os.getenv("TEMP", "")
    targets: list[tuple[str, Path, str]] = [
        (
            "Instaladores NVIDIA extraídos",
            Path(r"C:\NVIDIA"),
            "Seguro apagar após concluir a instalação do driver NVIDIA.",
        ),
        (
            "Cache de drivers NVIDIA (Installer2)",
            Path(r"C:\Program Files\NVIDIA Corporation\Installer2"),
            "Guarda pacotes antigos de instalação NVIDIA; remova apenas com cuidado (ex.: NVCleanstall).",
        ),
        (
            "Cache do Windows Update",
            Path(r"C:\Windows\SoftwareDistribution\Download"),
            "Baixado novamente se necessário; pode ser limpo pela Limpeza de Disco.",
        ),
        (
            "Temporários do Windows",
            Path(r"C:\Windows\Temp"),
            "Arquivos temporários do sistema fora de uso podem ser removidos.",
        ),
        (
            "Relatórios de erro (WER)",
            Path(r"C:\ProgramData\Microsoft\Windows\WER"),
            "Logs antigos de crash/erros do Windows.",
        ),
    ]
    if temp_dir:
        targets.insert(
            2,
            (
                "Temporários do usuário (%TEMP%)",
                Path(temp_dir),
                "Seguro remover arquivos que não estejam abertos por apps.",
            ),
        )
    if local_app:
        targets.append(
            (
                "Cache de Shaders NVIDIA (DXCache)",
                Path(local_app) / "NVIDIA" / "DXCache",
                "Cache recriado automaticamente pelos jogos ao abrir.",
            )
        )
        targets.append(
            (
                "Cache DirectX Shader (D3DSCache)",
                Path(local_app) / "D3DSCache",
                "Cache gráfico recriado automaticamente pelo Windows.",
            )
        )
    return targets


def scan_reclaimable_space() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    total_bytes = 0

    for name, path, note in get_cleanup_targets():
        if not path.exists():
            continue
        size_b, count = _dir_size_fast(path)
        if size_b < 1024 * 1024:  # skip tiny <1MB folders to keep UI clean
            continue
        total_bytes += size_b
        items.append(
            {
                "name": name,
                "path": _redact_path(str(path)),
                "size_mb": round(size_b / (1024 * 1024), 1),
                "file_count": count,
                "note": note,
            }
        )

    items.sort(key=lambda x: x["size_mb"], reverse=True)
    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "total_reclaimable_mb": round(total_bytes / (1024 * 1024), 1),
        "items": items,
    }
