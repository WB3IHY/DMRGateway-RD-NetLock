#!/bin/sh
# DMRGateway-RD-NetLock setup for Pi-Star OS (the Alpine based release).
#
# Builds the gateway on the hotspot, writes the network rules and installs it.
# The numbering modes and rules follow VE3RD's GWConfig.sh
# (https://github.com/ve3rd/DMRGateway-6).
#
#   sudo sh netlock-setup.sh           ask the questions, build, install
#   sudo sh netlock-setup.sh rebuild   build and install, keep the settings
#                                      (use this after a Pi-Star OS upgrade)
#   sudo sh netlock-setup.sh restore   put the stock gateway back
#   sh netlock-setup.sh config DMRGateway.ini MMDVM-Host.ini
#                                      only ask, and print the new settings
set -eu
umask 077

TESTED="20261028"                       # stock gateway versions we replace
REPO="WB3IHY/DMRGateway-RD-NetLock"
REF="${NL_REF:-network-lock}"
BIN=/usr/bin/DMRGateway
INI=/etc/dmrclients/DMRGateway.ini
HOSTINI=/etc/mmdvmhost/MMDVM-Host.ini
HOME_DIR=/home/pi-star/netlock           # on /data, survives upgrades
BUILD_DEPS="build-base mosquitto-dev gpsd-dev nlohmann-json mosquitto-clients"
NETS="1 2 4 5 6"                         # 3 was the YSF cross-over; the dashboard uses 77

say()  { printf '%s\n' "$*" >&2; }
die()  { say ""; say "ERROR: $*"; exit 1; }

ask() {     # ask "question" "default"  -> answer on stdout
	if [ -n "$2" ]; then printf '%s [%s]: ' "$1" "$2" >&2; else printf '%s: ' "$1" >&2; fi
	IFS= read -r a || die "no answer (end of input)"
	[ -n "$a" ] && printf '%s' "$a" || printf '%s' "$2"
}

yesno() {   # yesno "question" y|n  -> exit status
	while :; do
		reply=$(ask "$1 (y/n)" "$2") || exit 1
		case "$reply" in
			y|Y|yes) return 0 ;;
			n|N|no)  return 1 ;;
		esac
	done
}

secret() {  # read a password without showing it
	printf '%s: ' "$1" >&2
	stty -echo 2>/dev/null || true
	IFS= read -r a || a=""
	stty echo 2>/dev/null || true
	printf '\n' >&2
	printf '%s' "$a"
}

# ini_get FILE SECTION KEY -> raw value of the first match
ini_get() {
	awk -v s="[$2]" -v k="$3" '
		{ sub(/\r$/, "") }
		/^\[/ { on = ($0 == s) }
		on && index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }
	' "$1"
}

# Section number of the network whose address contains $2, if any.
find_net() {
	awk -v want="$2" '
		{ sub(/\r$/, "") }
		/^\[/ { n = ""; if ($0 ~ /^\[DMR Network [0-9]+\]$/) { n = $3; sub(/\]/, "", n) } }
		n != "" && /^Address=/ && index(tolower($0), want) { print n; exit }
	' "$1"
}

net_label() {
	case "$1" in
		1) echo "BrandMeister" ;;
		2) echo "DMR+" ;;
		4) echo "TGIF" ;;
		5) echo "MNet" ;;
		6) echo "another network" ;;
	esac
}

# name|address|port|address keyword
net_defaults() {
	case "$1" in
		1) echo "BrandMeister|3102.master.brandmeister.network|62031|brandmeister" ;;
		2) echo "DMR+|209.226.17.178|55555|209.226.17.178" ;;
		4) echo "TGIF_Network|tgif.network|62031|tgif.network" ;;
		5) echo "MNet|mnetdmr.com|62031|mnet" ;;
		6) echo "Network_6||62031|" ;;
	esac
}

# Ask about one network and write its section to stdout.
network_section() {
	n=$1 ini=$2 mode=$3 call=$4 dmrid=$5 hs=$6
	IFS='|' read -r name addr port word <<EOF
$(net_defaults "$n")
EOF
	old=""
	[ -n "$word" ] && old=$(find_net "$ini" "$word")
	[ -z "$old" ] && [ "$n" = 6 ] && [ -n "$(ini_get "$ini" "DMR Network 6" Address)" ] && old=6

	say ""
	def=n; [ -n "$old" ] && def=y
	yesno "Network $n: use $(net_label "$n")?" "$def" || return 0

	id="$dmrid$hs$n" pass="" opts="" loc=1
	if [ -n "$old" ]; then
		sec="DMR Network $old"
		v=$(ini_get "$ini" "$sec" Name);     [ -n "$v" ] && name=$v
		v=$(ini_get "$ini" "$sec" Address);  [ -n "$v" ] && addr=$v
		v=$(ini_get "$ini" "$sec" Port);     [ -n "$v" ] && port=$v
		v=$(ini_get "$ini" "$sec" Id);       [ -n "$v" ] && id=$v
		v=$(ini_get "$ini" "$sec" Location); [ -n "$v" ] && loc=$v
		pass=$(ini_get "$ini" "$sec" Password)
		opts=$(ini_get "$ini" "$sec" Options)
	fi
	case "$addr" in *mnet.hopto.org*) addr=mnetdmr.com ;; esac   # MNet moved

	name=$(ask "  Name (no spaces)" "$name")
	addr=$(ask "  Server address" "$addr")
	[ -n "$addr" ] || die "network $n needs a server address"
	port=$(ask "  Port" "$port")
	id=$(ask "  ID to log in with" "$id")
	if [ -n "$pass" ]; then
		new=$(secret "  Password (Enter keeps the current one)")
	else
		new=$(secret "  Password")
		[ -n "$new" ] || die "network $n needs a password"
	fi
	[ -n "$new" ] && pass="\"$new\""
	opts=$(ask "  Options line (usually empty)" "$opts")

	printf '[DMR Network %s]\nEnabled=1\nName=%s\nId=%s\nAddress=%s\nPort=%s\n' "$n" "$name" "$id" "$addr" "$port"
	printf 'Password=%s\nLocation=%s\nDebug=0\n' "$pass" "$loc"
	[ -n "$opts" ] && printf 'Options=%s\n' "$opts"

	if [ "$mode" = 8 ]; then
		printf 'TGRewrite0=2,1%s000001,2,1,999999\n' "$n"
		printf 'TGRewrite1=2,1000001,2,1000001,5599999\n'
		if [ "$n" = 1 ]; then
			printf 'PCRewrite1=2,1,2,1,9999999\n'
		else
			printf 'PCRewrite0=2,1%s000001,2,1,999999\n' "$n"
		fi
		printf 'SrcRewrite0=2,1,2,%s,9999999\n' "$call"
	else
		printf 'TGRewrite0=2,%s000001,2,1,999999\n' "$n"
		printf 'PCRewrite0=2,%s000001,2,1,999999\n' "$n"
		printf 'SrcRewrite0=2,1,2,%s,999999\n' "$call"
	fi
	# Numbers with no prefix go to network 1
	[ "$n" = 1 ] && printf 'PassAllTG=2\nPassAllPC=2\n'
	printf '\n'
}

# configure OLD_INI HOST_INI NEW_INI
configure() {
	ini=$1 host=$2 out=$3
	call=$(ini_get "$host" General Callsign)
	dmrid=$(ini_get "$host" General Id | cut -c1-7)
	[ -n "$call" ] && [ -n "$dmrid" ] || die "no Callsign and Id in $host: finish the dashboard setup first"
	say "Callsign $call, DMR ID $dmrid"

	hs=$(ask "Hotspot number, 0-9 (use 0 unless you have several)" 0)
	case "$hs" in [0-9]) ;; *) die "the hotspot number is one digit" ;; esac

	say ""
	say "Numbering mode:"
	say "  8  key 14031665 for TG 31665 on network 4"
	say "  7  key 4031665 for TG 31665 on network 4"
	mode=$(ask "Mode" 8)
	case "$mode" in 7|8) ;; *) die "the mode is 7 or 8" ;; esac

	sections="$WORK/sections"
	: > "$sections"
	for n in $NETS; do
		network_section "$n" "$ini" "$mode" "$call" "$dmrid" "$hs" >> "$sections"
	done
	chosen=$(sed -n 's/^\[DMR Network \([0-9]*\)\]$/\1/p' "$sections" | tr '\n' ' ')
	[ -n "$chosen" ] || die "no network chosen"
	case " $chosen" in
		*" 1 "*) ;;
		*) say ""; say "Note: without network 1, numbers with no prefix go nowhere." ;;
	esac
	[ "$mode" = 8 ] && case " $chosen" in
		*" 6 "*) say "Note: radios stop at 16777215, so network 6 reaches talkgroups up to 777215 only." ;;
	esac

	say ""
	say "The network lock hears one network at a time. Chosen: $chosen"
	def=$(ini_get "$ini" General StartNet)
	case " 0 $chosen" in *" $def "*) ;; *) def=${chosen%% *} ;; esac
	[ -n "$def" ] || def=${chosen%% *}
	start=$(ask "Network to start on (0 = lock off)" "$def")
	case " 0 $chosen" in *" $start "*) ;; *) die "network $start is not one of: $chosen" ;; esac

	# Keep everything else; replace sections 1,2,4,5,6 and set StartNet.
	awk -v start="$start" -v sections="$sections" '
		function put(  l) { if (done) return; while ((getline l < sections) > 0) print l; done = 1 }
		{ sub(/\r$/, "") }
		/^\[/ {
			skip = ($0 ~ /^\[DMR Network [12456]\]$/)
			if ($0 ~ /^\[DMR Network / || $0 == "[GPSD]") put()
			if (skip) next
			print
			if ($0 == "[General]") print "StartNet=" start
			next
		}
		skip || /^StartNet=/ { next }
		{ print }
		END { put() }
	' "$ini" > "$out"
	grep -q '^StartNet=' "$out" || die "no [General] section in $ini"
}

version_of() { "$1" -v 2>/dev/null | awk '/version/ { print $3; exit }'; }

preflight() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f /etc/pistar-os-release ] || die "this is not Pi-Star OS"
	[ -x "$BIN" ] || die "$BIN is missing"
	have=$(version_of "$BIN")
	case "$have" in
		"$TESTED"|"$TESTED-RD") ;;
		*) die "the installed gateway is version '$have'. This setup has only been tested
against $TESTED, so nothing was changed. Your hotspot is as it was." ;;
	esac
}

cleanup() {
	stty echo 2>/dev/null || true
	if [ "${DEPS_ADDED:-0}" = 1 ]; then
		say "Removing the compiler..."
		/sbin/apk del .netlock-build >/dev/null 2>&1 || say "Could not remove it; run: sudo apk del .netlock-build"
	fi
	[ -n "${WORK:-}" ] && rm -rf "$WORK"
}

build() {
	say ""
	say "Installing the compiler (removed again afterwards)..."
	( umask 022; /sbin/apk update >/dev/null ) || die "cannot reach the package servers"
	DEPS_ADDED=1
	( umask 022; /sbin/apk add --virtual .netlock-build $BUILD_DEPS ) >"$WORK/apk.log" 2>&1 ||
		{ tail -5 "$WORK/apk.log" >&2; die "the compiler did not install"; }

	say "Downloading the source..."
	rm -rf "$HOME_DIR/src"
	mkdir -p "$HOME_DIR/src"
	wget -q -O "$WORK/src.tar.gz" "https://codeload.github.com/$REPO/tar.gz/$REF" || die "download failed"
	tar -xzf "$WORK/src.tar.gz" -C "$HOME_DIR/src" --strip-components=1

	jobs=$(nproc)
	[ "$(awk '/^MemTotal/ { print $2 }' /proc/meminfo)" -lt 600000 ] && jobs=1
	say "Building (this can take a long time on a Pi Zero or Pi 1)..."
	started=$(date +%s)
	( cd "$HOME_DIR/src" && make -j"$jobs" \
		CFLAGS="-Os -Wall -DUSE_GPSD -DHAVE_LOG_H -std=c++0x -pthread" \
		LIBS="-lpthread -lgps -lmosquitto" ) >"$HOME_DIR/build.log" 2>&1 ||
		{ tail -15 "$HOME_DIR/build.log" >&2; die "the build failed; full log: $HOME_DIR/build.log"; }
	say "Built in $(( $(date +%s) - started )) seconds: $(version_of "$HOME_DIR/src/DMRGateway")"
}

# Replace a file in one step so a half copied one is never used.
put_file() { cp "$1" "$2.new" && chown root:root "$2.new" && chmod "$3" "$2.new" && mv "$2.new" "$2"; }

# The dashboard restarts the gateway by itself when it exits.
restart_gateway() {
	old=$(pidof DMRGateway || true)
	[ -n "$old" ] && kill $old
	i=0
	while [ $i -lt 30 ]; do
		sleep 1
		new=$(pidof DMRGateway || true)
		[ -n "$new" ] && [ "$new" != "$old" ] && return 0
		i=$((i + 1))
	done
	return 1
}

backup() {
	mkdir -p "$HOME_DIR/backup"
	case "$(version_of "$BIN")" in
		*-RD) ;;                                  # ours: keep the saved stock one
		*) cp "$BIN" "$HOME_DIR/backup/DMRGateway.stock" ;;
	esac
	[ -f "$HOME_DIR/backup/DMRGateway.ini.before" ] || cp "$INI" "$HOME_DIR/backup/DMRGateway.ini.before"
	cp "$INI" "$HOME_DIR/backup/DMRGateway.ini.$(date +%Y%m%d-%H%M%S)"
}

install_and_check() {   # $1 = new settings file, or "" to keep the current ones
	backup
	cp "$BIN" "$WORK/previous.bin"
	cp "$INI" "$WORK/previous.ini"
	: > "$WORK/gw.log"
	mosquitto_sub -h 127.0.0.1 -t dmr-gateway/log >"$WORK/gw.log" 2>/dev/null &
	sub=$!

	say "Installing and restarting the gateway..."
	[ -n "$1" ] && put_file "$1" "$INI" 644
	put_file "$HOME_DIR/src/DMRGateway" "$BIN" 755
	ok=1
	restart_gateway || ok=0
	if [ $ok = 1 ]; then
		pid=$(pidof DMRGateway)
		say "Waiting 40 seconds for the networks to log in..."
		sleep 40
		[ "$(pidof DMRGateway || true)" = "$pid" ] || ok=0
	fi
	kill $sub 2>/dev/null || true

	if [ $ok = 0 ]; then
		put_file "$WORK/previous.bin" "$BIN" 755
		put_file "$WORK/previous.ini" "$INI" 644
		restart_gateway || true
		die "the new gateway did not stay running, so the previous one and its
settings were put back."
	fi

	say ""
	failed=0
	for name in $(awk '{ sub(/\r$/, "") } /^\[/ { if (e && n != "") print n; e = 0; n = ""; d = /^\[DMR Network / }
			d && /^Enabled=1/ { e = 1 } d && /^Name=/ { n = substr($0, 6) }
			END { if (e && n != "") print n }' "$INI"); do
		if grep -qF "$name, Logged into the master successfully" "$WORK/gw.log"; then
			say "  $name: logged in"
		else
			say "  $name: NOT logged in - check its address, ID and password"
			failed=1
		fi
	done
	grep -o 'Network lock is on.*' "$WORK/gw.log" | head -1 >&2 || say "Network lock is off."
	say ""
	if [ $failed = 0 ]; then
		say "Done. The gateway is installed and running."
	else
		say "The gateway is installed and running, but not every network logged in."
	fi
	say "Do not apply changes on the dashboard before checking they keep these settings."
}

restore() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	stock="$HOME_DIR/backup/DMRGateway.stock"
	[ -f "$stock" ] || die "no saved stock gateway in $HOME_DIR/backup"
	[ "$(version_of "$stock")" = "$(version_of "$BIN" | sed 's/-RD$//')" ] ||
		die "the saved stock gateway is from a different version; nothing changed"
	put_file "$stock" "$BIN" 755
	before="$HOME_DIR/backup/DMRGateway.ini.before"
	if [ -f "$before" ] && yesno "Also restore the settings from before the first install?" y; then
		put_file "$before" "$INI" 644
	fi
	restart_gateway || die "the stock gateway is in place but did not start: reboot the hotspot"
	say "The stock gateway is back."
}

main() {
	WORK=$(mktemp -d)
	trap cleanup EXIT
	trap 'exit 1' INT TERM HUP
	case "${1:-install}" in
		config)
			[ $# = 3 ] || die "usage: config DMRGateway.ini MMDVM-Host.ini"
			configure "$2" "$3" "$WORK/new.ini"
			cat "$WORK/new.ini"
			;;
		install)
			preflight
			[ -f "$INI" ] || die "$INI is missing: set up DMR on the dashboard first"
			configure "$INI" "$HOSTINI" "$WORK/new.ini"
			say ""
			yesno "Build and install now? The hotspot drops briefly at the end." y || die "stopped; nothing changed"
			build
			install_and_check "$WORK/new.ini"
			;;
		rebuild)
			preflight
			build
			install_and_check ""
			;;
		restore)
			restore
			;;
		*)
			die "unknown command: $1 (use install, rebuild, restore or config)"
			;;
	esac
}

main "$@"
