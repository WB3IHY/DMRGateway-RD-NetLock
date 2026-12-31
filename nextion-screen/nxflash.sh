#!/bin/sh
# Load a design (.tft) into a Nextion screen on a USB or serial adapter:
#     sudo sh nxflash.sh NX4832K035.tft
#     sudo sh nxflash.sh --nextion-py NX4832K035.tft   the slower loader of Pi-Star 4, if the first one fails
#     sudo sh nxflash.sh --probe                        loads nothing, tests which speeds the screen takes
# The screen is asked what model it is, and the file must be for that one: the model at the start of the file's name,
# or NXF_MODEL=... when the name does not say.
# The upload is done by nxload (nxload.cpp). nextion.py is the Pi-Star 4 script, unchanged; Python is installed for
# it and removed again. It is used only when asked for.
# Pi-Star 5: only the screen goes off. MMDVM-Display is frozen (not stopped, so Pi-Star MCP does not start another), the
# screen listener is stopped and its 15 minute job switched off, and all three are put back whatever happens.
# Pi-Star 4: NextionDriver holds the screen, and MMDVMHost needs it, so the radio is off during a load. Both are stopped,
# with what would start them again (the watchdog, the MMDVMHost timer and cron), and started again if the load fails.
# After a load that worked the hotspot restarts, as on Pi-Star 4: without that the screen was left refreshing.
# A load that fails after sending began leaves a marker file, and the next nxload run sends at 115200.
# GPL v2 or later.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
OS=${NXF_OS:-}
if [ -z "$OS" ]; then
	if [ -f /etc/pistar-os-release ]; then OS=5; elif [ -f /etc/pistar-release ]; then OS=4; fi
fi
if [ "$OS" = 4 ]; then
	INI=${NXF_INI:-/etc/mmdvmhost}
else
	INI=${NXF_INI:-/etc/mmdvmhost/MMDVM-Display.ini}
fi
SYSTEMCTL=${NXF_SYSTEMCTL:-/bin/systemctl}
MOUNT=${NXF_MOUNT:-/bin/mount}
ROOT=${NXF_ROOT:-/}
# Pi-Star 4: in the order they are stopped, so that nothing starts the screen's programs again
SERVICES="pistar-watchdog.timer pistar-watchdog.service mmdvmhost.timer cron.service mmdvmhost.service nextiondriver.service"
JOB=${NXF_JOB:-/etc/periodic/15min/nextion-screen}
APK=${NXF_APK:-/sbin/apk}
RC=${NXF_RC:-/sbin/rc-service}
PY=${NXF_PY:-python3}
REBOOT=${NXF_REBOOT:-/sbin/reboot}
PROC=${NXF_PROC:-/proc}
LOG=${NXF_LOG:-/tmp/nxflash.log}
LOCK=${NXF_LOCK:-/run/nxflash.lock}
EVERY=${NXF_EVERY:-10}
LOADER=${NXF_LOADER:-$HERE/nxload}
# kept on the card, not in /tmp: it must still be there after the hotspot was switched off
MARK=${NXF_MARK:-$HERE/nxflash.failed}

say() { printf '%s\n' "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run this with sudo"
[ "$OS" = 4 ] || [ "$OS" = 5 ] || die "this is not Pi-Star"
old= probe=
case "${1:-}" in
	--nextion-py) old=1; shift ;;
	--probe) probe=1; shift ;;
esac
file=
if [ -n "$probe" ]; then
	[ $# = 0 ] || die "give nothing after --probe"
else
	[ $# = 1 ] || die "give the design file: sudo sh $HERE/nxflash.sh /full/path/to/FILE.tft"
	file=$1
	case "$file" in *.tft) ;; *) die "$file is not a .tft file" ;; esac
	[ -f "$file" ] || die "no file $file"
	[ "$(wc -c <"$file")" -ge 100000 ] || die "$file is too small to be a screen design (a download that failed?)"
fi
want=${NXF_MODEL:-}
full=
if [ -n "$file" ]; then
	base=${file##*/}
	case "$base" in NX[0-9][0-9][0-9][0-9][A-Z][0-9][0-9][0-9]*) [ -n "$want" ] || want=$(printf %.10s "$base") ;; esac
	case "$file" in /*) full=$file ;; *) full=$(cd "$(dirname "$file")" && pwd)/$base ;; esac
fi
if [ -n "$old" ]; then
	[ -f "$HERE/nextion.py" ] || die "nextion.py must be in the same folder as this script"
else
	[ -f "$LOADER" ] || die "nxload must be in the same folder as this script"
	[ -x "$LOADER" ] || chmod +x "$LOADER" 2>/dev/null || true
	case "$("$LOADER" 2>&1 || true)" in
		*"use: nxload"*) ;;
		*) die "$LOADER does not run here. Put it in your home folder and do: chmod +x $LOADER" ;;
	esac
fi
ini_port() { sed -n "/^\[$1\]/,/^\[/s/^Port=//p" "$INI" | tail -1 | tr -d '\r '; }
port=
# with NextionDriver, [Nextion] names its virtual port and the screen is on [NextionDriver]'s
[ "$OS" != 4 ] || port=$(ini_port NextionDriver)
[ -n "$port" ] || port=$(ini_port Nextion)
[ -n "$port" ] && [ "$port" != modem ] || die "no screen on a serial port of its own is set up"
[ -e "$port" ] || die "no screen port $port"
[ "$OS" != 4 ] || [ -z "$old" ] || "$PY" -c 'import serial' 2>/dev/null ||
	die "Python's serial module is missing: sudo apt install python3-serial"

slow=
[ -n "$old" ] || [ -n "$probe" ] || [ ! -f "$MARK" ] || slow=1
[ -z "$file" ] || say "Design: $file ($(wc -c <"$file") bytes)"
say "Screen port: $port"
if [ -n "$probe" ]; then
	say "The screen stops while its speeds are tested. Nothing is loaded."
	[ "$OS" != 4 ] || say "The radio is off meanwhile."
	printf 'Test it now? (y/n) [n]: '
else
	if [ -n "$old" ]; then
		say "The screen stops for 20 to 45 minutes. Do not remove power."
	elif [ -n "$slow" ]; then
		say "The last load failed, so this one is sent at 115200: the screen stops for about 20 minutes."
		say "Do not remove power."
	else
		say "The screen stops for a few minutes. Do not remove power."
	fi
	if [ "$OS" = 4 ]; then say "THE RADIO IS OFF during the load."; else say "The radio side stays on."; fi
	say "When the load has worked the hotspot restarts by itself."
	printf 'Load it now? (y/n) [n]: '
fi
read -r answer || answer=
case "$answer" in y | Y) ;; *) die "nothing was changed" ;; esac

mkdir "$LOCK" 2>/dev/null || die "another load is running (if not: sudo rmdir $LOCK)"
added= listener= job= held= ok= started= marked= stopped=

# the marker is on the card, which on Pi-Star 4 is often read-only: then it is opened for this and closed again
on_card() {
	"$@" 2>/dev/null && return 0
	[ "$OS" = 4 ] && "$MOUNT" -o remount,rw "$ROOT" 2>/dev/null || return 1
	"$@" 2>/dev/null && done_=0 || done_=1
	sync
	"$MOUNT" -o remount,ro "$ROOT" 2>/dev/null || say "The card stayed writable; a restart puts it back." || true
	return $done_
}
write_mark() { ( : >"$MARK" ) 2>/dev/null; }

# once sending has begun, remember it: cleared again by a load that works
mark_if_sending() {
	[ -n "$started" ] && [ -z "$marked" ] || return 0
	grep -q -e '^Sending ' -e 'Downloading' "$LOG" 2>/dev/null || return 0
	marked=1
	on_card write_mark || say "Could not write $MARK: give the next load after a failure by hand, at 115200" || true
}

# stop what holds the screen; called again during the load, in case something started it
hold_display() {
	if [ "$OS" = 4 ]; then
		for s in $SERVICES; do
			"$SYSTEMCTL" is-active --quiet "$s" 2>/dev/null || continue
			case " $stopped " in *" $s "*) ;; *) stopped="$stopped $s" ;; esac
			"$SYSTEMCTL" stop "$s" >/dev/null 2>&1 || say "Could not stop $s" || true
		done
		return 0
	fi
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

# a word of a command line, quoted if it has to be
word() {
	case "$1" in *[!A-Za-z0-9/._-]*) printf "'%s'" "$1" ;; *) printf %s "$1" ;; esac
}
# the whole line that loads this file, to be typed from any folder: $1 is --nextion-py or nothing
again() {
	printf '    sudo %ssh %s %s%s\n' "${NXF_MODEL:+NXF_MODEL=$NXF_MODEL }" "$(word "$HERE/nxflash.sh")" \
		"${1:+$1 }" "$(word "$full")"
}
how_to_retry() {
	say "1. Shut the hotspot down:"
	if [ "$OS" = 4 ]; then say "    sudo shutdown -h now"; else say "    sudo poweroff"; fi
	say "2. Unplug it for 10 seconds, plug it in again and log in with ssh."
	say "3. Type this line:"
	if [ -n "$old" ]; then
		again --nextion-py
		say "If it fails again, load the file from a microSD card put in the screen."
	else
		again ""
		say "If that fails too, do 1 and 2 again, then type this one (a slower loader):"
		again --nextion-py
	fi
}

# Pi-Star 4: start again what was stopped, the last one stopped first
start_again() {
	back=
	for s in $stopped; do back="$s $back"; done
	for s in $back; do
		"$SYSTEMCTL" start "$s" >/dev/null 2>&1 || say "Start it with: sudo systemctl start $s"
	done
}

cleanup() {
	rc=$?
	trap - EXIT
	set +e          # a lost terminal must not stop the putting back
	# a frozen display program is ended once thawed, and Pi-Star starts a fresh one
	for p in $held; do
		kill "$p" 2>/dev/null || true
		kill -CONT "$p" 2>/dev/null || true
	done
	# after a good load the restart brings Pi-Star 4's programs back
	[ -n "$ok" ] || start_again
	[ -z "$job" ] || chmod +x "$JOB" || true
	[ -z "$listener" ] || "$RC" nextion-screen start >/dev/null 2>&1 || say "Start the listener with: sudo rc-service nextion-screen start"
	[ -z "$added" ] || "$APK" del .nxflash >/dev/null 2>&1 || say "Remove Python with: sudo apk del .nxflash"
	rmdir "$LOCK" 2>/dev/null || true
	if [ -n "$started" ] && [ -z "$ok" ]; then
		say ""
		say "The load did NOT finish. Details: $LOG"
		how_to_retry
	fi
	# last, so that the job and the listener are back first
	if [ -n "$ok" ]; then
		say "Restarting the hotspot..."
		"$REBOOT" || { say "Restart it with: sudo reboot"; start_again; }
	fi
	exit $rc
}
trap cleanup EXIT
# a dropped SSH session or Ctrl-C must not stop a load half way
trap '' HUP INT TERM PIPE

if [ -n "$old" ] && [ "$OS" = 5 ]; then
	say "Installing Python (removed again afterwards)..."
	( umask 022; "$APK" update >/dev/null ) || die "cannot reach the package servers"
	added=1
	( umask 022; "$APK" add --virtual .nxflash python3 py3-pyserial ) >"$LOG" 2>&1 || die "Python did not install, see $LOG"
fi

if [ "$OS" = 5 ]; then
	if [ -x "$JOB" ]; then
		job=1
		chmod -x "$JOB"
	fi
	if "$RC" nextion-screen status >/dev/null 2>&1; then
		listener=1
		"$RC" nextion-screen stop >/dev/null 2>&1 || die "the screen listener would not stop"
	fi
fi
hold_display
sleep 1
! port_busy || die "another program still has $port open; nothing was sent"

# ask the screen what it is: nxload says so and, as no screen is an ASK, sends nothing
model=
if [ -z "$probe" ]; then
	found=
	if [ -x "$LOADER" ]; then
		found=$("$LOADER" "$file" "$port" ASK 2>/dev/null | sed -n 's/^Screen: \([A-Z0-9]*\).* at .*/\1/p' | head -1) || found=
	fi
	if [ -z "$found" ]; then
		# the old loader is for when nxload cannot: it checks the model itself
		if [ -z "$old" ]; then
			say "The screen did not answer. Nothing was sent."
			how_to_retry
			exit 1
		fi
		[ -n "$want" ] || die "the screen did not answer and the file name does not say what screen it is for"
		model=$want
	else
		say "The screen says it is a $found."
		[ -n "$want" ] || die "the file name does not say what screen it is for. If it is for a $found, type:
    sudo NXF_MODEL=$found sh $(word "$HERE/nxflash.sh") $(word "$full")"
		[ "$found" = "$want" ] || die "this file is for a $want, the screen is a $found: nothing was sent.
Get the $found file, then load that one."
		model=$found
	fi
fi

if [ -n "$probe" ]; then
	say "Testing the speeds. Progress is shown every $EVERY seconds."
	set -- "$LOADER" --probe "$port"
elif [ -n "$old" ]; then
	set -- "$PY" -u "$HERE/nextion.py" "$file" "$port"
	# nextion.py takes only T and K model names
	case "$model" in NX[0-9][0-9][0-9][0-9][TK][0-9][0-9][0-9]) set -- "$@" "$model" ;; esac
else
	set -- "$LOADER" "$file" "$port" "$model"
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
	[ ! -f "$MARK" ] || on_card rm -f "$MARK" || say "Could not remove $MARK" || true
	say "Done: the design is on the screen."
else
	mark_if_sending
	tail -c 600 "$LOG" | tr '\r' '\n' | grep . | tail -8
	exit 1
fi
