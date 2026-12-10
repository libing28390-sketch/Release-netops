#!/usr/bin/env bash
set -euo pipefail

PORT="${NEXORA_AGENT_PORT:-17890}"
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"
SERVICE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICE_FILE="$SERVICE_DIR/nexora-terminal-agent.service"

if [[ -z "$PYTHON_BIN" || ! -x "$PYTHON_BIN" ]]; then
  echo "python3 is required" >&2
  exit 1
fi

VENV_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/nexora-terminal-agent/venv"
"$PYTHON_BIN" -m venv "$VENV_DIR"
PYTHON_BIN="$VENV_DIR/bin/python"
"$PYTHON_BIN" -m pip install 'websockets>=15,<17' 'python-socks==3.2.2'

if [[ "${NEXORA_INSTALL_WEB_RUNTIME:-0}" == "1" ]]; then
  # Kept for backwards compatibility with older deployment commands.  The
  # current Web PAM flow uses the installed system browser and Python stdlib.
  echo "Web PAM uses the installed system browser; no extra runtime is required."
fi

mkdir -p "$SERVICE_DIR"
cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=Nexora local Terminal Agent
After=network-online.target

[Service]
Type=simple
ExecStart=$PYTHON_BIN $PROJECT_ROOT/scripts/terminal_agent.py --host 127.0.0.1 --port $PORT
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable nexora-terminal-agent.service
systemctl --user restart nexora-terminal-agent.service
echo "Nexora Terminal Agent started on http://127.0.0.1:$PORT"
curl -fsS "http://127.0.0.1:$PORT/health"
