#!/usr/bin/env bash
# install.sh -- set up multicammer on a Raspberry Pi (Raspberry Pi OS, 64-bit).
#
# Run once, from the folder that holds multicammer.py:
#     bash install.sh
# Safe to run again later (for example after copying a new multicammer.py).
#
# What it does:
#   1. installs Python libraries and Samba (file sharing) from Raspberry Pi OS
#   2. installs ZWO's drivers for cameras, EAF focusers, EFW filter wheels and
#      CAA rotators, and their USB rules (from the INDI project's copy)
#      plus INDI, for focusers, filter wheels and rotators of other brands
#   3. installs the zwoasi Python library in a private environment
#   4. makes multicammer start at power-on and restart if it ever stops
#   5. shares the images folder so it shows up in Finder on your Mac

set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"
INDI_RAW="https://raw.githubusercontent.com/indilib/indi-3rdparty/master/libasi"

if [ "$USER_NAME" = "root" ]; then
  echo "Run this as your normal user (not with sudo); it asks for sudo itself."; exit 1
fi
if [ ! -f "$APP_DIR/multicammer.py" ]; then
  echo "multicammer.py not found next to install.sh"; exit 1
fi
ARCH="$(uname -m)"
if [ "$ARCH" != "aarch64" ]; then
  echo "This needs 64-bit Raspberry Pi OS (found $ARCH). Re-image with the 64-bit version."; exit 1
fi

echo "== 1/5  System packages"
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
  python3-venv python3-numpy python3-astropy python3-pil libusb-1.0-0 samba curl libudev1 \
  python3-gpiozero python3-lgpio indi-bin
# serial-port focusers (dialout) and the photo-camera trigger pins (gpio)
sudo usermod -aG dialout,gpio "$USER_NAME" || true

echo "== 2/5  ZWO drivers (camera, EAF, EFW, CAA) and USB rules"
TMP="$(mktemp -d)"
for LIB in ASICamera2 EAFFocuser EFWFilter CAARotator; do
  curl -fsSL "$INDI_RAW/armv8/lib$LIB.bin" -o "$TMP/lib$LIB.so"
  sudo install -m 0644 "$TMP/lib$LIB.so" "/usr/local/lib/lib$LIB.so"
done
curl -fsSL "$INDI_RAW/99-asi.rules" -o "$TMP/99-asi.rules"
sudo install -m 0644 "$TMP/99-asi.rules" /etc/udev/rules.d/99-asi.rules
sudo ldconfig
sudo udevadm control --reload-rules
sudo udevadm trigger
rm -rf "$TMP"
# Big frames (26 MP) need more USB buffer memory than Linux allows by default.
# The rule above raises it when a camera is plugged in; this makes it permanent.
CMDLINE=/boot/firmware/cmdline.txt
[ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt
if ! grep -q "usbcore.usbfs_memory_mb" "$CMDLINE"; then
  sudo sed -i '1 s/$/ usbcore.usbfs_memory_mb=1024/' "$CMDLINE"
  NEED_REBOOT=1
fi

echo "== 3/5  Python environment"
python3 -m venv --system-site-packages "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade zwoasi

echo "== 4/5  Start at power-on"
sudo tee /etc/systemd/system/multicammer.service >/dev/null <<EOF
[Unit]
Description=multicammer - extra cameras that follow the ASIAir
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/multicammer.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable multicammer.service
mkdir -p "$APP_DIR/images"

echo "== 5/5  Share the images folder (Finder: smb://$(hostname).local)"
if ! grep -q "^\[multicammer\]" /etc/samba/smb.conf; then
  sudo tee -a /etc/samba/smb.conf >/dev/null <<EOF

[multicammer]
   comment = multicammer images
   path = $APP_DIR/images
   browseable = yes
   read only = no
   guest ok = yes
   force user = $USER_NAME
EOF
fi
sudo systemctl restart smbd

sudo systemctl restart multicammer.service
echo
echo "Done."
echo "  Control page:  http://$(hostname).local:8080"
echo "  Images:        Finder > Go > Connect to Server > smb://$(hostname).local/multicammer"
echo "  Live log:      journalctl -u multicammer -f"
if [ "${NEED_REBOOT:-0}" = "1" ]; then
  echo
  echo "One-time reboot needed for the USB memory setting:  sudo reboot"
fi
