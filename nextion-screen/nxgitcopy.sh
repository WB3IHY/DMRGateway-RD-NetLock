#!/bin/sh
# The Flash page's GIT Copy buttons: runs Phil's gitcopy.sh, unchanged, as root through the sudo rule (see nxrules.sh).
# Its output goes back to the listener, which shows the last line on the screen. A Pi-Star update removes git, so it is
# installed again here when it is missing.
# "nxgitcopy.sh Scripts" (the Update Scripts button, and the installer) instead downloads Phil's update.sh from GitHub
# and runs that: it brings Scripts to the newest tagged release, also when Scripts is old or missing.
# GPL v2 or later.

# sudo clears the environment, so these are only for the tests
SCRIPT=${NX_GITCOPY:-/home/pi-star/Scripts/gitcopy.sh}
APK=${NX_APK:-/sbin/apk}
GIT=${NX_GIT:-git}
LIMIT=${NX_LIMIT:-300}
RC=${NX_RC:-/sbin/rc-service}
WGET=${NX_WGET:-wget}
UPDATE=https://raw.githubusercontent.com/TGIF-Network/Scripts/main/update.sh

fail() {
	echo "ERROR: $*"
	exit 1
}

case "$*" in
Scripts | 'NX4832K035 Upgrade' | 'NX4832K035 Beta' | 'NX4832K035-Beta' | 'NX4832K035-PS45' | 'NX4832K035-Original') ;;
*) fail "not a download this knows" ;;
esac
[ "$*" = Scripts ] || [ -f "$SCRIPT" ] || fail "gitcopy.sh is not installed"
if ! command -v "$GIT" >/dev/null 2>&1; then
	"$APK" add --no-cache git >/dev/null 2>&1
	command -v "$GIT" >/dev/null 2>&1 || fail "cannot install git. Internet?"
fi
# The script and everything it starts get their own process group, so that a stuck download can be stopped whole. Its
# output goes through a file: a program left behind cannot then keep the listener waiting.
out=$(mktemp) || fail "cannot make a temporary file"
new=
trap 'rm -f "$out" $new' EXIT
if [ "$*" = Scripts ]; then
	new=$(mktemp) || fail "cannot make a temporary file"
	"$WGET" -q -T 30 -O "$new" "$UPDATE" && head -n 1 "$new" | grep -qx '#!/bin/sh' || fail "download failed"
	SCRIPT=$new
	set --                          # update.sh takes a word only for testing
fi
setsid sh "$SCRIPT" "$@" >"$out" &
pid=$!
waited=0
while kill -0 "$pid" 2>/dev/null; do
	if [ "$waited" -ge "$LIMIT" ]; then
		kill -TERM "-$pid" 2>/dev/null
		sleep 2
		kill -KILL "-$pid" 2>/dev/null
		# the script stops crond while it works, and had no chance to start it again
		"$RC" crond start >/dev/null 2>&1
		cat "$out"
		fail "the download took too long"
	fi
	sleep 1
	waited=$((waited + 1))
done
wait "$pid"
status=$?
cat "$out"
exit $status
