#!/bin/sh
# DMRGateway-RD-NetLock setup for Pi-Star OS (the Alpine based release).
#
# Set up your DMR networks (server, ID, password) on the dashboard first. This
# script builds the gateway on the hotspot, gives each network a dialing prefix,
# sets the network the lock starts on, and installs it. It never asks for or
# changes passwords, and does not add or remove networks.
#
# The numbering modes and rules follow VE3RD's GWConfig.sh
# (https://github.com/ve3rd/DMRGateway-6).
#
#   sudo sh netlock-setup.sh           ask the questions, build, install
#   sudo sh netlock-setup.sh rebuild   build and install, keep the settings
#   sudo sh netlock-setup.sh reinstall the same, but use the gateway built last
#                                      time if nothing has changed
#   sudo sh netlock-setup.sh settings  ask the questions, change only settings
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

# ini_get FILE SECTION KEY -> raw value of the first match
ini_get() {
	awk -v s="[$2]" -v k="$3" '
		{ sub(/\r$/, "") }
		/^\[/ { on = ($0 == s) }
		on && index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }
	' "$1"
}

# The enabled DMR networks, one section number a line, in file order. Numbers
# from 70 up are the dashboard's own cross-mode links.
networks() {
	awk '
		function out() { if (n != "" && n < 70 && on) print n }
		{ sub(/\r$/, "") }
		/^\[/ { out(); n = ""; on = 0
			if ($0 ~ /^\[DMR Network [0-9]+\]$/) { n = $3; sub(/\]/, "", n); n += 0 } }
		/^Enabled=1/ { on = 1 }
		END { out() }
	' "$1"
}

# The dialing prefix a network's rules use now, as "mode prefix".
current_prefix() {
	awk -v s="[DMR Network $2]" '
		{ sub(/\r$/, "") }
		/^\[/ { on = ($0 == s) }
		on && /^TGRewrite[0-9]*=2,1[1-6]000001,2,1,/ { split($0, a, ","); print 8, substr(a[2], 2, 1); exit }
		on && /^TGRewrite[0-9]*=2,[1-9]000001,2,1,/  { split($0, a, ","); print 7, substr(a[2], 1, 1); exit }
	' "$1"
}

# Does a network take plain numbers now (raw mode)?
is_raw() {
	awk -v s="[DMR Network $2]" '
		{ sub(/\r$/, "") }
		/^\[/ { on = ($0 == s) }
		on && /^TGRewrite[0-9]*=2,1,2,1,999999$/ { f = 1 }
		END { exit !f }
	' "$1"
}

# The usual prefix for a well known server.
usual_prefix() {
	case "$(printf '%s' "$1" | tr 'A-Z' 'a-z')" in
		*brandmeister*) echo 1 ;;
		*dmrplus*|*ipsc2*|209.226.17.178) echo 2 ;;
		*tgif*) echo 4 ;;
		*mnet*) echo 5 ;;
	esac
}

# A starting name for a network that has none, from its server address.
suggest_name() {
	case "$1" in
		*brandmeister*) echo BrandMeister ;;
		*tgif*) echo TGIF_Network ;;
		*mnet*) echo MNet ;;
		*) echo "Network_$2" ;;
	esac
}

# The rules for one network: mode, prefix, section number, callsign,
# whether it is the raw one (1/0), whether any network is raw (1/0).
rules() {
	if [ "$5" = 1 ]; then
		# Raw: plain numbers, not translated, in place of a prefix
		printf 'TGRewrite0=2,1,2,1,999999\n'
		if [ "$1" = 8 ]; then
			printf 'TGRewrite1=2,1000001,2,1000001,5599999\n'
			printf 'PCRewrite0=2,1,2,1,9999999\n'
		else
			printf 'PCRewrite0=2,1,2,1,999999\n'    # longer numbers are prefixes here
		fi
		printf 'SrcRewrite0=2,1,2,%s,9999999\n' "$4"
	elif [ "$1" = 8 ]; then
		printf 'TGRewrite0=2,1%s000001,2,1,999999\n' "$2"
		printf 'TGRewrite1=2,1000001,2,1000001,5599999\n'
		if [ "$3" = 1 ] && [ "$6" = 0 ]; then
			printf 'PCRewrite1=2,1,2,1,9999999\n'      # the main network takes other private calls
		else
			printf 'PCRewrite0=2,1%s000001,2,1,999999\n' "$2"
		fi
		printf 'SrcRewrite0=2,1,2,%s,9999999\n' "$4"
	else
		printf 'TGRewrite0=2,%s000001,2,1,999999\n' "$2"
		printf 'PCRewrite0=2,%s000001,2,1,999999\n' "$2"
		printf 'SrcRewrite0=2,1,2,%s,999999\n' "$4"
	fi
}

# configure OLD_INI HOST_INI NEW_INI
configure() {
	ini=$1 host=$2 out=$3
	call=$(ini_get "$host" General Callsign)
	[ -n "$call" ] || die "no Callsign in $host: finish the dashboard setup first"
	nets=$(networks "$ini")
	[ -n "$nets" ] || die "no DMR network is enabled: set up your networks on the dashboard first"

	say "Your DMR networks, as set up on the dashboard:"
	defmode=8
	for n in $nets; do
		name=$(ini_get "$ini" "DMR Network $n" Name)
		say "  $n  ${name:-(no name)}  $(ini_get "$ini" "DMR Network $n" Address)"
		case "$(current_prefix "$ini" "$n")" in "7 "*) defmode=7 ;; esac
	done

	say ""
	say "Numbering mode:"
	say "  8  key 14031665 for TG 31665 on the network with prefix 4 (prefixes 1-6)"
	say "  7  key 4031665 for TG 31665 on the network with prefix 4 (prefixes 1-9)"
	mode=$(ask "Mode" "$defmode")
	case "$mode" in 8) max=6 ;; 7) max=9 ;; *) die "the mode is 7 or 8" ;; esac

	say ""
	say "Give each network a prefix. Its rewrite rules are replaced (catch-all"
	say "PassAll lines are kept). Answer - to leave a network exactly as it is."

	: > "$WORK/choices"          # section number|prefix|name
	used=" "
	for n in $nets; do
		sec="DMR Network $n"
		name=$(ini_get "$ini" "$sec" Name)
		addr=$(ini_get "$ini" "$sec" Address)
		cur=$(current_prefix "$ini" "$n")
		def=${cur#* }
		[ -n "$def" ] || def=$(usual_prefix "$addr")
		# A raw network has no prefix in its rules: still offer it one
		if [ -z "$def" ] && is_raw "$ini" "$n"; then
			for d in 1 2 3 4 5 6; do case "$used" in *" $d "*) ;; *) def=$d; break ;; esac; done
		fi
		case "$def" in [1-9]) ;; *) def=- ;; esac
		[ "$def" != - ] && [ "$def" -gt "$max" ] && def=-
		case "$used" in *" $def "*) def=- ;; esac

		say ""
		while :; do
			p=$(ask "Prefix for ${name:-$addr}" "$def") || exit 1
			case "$p" in
				-) break ;;
				[1-9]) ;;
				*) say "  One digit, or - to leave it alone."; continue ;;
			esac
			[ "$p" -le "$max" ] || { say "  Mode $mode has prefixes 1-$max only."; continue; }
			case "$used" in *" $p "*) say "  Prefix $p is already taken."; continue ;; esac
			break
		done
		if [ "$p" != - ]; then
			used="$used$p "
			# StartNet finds a network by name, so each one needs a name
			if [ -z "$name" ]; then
				name=$(ask "  This network has no name. Name it" "$(suggest_name "$addr" "$p")")
				name=$(printf '%s' "$name" | tr -c 'A-Za-z0-9_+.-' '_')
			fi
		fi
		printf '%s|%s|%s\n' "$n" "$p" "$name" >> "$WORK/choices"
	done
	[ "$used" != " " ] || die "no network was given a prefix; nothing to do"
	[ -z "$(cut -d'|' -f3 "$WORK/choices" | grep . | tr 'A-Z' 'a-z' | sort | uniq -d)" ] ||
		die "two networks have the same name: rename one on the dashboard or in this setup"

	say ""
	say "Raw mode: one network can take plain talkgroup numbers, with no prefix and"
	say "no translation. The others keep their prefixes."
	rawdef=0
	while IFS='|' read -r n p name; do
		[ "$p" = - ] && continue
		say "  $p  $name"
		is_raw "$ini" "$n" && rawdef=$p
	done < "$WORK/choices"
	while :; do
		raw=$(ask "Which one runs raw (0 = none)" "$rawdef") || exit 1
		[ "$raw" = 0 ] && break
		[ -n "$(awk -F'|' -v p="$raw" '$2 == p { print 1; exit }' "$WORK/choices")" ] && break
		say "  No network has prefix $raw."
	done
	hasraw=0
	if [ "$raw" != 0 ]; then
		hasraw=1
		say "  Plain numbers, group and private, now go to that network."
		[ "$mode" = 7 ] && say "  In mode 7 this covers private calls up to 6 digits only."
	fi
	while IFS='|' read -r n p name; do
		if [ "$p" = - ] && is_raw "$ini" "$n"; then
			say "  Note: ${name:-network $n} is being left alone and keeps its raw rules."
		fi
	done < "$WORK/choices"

	say ""
	say "The network lock hears one network at a time. Which should it start on?"
	current=$(ini_get "$ini" General StartNet)
	def=""
	while IFS='|' read -r n p name; do
		[ "$p" = - ] && continue
		say "  $p  $name"
		[ -n "$def" ] || def=$p
		[ "$current" = "$name" ] && def=$p
	done < "$WORK/choices"
	[ "$current" = 0 ] && def=0
	start=$(ask "Start on prefix (0 = lock off)" "$def")
	startname=0
	if [ "$start" != 0 ]; then
		startname=$(awk -F'|' -v p="$start" '$2 == p { print $3; exit }' "$WORK/choices")
		[ -n "$startname" ] || die "no network has prefix $start"
	fi

	# The rules to write, one file for each chosen network
	while IFS='|' read -r n p name; do
		[ "$p" = - ] && continue
		israw=0
		[ "$p" = "$raw" ] && israw=1
		rules "$mode" "$p" "$n" "$call" "$israw" "$hasraw" > "$WORK/rules.$n"
		# The main network takes numbers that no prefix claims
		if [ "$n" = 1 ] && ! awk '{ sub(/\r$/, "") } /^\[/ { on = ($0 == "[DMR Network 1]") }
				on && /^PassAll/ { f = 1 } END { exit !f }' "$ini"; then
			printf 'PassAllTG=2\nPassAllPC=2\n' >> "$WORK/rules.$n"
		fi
		printf '%s\n' "$name" > "$WORK/name.$n"
	done < "$WORK/choices"

	# Edit in place: only the chosen sections' rules, missing names, and StartNet
	START="$startname" WORK="$WORK" awk '
		function finish(  f, l) {
			if (n != "") {
				if (!named) { f = ENVIRON["WORK"] "/name." n; if ((getline l < f) > 0) print "Name=" l; close(f) }
				f = ENVIRON["WORK"] "/rules." n
				while ((getline l < f) > 0) print l
				close(f)
				print ""
				n = ""
			}
		}
		{ sub(/\r$/, "") }
		/^\[/ {
			finish()
			if ($0 ~ /^\[DMR Network [0-9]+\]$/) {
				x = $3; sub(/\]/, "", x)
				f = ENVIRON["WORK"] "/rules." (x + 0)
				if ((getline l < f) > 0) { n = x + 0; named = 0 }
				close(f)
			}
			print
			if ($0 == "[General]") print "StartNet=" ENVIRON["START"]
			next
		}
		/^StartNet=/ { next }
		n != "" && /^(TG|PC|Type|Src|Id|TGDyn)Rewrite[0-9]*=/ { next }
		n != "" && /^$/ { next }
		n != "" && /^Name=./ { named = 1 }
		n != "" && /^Name=$/ { next }
		{ print }
		END { finish() }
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
	say "Checking that the gateway is running..."
	check_running
}

# The same process a few seconds apart: neither stopped nor restarting over and over.
check_running() {
	first=$(pidof DMRGateway || true)
	[ -n "$first" ] || die "DMRGateway is not running, so nothing was changed.
This usually means DMR is not set to go through the gateway. Set that up on the
dashboard, check that you can talk through it, then run this again."
	sleep 10
	[ "$(pidof DMRGateway || true)" = "$first" ] || die "DMRGateway stopped or restarted while being checked, so nothing was
changed. It has to run steadily before it is replaced. Check your DMR settings
on the dashboard, wait a minute, then run this again."
}

# Whether a gateway is running now, in words.
gateway_state() {
	first=$(pidof DMRGateway || true)
	sleep 5
	if [ -n "$first" ] && [ "$(pidof DMRGateway || true)" = "$first" ]; then
		say "The previous gateway is running again."
	else
		say "WARNING: the gateway is NOT running steadily now. Reboot the hotspot, then run:"
		say "  pidof DMRGateway"
	fi
}

# Keep what the gateway said when an install fails, and show the end of it.
save_failure() {   # $1 = what went wrong
	log="$HOME_DIR/last-failure.log"
	{
		date
		echo "$1"
		echo "gateway tried: $(version_of "$BIN")"
		echo "--- gateway messages ---"
		cat "$WORK/gw.log"
	} >"$log"
	say ""
	say "$1"
	if [ -s "$WORK/gw.log" ]; then
		say "Last messages from the gateway:"
		tail -15 "$WORK/gw.log" >&2
	else
		say "The gateway sent no messages."
	fi
	say "Saved to $log (read it with sudo)."
}

cleanup() {
	stty echo 2>/dev/null || true
	if [ "${DEPS_ADDED:-0}" = 1 ]; then
		say "Removing the temporary packages..."
		/sbin/apk del .netlock-build >/dev/null 2>&1 || say "Could not remove it; run: sudo apk del .netlock-build"
	fi
	[ -n "${WORK:-}" ] && rm -rf "$WORK"
}

# Download into $WORK/src.
fetch_source() {
	say "Downloading the source..."
	mkdir -p "$WORK/src"
	wget -q -O "$WORK/src.tar.gz" "https://codeload.github.com/$REPO/tar.gz/$REF" || die "download failed"
	tar -xzf "$WORK/src.tar.gz" -C "$WORK/src" --strip-components=1 || die "the download is damaged"
}

# A checksum of what goes into the program: README or script changes don't count.
source_id() {
	( cd "$1" && find . -type f \( -name '*.cpp' -o -name '*.h' -o -name 'Makefile*' \) |
		sort | xargs sha256sum ) | sha256sum | cut -d' ' -f1
}

# Version and commit of the stock gateway: the installed one, or the saved one
# while ours is installed.
stock_id() {
	case "$(version_of "$BIN")" in
		*-RD) f="$HOME_DIR/backup/DMRGateway.stock" ;;
		*) f=$BIN ;;
	esac
	"$f" -v 2>/dev/null | head -n 1 || true
}

# Note what a build was made from, so reinstall can tell whether it still fits.
remember_build() {
	{
		# as downloaded: the build adds files of its own to $HOME_DIR/src
		echo "source=$(source_id "$WORK/src")"
		echo "stock=$(stock_id)"
		echo "binary=$(sha256sum "$HOME_DIR/src/DMRGateway" | cut -d' ' -f1)"
	} >"$HOME_DIR/built.stamp"
}

stamp() { sed -n "s/^$1=//p" "$HOME_DIR/built.stamp"; }

# Why the saved build cannot be used again; prints nothing if it can.
reuse_problem() {
	saved="$HOME_DIR/src/DMRGateway"
	if [ ! -f "$HOME_DIR/built.stamp" ] || [ ! -f "$saved" ]; then
		echo "there is no recorded earlier build"
	elif [ "$(stamp source)" != "$(source_id "$WORK/src")" ]; then
		echo "the gateway source has changed"
	elif [ -z "$(stock_id)" ] || [ "$(stamp stock)" != "$(stock_id)" ]; then
		echo "the stock gateway has changed"
	elif [ "$(stamp binary)" != "$(sha256sum "$saved" | cut -d' ' -f1)" ]; then
		echo "the saved copy is not the one that was built"
	elif [ -z "$(version_of "$saved")" ]; then
		echo "the saved copy no longer starts on this system"
	fi
}

# The login check needs mosquitto_sub, which is normally removed with the compiler.
need_listener() {
	command -v mosquitto_sub >/dev/null 2>&1 && return 0
	( umask 022; /sbin/apk update >/dev/null ) || die "cannot reach the package servers"
	DEPS_ADDED=1
	( umask 022; /sbin/apk add --virtual .netlock-build mosquitto-clients ) >"$WORK/apk.log" 2>&1 ||
		{ tail -5 "$WORK/apk.log" >&2; die "a needed package did not install"; }
}

build() {   # fetch_source comes first
	say ""
	say "Installing the compiler (removed again afterwards)..."
	( umask 022; /sbin/apk update >/dev/null ) || die "cannot reach the package servers"
	DEPS_ADDED=1
	( umask 022; /sbin/apk add --virtual .netlock-build $BUILD_DEPS ) >"$WORK/apk.log" 2>&1 ||
		{ tail -5 "$WORK/apk.log" >&2; die "the compiler did not install"; }

	rm -rf "$HOME_DIR/src" "$HOME_DIR/built.stamp"
	mkdir -p "$HOME_DIR/src"
	cp -R "$WORK/src/." "$HOME_DIR/src/"

	jobs=$(nproc)
	[ "$(awk '/^MemTotal/ { print $2 }' /proc/meminfo)" -lt 600000 ] && jobs=1
	say "Building (this can take a long time on a Pi Zero or Pi 1)..."
	started=$(date +%s)
	( cd "$HOME_DIR/src" && make -j"$jobs" \
		CFLAGS="-Os -Wall -DUSE_GPSD -DHAVE_LOG_H -std=c++0x -pthread" \
		LIBS="-lpthread -lgps -lmosquitto" ) >"$HOME_DIR/build.log" 2>&1 ||
		{ tail -15 "$HOME_DIR/build.log" >&2; die "the build failed; full log: $HOME_DIR/build.log"; }
	say "Built in $(( $(date +%s) - started )) seconds: $(version_of "$HOME_DIR/src/DMRGateway")"
	remember_build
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
	check_running           # the build takes a while: look again
	backup
	cp "$BIN" "$WORK/previous.bin"
	cp "$INI" "$WORK/previous.ini"
	: > "$WORK/gw.log"
	mosquitto_sub -h 127.0.0.1 -t dmr-gateway/log >"$WORK/gw.log" 2>/dev/null &
	sub=$!
	sleep 1                 # let it subscribe before the gateway starts

	if [ "${SETTINGS_ONLY:-0}" = 1 ]; then
		say "Applying the settings and restarting the gateway..."
		put_file "$1" "$INI" 644
	else
		say "Installing and restarting the gateway..."
		[ -n "$1" ] && put_file "$1" "$INI" 644
		put_file "$HOME_DIR/src/DMRGateway" "$BIN" 755
	fi
	why=""
	restart_gateway || why="No new gateway process appeared within 30 seconds."
	if [ -z "$why" ]; then
		pid=$(pidof DMRGateway)
		say "Waiting 40 seconds for the networks to log in..."
		sleep 40
		[ "$(pidof DMRGateway || true)" = "$pid" ] ||
			why="The gateway stopped or restarted within 40 seconds."
	fi
	kill $sub 2>/dev/null || true

	if [ -n "$why" ]; then
		save_failure "$why"
		put_file "$WORK/previous.bin" "$BIN" 755
		put_file "$WORK/previous.ini" "$INI" 644
		restart_gateway || true
		say ""
		say "The previous gateway and its settings were put back."
		gateway_state
		[ "${SETTINGS_ONLY:-0}" = 1 ] && die "the new settings were not applied."
		die "the new gateway was not installed."
	fi

	say ""
	failed=0
	for n in $(networks "$INI"); do
		name=$(ini_get "$INI" "DMR Network $n" Name)
		[ -n "$name" ] || continue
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
		say "Done. The gateway is running."
	else
		say "The gateway is running, but not every network logged in."
	fi
	say "Do not apply changes on the dashboard before checking they keep these settings."
}

# New prefixes, raw or start network for the gateway already installed.
change_settings() {
	case "$(version_of "$BIN")" in
		*-RD) ;;
		*) die "the stock gateway is installed, so nothing was changed.
Put ours back first:  sudo sh netlock-setup.sh reinstall" ;;
	esac
	[ -f "$INI" ] || die "$INI is missing: set up DMR on the dashboard first"
	configure "$INI" "$HOSTINI" "$WORK/new.ini"
	if cmp -s "$INI" "$WORK/new.ini"; then
		say ""
		say "Your answers match the current settings: nothing to change."
		return 0
	fi
	say ""
	yesno "Apply now? The hotspot drops briefly." y || die "stopped; nothing changed"
	need_listener
	SETTINGS_ONLY=1
	install_and_check "$WORK/new.ini"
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
			fetch_source
			build
			install_and_check "$WORK/new.ini"
			;;
		settings)
			preflight
			change_settings
			;;
		rebuild)
			preflight
			fetch_source
			build
			install_and_check ""
			;;
		reinstall)
			preflight
			fetch_source
			why=$(reuse_problem)
			if [ -z "$why" ]; then
				say "Nothing has changed: using the gateway built last time."
				need_listener
			else
				say "Building again because $why."
				build
			fi
			install_and_check ""
			;;
		restore)
			restore
			;;
		*)
			die "unknown command: $1 (use install, settings, rebuild, reinstall, restore or config)"
			;;
	esac
}

main "$@"
