#!/usr/bin/env bash
set -euo pipefail

echo "=== Desinstalando PCStats Agent (Linux) ==="

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now pcstats-agent.service 2>/dev/null || true
  rm -f "${HOME}/.config/systemd/user/pcstats-agent.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi

rm -f "${HOME}/.local/bin/pcstats-agent"
rm -rf "${HOME}/.local/share/pcstats-agent"
rm -rf "${HOME}/.config/pcstats"

echo "PCStats Agent, configuração e logs locais foram removidos."
