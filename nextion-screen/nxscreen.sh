#!/bin/sh
# Install or remove the TGIF Nextion screen support on Pi-Star OS (Beta).
#   sudo sh nxscreen.sh install DIR    DIR holds the built nxlistener; the user list is downloaded if needed
#   sudo sh nxscreen.sh remove
#   sh nxscreen.sh status
# GPL v2 or later.

umask 022
D=/home/nextion-screen                     # /home survives Pi-Star updates
INI=/etc/mmdvmhost/MMDVM-Display.ini
STOCK=/etc/mmdvmhost/DMRIds.dat
PERIODIC=/data/etc/periodic                # Pi-Star mounts /data/etc/NAME over /etc/NAME at boot
SCRIPTS=/home/pi-star/Scripts
GITCOPY=https://raw.githubusercontent.com/TGIF-Network/Scripts/Tagged-for-WB3IHY/gitcopy.sh
HERE=$(cd "$(dirname "$0")" && pwd)

say() { printf '%s\n' "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }
root() { [ "$(id -u)" = 0 ] || die "run this with sudo"; }

# The GIT Copy buttons run Phil's gitcopy.sh from the release he tagged for this. One already there is left alone.
get_gitcopy() {
	[ -f "$SCRIPTS/gitcopy.sh" ] && return 0
	mkdir -p "$SCRIPTS" &&
		wget -q -O "$SCRIPTS/gitcopy.sh.new" "$GITCOPY" &&
		head -n 1 "$SCRIPTS/gitcopy.sh.new" | grep -qx '#!/bin/sh' &&
		chmod 755 "$SCRIPTS/gitcopy.sh.new" && mv "$SCRIPTS/gitcopy.sh.new" "$SCRIPTS/gitcopy.sh" &&
		{ chown pi-star "$SCRIPTS" "$SCRIPTS/gitcopy.sh" 2>/dev/null || :; } && return 0
	rm -f "$SCRIPTS/gitcopy.sh.new"
	say "Note: the GIT Copy buttons need Phil's gitcopy.sh in $SCRIPTS, and it could not be downloaded."
}

do_install() {
	root
	from=$1
	[ -n "$from" ] && [ -x "$from/nxlistener" ] || die "no built nxlistener in '$from'. Nothing was changed."
	[ -d /data/etc ] && [ -f "$INI" ] || die "this does not look like Pi-Star OS (Beta). Nothing was changed."
	grep -qx 'ScreenLayout=3' "$INI" || die "the Nextion screen layout in Pi-Star is not set to 3. Nothing was changed."
	grep -qxF "DMRIdFile=$STOCK" "$INI" || grep -qxF "DMRIdFile=$D/user.csv" "$INI" ||
		die "DMRIdFile in $INI has a value this script does not expect. Nothing was changed."
	list=$from/user.csv
	[ -f "$list" ] || list=$D/user.csv
	if [ ! -f "$list" ]; then
		say "Downloading the user list..."
		list=$from/user.csv
		sh "$HERE/nxlist.sh" "$list" || die "no user list. Nothing was changed."
	fi
	head -n 1 "$list" | grep -q RADIO_ID || die "$list is not a user list with RadioID's columns. Nothing was changed."

	set -e
	mkdir -p "$D"
	chmod 755 "$D"
	install -m 755 "$from/nxlistener" "$D/nxlistener.new"
	mv "$D/nxlistener.new" "$D/nxlistener"
	if [ "$list" != "$D/user.csv" ]; then
		install -m 644 "$list" "$D/user.csv"
		[ ! -f "$from/list.checked" ] || cp -p "$from/list.checked" "$D/list.checked"
	fi
	for f in nxwatch.sh nxlist.sh nxrules.sh nxapply.sh nxwifi.sh nxgitcopy.sh nxbutton.sh nxflash.sh nxload nxscreen.sh nextion-screen.init nextion-screen.cron; do
		[ "$HERE" = "$D" ] || install -m 755 "$HERE/$f" "$D/$f"
	done
	if [ ! -d "$PERIODIC" ]; then
		# copy what is there first: this directory will hide /etc/periodic after the next boot
		mkdir -p "$PERIODIC"
		cp -a /etc/periodic/. "$PERIODIC/"
		: >"$D/made-periodic"
	fi
	mkdir -p "$PERIODIC/15min" /etc/periodic/15min
	install -m 755 "$D/nextion-screen.cron" "$PERIODIC/15min/nextion-screen"
	install -m 755 "$D/nextion-screen.cron" /etc/periodic/15min/nextion-screen
	install -m 755 "$D/nextion-screen.init" /etc/init.d/nextion-screen
	get_gitcopy
	# What the listener's user may run as root: see nxrules.sh
	NX_DIR=$D sh "$D/nxrules.sh" ||
		say "Note: the Wi-Fi scan will only list the connected network, Load and List may show nothing, and Apply Mode will not work."
	rc-update add nextion-screen default >/dev/null
	rc-service nextion-screen stop >/dev/null 2>&1 || true
	rc-service nextion-screen start >/dev/null
	say "Installed. The screen may restart once."
	[ -f "$D/dashboard.pass" ] ||
		say "For the screen's Apply Mode button, save the dashboard login: sudo sh $D/nxapply.sh password"
}

do_remove() {
	root
	rc-service nextion-screen stop >/dev/null 2>&1
	rc-update del nextion-screen default >/dev/null 2>&1
	rm -f /etc/sudoers.d/nextion-screen /etc/init.d/nextion-screen /etc/periodic/15min/nextion-screen "$PERIODIC/15min/nextion-screen"
	if [ -f "$D/made-periodic" ] && [ -z "$(find "$PERIODIC" ! -type d 2>/dev/null)" ]; then
		if grep -q ' /etc/periodic ' /proc/mounts; then umount /etc/periodic; fi
		grep -q ' /etc/periodic ' /proc/mounts || rm -rf "$PERIODIC"
	fi
	if grep -qxF "DMRIdFile=$D/user.csv" "$INI"; then
		sed -i "s|^DMRIdFile=$D/user.csv\$|DMRIdFile=$STOCK|" "$INI"
		pids=$(pidof MMDVM-Display) && kill $pids
	fi
	rm -rf "$D"
	say "Removed."
}

do_status() {
	[ -d "$D" ] || { say "Not installed."; return 1; }
	rc-service nextion-screen status
	say "listener: $(pidof nxlistener || say 'not running')"
	grep '^DMRIdFile=' "$INI"
	tail -n 15 /var/log/nextion-screen.log 2>/dev/null
}

case $1 in
install) do_install "$2" ;;
remove) do_remove ;;
status) do_status ;;
*) die "use: nxscreen.sh install DIR | remove | status" ;;
esac
