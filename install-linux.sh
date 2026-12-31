#!/usr/bin/env bash
set -euo pipefail

DEFAULT_SERVER="https://pcstats.tail2f40a5.ts.net"
REPO_URL="https://github.com/arkhanlk/pcstats-agent"
INSTALL_DIR="${HOME}/.local/share/pcstats-agent"
BIN_PATH="${HOME}/.local/bin/pcstats-agent"
CONFIG_DIR="${HOME}/.config/pcstats"
CONFIG_FILE="${CONFIG_DIR}/config.json"
SERVICE_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SERVICE_DIR}/pcstats-agent.service"

SERVER="${DEFAULT_SERVER}"
API_KEY=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server)
      SERVER="$2"
      shift 2
      ;;
    --api-key)
      API_KEY="$2"
      shift 2
      ;;
    *)
      echo "Uso: $0 [--api-key pcs_...] [--server https://...]"
      exit 1
      ;;
  esac
done

echo "=== PCStats Agent — Instalador Linux ==="

if [[ -z "${API_KEY}" ]]; then
  read -r -p "Cole sua API Key (pcs_...): " API_KEY </dev/tty
fi

if [[ -z "${API_KEY}" ]]; then
  echo "Erro: API Key obrigatória."
  exit 1
fi

mkdir -p "${CONFIG_DIR}" "${HOME}/.local/bin" "${SERVICE_DIR}"

cat > "${CONFIG_FILE}" <<EOF
{
  "server": "${SERVER%/}",
  "api_key": "${API_KEY}",
  "interval": 2.0,
  "process_interval": 15.0,
  "cpu_sensor_mode": "app_only"
}
EOF
chmod 600 "${CONFIG_FILE}"

EXEC_START=""
BIN_DOWNLOAD_URL="${REPO_URL}/releases/latest/download/pcstats-agent-linux"

echo "Tentando baixar binário pronto para Linux..."
if curl -fsSL "${BIN_DOWNLOAD_URL}" -o "${BIN_PATH}" 2>/dev/null; then
  chmod +x "${BIN_PATH}"
  EXEC_START="${BIN_PATH}"
  echo "Binário instalado em ${BIN_PATH}"
else
  echo "Binário pré-compilado não encontrado na release. Instalando via Python (.venv)..."
  command -v python3 >/dev/null 2>&1 || { echo "Erro: instale python3 e python3-venv."; exit 1; }
  mkdir -p "${INSTALL_DIR}"
  if [[ -d "${INSTALL_DIR}/.git" ]]; then
    git -C "${INSTALL_DIR}" pull --ff-only
  elif command -v git >/dev/null 2>&1; then
    rm -rf "${INSTALL_DIR}"
    git clone --depth 1 "${REPO_URL}.git" "${INSTALL_DIR}"
  else
    TMP_TAR="$(mktemp)"
    curl -fsSL "${REPO_URL}/archive/refs/heads/main.tar.gz" -o "${TMP_TAR}"
    rm -rf "${INSTALL_DIR}"
    mkdir -p "${INSTALL_DIR}"
    tar -xzf "${TMP_TAR}" --strip-components=1 -C "${INSTALL_DIR}"
    rm -f "${TMP_TAR}"
  fi
  python3 -m venv "${INSTALL_DIR}/.venv"
  "${INSTALL_DIR}/.venv/bin/pip" install --quiet --upgrade pip
  "${INSTALL_DIR}/.venv/bin/pip" install --quiet -r "${INSTALL_DIR}/requirements.txt"
  EXEC_START="${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/pcstats_agent.py"
fi

cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=PCStats Lightweight Monitoring Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${EXEC_START}
Nice=10
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
  systemctl --user daemon-reload
  systemctl --user enable --now pcstats-agent.service
  echo ""
  echo "PCStats Agent instalado e rodando em segundo plano!"
  echo "Comandos úteis:"
  echo "  systemctl --user status pcstats-agent"
  echo "  journalctl --user -u pcstats-agent -f"
  echo "  systemctl --user stop pcstats-agent"
else
  echo ""
  echo "Configuração salva! (systemd --user não está ativo nesta sessão)."
  echo "Para rodar agora: ${EXEC_START}"
fi
