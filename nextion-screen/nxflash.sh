#!/bin/sh
# Load a design (.tft) into a Nextion screen on a USB or serial adapter:
#     sudo sh nxflash.sh NX4832K035.tft
#     sudo sh nxflash.sh --nextion-py NX4832K035.tft   the slower loader of Pi-Star 4, if the first one fails
#     sudo sh nxflash.sh --probe                        loads nothing, tests which speeds the screen takes
# The upload is done by nxload (nxload.cpp). nextion.py is the Pi-Star 4 script, unchanged; Python is installed for
# it and removed again. It is used only when asked for.
# Only the screen goes off: MMDVM-Display is frozen (not stopped, so Pi-Star MCP does not start another), the screen
# listener is stopped and its 15 minute job switched off, and all three are put back whatever happens.
# After a load that worked the hotspot restarts, as on Pi-Star 4: without that the screen was left refreshing.
# A load that fails after sending began leaves a marker file, and the next nxload run sends at 115200.
# GPL v2 or later.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
INI=${NXF_INI:-/etc/mmdvmhost/MMDVM-Display.ini}
JOB=${NXF_JOB:-/etc/periodic/15min/nextion-screen}
APK=${NXF_APK:-/sbin/apk}
RC=${NXF_RC:-/sbin/rc-service}
PY=${NXF_PY:-python3}
REBOOT=${NXF_REBOOT:-/sbin/reboot}
PROC=${NXF_PROC:-/proc}
LOG=${NXF_LOG:-/tmp/nxflash.log}
LOCK=${NXF_LOCK:-/run/nxflash.lock}
EVERY=${NXF_EVERY:-10}
MODEL=${NXF_MODEL:-NX4832K035}
LOADER=${NXF_LOADER:-$HERE/nxload}
# kept on the card, not in /tmp: it must still be there after the hotspot was switched off
MARK=${NXF_MARK:-$HERE/nxflash.failed}

say() { printf '%s\n' "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run this with sudo"
old= probe=
case "${1:-}" in
	--nextion-py) old=1; shift ;;
	--probe) probe=1; shift ;;
esac
file=
if [ -n "$probe" ]; then
	[ $# = 0 ] || die "give nothing after --probe"
else
	[ $# = 1 ] || die "give the design file: sudo sh nxflash.sh FILE.tft"
	file=$1
	case "$file" in *.tft) ;; *) die "$file is not a .tft file" ;; esac
	[ -f "$file" ] || die "no file $file"
	[ "$(wc -c <"$file")" -ge 100000 ] || die "$file is too small to be a screen design (a download that failed?)"
fi
if [ -n "$old" ]; then
	[ -f "$HERE/nextion.py" ] || die "nextion.py must be in the same folder as this script"
else
	[ -f "$LOADER" ] || die "nxload must be in the same folder as this script"
	[ -x "$LOADER" ] || chmod +x "$LOADER" 2>/dev/null || true
	case "$("$LOADER" 2>&1 || true)" in
		*"use: nxload"*) ;;
		*) die "$LOADER does not run here (in /tmp nothing may run: use your home folder)" ;;
	esac
fi
port=$(sed -n '/^\[Nextion\]/,/^\[/s/^Port=//p' "$INI" | tail -1 | tr -d '\r ')
[ -n "$port" ] && [ "$port" != modem ] || die "MMDVM-Display has no screen on a serial port of its own"
[ -e "$port" ] || die "no screen port $port"

slow=
[ -n "$old" ] || [ -n "$probe" ] || [ ! -f "$MARK" ] || slow=1
[ -z "$file" ] || say "Design: $file ($(wc -c <"$file") bytes)"
say "Screen: $MODEL on $port"
if [ -n "$probe" ]; then
	say "The screen stops while its speeds are tested. Nothing is loaded."
	printf 'Test it now? (y/n) [n]: '
else
	if [ -n "$old" ]; then
		say "The screen stops for 20 to 45 minutes. Do not remove power. The radio side stays on."
	elif [ -n "$slow" ]; then
		say "The last load failed, so this one is sent at 115200: the screen stops for about 20 minutes."
		say "Do not remove power. The radio side stays on."
	else
		say "The screen stops for a few minutes. Do not remove power. The radio side stays on."
	fi
	say "When the load has worked the hotspot restarts by itself."
	printf 'Load it now? (y/n) [n]: '
fi
read -r answer || answer=
case "$answer" in y | Y) ;; *) die "nothing was changed" ;; esac

mkdir "$LOCK" 2>/dev/null || die "another load is running (if not: sudo rmdir $LOCK)"
added= listener= job= held= ok= started= marked=

# once sending has begun, remember it: cleared again by a load that works
mark_if_sending() {
	[ -n "$started" ] && [ -z "$marked" ] || return 0
	grep -q -e '^Sending ' -e 'Downloading' "$LOG" 2>/dev/null || return 0
	marked=1
	{ : >"$MARK"; } 2>/dev/null || say "Could not write $MARK"
}

hold_display() {
	for p in $(pidof MMDVM-Display || true); do
		kill -STOP "$p" 2>/dev/null && held="$held $p"
	done
}

# is any process that is not frozen holding the port?
port_busy() {
	real=$(readlink -f "$port")
	for fd in "$PROC"/[0-9]*/fd/*; do
		[ "$(readlink "$fd" 2>/dev/null || true)" = "$real" ] || continue
		p=${fd#"$PROC"/}
		p=${p%%/*}
		case "$(sed -n 's/^State:[[:space:]]*//p' "$PROC/$p/status" 2>/dev/null)" in T*) ;; *) return 0 ;; esac
	done
	return 1
}

cleanup() {
	rc=$?
	trap - EXIT
	# a frozen display program is ended once thawed, and Pi-Star starts a fresh one
	for p in $held; do
		kill "$p" 2>/dev/null || true
		kill -CONT "$p" 2>/dev/null || true
	done
	[ -z "$job" ] || chmod +x "$JOB" || true
	[ -z "$listener" ] || "$RC" nextion-screen start >/dev/null 2>&1 || say "Start the listener with: sudo rc-service nextion-screen start"
	[ -z "$added" ] || "$APK" del .nxflash >/dev/null 2>&1 || say "Remove Python with: sudo apk del .nxflash"
	rmdir "$LOCK" 2>/dev/null || true
	if [ -n "$started" ] && [ -z "$ok" ]; then
		say ""
		say "The load did NOT finish. Switch the screen off and on (if it is powered by the hotspot, shut the"
		say "hotspot down and unplug it), then run the same command again. Details: $LOG"
		[ -n "$old" ] || say "The other loader, much slower, is: sudo sh nxflash.sh --nextion-py FILE.tft"
	fi
	# last, so that the job and the listener are back first
	if [ -n "$ok" ]; then
		say "Restarting the hotspot..."
		"$REBOOT" || say "Restart it with: sudo reboot"
	fi
	exit $rc
}
trap cleanup EXIT
# a dropped SSH session or Ctrl-C must not stop a load half way
trap '' HUP INT TERM

if [ -n "$old" ]; then
	say "Installing Python (removed again afterwards)..."
	( umask 022; "$APK" update >/dev/null ) || die "cannot reach the package servers"
	added=1
	( umask 022; "$APK" add --virtual .nxflash python3 py3-pyserial ) >"$LOG" 2>&1 || die "Python did not install, see $LOG"
fi

if [ -x "$JOB" ]; then
	job=1
	chmod -x "$JOB"
fi
if "$RC" nextion-screen status >/dev/null 2>&1; then
	listener=1
	"$RC" nextion-screen stop >/dev/null 2>&1 || die "the screen listener would not stop"
fi
hold_display
sleep 1
! port_busy || die "another program still has $port open; nothing was sent"

if [ -n "$probe" ]; then
	say "Testing the speeds. Progress is shown every $EVERY seconds."
	set -- "$LOADER" --probe "$port"
elif [ -n "$old" ]; then
	set -- "$PY" -u "$HERE/nextion.py" "$file" "$port" "$MODEL"
else
	set -- "$LOADER" "$file" "$port" "$MODEL"
	[ -z "$slow" ] || set -- "$@" --baud 115200
fi
if [ -z "$probe" ]; then
	say "Loading. Progress is shown every $EVERY seconds."
	started=1
fi
setsid "$@" >"$LOG" 2>&1 </dev/null &
pid=$!
while kill -0 "$pid" 2>/dev/null; do
	sleep "$EVERY"
	mark_if_sending
	hold_display                       # Pi-Star may have started another
	last=$(tail -c 200 "$LOG" | tr '\r' '\n' | grep . | tail -1 || true)
	say "  $last" 2>/dev/null || true
done
if [ -n "$probe" ]; then
	wait "$pid" && rc=0 || rc=$?
	cat "$LOG"
	exit $rc
fi
if wait "$pid"; then
	ok=1
	rm -f "$MARK" || say "Could not remove $MARK"
	say "Done: the design is on the screen."
else
	mark_if_sending
	tail -c 600 "$LOG" | tr '\r' '\n' | grep . | tail -8
	exit 1
fi
