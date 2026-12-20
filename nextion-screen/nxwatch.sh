#!/bin/sh
# Keeps the TGIF Nextion screen support in place on Pi-Star OS (Beta). Run as root by the nextion-screen service.
# 1. Pi-Star writes MMDVM-Display's DMRIdFile back to its own list at every boot. When it does, point it at the
#    RadioID list again (the screen needs city, state and country) and restart only the display program.
# 2. Run the screen listener. It opens the screen's serial port (to free a screen stuck on "hold") and then runs as an
#    unprivileged user. It is told the hotspot's ID on TGIF, for the screen's "Release TG" buttons: only that number
#    is read from the gateway settings, which also hold passwords.
# 3. Fetch the user list once a day, at a time between 04:00 and 04:59 picked at start (after Pi-Star's own
#    server has rebuilt it, and spread so hotspots do not all ask at once).
# GPL v2 or later.

umask 022
DIR=${NX_DIR:-/home/nextion-screen}
INI=${NX_INI:-/etc/mmdvmhost/MMDVM-Display.ini}
STOCK=${NX_STOCK:-/etc/mmdvmhost/DMRIds.dat}
GATEWAY=${NX_GATEWAY:-/etc/dmrclients/DMRGateway.ini}
LOG=${NX_LOG:-/var/log/nextion-screen.log}
USER_=${NX_USER-nobody}
EVERY=${NX_EVERY:-10}
MAXLOG=${NX_MAXLOG:-1048576}
LIST=$DIR/user.csv
# TGIF's saved Wi-Fi profiles, where Pi-Star 4 keeps them (beside ours in the tests)
PROFILES=${NX_PROFILES:-${NX_DIR:+$DIR/wifiprofiles.ini}}
PROFILES=${PROFILES:-/home/pi-star/TGIFSpot/profiles/wifiprofiles.ini}
# TGIF's page colors, if the user turned them on. Phil replaces this file freely, which drops the group write the
# listener needs for Color Save; the loop below gives it back.
THEMES=${NX_THEMES:-${NX_DIR:+$DIR/ColorThemes.ini}}
THEMES=${THEMES:-/home/pi-star/TGIFSpot/ColorThemes.ini}
STAMP=$DIR/list.checked
FETCH=${NX_FETCH:-$DIR/nxlist.sh}
RETRY=${NX_RETRY:-3600}
SETTLE=${NX_SETTLE:-20}                   # how long a new display program is left alone, in seconds
AT=$((400 + $(od -An -N2 -tu2 /dev/urandom) % 60))     # hour and minute, as in 0417
child=
opened=
quiet=
noted=
fetching=
tried=0

say() { echo "$(date +%H:%M:%S) watch: $*" >>"$LOG"; }
note() { [ "$noted" = "$1" ] || say "$1"; noted=$1; }      # once, until something else happens

# Whether the display program has only just started. Pi-Star restarts it when settings are applied; killing it in its
# first seconds makes Pi-Star report "failed to start" and give up on it, which leaves the screen dead.
just_started() {
	read -r up _ </proc/uptime
	for p in $(pidof MMDVM-Display); do
		stat=$(cat "/proc/$p/stat" 2>/dev/null) || continue
		set -- ${stat##*) }
		[ $((${up%.*} - ${20} / 100)) -lt "$SETTLE" ] && return 0
	done
	return 1
}

fix_lookup() {
	if ! head -n 1 "$LIST" 2>/dev/null | grep -q RADIO_ID; then
		note "no usable user list at $LIST: callsign and location lookup left as Pi-Star set it"
	elif grep -qxF "DMRIdFile=$STOCK" "$INI" 2>/dev/null; then
		just_started && return       # looked at again on the next pass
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

list_due() {
	[ -f "$LIST" ] && [ -f "$STAMP" ] || return 0
	[ $(($(date +%s) - $(date -r "$STAMP" +%s))) -ge 129600 ] && return 0     # off overnight: 36 hours old
	[ "$(date -r "$STAMP" +%Y%m%d)" != "$(date +%Y%m%d)" ] && [ "$(date +%H%M)" -ge "$AT" ]
}

fetch_list() {
	[ -n "$fetching" ] && kill -0 "$fetching" 2>/dev/null && return
	list_due || return
	now=$(date +%s)
	[ $((now - tried)) -ge "$RETRY" ] || return    # after a failure, not at once again
	tried=$now
	sh "$FETCH" "$LIST" >>"$LOG" 2>&1 &
	fetching=$!
}

# The screen's serial port from the [Nextion] section, if it is one this can write to
screen_port() {
	p=$(sed -n '/^\[Nextion\]/,/^\[[^N]/s/^Port=\([^[:space:]]*\).*/\1/p' "$INI" 2>/dev/null | head -n 1)
	[ -c "$p" ] && echo "$p"
}

# The ID of the first enabled TGIF network in the gateway settings
tgif_id() {
	awk -F= '
		function done_() { if (!found && on && tgif && id ~ /^[0-9]+$/) { print id; found = 1 } on = tgif = 0; id = "" }
		{ sub(/\r$/, "") }
		/^\[/ { done_(); net = /^\[DMR Network [0-9]+\]/ }
		net && $1 == "Enabled" { on = $2 == "1" }
		net && $1 == "Address" { tgif = tolower($2) == "tgif.network" }
		net && $1 == "Id" { id = $2 }
		END { done_() }' "$GATEWAY" 2>/dev/null
}

# The listener may not create files, so the profiles file is made here, for pi-star and the listener to read and write (it
# holds Wi-Fi passwords). A file already there is not changed inside, only its group and mode.
wifi_file() {
	top=${PROFILES%/*}
	made=
	[ -d "$top" ] || made=1
	mkdir -p "$top" || return
	[ -z "$made" ] || chown pi-star "${top%/*}" "$top" 2>/dev/null
	[ ! -L "$PROFILES" ] || { say "$PROFILES is a link: left alone"; return; }
	[ -e "$PROFILES" ] || { (umask 077; : >"$PROFILES") && { chown pi-star "$PROFILES" 2>/dev/null || :; }; }
	chmod 660 "$PROFILES"
	[ -z "$USER_" ] || chgrp "$(id -gn "$USER_")" "$PROFILES" || say "cannot give $PROFILES to $USER_"
}

# gitcopy.sh rebuilds TGIFSpot and gives all of it to pi-star, which takes the profiles file from the listener. Only a
# file that is there is changed: making folders while gitcopy.sh swaps them would break its swap.
wifi_group() {
	[ -f "$PROFILES" ] && [ ! -L "$PROFILES" ] && [ -n "$USER_" ] || return 0
	grp=$(id -g "$USER_") || return 0
	[ "$(stat -c '%g %a' "$PROFILES")" = "$grp 660" ] && return 0
	if chgrp "$grp" "$PROFILES" && chmod 660 "$PROFILES"; then
		say "gave $PROFILES back to group $grp (mode 660)"
	else
		note "cannot give $PROFILES to group $grp"
	fi
}

# Color Save writes ColorThemes.ini as the listener's group: give that back after a replaced file. Only a file that is
# there (colors on) and not a link; a file already right is not touched.
colors_file() {
	[ -f "$THEMES" ] && [ ! -L "$THEMES" ] && [ -n "$USER_" ] || return 0
	grp=$(id -g "$USER_") || return 0
	[ "$(stat -c '%g %a' "$THEMES")" = "$grp 664" ] && return 0
	if chgrp "$grp" "$THEMES" && chmod 664 "$THEMES"; then
		say "gave $THEMES back to group $grp (mode 664)"
	else
		note "cannot give $THEMES to group $grp"
	fi
}

check_logging() {
	level=$(sed -n '/^\[Log\]/,/^\[[^L]/s/^MQTTLevel=\([0-9]*\).*/\1/p' "$INI" 2>/dev/null | head -n 1)
	case $level in
	0 | [3-9]) [ -n "$quiet" ] || { say "MQTTLevel=$level in $INI hides the screen's hold: a stuck screen will not be freed"; quiet=1; } ;;
	esac
}

run_listener() {
	port=$(screen_port)
	tgif=$(tgif_id)
	# the port or the TGIF network came or changed since it was started: start again
	if [ -n "$child" ] && [ "$port $tgif" != "$opened" ] && kill -0 "$child" 2>/dev/null; then
		say "screen port or TGIF network changed (port ${port:-none}), starting the listener again"
		kill "$child"
		wait "$child"
		child=
	fi
	[ -n "$child" ] && kill -0 "$child" 2>/dev/null && return
	if [ -n "$child" ]; then
		wait "$child"
		say "listener ended (status $?), starting it again"
	fi
	opened="$port $tgif"
	[ -n "$port" ] || say "no serial port for the screen in $INI: a stuck screen will not be freed"
	"$DIR/nxlistener" -c "$LIST" ${port:+-s "$port"} ${USER_:+-u "$USER_"} ${tgif:+-r "$tgif"} >>"$LOG" 2>&1 &
	child=$!
}

finish() {
	[ -n "$child" ] && kill "$child" 2>/dev/null
	[ -n "$fetching" ] && kill "$fetching" 2>/dev/null
	say "stopped"
	exit 0
}
trap finish TERM INT

say "started"
# a Pi-Star update replaces /etc, and the sudo rule with it
[ ! -f "$DIR/nxrules.sh" ] || NX_DIR=$DIR sh "$DIR/nxrules.sh" >>"$LOG" 2>&1
wifi_file >>"$LOG" 2>&1
old=$(pidof nxlistener) && kill $old && say "stopped a listener that was already running" && sleep 1

while :; do
	fetch_list
	fix_lookup
	colors_file
	wifi_group
	check_logging
	run_listener
	# /var/log is held in memory: keep the log small
	[ "$(wc -c <"$LOG")" -gt "$MAXLOG" ] && { : >"$LOG"; say "log emptied"; }
	sleep "$EVERY" &
	wait $!
done
