#!/bin/sh
# The sudo rule that lets the screen listener (user nobody) run these as root and nothing else: a Wi-Fi scan,
# the Wi-Fi page's Apply and Reset Lan (nxwifi.sh), GIT Copy and Update Scripts (nxgitcopy.sh), OK to Flash (nxbutton.sh), and hand the Modes page's Apply to nxapply.sh. A Pi-Star update replaces /etc, so the
# watcher runs this at every start, not only the installer.
# GPL v2 or later.

umask 022
D=${NX_DIR:-/home/nextion-screen}
rule=${NX_RULE:-/etc/sudoers.d/nextion-screen}
new=$rule.new                                   # sudo skips names with a dot in them, so a half-written one is harmless

[ -d "${rule%/*}" ] && command -v visudo >/dev/null || { echo "cannot add the sudo rule: no sudo here"; exit 1; }
printf 'nobody ALL=(root) NOPASSWD: %s\n' '/usr/sbin/iwlist wlan0 scanning' \
	"$D/nxapply.sh apply *" \
	"$D/nxwifi.sh single" "$D/nxwifi.sh multi" "$D/nxwifi.sh reset" \
	"$D/nxgitcopy.sh Scripts" "$D/nxgitcopy.sh NX4832K035 Upgrade" "$D/nxgitcopy.sh NX4832K035 Beta" \
	"$D/nxgitcopy.sh NX4832K035-Beta" "$D/nxgitcopy.sh NX4832K035-PS45" "$D/nxgitcopy.sh NX4832K035-Original" \
	"$D/nxbutton.sh \"\"" >"$new" || exit 1
if cmp -s "$new" "$rule"; then rm -f "$new"; exit 0; fi
chmod 440 "$new"
visudo -c -f "$new" >/dev/null 2>&1 || { rm -f "$new"; echo "cannot add the sudo rule: visudo refused it"; exit 1; }
mv "$new" "$rule" && echo "added the sudo rule"
