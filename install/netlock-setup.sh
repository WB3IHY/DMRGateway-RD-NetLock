#!/bin/sh
# DMRGateway-RD-NetLock setup for Pi-Star OS (the Alpine based release).
#
# Set up your DMR networks (server, ID, password) on the dashboard first. This
# script builds the gateway on the hotspot, sets up how you dial each network and
# which one the lock starts on, and installs it. It never asks for or changes
# passwords, and does not add or remove networks.
#
# The numbering modes and rules follow VE3RD's GWConfig.sh
# (https://github.com/ve3rd/DMRGateway-6).
#
#   sudo sh netlock-setup.sh           the menu
#
# Or go straight to one task:
#   install    ask the questions, build, install
#   settings   ask the questions, change only settings
#   rebuild    build and install, keep the settings
#   reinstall  the same, but use the gateway built last time if nothing changed
#   update     after a Pi-Star update: bring up to date whatever of ours is here
#              (gateway, screen support or both), adding nothing
#   auto       for the 15 minute job: after a Pi-Star update put the saved gateway back, offline, no questions
#   restore    put the stock gateway back
#   block-9998, allow-9998
#              stop, or let through, TGIF's announcements (calls from the networks from ID 9998)
#   screen     install or update support for the TGIF Nextion screen
#   screen-status, screen-remove
#   screen-load [FILE.tft]
#              load a design into a Nextion screen on a USB or serial port (Pi-Star 5 and Pi-Star 4)
#   screen-probe
#              load nothing; test which speeds that screen takes (Pi-Star 5 and Pi-Star 4)
#   colors-on, colors-off
#              TGIF's page colors on the screen, or the screen's own
#   clone      copy this SD card to a card in a USB reader
#   sh netlock-setup.sh config DMRGateway.ini MMDVM-Host.ini
#                                      only ask, and print the new settings
#
# Menus use the "dialog" program, added while the script runs and removed again.
# NL_UI=text asks the same questions as plain text.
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

UI=text
QUIT=
RAWMARK="Raw mode is on"          # in gateways that have raw mode
DROPMARK="Blocked from the networks"   # in gateways that can block talkgroups
ANNOUNCE=9998                     # the caller ID of TGIF's announcements

stop() { say ""; say "Stopped. Nothing was changed."; exit 1; }

dlg() {     # run dialog; the answer comes out on stdout
	dialog --clear --no-collapse --backtitle "DMRGateway NetLock setup" "$@" 3>&1 1>&2 2>&3
}

# ui_menu TITLE TEXT DEFAULT tag label [tag label ...]  -> tag on stdout
ui_menu() {
	t=$1 text=$2 d=$3
	shift 3
	if [ "$UI" = dialog ]; then
		dlg --title "$t" --default-item "$d" --menu "$text" 0 0 0 "$@" || stop
		return 0
	fi
	say ""
	say "== $t =="
	say "$text"
	tags=" " i=0
	for a in "$@"; do
		if [ $((i % 2)) = 0 ]; then tag=$a; tags="$tags$a "; else say "  $tag  $a"; fi
		i=$((i + 1))
	done
	while :; do
		a=$(ask "Choice" "$d") || exit 1
		a=$(printf '%s' "$a" | tr 'a-z' 'A-Z')
		case "$tags" in *" $a "*) break ;; esac
		say "  Choose one of:$tags"
	done
	printf '%s' "$a"
}

# ui_input TITLE TEXT DEFAULT  -> answer on stdout
ui_input() {
	if [ "$UI" = dialog ]; then
		dlg --title "$1" --inputbox "$2" 0 0 "$3" || stop
		return 0
	fi
	say ""
	say "$2"
	ask "$1" "$3"
}

# ui_yesno TITLE TEXT y|n  -> exit status
ui_yesno() {
	if [ "$UI" = dialog ]; then
		no=""
		[ "$3" = n ] && no=--defaultno
		rc=0
		dlg --title "$1" $no --yesno "$2" 0 0 || rc=$?
		case "$rc" in 0) return 0 ;; 1) return 1 ;; *) stop ;; esac
	fi
	say ""
	say "$2"
	yesno "$1" "$3"
}

ui_show() {     # ui_show TITLE TEXT
	if [ "$UI" = dialog ]; then
		dlg --title "$1" --msgbox "$2" 0 0 || true
	else
		say ""
		say "== $1 =="
		say "$2"
	fi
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

# The rules for one network: mode, prefix, section number, whether it is the
# raw one (1/0), whether any network is raw (1/0).
rules() {
	if [ "$4" = 1 ]; then
		# Raw: plain numbers, not translated, in place of a prefix
		printf 'TGRewrite0=2,1,2,1,999999\n'
		if [ "$1" = 8 ]; then
			printf 'TGRewrite1=2,1000001,2,1000001,5599999\n'
			printf 'PCRewrite0=2,1,2,1,9999999\n'
		else
			printf 'PCRewrite0=2,1,2,1,999999\n'    # longer numbers are prefixes here
		fi
	elif [ "$1" = 8 ]; then
		printf 'TGRewrite0=2,1%s000001,2,1,999999\n' "$2"
		printf 'TGRewrite1=2,1000001,2,1000001,5599999\n'
		printf 'PCRewrite0=2,1%s000001,2,1,999999\n' "$2"
		if [ "$3" = 1 ] && [ "$5" = 0 ]; then
			printf 'PCRewrite1=2,1,2,1,9999999\n'      # the main network takes other private calls
		fi
	else
		printf 'TGRewrite0=2,%s000001,2,1,999999\n' "$2"
		printf 'PCRewrite0=2,%s000001,2,1,999999\n' "$2"
	fi
}

# The catch-all lines a network still lacks. Every network lets private calls in
# (parrot replies); the main one also takes what no prefix claims.
passalls() {    # ini section
	want="PassAllPC=2"
	[ "$2" = 1 ] && want="PassAllTG=2 PassAllPC=2"
	for line in $want; do
		awk -v s="[DMR Network $2]" -v l="$line" '
			{ sub(/\r$/, "") } /^\[/ { on = ($0 == s) } on && $0 == l { f = 1 }
			END { exit !f }' "$1" || printf '%s\n' "$line"
	done
}

# Rules as the choices on the dashboard's DMR Policy page.
as_choices() {
	awk -F'[=,]' '
		/^(TG|PC)Rewrite/ {
			what = ($1 ~ /^TG/) ? "Talkgroups to a network" : "Private calls to a network"
			printf "  %s: %d to %d, ", what, $3, $3 + $6 - 1
			if ($3 == $5) print "the same numbers"; else printf "renumbered from %d\n", $5
		}
		/^PassAllPC=/ { print "  Catch-all: private calls" }
		/^PassAllTG=/ { print "  Catch-all: talkgroups" }
	'
}

mode_text() {
	case "$1" in
		8) echo "8 digit" ;;
		7) echo "7 digit" ;;
		R) echo "Raw" ;;
	esac
}

# configure OLD_INI HOST_INI NEW_INI
# Leaves a summary in $WORK/summary, and in $WORK/enter the rules to type in
# when the user chose to do that.
configure() {
	ini=$1 host=$2 out=$3
	call=$(ini_get "$host" General Callsign)
	[ -n "$call" ] || die "no Callsign in $host: finish the dashboard setup first"
	nets=$(networks "$ini")
	[ -n "$nets" ] || die "no DMR network is enabled: set up your networks on the dashboard first"

	defmode=8
	for n in $nets; do
		case "$(current_prefix "$ini" "$n")" in "7 "*) defmode=7 ;; esac
	done
	[ "$(ini_get "$ini" General RawMode)" = 1 ] && defmode=R

	mode=$(ui_menu "Numbering mode" "How do you want to reach a network?
8 digit: 14031665 = TG 31665 on network 4. Takes 7 digit talkgroups.
7 digit: 4031665 = TG 31665 on network 4. No 7 digit talkgroups.
Raw: key 9004 once, then plain numbers such as 31665." "$defmode" \
		8 "8 digit" 7 "7 digit" R "Raw") || exit 1
	max=6

	writer=1
	if [ "$mode" != R ]; then
		writer=$(ui_menu "Rewrite rules" "Rewrite rules turn the number you key into a network and a talkgroup.
Who should set them up?" 1 \
			1 "Write them for me (recommended)" \
			2 "I'll enter them in DMR Policy; show me what to type") || exit 1
	fi

	if [ "$mode" = R ]; then
		word=selector
		intro="Give each network a selector digit, 1 to 6. Digit 4 means you key 9004 to
lock that network. Its rewrite rules are removed: raw mode needs none.
Answer - to leave a network as it is, with no selector."
	else
		word=prefix
		intro="Give each network a number, 1 to 6: it starts what you key for it.
Answer - to leave a network as it is."
		[ "$writer" = 1 ] && intro="$intro
Its rewrite rules are replaced; catch-all (PassAll) lines are kept."
	fi

	: > "$WORK/choices"          # section number|prefix|name
	used=" " note=""
	for n in $nets; do
		sec="DMR Network $n"
		name=$(ini_get "$ini" "$sec" Name)
		addr=$(ini_get "$ini" "$sec" Address)
		cur=$(current_prefix "$ini" "$n")
		def=${cur#* }
		# Raw mode keeps the digits in Select1-6
		for d in 1 2 3 4 5 6; do
			[ -n "$name" ] && [ "$(ini_get "$ini" General "Select$d")" = "$name" ] && def=$d
		done
		[ -n "$def" ] || def=$(usual_prefix "$addr")
		# A raw network has no prefix in its rules: still offer it one
		if [ -z "$def" ] && is_raw "$ini" "$n"; then
			for d in 1 2 3 4 5 6; do case "$used" in *" $d "*) ;; *) def=$d; break ;; esac; done
		fi
		case "$def" in [1-6]) ;; *) def=- ;; esac
		case "$used" in *" $def "*) def=- ;; esac

		while :; do
			p=$(ui_input "The $word for ${name:-$addr}" "$intro

Network: ${name:-(no name)}  $addr$note" "$def") || exit 1
			note=""
			case "$p" in
				-) break ;;
				[1-9]) ;;
				*) note="
One digit, or - to leave it alone."; continue ;;
			esac
			[ "$p" -le "$max" ] || { note="
Only 1-$max can be used."; continue; }
			case "$used" in *" $p "*) note="
$p is already taken."; continue ;; esac
			break
		done
		if [ "$p" != - ]; then
			used="$used$p "
			# The lock finds a network by name, so each one needs a name
			if [ -z "$name" ]; then
				name=$(ui_input "Name" "The network at $addr has no name. Name it:" "$(suggest_name "$addr" "$p")") || exit 1
				name=$(printf '%s' "$name" | tr -c 'A-Za-z0-9_+.-' '_')
			fi
		fi
		printf '%s|%s|%s\n' "$n" "$p" "$name" >> "$WORK/choices"
	done
	[ "$used" != " " ] || die "no network was given a $word; nothing to do"
	[ -z "$(cut -d'|' -f3 "$WORK/choices" | grep . | tr 'A-Z' 'a-z' | sort | uniq -d)" ] ||
		die "two networks have the same name: rename one on the dashboard or in this setup"

	# Menu entries for the chosen networks: digit, name
	set --
	rawdef=0 first=""
	current=$(ini_get "$ini" General StartNet)
	startdef=""
	while IFS='|' read -r n p name; do
		[ "$p" = - ] && continue
		set -- "$@" "$p" "$name"
		is_raw "$ini" "$n" && rawdef=$p
		[ -n "$first" ] || first=$p
		[ "$current" = "$name" ] && startdef=$p
	done < "$WORK/choices"
	[ "$current" = 0 ] && startdef=0
	[ -n "$startdef" ] || startdef=$first

	raw=0
	if [ "$mode" != R ]; then
		more=""
		[ "$mode" = 7 ] && more="
In 7 digit mode this covers private calls of up to 6 digits."
		raw=$(ui_menu "Raw network" "One network can also take plain numbers, with no prefix: key 31665 and it
goes there. The others keep their prefixes. Most people choose none.$more" "$rawdef" \
			0 "None" "$@") || exit 1
	fi
	hasraw=0
	[ "$raw" != 0 ] && hasraw=1

	off="Lock off: all networks are heard"
	[ "$mode" = R ] && off="None: start released, all networks are heard"
	start=$(ui_menu "Starting network" "The lock hears one network at a time.
Which should it be when the hotspot starts?" "$startdef" "$@" 0 "$off") || exit 1
	startname=0
	[ "$start" != 0 ] &&
		startname=$(awk -F'|' -v p="$start" '$2 == p { print $3; exit }' "$WORK/choices")

	# What to write: for each chosen network its rules and any missing name
	: > "$WORK/enter"
	: > "$WORK/dial"
	: > "$WORK/general"
	[ "$mode" = R ] && echo "RawMode=1" >> "$WORK/general"
	echo "StartNet=$startname" >> "$WORK/general"
	while IFS='|' read -r n p name; do
		if [ "$p" = - ]; then
			left=${name:-$(ini_get "$ini" "DMR Network $n" Address)}
			echo "  $left: left as it is" >> "$WORK/dial"
			if [ "$mode" != R ] && is_raw "$ini" "$n"; then
				echo "    (it keeps its plain-number rules)" >> "$WORK/dial"
			fi
			continue
		fi
		israw=0
		[ "$p" = "$raw" ] && israw=1
		: > "$WORK/rules.$n"
		if [ "$mode" = R ]; then
			echo "Select$p=$name" >> "$WORK/general"
			[ "$n" = 1 ] && passalls "$ini" "$n" > "$WORK/rules.$n"
			echo "  $name: key 900$p, then the talkgroup" >> "$WORK/dial"
		else
			# PassAll lines first: that is where they stay on the next run
			{ passalls "$ini" "$n"; rules "$mode" "$p" "$n" "$israw" "$hasraw"; } > "$WORK/want"
			if [ "$writer" = 1 ]; then
				cp "$WORK/want" "$WORK/rules.$n"
			else
				{ echo "$name"; as_choices < "$WORK/want"; echo; } >> "$WORK/enter"
			fi
			if [ "$israw" = 1 ]; then
				echo "  $name: plain numbers, e.g. 31665" >> "$WORK/dial"
			elif [ "$mode" = 8 ]; then
				echo "  $name: 1$p + talkgroup, e.g. 1${p}031665 = TG 31665" >> "$WORK/dial"
			else
				echo "  $name: $p + talkgroup, e.g. ${p}031665 = TG 31665" >> "$WORK/dial"
			fi
		fi
		printf '%s\n' "$name" > "$WORK/name.$n"
	done < "$WORK/choices"

	{
		echo "Mode: $(mode_text "$mode")"
		cat "$WORK/dial"
		if [ "$start" = 0 ]; then echo "At startup: all networks are heard"
		else echo "At startup: $startname"; fi
		[ "$mode" = R ] && echo "9000 releases the lock."
		if [ "$writer" = 2 ]; then
			echo "Rewrite rules: not touched. You enter them in DMR Policy."
		fi
	} > "$WORK/summary"

	# Edit in place: the chosen sections' rules and missing names, and the lock's
	# lines in [General]
	KEEP=$([ "$writer" = 2 ] && echo 1 || echo 0) WORK="$WORK" awk '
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
				if ((getline l < f) >= 0) { n = x + 0; named = 0 }
				close(f)
			}
			print
			if ($0 == "[General]") {
				f = ENVIRON["WORK"] "/general"
				while ((getline l < f) > 0) print l
				close(f)
			}
			next
		}
		/^(StartNet|RawMode|Select[1-6])=/ { next }
		n != "" && ENVIRON["KEEP"] != 1 && /^(TG|PC|Type|Src|Id|TGDyn)Rewrite[0-9]*=/ { next }
		n != "" && /^$/ { next }
		n != "" && /^Name=./ { named = 1 }
		n != "" && /^Name=$/ { next }
		{ print }
		END { finish() }
	' "$ini" > "$out"
	grep -q '^StartNet=' "$out" || die "no [General] section in $ini"
}

# The rules to type in, kept where they can be read again.
show_rules_to_enter() {
	[ -s "$WORK/enter" ] || return 0
	text="On the dashboard's DMR Policy page add these, with slot 2 on both sides.
Remove other rewrite rules for these networks. Rules it calls \"never reached\"
are still needed.

$(cat "$WORK/enter")"
	if [ -d "$HOME_DIR" ]; then
		printf '%s\n' "$text" > "$HOME_DIR/rules-to-enter.txt"
		text="$text

Saved in $HOME_DIR/rules-to-enter.txt (read it with sudo)."
	fi
	say ""
	say "$text"
}

# Help, one short screen a topic.
help_text() {
	case "$1" in
		1) echo "THE LOCK
Only one network is heard at a time, so busy ones cannot talk over each other.

8 DIGIT: key 1, the network's number, then a 6 digit talkgroup.
  14031665 is TG 31665 on network 4.
  A 7 digit talkgroup, such as 3100012, goes to the locked network as it is.

7 DIGIT: key the network's number, then a 6 digit talkgroup: 4031665.
  No 7 digit talkgroups or 7 digit private IDs.

The lock moves to the network you key." ;;
		2) echo "RAW MODE
Key 9001 to 9006 to lock a network, then plain talkgroups.
9000 releases the lock: all networks are heard, and plain numbers go to the
main network.

9000 to 9006 are never sent to a network while the lock is on.

A busy hotspot cannot hear you while it transmits. If a code does not take,
wait for a gap and key it again." ;;
		3) echo "PRIVATE CALLS
With the lock on, a private call to a plain number goes to the locked network,
so you can answer someone you hear.

A raw network set up inside 8 or 7 digit mode still takes plain private calls." ;;
		4) echo "PARROT, 8 digit mode (1 = BrandMeister, 4 = TGIF)

TGIF          group    14009990 or 14031000
TGIF          private  14009990
BrandMeister  private  11009990 or 11310997   (not tried on air)

With a network already locked, in raw mode, key the number without a prefix." ;;
	esac
}

help_menu() {
	topic=1
	while :; do
		topic=$(ui_menu "Help" "Pick a topic." "$topic" \
			1 "The lock, 8 and 7 digit dialing" 2 "Raw mode and 9000-9006" \
			3 "Private calls" 4 "Parrot numbers" B "Back") || return 0
		[ "$topic" = B ] && return 0
		ui_show "Help" "$(help_text "$topic")"
	done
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
	if [ "${UI_ADDED:-0}" = 1 ]; then
		/sbin/apk del .netlock-ui >/dev/null 2>&1 || say "Could not remove dialog; run: sudo apk del .netlock-ui"
	fi
	return 0
}

have_sub() { command -v mosquitto_sub >/dev/null 2>&1; }

# Download into $WORK/src.
fetch_source() {
	mkdir -p "$WORK/src"
	if [ -n "${NL_SRC:-}" ]; then      # testing: a source folder instead of GitHub
		say "Using the source in $NL_SRC..."
		cp -R "$NL_SRC/." "$WORK/src/" || die "cannot copy $NL_SRC"
		return 0
	fi
	wget -q -O "$WORK/src.tar.gz" "https://codeload.github.com/$REPO/tar.gz/$REF" || die "download failed"
	tar -xzf "$WORK/src.tar.gz" -C "$WORK/src" --strip-components=1 || die "the download is damaged"
}

# A checksum of what goes into the program: README or script changes don't count.
source_id() {
	( cd "$1" && find . -path ./nextion-screen -prune -o -type f \( -name '*.cpp' -o -name '*.h' -o -name 'Makefile*' \) -print |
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
	sub=""
	# the unattended job (auto) runs offline, where mosquitto_sub may not be installed: then logins are not checked
	if [ "${AUTO:-0}" = 1 ] && ! have_sub; then
		say "mosquitto_sub is not installed: the logins will not be checked."
	else
		mosquitto_sub -h 127.0.0.1 -t dmr-gateway/log >"$WORK/gw.log" 2>/dev/null &
		sub=$!
		sleep 1             # let it subscribe before the gateway starts
	fi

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
	[ -z "$sub" ] || kill $sub 2>/dev/null || true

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

	echo ours >"$HOME_DIR/gateway"
	say ""
	failed=0
	nets=""
	[ -z "$sub" ] || nets=$(networks "$INI")
	for n in $nets; do
		name=$(ini_get "$INI" "DMR Network $n" Name)
		[ -n "$name" ] || continue
		if grep -qF "$name, Logged into the master successfully" "$WORK/gw.log"; then
			say "  $name: logged in"
		else
			say "  $name: NOT logged in - check its address, ID and password"
			failed=1
		fi
	done
	if [ -n "$sub" ]; then
		grep -o 'Network lock is on.*' "$WORK/gw.log" | head -1 >&2 || say "Network lock is off."
	fi
	say ""
	if [ $failed = 0 ]; then
		say "Done. The gateway is running."
	else
		say "The gateway is running, but not every network logged in."
	fi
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
	if grep -q '^RawMode=1' "$WORK/new.ini" && ! grep -q "$RAWMARK" "$BIN"; then
		die "the installed gateway is an earlier build without raw mode, so nothing was
changed. Choose Update first, then come back."
	fi
	if cmp -s "$INI" "$WORK/new.ini"; then
		say ""
		say "Your answers match the current settings: nothing to change."
		return 0
	fi
	ui_yesno "Apply now?" "$(cat "$WORK/summary")

Apply now? The hotspot drops briefly." y || stop
	need_listener
	SETTINGS_ONLY=1
	install_and_check "$WORK/new.ini"
	show_rules_to_enter
}

# $1 = settings file: whether $ANNOUNCE is in [General] NetDropID
is_blocked() {
	case ",$(ini_get "$1" General NetDropID | tr -d ' \r')," in *",$ANNOUNCE,"*) return 0 ;; esac
	return 1
}

# $1 = settings file, $2 = new file, $3 = block or allow. Other numbers in the list are kept.
set_blocked() {
	list=$(ini_get "$1" General NetDropID | tr -d ' \r' | tr ',' '\n' | grep -v -x -e "$ANNOUNCE" -e '' | tr '\n' ',' || true)
	[ "$3" = block ] && list="$list$ANNOUNCE,"
	LIST="${list%,}" awk '
		{ line = $0; sub(/\r$/, "", line) }
		line ~ /^\[/ { general = (line == "[General]") }
		general && line ~ /^NetDropID=/ { next }
		{ print }
		line == "[General]" && ENVIRON["LIST"] != "" { print "NetDropID=" ENVIRON["LIST"] }
	' "$1" >"$2"
}

# $1 = block or allow
announcements() {
	case "$(version_of "$BIN")" in
		*-RD) ;;
		*) die "the stock gateway is installed, so nothing was changed.
Put ours back first:  sudo sh netlock-setup.sh reinstall" ;;
	esac
	[ -f "$INI" ] || die "$INI is missing: set up DMR on the dashboard first"
	grep -q "$DROPMARK" "$BIN" || die "the installed gateway is an earlier build that cannot block talkgroups, so
nothing was changed. Choose Update first, then come back."
	if [ "$1" = block ]; then
		! is_blocked "$INI" || { say "$ANNOUNCE is already blocked: nothing to change."; return 0; }
		what="Block TGIF's announcements (calls from ID $ANNOUNCE, or to TG $ANNOUNCE, coming from
any network)? What you key from the radio is not affected."
	else
		is_blocked "$INI" || { say "$ANNOUNCE is not blocked: nothing to change."; return 0; }
		what="Let calls from, and to, $ANNOUNCE from the networks through again?"
	fi
	set_blocked "$INI" "$WORK/new.ini" "$1"
	if [ "$1" = block ]; then
		is_blocked "$WORK/new.ini" || die "no [General] section in $INI: nothing was changed."
	fi
	ui_yesno "Apply now?" "$what

The hotspot drops briefly." y || stop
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
	if [ -f "$before" ] && ui_yesno "Settings too?" "Also put back the settings from before the first install?
This undoes changes made since, including on the dashboard. If you plan to
reinstall later, answer no." n; then
		put_file "$before" "$INI" 644
	fi
	echo stock >"$HOME_DIR/gateway"
	restart_gateway || die "the stock gateway is in place but did not start: reboot the hotspot"
	say "The stock gateway is back."
}

# A one-line way back here after a Pi-Star update, left in the home folder (it survives updates). It fetches the
# current copy of this script and runs it.
leave_updater() {
	u="$(dirname "$HOME_DIR")/netlock-update.sh"
	cat >"$u.new" <<EOF
#!/bin/sh
# Fetch the current netlock-setup.sh and run it. With no word after it: the menu, which has everything.
#   sudo sh netlock-update.sh            the menu
#   sudo sh netlock-update.sh update     after a Pi-Star update: bring up to date what is installed
set -u
cd "\$(dirname "\$0")" || exit 1
new=netlock-setup.sh.new
if wget -q -O \$new "https://raw.githubusercontent.com/$REPO/$REF/install/netlock-setup.sh" &&
	[ "\$(tail -n 1 \$new)" = 'main "\$@"' ] && sh -n \$new; then
	mv \$new netlock-setup.sh || exit 1
else
	rm -f \$new
	echo "ERROR: could not download the current netlock-setup.sh. Nothing was changed." >&2
	[ ! -f netlock-setup.sh ] || echo "To use the copy already here instead: sudo sh netlock-setup.sh \${1:-menu}" >&2
	exit 1
fi
exec sh netlock-setup.sh "\${1:-menu}" \${2:+"\$2"}
EOF
	chmod 755 "$u.new" && mv "$u.new" "$u" || { say "Could not write $u"; return 0; }
	say "For the menu, and after a Pi-Star update (choose Update):  sudo sh $u"
}

# Whether our gateway was ever installed here.
ever_gateway() {
	case "$(version_of "$BIN")" in *-RD) return 0 ;; esac
	[ -f "$HOME_DIR/gateway" ] || [ -f "$HOME_DIR/built.stamp" ]
}

# Whether this hotspot is meant to run it: installed, and not put back to stock with Restore since. Installs made
# before that was noted are known by their saved build.
wants_gateway() {
	case "$(version_of "$BIN")" in *-RD) return 0 ;; esac
	if [ -f "$HOME_DIR/gateway" ]; then
		grep -qx ours "$HOME_DIR/gateway"
	else
		[ -f "$HOME_DIR/built.stamp" ]
	fi
}

reinstall_gateway() {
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
}

# The 15 minute job (sh netlock-setup.sh auto). A Pi-Star update puts the stock gateway back; this puts our saved
# build back, with no network and no questions, but only when nothing has to be built: same stock version, same saved
# binary. Otherwise it writes the reason to the log and leaves the gateway alone (Update does the rest by hand).
AUTOLOG="$HOME_DIR/auto.log"
OSREL=/etc/pistar-os-release

# Why the saved build cannot be put back unattended; prints nothing if it can.
auto_problem() {
	saved="$HOME_DIR/src/DMRGateway"
	if [ ! -f "$OSREL" ] || [ ! -f "$INI" ]; then
		echo "this does not look like Pi-Star OS with a DMR setup"
	elif [ "$(version_of "$BIN")" != "$TESTED" ]; then
		echo "the stock gateway is version '$(version_of "$BIN")', not the tested $TESTED"
	elif [ ! -f "$HOME_DIR/built.stamp" ] || [ ! -f "$saved" ]; then
		echo "there is no recorded earlier build"
	elif [ -z "$(stock_id)" ] || [ "$(stamp stock)" != "$(stock_id)" ]; then
		echo "the stock gateway has changed since the saved build was made: it needs a build (Update)"
	elif [ "$(stamp binary)" != "$(sha256sum "$saved" | cut -d' ' -f1)" ]; then
		echo "the saved copy is not the one that was built"
	elif [ "$(version_of "$saved")" != "$TESTED-RD" ]; then
		echo "the saved copy does not start on this system"
	elif [ -z "$(pidof DMRGateway || true)" ]; then
		echo "the gateway is not running yet"
	fi
}

auto_log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$AUTOLOG"; }

auto_gateway() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -x "$BIN" ] || return 0
	case "$(version_of "$BIN")" in *-RD) return 0 ;; esac    # ours is in place: nothing to do
	wants_gateway || return 0               # never installed, or put back to stock with Restore
	mkdir -p "$HOME_DIR"
	# another run, or a person at the menu
	find "$HOME_DIR/auto.lock" -maxdepth 0 -mmin +30 -exec rmdir {} \; 2>/dev/null || true
	mkdir "$HOME_DIR/auto.lock" 2>/dev/null || return 0
	trap 'rmdir "$HOME_DIR/auto.lock" 2>/dev/null; cleanup' EXIT
	if ps -o pid,args 2>/dev/null | awk -v me=$$ '/netlock-(setup|update)\.sh/ && !/ auto( |$)/ && $1 != me { f = 1 } END { exit !f }'; then
		return 0
	fi
	if [ -f "$AUTOLOG" ]; then
		tail -n 300 "$AUTOLOG" >"$AUTOLOG.new" && mv "$AUTOLOG.new" "$AUTOLOG"
	fi
	why=$(auto_problem)
	last=$(cat "$HOME_DIR/auto-last" 2>/dev/null || true)
	if [ -n "$why" ]; then
		# say it once, not every 15 minutes
		if [ "$why" != "$last" ]; then auto_log "waiting: $why"; printf '%s\n' "$why" >"$HOME_DIR/auto-last"; fi
		return 0
	fi
	# one try per stock version and saved build: a failure is not repeated every 15 minutes
	key="$(stock_id) $(stamp binary)"
	if [ "$(cat "$HOME_DIR/auto-failed" 2>/dev/null || true)" = "$key" ]; then
		if [ "$last" != failed ]; then
			auto_log "not trying again: the last try with this build failed (see last-failure.log). Run Update."
			echo failed >"$HOME_DIR/auto-last"
		fi
		return 0
	fi
	auto_log "putting the saved gateway back: $(version_of "$HOME_DIR/src/DMRGateway")"
	set +e
	( set -e; AUTO=1; install_and_check "" ) >>"$AUTOLOG" 2>&1
	rc=$?
	set -e
	if [ $rc = 0 ]; then
		auto_log "done: the gateway is running"
		rm -f "$HOME_DIR/auto-failed" "$HOME_DIR/auto-last"
	else
		auto_log "FAILED: the previous gateway was put back. Run Update."
		printf '%s\n' "$key" >"$HOME_DIR/auto-failed"
		rm -f "$HOME_DIR/auto-last"
	fi
	return 0
}

# Put the 15 minute job where the screen support already keeps its own: Pi-Star mounts /data/etc/periodic over
# /etc/periodic at boot, so a job there survives updates. Only when that folder exists (the screen installer makes it).
auto_hook() {
	P=/data/etc/periodic
	ever_gateway || return 0
	if [ ! -d "$P" ]; then
		say "The job that puts the gateway back after an update needs the screen support's folder, so it was not added."
		return 0
	fi
	mkdir -p "$P/15min" /etc/periodic/15min
	cat >"$P/15min/netlock-auto.new" <<'JOBEND'
#!/bin/sh
# Every 15 minutes. A Pi-Star update puts the stock gateway back: put NetLock's saved build back. Offline.
# This file is kept under /data/etc/periodic, which survives updates.
S=/home/pi-star/netlock-setup.sh
[ -f "$S" ] || exit 0
exec sh "$S" auto
JOBEND
	chmod 755 "$P/15min/netlock-auto.new" && mv "$P/15min/netlock-auto.new" "$P/15min/netlock-auto"
	# after a boot the two folders are one (mounted over each other): copying a file onto itself is an error
	[ "$P/15min/netlock-auto" -ef /etc/periodic/15min/netlock-auto ] || cp -p "$P/15min/netlock-auto" /etc/periodic/15min/netlock-auto
	say "After a Pi-Star update the gateway is put back by itself within 15 minutes, when the saved build still fits."
}

# After a Pi-Star update: bring up to date what is here, and add nothing.
update_installed() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	gw="" sc="" list=""
	if wants_gateway; then
		gw=1
		list="
- NetLock's gateway, with your settings kept. The hotspot drops briefly."
	fi
	if [ -f "$SCREEN_DIR/nxscreen.sh" ]; then
		sc=1
		list="$list
- TGIF Nextion screen support, with your colors left as they are."
	fi
	[ -n "$list" ] || die "neither NetLock's gateway nor the screen support is installed here, so there is
nothing to update and nothing was changed. Use Install for the gateway, or the
TGIF Nextion screen menu for the screen."
	ui_yesno "Update?" "This brings up to date:
$list

Nothing else is added. Update now?" y || stop
	[ -z "$gw" ] || reinstall_gateway
	if [ -n "$sc" ]; then
		screen_preflight
		screen_build
	fi
}

task() {
	case "$1" in
		install)
			preflight
			[ -f "$INI" ] || die "$INI is missing: set up DMR on the dashboard first"
			configure "$INI" "$HOSTINI" "$WORK/new.ini"
			ui_yesno "Build and install?" "$(cat "$WORK/summary")

Build and install now? The hotspot drops briefly at the end." y || stop
			fetch_source
			build
			install_and_check "$WORK/new.ini"
			show_rules_to_enter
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
			# an updater from an earlier release asks for this when run without a word, screen only hotspots too
			ever_gateway || die "NetLock's gateway has never been installed here, so nothing was changed.
For the menu:            sudo sh netlock-update.sh menu
To update the screen:    sudo sh netlock-update.sh screen
To install the gateway:  sudo sh netlock-update.sh install"
			reinstall_gateway
			;;
		update)
			update_installed
			;;
		restore)
			restore
			;;
		screen)
			screen_install
			;;
		screen-status)
			screen_status
			;;
		screen-remove)
			screen_remove
			;;
		screen-load)
			screen_load "${2:-}"
			;;
		screen-probe)
			screen_probe
			;;
		colors-on)
			screen_colors on
			;;
		colors-off)
			screen_colors off
			;;
		clone)
			clone_card
			;;
		block-9998)
			preflight
			announcements block
			;;
		allow-9998)
			preflight
			announcements allow
			;;
	esac
	case "$1" in        # reached only when the task succeeded
		install|rebuild|reinstall|update|screen) leave_updater; auto_hook ;;
	esac
}

# Support for the TGIF Nextion screen: the program in nextion-screen/, installed by its own script.
SCREEN_DIR=/home/nextion-screen
COLORMARK="Screen colors from"      # in listeners that answer for colors
THEMES_URL="https://raw.githubusercontent.com/TGIF-Network/NX4832K035-P5/master/ColorThemes.ini"
DISPLAYINI=/etc/mmdvmhost/MMDVM-Display.ini
SCREEN_DEPS="build-base mosquitto-dev nlohmann-json"

screen_preflight() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f /etc/pistar-os-release ] || die "this is not Pi-Star OS"
	[ -f "$DISPLAYINI" ] && grep -qx 'ScreenLayout=3' "$DISPLAYINI" ||
		die "the dashboard is not set up for a Nextion screen with screen layout 3, so
nothing was changed. Set the display up on the dashboard, check that the screen
shows something, then run this again."
}

screen_install() {
	screen_preflight
	note=""
	case "$(version_of "$BIN")" in
		*-RD) ;;
		*) note="

NetLock's gateway is not installed, so the screen's top line will not show the
network. The rest works. You can install the gateway before or after this." ;;
	esac
	ui_yesno "Install screen support?" "For hotspots with the TGIF Nextion screen file.

This builds a small program on the hotspot, downloads the list of DMR users from
pistar.uk (and again every night), and keeps the display pointed at that list.
It starts by itself after a reboot or a Pi-Star update (within 15 minutes of the
update).$note

Install now?" y || stop
	screen_build
}

screen_build() {
	fetch_source
	[ -f "$WORK/src/nextion-screen/Makefile" ] || die "the download has no screen support in it"
	say ""
	say "Installing the compiler (removed again afterwards)..."
	( umask 022; /sbin/apk update >/dev/null ) || die "cannot reach the package servers"
	DEPS_ADDED=1
	( umask 022; /sbin/apk add --virtual .netlock-build $SCREEN_DEPS ) >"$WORK/apk.log" 2>&1 ||
		{ tail -5 "$WORK/apk.log" >&2; die "the compiler did not install"; }
	# not under $WORK: nothing in /tmp may be run
	mkdir -p "$HOME_DIR"
	rm -rf "$HOME_DIR/screen-build"
	cp -R "$WORK/src/nextion-screen" "$HOME_DIR/screen-build"
	rm -f "$HOME_DIR/screen-build/nxlistener"
	say "Building (a few minutes on a Pi Zero or Pi 1)..."
	( cd "$HOME_DIR/screen-build" && make ) >"$HOME_DIR/screen-build.log" 2>&1 ||
		{ tail -15 "$HOME_DIR/screen-build.log" >&2; die "the build failed, so nothing was changed.
Full log: $HOME_DIR/screen-build.log"; }
	sh "$HOME_DIR/screen-build/nxscreen.sh" install "$HOME_DIR/screen-build" || die "screen support was not installed."
	rm -rf "$HOME_DIR/screen-build"
	put_loader || die "screen support is installed, but the screen loader could not be put in
$(dirname "$HOME_DIR")/nxflash, so flash5.sh will not find it. To try again:
  sudo sh netlock-setup.sh screen-probe"
	if colors_are_on; then colors_writable "$(dirname "$HOME_DIR")/TGIFSpot/ColorThemes.ini"; fi
	say "Checking that it runs..."
	sleep 20
	if pidof nxlistener >/dev/null; then
		say "Done. Make a call and check that the screen fills in."
	else
		die "it was installed but the program is not running. See:
  sudo sh netlock-setup.sh screen-status"
	fi
}

screen_status() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f "$SCREEN_DIR/nxscreen.sh" ] || { say "Screen support is not installed."; return 0; }
	sh "$SCREEN_DIR/nxscreen.sh" status >&2 || true
}

screen_remove() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f "$SCREEN_DIR/nxscreen.sh" ] || die "screen support is not installed, so nothing was changed."
	ui_yesno "Remove screen support?" "Remove the screen program and its user list, and put the display back as
Pi-Star sets it?" n || stop
	sh "$SCREEN_DIR/nxscreen.sh" remove || die "it was not completely removed."
}

# $1 = on or off: TGIF's page colors on the screen. They come from ColorThemes.ini, which the listener reads each
# time a page asks, so nothing is restarted. A file already there is never overwritten: it may hold the user's own colors.
screen_colors() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	# on Pi-Star 4 the file there belongs to the screen's own scripts
	[ -f /etc/pistar-os-release ] || die "this is not Pi-Star OS, so nothing was changed."
	dir="$(dirname "$HOME_DIR")/TGIFSpot"
	file="$dir/ColorThemes.ini"
	if [ "$1" = off ]; then
		[ -f "$file" ] || { say "The colors are not on: nothing to change."; return 0; }
		mv "$file" "$file.off" || die "$file could not be renamed: nothing was changed."
		say "Colors off. Each page goes back to the screen's own colors when next shown."
		return 0
	fi
	[ -f "$SCREEN_DIR/nxlistener" ] && grep -q "$COLORMARK" "$SCREEN_DIR/nxlistener" ||
		die "the screen support installed here is missing or too old for colors, so nothing was
changed. Install or update it first:  sudo sh netlock-setup.sh screen"
	[ ! -f "$file" ] || { colors_writable "$file"; say "The colors are already on ($file)."; return 0; }
	if [ ! -f "$file.off" ]; then
		say "Downloading TGIF's color themes..."
		wget -q -O "$WORK/themes.ini" "$THEMES_URL" &&
			tr -d '\r' <"$WORK/themes.ini" | grep -q -x '\[MMDVM\]' &&
			tr -d '\r' <"$WORK/themes.ini" | grep -q -x '\[Theme0\]' ||
			die "TGIF's ColorThemes.ini could not be downloaded, so nothing was changed."
	fi
	if [ ! -d "$dir" ]; then
		( umask 022; mkdir -p "$dir" ) || die "cannot make $dir"
		chown "$(stat -c %u:%g "$(dirname "$dir")")" "$dir" || die "cannot set the owner of $dir"
	fi
	if [ -f "$file.off" ]; then
		mv "$file.off" "$file" || die "$file.off could not be renamed: nothing was changed."
		say "Colors on again, with the file as you left it."
	else
		cp "$WORK/themes.ini" "$file.new" && chmod 644 "$file.new" &&
			chown "$(stat -c %u:%g "$dir")" "$file.new" && mv "$file.new" "$file" || die "could not write $file"
		say "Colors on. TGIF's themes are in $file"
	fi
	colors_writable "$file"
	say "Each page takes them when next shown."
}

# The listener runs as nobody; its group may write the color file, so the screen's color save buttons work.
colors_writable() {
	[ ! -L "$1" ] && chgrp 65534 "$1" && chmod 664 "$1" ||
		say "Could not change $1: the screen's color save buttons will not work."
}

colors_are_on() { [ -f "$(dirname "$HOME_DIR")/TGIFSpot/ColorThemes.ini" ]; }

# Loading a screen design with nextion-screen/nxflash.sh. It needs none of the rest of this script, so it is the one
# thing that also runs on Pi-Star 4.
PS4REL=/etc/pistar-release
TFT_DIRS=                                  # where to look for designs; empty: the usual places
is_pi4() { [ ! -f "$OSREL" ] && [ -f "$PS4REL" ]; }

# Put the loader where it stays: its failed-load marker must be there for the next try. Screen scripts (flash5.sh)
# look for it there, so screen support puts it there too. Needs fetch_source first; returns 1 if it cannot.
put_loader() {
	home=$(dirname "$HOME_DIR")
	dir="$home/nxflash"
	[ -f "$WORK/src/nextion-screen/nxload" ] || return 1
	closed=""
	if is_pi4 && ! ( : >"$home/.netlock-write" ) 2>/dev/null; then     # its card is usually read-only
		"${NL_MOUNT:-/bin/mount}" -o remount,rw "${NL_ROOT:-/}" || die "the card cannot be made writable"
		closed=1
	fi
	rm -f "$home/.netlock-write" 2>/dev/null || true
	ok=1
	mkdir -p "$dir" && chmod 755 "$dir" || ok=""
	for f in nxflash.sh nxload nextion.py; do
		[ -n "$ok" ] && cp "$WORK/src/nextion-screen/$f" "$dir/$f.new" && chmod 755 "$dir/$f.new" &&
			mv "$dir/$f.new" "$dir/$f" || ok=""
	done
	if [ -n "$closed" ]; then
		sync
		"${NL_MOUNT:-/bin/mount}" -o remount,ro "${NL_ROOT:-/}" 2>/dev/null || say "The card stayed writable; a restart puts it back."
	fi
	[ -n "$ok" ]
}

fetch_loader() {
	fetch_source
	[ -f "$WORK/src/nextion-screen/nxload" ] || die "the download has no screen loader in it"
	put_loader || die "the loader could not be copied to $dir"
}

# The design to load, on stdout: chosen from those on the hotspot, or typed.
pick_design() {
	home=$(dirname "$HOME_DIR")
	places=${TFT_DIRS:-"$home $home/nxflash $home/TGIFSpot $home/Nextion_Temp /usr/local/etc"}
	list=$(for p in $places; do for f in "$p"/*.tft; do
		# an "if": a last file that does not count must not end the script (dash stops on it)
		if [ -f "$f" ] && [ "$(wc -c <"$f")" -ge 100000 ]; then printf '%s\n' "$f"; fi; done; done)
	nl='
'
	old=$IFS IFS=$nl i=0
	set --
	for f in $list; do
		i=$((i + 1))
		set -- "$@" "$i" "$f ($(wc -c <"$f") bytes)"
	done
	IFS=$old
	a=$(ui_menu "Screen design" "Which design goes into the screen?" 1 "$@" T "Type the name of another file") || exit 1
	if [ "$a" = T ]; then
		ui_input "Screen design" "Full name of the .tft file" ""
		return 0
	fi
	printf '%s\n' "$list" | sed -n "${a}p"
}

screen_load() {     # $1 = the design, or nothing to be asked
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f "$OSREL" ] || is_pi4 || die "this is not Pi-Star"
	design=${1:-}
	[ -n "$design" ] || design=$(pick_design) || stop
	[ -n "$design" ] || stop
	case "$design" in /*) ;; *) design="$PWD/$design" ;; esac
	[ -f "$design" ] || die "no file $design, so nothing was changed."
	fetch_loader
	[ "$UI" != dialog ] || clear
	sh "$dir/nxflash.sh" "$design" || die "the design was not loaded (see above)."
}

screen_probe() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f "$OSREL" ] || is_pi4 || die "this is not Pi-Star"
	fetch_loader
	[ "$UI" != dialog ] || clear
	sh "$dir/nxflash.sh" --probe || die "the screen was not tested (see above)."
}

# Pi-Star 4's whole menu here
pi4_menu() {
	pick=1
	while :; do
		pick=$(ui_menu "TGIF Nextion screen" "On Pi-Star 4 this script only loads screen designs." "$pick" \
			1 "Load a screen design (.tft) into the screen" \
			2 "Test the screen's speeds (loads nothing)" \
			Q "Quit") || return 0
		case "$pick" in
			1) run_task screen-load ;;
			2) run_task screen-probe ;;
			Q) return 0 ;;
		esac
		[ -z "$QUIT" ] || return 0
	done
}

screen_menu() {
	pick=1
	while :; do
		if [ -f "$SCREEN_DIR/nxscreen.sh" ]; then now="Screen support is installed."; else now="Screen support is not installed."; fi
		if colors_are_on; then colors="TGIF page colors are on: turn off"; else colors="TGIF page colors are off: turn on"; fi
		pick=$(ui_menu "TGIF Nextion screen" "$now" "$pick" \
			1 "Install or update" 2 "Status: is it running" 3 "Remove" 4 "$colors" \
			5 "Load a screen design (.tft) into the screen" 6 "Test the screen's speeds (loads nothing)" B "Back") || return 0
		case "$pick" in
			1) what=screen ;;
			2) what=screen-status ;;
			3) what=screen-remove ;;
			4) if colors_are_on; then what=colors-off; else what=colors-on; fi ;;
			5) what=screen-load ;;
			6) what=screen-probe ;;
			*) return 0 ;;
		esac
		run_task "$what"
		[ -z "$QUIT" ] || return 0
	done
}

# Copy the SD card to one in a USB reader: the program in sd-clone/, which asks again before it writes.
clone_card() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	[ -f /etc/pistar-os-release ] || die "this is not Pi-Star OS"
	fetch_source
	tool="$WORK/src/sd-clone/pi-clone.sh"
	[ -f "$tool" ] || die "the download has no SD card copy tool in it"
	disks=$(sh "$tool" --list) || die "cannot look for USB disks"
	[ -n "$disks" ] || die "no card found in a USB reader, so nothing was changed.
Put a card in a reader, plug the reader into the hotspot, and try again."
	# turn the lines "name|description" into numbered menu entries
	set --
	n=0
	old=$IFS
	IFS='
'
	for line in $disks; do
		n=$((n + 1))
		set -- "$@" "$n" "${line%%|*}: ${line#*|}"
	done
	IFS=$old
	pick=$(ui_menu "Back up SD card" "Which card should become a copy of this hotspot's SD card?
Everything on it will be erased. You are asked to confirm on the next screen." 1 "$@" B "Back") || stop
	[ "$pick" != B ] || stop
	target=$(printf '%s\n' "$disks" | sed -n "${pick}s/|.*//p")
	[ -n "$target" ] || stop
	[ "$UI" = dialog ] && clear
	say "The copy holds your passwords and settings: look after it like the original."
	say "Do not use the radio or change settings until it says Done."
	say ""
	( umask 022; sh "$tool" "$target" ) || die "the card was not copied."
}

# One line about what is installed now.
status() {
	gateway_line
	[ -f "$SCREEN_DIR/nxscreen.sh" ] || return 0
	if colors_are_on; then echo "Screen support installed, TGIF page colors on"; else echo "Screen support installed"; fi
}

gateway_line() {
	case "$(version_of "$BIN")" in
		"") echo "Installed: no gateway found" ; return ;;
		*-RD) which="NetLock gateway" ;;
		*) echo "Installed: Pi-Star's own gateway"; return ;;
	esac
	if [ "$(ini_get "$INI" General RawMode)" = 1 ]; then m="raw mode, "; else m=""; fi
	start=$(ini_get "$INI" General StartNet)
	case "$start" in ""|0) start="lock off" ;; *) start="starts on $start" ;; esac
	b=""
	if is_blocked "$INI"; then b=", announcements blocked"; fi
	echo "Installed: $which, $m$start$b"
}

# Use dialog when someone is at a terminal; add it for as long as we run.
setup_screens() {
	[ "${NL_UI:-}" = text ] && return 0
	[ -t 0 ] && [ -t 2 ] || return 0
	if ! command -v dialog >/dev/null 2>&1; then
		say "Adding the menu program (removed again afterwards)..."
		if ( umask 022; /sbin/apk update >/dev/null 2>&1 &&
			/sbin/apk add --virtual .netlock-ui dialog >/dev/null 2>&1 ); then
			UI_ADDED=1
		else
			say "It could not be added, so the questions are asked as plain text."
			return 0
		fi
	fi
	dialog --print-version >/dev/null 2>&1 && UI=dialog
	return 0
}

menu() {
	[ "$(id -u)" = 0 ] || die "run this with sudo"
	setup_screens
	if is_pi4; then pi4_menu; return 0; fi
	# an updater left by an earlier release reinstalls the gateway when run without a word: replace it
	[ ! -f "$(dirname "$HOME_DIR")/netlock-update.sh" ] || leave_updater 2>/dev/null
	choice=1
	while :; do
		choice=$(ui_menu "Main menu" "$(status)" "$choice" \
			1 "Install: first time setup, step by step" \
			2 "Change settings: mode, numbers, starting network" \
			3 "Update: after a Pi-Star update, put back what you had" \
			4 "Restore: put Pi-Star's own gateway back" \
			5 "Help: how the modes and dialing work" \
			6 "TGIF Nextion screen: install, colors, status, remove" \
			7 "Back up SD card: copy it to a card in a USB reader" \
			8 "TGIF announcements (9998): block or allow" \
			Q "Quit") || return 0
		case "$choice" in
			1) what=install ;;
			2) what=settings ;;
			3) what=update ;;
			4) what=restore ;;
			5) ( help_menu ) || true; continue ;;
			6) screen_menu; [ -z "$QUIT" ] || return 0; continue ;;
			7) what=clone ;;
			8) if is_blocked "$INI"; then what=allow-9998; else what=block-9998; fi ;;
			Q) return 0 ;;
		esac
		run_task "$what"
		[ -z "$QUIT" ] || return 0
	done
}

# Each task in its own shell, so a stop returns to the menu and tidies up. Sets QUIT when there is no more input.
# Never call this (or screen_menu) in an "||" or "if": the shell would then ignore "set -e" inside the task.
run_task() {
	[ "$UI" = dialog ] && clear
	set +e
	(
		set -e
		WORK=$(mktemp -d)
		DEPS_ADDED=0
		UI_ADDED=0
		trap cleanup EXIT
		trap 'exit 1' INT TERM HUP
		task "$1"
	)
	set -e
	say ""
	printf 'Press Enter to go back to the menu: ' >&2
	IFS= read -r a || QUIT=1
}

main() {
	trap cleanup EXIT
	trap 'exit 1' INT TERM HUP
	case "${1:-menu}" in
		menu)
			menu
			;;
		config)
			[ $# = 3 ] || die "usage: config DMRGateway.ini MMDVM-Host.ini"
			WORK=$(mktemp -d)
			configure "$2" "$3" "$WORK/new.ini"
			say ""
			cat "$WORK/summary" >&2
			show_rules_to_enter
			cat "$WORK/new.ini"
			;;
		auto)
			WORK=$(mktemp -d)
			auto_gateway
			;;
		install|settings|rebuild|reinstall|update|restore|screen|screen-status|screen-remove|colors-on|colors-off|clone|block-9998|allow-9998|screen-load|screen-probe)
			WORK=$(mktemp -d)
			setup_screens
			task "$1" "${2:-}"
			;;
		*)
			die "unknown command: $1 (use install, settings, rebuild, reinstall, update, auto, restore, screen,
screen-status, screen-remove, screen-load, screen-probe, colors-on, colors-off, clone, block-9998, allow-9998 or config)"
			;;
	esac
}

main "$@"
