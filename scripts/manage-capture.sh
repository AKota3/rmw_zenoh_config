#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo 'Run with sudo'; exit 1; }
case "${1:-}" in
  install|update)
    install -d /usr/local/lib/zenoh-capture
    for file in zenoh-capture.sh capture-metrics.py capture_storage.py capture_processes.py capture-supervisor.py; do
      install -m 0755 "scripts/$file" "/usr/local/lib/zenoh-capture/$file"
    done
    if [[ ! -e /etc/zenoh-capture.conf ]]; then
      install -m 0644 config/zenoh-capture.conf /etc/zenoh-capture.conf
    fi
    install -m 0644 systemd/zenoh-capture.service /etc/systemd/system/zenoh-capture.service
    systemctl daemon-reload
    if [[ $1 == install ]]; then systemctl enable --now zenoh-capture.service
    elif systemctl is-active --quiet zenoh-capture.service; then systemctl restart zenoh-capture.service; fi
    ;;
  uninstall)
    systemctl disable --now zenoh-capture.service
    rm -f /etc/systemd/system/zenoh-capture.service
    systemctl daemon-reload
    # Preserve logs and configuration.
    ;;
  *) echo 'Usage: manage-capture.sh install|update|uninstall'; exit 2;;
esac
