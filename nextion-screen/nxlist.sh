#!/bin/sh
# Fetch the DMR user list for the screen: Pi-Star's copy for Nextion displays (RadioID's columns).
#   sh nxlist.sh OUTFILE
# OUTFILE is replaced only by a complete, sensible list; otherwise it stays as it was. On success the file
# list.checked beside it is touched. MMDVM-Display notices a changed file by itself.
# GPL v2 or later.

URL=${NX_URL:-https://www.pistar.uk/downloads/nextionUsers.csv.gz}
MIN=${NX_MIN:-200000}                      # fewer entries than this is not the whole list
HEADER=RADIO_ID,CALLSIGN,FIRST_NAME,LAST_NAME,CITY,STATE,COUNTRY
out=$1
[ -n "$out" ] || { echo "use: nxlist.sh OUTFILE"; exit 2; }
dir=$(dirname "$out")
gz=$out.download.gz
new=$out.new

fail() { echo "list: $*; the old list is kept"; rm -f "$gz" "$new"; exit 1; }

wget -q -T 60 -U nextion-screen -O "$gz" "$URL" || fail "download failed from $URL"
gunzip -c "$gz" >"$new" 2>/dev/null || fail "the download is damaged or incomplete"
[ "$(head -n 1 "$new" | tr -d '\r')" = "$HEADER" ] || fail "the download does not start with the expected column names"
rows=$(($(wc -l <"$new") - 1))
[ "$rows" -ge "$MIN" ] || fail "the download has only $rows entries"
if [ -f "$out" ]; then
	had=$(($(wc -l <"$out") - 1))
	[ "$rows" -ge $((had * 9 / 10)) ] || fail "the download has $rows entries, far fewer than the $had now"
fi
# shorter country names fit the screen better (the same three as on Pi-Star 4); the country is the last column
cr=$(printf '\r')
sed -i -e "s/,United States\($cr\{0,1\}\)\$/,USA\1/" -e "s/,Canada\($cr\{0,1\}\)\$/,Can\1/" \
	-e "s/,Australia\($cr\{0,1\}\)\$/,Aus\1/" "$new" || fail "could not prepare the list"
chmod 644 "$new" && mv "$new" "$out" || fail "could not put the new list in place"
rm -f "$gz"
: >"$dir/list.checked"
echo "list: updated, $rows entries"
