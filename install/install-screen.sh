#!/bin/sh
# Install TGIF Nextion screen support on Pi-Star 5.
# Fetches the current installer from WB3IHY/DMRGateway-RD-NetLock and runs it.
#   sudo sh install-screen.sh
set -u

URL="https://raw.githubusercontent.com/WB3IHY/DMRGateway-RD-NetLock/network-lock/install/netlock-setup.sh"

die() { echo "ERROR: $* Nothing was changed." >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run this with sudo."
[ -f /etc/pistar-os-release ] || die "this is for Pi-Star 5 only."
cd /home/pi-star || die "cannot open /home/pi-star."

new=netlock-setup.sh.new
if wget -q -O "$new" "$URL" && [ "$(tail -n 1 "$new")" = 'main "$@"' ] && sh -n "$new"; then
	mv "$new" netlock-setup.sh || die "could not save the installer."
else
	rm -f "$new"
	die "could not download the installer. Check the internet connection and try again."
fi
exec sh netlock-setup.sh screen
