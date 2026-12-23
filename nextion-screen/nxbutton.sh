#!/bin/sh
# The Flash page's "OK to Flash" button (Pi-Star 5): loads the screen file GIT Copy downloaded, with nxflash.sh, as
# screen-load does. Run as root through the sudo rule (see nxrules.sh). It prints one line for the screen and leaves the
# load running on its own: nxflash.sh stops the listener that started it. A load that fails later leaves its error in
# the result file, which the listener shows when it is back.
# GPL v2 or later.

umask 022
HERE=$(cd "$(dirname "$0")" && pwd)
# sudo clears the environment, so these are only for the tests
FILE=${NXB_FILE:-/home/pi-star/TGIFSpot/NX4832K035.tft}
FLASH=${NXB_FLASH:-$HERE/nxflash.sh}
LOG=${NXB_LOG:-/var/log/nxflash-button.log}
LOCK=${NXB_LOCK:-/run/nxflash.lock}
RESULT=${NXB_RESULT:-/run/nxflash.result}

fail() {
	echo "ERROR: $*"
	exit 1
}

if [ "${1:-}" = run ]; then
	echo y | sh "$FLASH" "$FILE" >"$LOG" 2>&1 && exit 0
	why=$(sed -n 's/.*\(ERROR: .*\)/\1/p' "$LOG" | tail -1)
	[ -n "$why" ] || why="ERROR: the load failed. Switch off and on"
	printf '%s\n' "$why" >"$RESULT.new" && mv "$RESULT.new" "$RESULT"
	exit 1
fi

[ ! -d "$LOCK" ] || fail "a load is already running"
[ -f "$FILE" ] || fail "no screen file. Press GIT Copy first"
[ "$(wc -c <"$FILE")" -ge 100000 ] || fail "screen file incomplete. Press GIT Copy"
[ -f "$FLASH" ] || fail "loader missing. Run Update"
rm -f "$RESULT"
setsid -f sh "$HERE/$(basename "$0")" run </dev/null >/dev/null 2>&1 || fail "cannot start the load"
echo started
