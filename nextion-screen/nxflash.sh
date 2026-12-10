#!/bin/sh
# Load a design (.tft) into a Nextion screen on a USB adapter, as Pi-Star 4 did:
#     sudo sh nxflash.sh NX4832K035.tft
# The upload is done by nextion.py (the Pi-Star 4 script, unchanged). Python is installed for it and removed again.
# Only the screen goes off: MMDVM-Display is frozen (not stopped, so Pi-Star MCP does not start another), the screen
# listener is stopped and its 15 minute job switched off, and all three are put back whatever happens.
# After a load that worked the hotspot restarts, as on Pi-Star 4: without that the screen was left refreshing.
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

say() { printf '%s\n' "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run this with sudo"
[ $# = 1 ] || die "give the design file: sudo sh nxflash.sh FILE.tft"
file=$1
case "$file" in *.tft) ;; *) die "$file is not a .tft file" ;; esac
[ -f "$file" ] || die "no file $file"
[ "$(wc -c <"$file")" -ge 100000 ] || die "$file is too small to be a screen design (a download that failed?)"
[ -f "$HERE/nextion.py" ] || die "nextion.py must be in the same folder as this script"
port=$(sed -n '/^\[Nextion\]/,/^\[/s/^Port=//p' "$INI" | tail -1 | tr -d '\r ')
[ -n "$port" ] && [ "$port" != modem ] || die "MMDVM-Display has no screen on a serial port of its own"
[ -e "$port" ] || die "no screen port $port"

say "Design: $file ($(wc -c <"$file") bytes)"
say "Screen: $MODEL on $port"
say "The screen stops for 20 to 45 minutes. Do not remove power. The radio side stays on."
say "When the load has worked the hotspot restarts by itself."
printf 'Load it now? (y/n) [n]: '
read -r answer || answer=
case "$answer" in y | Y) ;; *) die "nothing was changed" ;; esac

mkdir "$LOCK" 2>/dev/null || die "another load is running (if not: sudo rmdir $LOCK)"
added= listener= job= held= ok= started=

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
		say "The load did NOT finish. If the screen is blank or shows an update error, it is waiting for a design:"
		say "run the same command again. Details: $LOG"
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

say "Installing Python (removed again afterwards)..."
( umask 022; "$APK" update >/dev/null ) || die "cannot reach the package servers"
added=1
( umask 022; "$APK" add --virtual .nxflash python3 py3-pyserial ) >"$LOG" 2>&1 || die "Python did not install, see $LOG"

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

say "Loading. This takes a long time; progress is shown every $EVERY seconds."
started=1
setsid "$PY" -u "$HERE/nextion.py" "$file" "$port" "$MODEL" >"$LOG" 2>&1 </dev/null &
pid=$!
while kill -0 "$pid" 2>/dev/null; do
	sleep "$EVERY"
	hold_display                       # Pi-Star may have started another
	last=$(tail -c 200 "$LOG" | tr '\r' '\n' | grep . | tail -1 || true)
	say "  $last" 2>/dev/null || true
done
if wait "$pid"; then
	ok=1
	say "Done: the design is on the screen."
else
	tail -c 600 "$LOG" | tr '\r' '\n' | grep . | tail -8
	exit 1
fi
