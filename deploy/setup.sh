#!/usr/bin/env bash
# Sets up the Pi: Python packages, the DHT11 driver, the services and the full-screen monitor.
#   bash deploy/setup.sh 4        4 is the GPIO number of the DHT11's data wire
# Safe to run again. Not tried on a real Pi yet.
set -euo pipefail

pin="${1:-}"
if ! [[ "$pin" =~ ^[0-9]+$ ]] || (( pin < 2 || pin > 27 )); then
  echo "Give the GPIO number of the DHT11's data wire, for example: bash deploy/setup.sh 4" >&2; exit 2
fi
[[ $EUID -ne 0 ]] || { echo "Run this as your normal user, without sudo." >&2; exit 2; }
folder="$(cd "$(dirname "$0")/.." && pwd)"; cd "$folder"
[[ "$folder" != *" "* ]] || { echo "Move the project to a folder without spaces in its path." >&2; exit 2; }
boot=/boot/firmware/config.txt; [[ -f $boot ]] || boot=/boot/config.txt
[[ -f $boot ]] || { echo "This does not look like a Raspberry Pi: no config.txt." >&2; exit 2; }

echo "1. Python packages"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install --quiet -e '.[pi]'

echo "2. DHT11 on GPIO $pin"
(( pin != 18 && pin != 27 )) || { echo "GPIO 18 is for the gas sensor and 27 for the buzzer. Move the DHT11's data wire." >&2; exit 2; }
# Only the DHT11's own pin: the gas sensor has a line that looks the same.
sed -i -E "/driver: dht/,/bus:/ s/^(    bus: \{type: gpio, pin: )[0-9]+/\1$pin/" config/inventory.yaml
sudo cp -n "$boot" "$boot.before-copilot" || true
if grep -q '^dtoverlay=dht11' "$boot"; then
  sudo sed -i -E "s/^dtoverlay=dht11.*/dtoverlay=dht11,gpiopin=$pin/" "$boot"
else
  printf '\n[all]\ndtoverlay=dht11,gpiopin=%s\n' "$pin" | sudo tee -a "$boot" >/dev/null
fi

echo "3. Dashboard passcode"
.venv/bin/python -c "from copilot.dev import ensure_passcode; ensure_passcode()"
chmod 600 .env

echo "4. Services"
for unit in copilot-edge@.service copilot-api.service; do
  sed -e "s|@USER@|$USER|" -e "s|@FOLDER@|$folder|" "deploy/$unit" | sudo tee "/etc/systemd/system/$unit" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable copilot-edge@flat-101 copilot-edge@flat-102 copilot-edge@flat-201 copilot-api

echo "5. Full-screen monitor when the desktop starts"
mkdir -p ~/.config/autostart
cp deploy/copilot-monitor.desktop ~/.config/autostart/

address="$(hostname -I | awk '{print $1}')"
cat <<END

Done. Stop your own DHT11 script, because two programs cannot use the pin. Then: sudo reboot

  Laptop (dashboard)   http://$address:8000/dashboard/     the passcode is in $folder/.env
  Phones (tenants)     http://$address:8000/               each needs a code: dashboard, Manager, Screens
END
