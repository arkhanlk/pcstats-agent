#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi

.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt pyinstaller

.venv/bin/pyinstaller \
  --noconfirm \
  --clean \
  --onefile \
  --name pcstats-agent-linux \
  --paths "${SCRIPT_DIR}" \
  --hidden-import pynvml \
  --hidden-import cpu_sensors \
  --hidden-import system_cleaner \
  pcstats_agent.py

echo "Build Linux concluído: ${SCRIPT_DIR}/dist/pcstats-agent-linux"
