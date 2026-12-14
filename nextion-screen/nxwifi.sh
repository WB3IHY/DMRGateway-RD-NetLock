#!/bin/sh
# The Wi-Fi page's Apply and Reset Lan buttons: what Pi-Star 4's setwifi.sh, setwifi2.sh and "wpa_cli reconfigure" do,
# run as root through the sudo rule (see nxrules.sh). The files written are those scripts' own, quirks included.
#
#   nxwifi.sh single   replace the Wi-Fi settings with one network (name and password on stdin, a line each), reconnect
#   nxwifi.sh multi    replace them with the five saved profiles, without reconnecting
#   nxwifi.sh reset    reconnect
# GPL v2 or later.

# sudo clears the environment, so these are only for the tests
WPA=${NX_WPA:-/etc/wpa_supplicant/wpa_supplicant.conf}
PROFILES=${NX_PROFILES:-/home/pi-star/TGIFSpot/profiles/wifiprofiles.ini}
WPACLI=${NX_WPACLI:-/sbin/wpa_cli}
WAIT=${NX_WAIT:-5}

umask 077

say() {
	echo "$(date '+%T') $*"
}

header() {
	printf '%s\n' 'ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev' 'update_config=1' 'ap_scan=1' \
		'fast_reauth=1' 'country=US' ''
}

# wpa_cli's exit code does not tell a refused file ("FAIL") from "OK". And when the new file changes where
# wpa_supplicant listens, the answer is lost and wpa_cli times out: then ask whether it is still there.
reconnect() {
	case $("$WPACLI" -i wlan0 reconfigure 2>&1) in
	OK*) return 0 ;;
	*'timed out'*) [ "$("$WPACLI" -i wlan0 ping 2>/dev/null)" = PONG ] ;;
	*) return 1 ;;
	esac
}

# $1 = profile number, $2 = key: the sed line of setwifi2.sh
get() {
	sed -nr "/^\[Profile$1\]/ { :l /^$2[ ]*=/ { s/.*=[ ]*//; p; q;}; n; b l;}" "$PROFILES"
}

case ${1:-} in
single)
	IFS= read -r ssid
	IFS= read -r psk
	[ -n "$ssid" ] || ssid=$(hostname)
	[ -n "$psk" ] || psk=raspberry
	{
		header
		printf 'network={\n        ssid="%s"\n        psk="%s"\n' "$ssid" "$psk"
		printf '        %s\n' 'key_mgmt=WPA-PSK' 'id_str="0"' 'priority=90' '}'
		echo
	} >"$WPA" || { say "setwifi: FAILED: cannot write $WPA"; exit 1; }
	sleep "$WAIT"
	reconnect || { say "setwifi: written, but FAILED to reconnect"; exit 1; }
	say "setwifi: written, reconnecting"
	;;
multi)
	[ -f "$PROFILES" ] && [ ! -L "$PROFILES" ] || { say "setwifi2: FAILED: no profiles file at $PROFILES"; exit 1; }
	{
		header
		for n in 0 1 2 3 4; do
			printf 'network={\n        ssid="%s"\n        psk="%s"\n        id_str="%s"\n        priority=%s\n        scan_ssid=0\n}\n\n' \
				"$(get $n ssid)" "$(get $n password)" "$(get $n id_str)" "$(get $n priority)"
		done
	} >"$WPA" || { say "setwifi2: FAILED: cannot write $WPA"; exit 1; }
	say "setwifi2: the five profiles written, not reconnecting"
	;;
reset)
	reconnect || { say "Reset Lan: FAILED to reconnect"; exit 1; }
	say "Reset Lan: reconnecting"
	;;
*)
	echo "usage: nxwifi.sh single|multi|reset" >&2
	exit 2
	;;
esac
