#!/bin/sh
# The Nextion Modes page's Apply, on Pi-Star OS: the change goes through the dashboard's own web interface, so the
# screen, the dashboard and the services agree. Run as root.
#   sudo sh nxapply.sh password     ask for the dashboard login, try it, and keep it (a file only root can read)
#   sudo sh nxapply.sh forget       delete the kept login
#   nxapply.sh apply DMR DSTAR YSF P25 NXDN     each 1 (on), 0 (off) or _ (leave as it is)
# "apply" prints one line, "setallmode: ..." with the outcome, which the listener's log keeps. It never shows the
# password, and after the dashboard has refused it once it does not try again until "password" is run.
# GPL v2 or later.

umask 077
# The overrides are for the tests. Under sudo they are ignored.
[ -z "$SUDO_USER" ] || [ "$1" != apply ] || unset NX_DIR NX_CONNECT
[ -n "$NX_DIR" ] || PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=${NX_DIR:-/home/nextion-screen}
CONNECT=${NX_CONNECT:-"timeout 90 openssl s_client -quiet -connect 127.0.0.1:443"}
PASS=$D/dashboard.pass
REFUSED=$D/dashboard.refused
LOCK=$D/apply.lock
COOKIE=

result() { echo "$(date +%H:%M:%S) setallmode: $*"; }
fail() { result "FAILED: $*"; exit 0; }

# http METHOD PATH [TYPE BODY]: the whole reply. Everything sent goes down a pipe, never on a command line.
# HTTP/1.0, so that the reply comes in one piece and the connection closes after it.
http() {
	{
		printf '%s %s HTTP/1.0\r\nHost: localhost\r\nX-Requested-With: XMLHttpRequest\r\n' "$1" "$2"
		[ -z "$COOKIE" ] || printf 'Cookie: %s\r\n' "$COOKIE"
		[ -z "$3" ] || printf 'Content-Type: %s\r\n' "$3"
		printf 'Content-Length: %d\r\n\r\n%s' "${#4}" "$4"
	} | $CONNECT 2>/dev/null | tr -d '\r'
}
code_of() { printf '%s\n' "$1" | sed -n '1s/^HTTP[^ ]* \([0-9]*\).*/\1/p'; }
encode() { printf '%s' "$1" | od -An -v -tx1 | tr -d ' \n' | sed 's/../%&/g'; }

# login USER PASSWORD: 0 logged in, 1 refused, 2 too many tries, 3 no answer
login() {
	reply=$(http POST /login application/x-www-form-urlencoded "username=$(encode "$1")&password=$(encode "$2")&return_to=%2Fadmin")
	code=$(code_of "$reply")
	COOKIE=$(printf '%s\n' "$reply" | sed -n 's/^[Ss]et-[Cc]ookie: *\(__Host-pistar-[^;]*\).*/\1/p' | head -n 1)
	[ -n "$COOKIE" ] && return 0
	case $code in
	'') return 3 ;;
	429) return 2 ;;
	*) return 1 ;;
	esac
}
logout() { [ -z "$COOKIE" ] || http POST /logout >/dev/null; COOKIE=; }

do_password() {
	[ "$(id -u)" = 0 ] || [ -n "$NX_DIR" ] || { echo "ERROR: run this with sudo"; exit 1; }
	printf 'Dashboard username [pi-star]: '
	read -r user
	[ -n "$user" ] || user=pi-star
	printf 'Dashboard password (not shown): '
	stty -echo 2>/dev/null
	trap 'stty echo 2>/dev/null' EXIT INT TERM
	IFS= read -r password
	stty echo 2>/dev/null
	echo
	[ -n "$password" ] || { echo "ERROR: no password typed. Nothing was saved."; exit 1; }
	login "$user" "$password"
	case $? in
	0) ;;
	1) echo "ERROR: the dashboard refused that login. Nothing was saved."; exit 1 ;;
	2) echo "ERROR: too many wrong tries. Wait 15 minutes. Nothing was saved."; exit 1 ;;
	*) echo "ERROR: the dashboard did not answer. Nothing was saved."; exit 1 ;;
	esac
	logout
	printf '%s\n%s\n' "$user" "$password" >"$PASS.new" && mv "$PASS.new" "$PASS" && rm -f "$REFUSED" ||
		{ echo "ERROR: could not save it."; exit 1; }
	echo "Saved. The screen's Modes page can now apply changes."
}

do_apply() {
	[ $# = 5 ] || fail "wrong number of values"
	json= keys=
	for key in dmrEnable dstarEnable ysfEnable p25Enable nxdnEnable; do
		case $1 in
		0 | 1) json=$json${json:+,}"\"$key\":\"$1\""; keys="$keys $key=$1" ;;
		_) ;;
		*) fail "a value that is not 1, 0 or _" ;;
		esac
		shift
	done
	[ -n "$json" ] || { result "no mode button was touched: nothing to change"; exit 0; }
	[ -f "$PASS" ] || fail "no dashboard password saved. Run: sudo sh $D/nxapply.sh password"
	[ ! -f "$REFUSED" ] || fail "the saved password was refused earlier. Run: sudo sh $D/nxapply.sh password"
	# one at a time; a lock left by a power cut is cleared after ten minutes
	[ -z "$(find "$LOCK" -maxdepth 0 -mmin +10 2>/dev/null)" ] || rmdir "$LOCK" 2>/dev/null
	mkdir "$LOCK" 2>/dev/null || fail "an earlier Apply is still running: try again in a minute"
	trap 'logout; rmdir "$LOCK" 2>/dev/null' EXIT
	{ IFS= read -r user; IFS= read -r password; } <"$PASS"
	login "$user" "$password"
	case $? in
	0) ;;
	1) : >"$REFUSED"; fail "the dashboard refused the saved password. Run: sudo sh $D/nxapply.sh password" ;;
	2) fail "the dashboard says too many wrong logins: wait 15 minutes" ;;
	*) fail "the dashboard did not answer" ;;
	esac
	reply=$(http POST /admin/api/apply application/json "{\"radio\":{$json}}")
	code=$(code_of "$reply")
	body=$(printf '%s\n' "$reply" | sed '1,/^$/d' | tr -d '\n' | cut -c1-300)
	[ -n "$code" ] || fail "no answer to the change: check the dashboard"
	[ "$code" = 200 ] || fail "the dashboard refused$keys (answer $code): $body"
	# believe it only when the dashboard shows the new values
	now=$(http GET /admin/api/radio/settings | sed '1,/^$/d' | tr -d ' \n')
	for pair in $keys; do
		case $now in
		*"\"${pair%=*}\":\"${pair#*=}\""*) ;;
		*) fail "${pair%=*} did not change to ${pair#*=}: $body" ;;
		esac
	done
	case $(printf '%s' "$body" | tr -d ' ') in
	*'"errors":['[!]]*) result "applied$keys, BUT the dashboard reported: $body" ;;
	*) result "applied$keys" ;;
	esac
}

case $1 in
password) do_password ;;
forget) rm -f "$PASS" "$REFUSED" && echo "The dashboard login was deleted." ;;
apply) shift; do_apply "$@" ;;
*) echo "use: nxapply.sh password | forget | apply DMR DSTAR YSF P25 NXDN"; exit 2 ;;
esac
