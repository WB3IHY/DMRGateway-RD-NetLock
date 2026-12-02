#!/bin/sh
# Keeps the TGIF Nextion screen support in place on Pi-Star OS (Beta). Run as root by the nextion-screen service.
# 1. Pi-Star writes MMDVM-Display's DMRIdFile back to its own list at every boot. When it does, point it at the
#    RadioID list again (the screen needs city, state and country) and restart only the display program.
# 2. Run the screen listener, as an unprivileged user.
# GPL v2 or later.

DIR=${NX_DIR:-/home/nextion-screen}
INI=${NX_INI:-/etc/mmdvmhost/MMDVM-Display.ini}
STOCK=${NX_STOCK:-/etc/mmdvmhost/DMRIds.dat}
LOG=${NX_LOG:-/var/log/nextion-screen.log}
USER_=${NX_USER-nobody}
EVERY=${NX_EVERY:-10}
MAXLOG=${NX_MAXLOG:-1048576}
LIST=$DIR/user.csv
child=
noted=

say() { echo "$(date +%H:%M:%S) watch: $*" >>"$LOG"; }
note() { [ "$noted" = "$1" ] || say "$1"; noted=$1; }      # once, until something else happens

fix_lookup() {
	if ! head -n 1 "$LIST" 2>/dev/null | grep -q RADIO_ID; then
		note "no usable user list at $LIST: callsign and location lookup left as Pi-Star set it"
	elif grep -qxF "DMRIdFile=$STOCK" "$INI" 2>/dev/null; then
		if sed -i "s|^DMRIdFile=$STOCK\$|DMRIdFile=$LIST|" "$INI"; then
			say "set DMRIdFile to $LIST"
			noted=
			pids=$(pidof MMDVM-Display) && kill $pids && say "restarted MMDVM-Display"
		else
			note "could not change $INI"
		fi
	elif ! grep -qxF "DMRIdFile=$LIST" "$INI" 2>/dev/null; then
		note "DMRIdFile in $INI is neither Pi-Star's list nor ours: left alone"
	fi
}

run_listener() {
	[ -n "$child" ] && kill -0 "$child" 2>/dev/null && return
	if [ -n "$child" ]; then
		wait "$child"
		say "listener ended (status $?), starting it again"
	fi
	if [ -n "$USER_" ]; then
		su "$USER_" -s /bin/sh -c "exec '$DIR/nxlistener'" >>"$LOG" 2>&1 &
	else
		"$DIR/nxlistener" >>"$LOG" 2>&1 &
	fi
	child=$!
}

finish() {
	[ -n "$child" ] && kill "$child" 2>/dev/null
	say "stopped"
	exit 0
}
trap finish TERM INT

say "started"
old=$(pidof nxlistener) && kill $old && say "stopped a listener that was already running" && sleep 1

while :; do
	fix_lookup
	run_listener
	# /var/log is held in memory: keep the log small
	[ "$(wc -c <"$LOG")" -gt "$MAXLOG" ] && { : >"$LOG"; say "log emptied"; }
	sleep "$EVERY" &
	wait $!
done
