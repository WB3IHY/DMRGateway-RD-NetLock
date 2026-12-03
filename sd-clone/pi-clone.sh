#!/bin/sh
# Copy the running Pi-Star OS (Beta) SD card to a card in a USB reader.
#   sudo sh pi-clone.sh          list the USB disks
#   sudo sh pi-clone.sh --list   the same for netlock-setup.sh: name|size and model
#   sudo sh pi-clone.sh sda      erase sda and make it a copy of this card
# The copy is meant to go into the SD slot in place of the original.
# GPL v2 or later.

PATH=/usr/sbin:/usr/bin:/sbin:/bin:$PATH
SRC=${PC_SRC:-mmcblk0}
DEV=${PC_DEV:-/dev}
SYS=${PC_SYS:-/sys}
MOUNTS=${PC_MOUNTS:-/proc/mounts}
BOOT=${PC_BOOT:-/boot/firmware}
DATA=${PC_DATA:-/data}
WORK=${PC_WORK:-/tmp/pi-clone}
EXTRA=${PC_EXTRA:-2097152}      # spare sectors wanted on the new /data (1 GB)

say() { printf '%s\n' "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }
sectors() { cat "$SYS/class/block/$1/size"; }
gb() { awk -v s="$1" 'BEGIN { printf "%.1f GB", s * 512 / 1e9 }'; }
is_usb() { readlink -f "$SYS/block/$1" | grep -q /usb; }
in_use() { grep -q "^$DEV/$1[0-9]* " "$MOUNTS" || grep -q "^$DEV/$1[0-9]* " "${PC_SWAPS:-/proc/swaps}" 2>/dev/null; }
model() { cat "$SYS/block/$1/device/model" 2>/dev/null | sed 's/ *$//'; }
# A device entry, and not an ordinary file that a stray write could create (the tests use files).
isdev() { [ -b "$1" ] || { [ "${PC_NOROOT:-}" = 1 ] && [ -f "$1" ]; }; }
# Alpine's mdev handles device events in no fixed order, so a partition's entry can vanish just after
# the disk is repartitioned. Make sure it is there before every use.
node() {
	n=0
	until isdev "$DEV/$1" && [ -e "$SYS/class/block/$1/size" ]; do
		mdev -s 2>/dev/null
		isdev "$DEV/$1" && [ -e "$SYS/class/block/$1/size" ] && return
		n=$((n + 1))
		[ $n -le 20 ] || die "$1 did not appear. Unplug the reader, plug it in, and run again."
		sleep 1
	done
}
# the source partition mounted at $1 is mounted read-write
is_rw() { awk -v m="$1" '$2 == m { o = $4 } END { exit o !~ /^rw/ }' "$MOUNTS"; }

usb_disks() {        # name|size and model
	for d in "$SYS"/block/sd*; do
		[ -e "$d" ] || continue
		n=${d##*/}
		is_usb "$n" || continue
		[ "$(cat "$d/size")" != 0 ] || continue
		say "$n|$(gb "$(cat "$d/size")")   $(model "$n")"
	done
}

list_disks() {
	found=$(usb_disks)
	[ -n "$found" ] || { say "  none found. Put a card in the USB reader."; return; }
	printf '%s\n' "$found" | sed 's/^\([^|]*\)|/  \1   /'
}

[ "${PC_NOROOT:-}" = 1 ] || [ "$(id -u)" = 0 ] || die "run this with sudo"

if [ $# -eq 0 ]; then
	say "USB disks:"
	list_disks
	say "To copy this card to one of them:  sudo sh pi-clone.sh sda"
	exit 0
fi

[ "$1" != --list ] || { usb_disks; exit 0; }

T=${1#/dev/}
case $T in
sd[a-z]) ;;
*) die "give a whole disk such as sda. Nothing was changed." ;;
esac

# ---- checks: nothing is written until all of these pass
[ -e "$SYS/block/$T" ] || die "there is no disk $T. Nothing was changed."
is_usb "$T" || die "$T is not a USB disk. Nothing was changed."
! in_use "$T" || die "$T is mounted or in use. Nothing was changed."
[ "$(cat "$SYS/block/$T/queue/logical_block_size")" = 512 ] || die "$T does not use 512 byte sectors."
[ -f "$BOOT/slot.conf" ] || die "this does not look like Pi-Star OS (Beta). Nothing was changed."
grep -qx 'PENDING=false' "$BOOT/slot.conf" ||
	die "an update is waiting to be confirmed. Let it finish, then try again. Nothing was changed."
! pidof pistar-upgrade >/dev/null 2>&1 || die "an update is running. Nothing was changed."

table=$(sfdisk -d "$DEV/$SRC") || die "cannot read the partition table of $SRC."
printf '%s\n' "$table" | grep -qx 'label: dos' || die "unexpected partition table on $SRC. Nothing was changed."
[ "$(printf '%s\n' "$table" | grep -c "^$DEV/${SRC}p")" = 4 ] || die "$SRC does not have 4 partitions. Nothing was changed."
p4start=$(printf '%s\n' "$table" | sed -n "s|^$DEV/${SRC}p4 : start= *\([0-9]*\),.*|\1|p")
[ -n "$p4start" ] || die "cannot find partition 4. Nothing was changed."
uuid=$(blkid -s UUID -o value "$DEV/${SRC}p4")
label=$(blkid -s LABEL -o value "$DEV/${SRC}p4")
[ -n "$uuid" ] && [ "$label" = data ] || die "partition 4 is not Pi-Star's data partition. Nothing was changed."
used=$(du -skx "$DATA" | cut -f1)
need=$((p4start + used * 2 * 13 / 10 + EXTRA))
size=$(cat "$SYS/block/$T/size")
[ "$size" -ge "$need" ] || die "$T is too small: $(gb "$size"), needs at least $(gb "$need"). Nothing was changed."

say "Source: this Pi's card ($SRC)"
say "Target: $T   $(gb "$size")   $(model "$T")"
say "EVERYTHING on $T will be erased."
printf 'Type  erase %s  to go ahead: ' "$T"
read -r answer
[ "$answer" = "erase $T" ] || die "not confirmed. Nothing was changed."

# ---- copying
ro_boot= ro_root= mounted=
restore() {
	[ -z "$mounted" ] || umount "$WORK/mnt"
	mounted=
	[ -z "$ro_root" ] || mount -o remount,rw / || say "WARNING: / is still read-only; reboot the Pi."
	ro_root=
	[ -z "$ro_boot" ] || mount -o remount,rw "$BOOT" || say "WARNING: $BOOT is still read-only; reboot the Pi."
	ro_boot=
}
trap restore EXIT
trap 'exit 130' INT TERM HUP
mkdir -p "$WORK/mnt" || die "cannot make $WORK"

say "Writing the partition table..."
say "  Lines saying a partition contains a signature are normal: the card's old contents."
# same table and disk ID; partition 4 has no size, so it fills the new card
printf '%s\n' "$table" | sed -e "/^device:/d" -e "/^last-lba:/d" -e "s|^$DEV/${SRC}p|$DEV/$T|" \
	-e "\|^$DEV/${T}4 |s| size= *[0-9]*,||" |
	sfdisk -q --wipe always --wipe-partitions always "$DEV/$T" || die "could not partition $T."
sync
blockdev --rereadpt "$DEV/$T" || die "the new partition table was not read. Unplug the reader, plug it in, and run again."
sleep 5                # let the device events finish
mdev -s 2>/dev/null
for p in 1 2 3 4; do node "$T$p"; done
for p in 1 2 3; do
	[ "$(sectors "$T$p")" = "$(sectors "${SRC}p$p")" ] || die "partition $p on $T is the wrong size."
done

# $1 = partition number, $2 = what it is, $3 = where it is mounted ("" if not)
copy_raw() {
	still=
	if [ -n "$3" ] && is_rw "$3"; then
		sync
		if mount -o remount,ro "$3" 2>/dev/null; then
			case $3 in /) ro_root=1 ;; *) ro_boot=1 ;; esac
		else
			still=1
		fi
	fi
	say "Copying partition $1 ($2)..."
	node "$T$1"
	dd if="$DEV/${SRC}p$1" of="$DEV/$T$1" bs=4M conv=fsync 2>/dev/null || die "copying partition $1 failed."
	if [ -z "$still" ]; then
		sync
		[ -n "${PC_NOROOT:-}" ] || echo 3 >/proc/sys/vm/drop_caches   # read back from the card
		node "$T$1"
		cmp "$DEV/${SRC}p$1" "$DEV/$T$1"
		case $? in
		0) ;;
		1) die "partition $1 does not match after copying. Try another card." ;;
		*) die "partition $1 could not be read back." ;;
		esac
		say "  verified"
	else
		say "  $3 was busy, so it was copied while in use; the copy is checked below"
	fi
	restore
}

rootdev=$(sed -n 's/.*root=\([^ ]*\).*/\1/p' "${PC_CMDLINE:-/proc/cmdline}")
copy_raw 1 "boot" "$BOOT"
for p in 2 3; do
	if [ "$rootdev" = "/dev/${SRC}p$p" ]; then copy_raw $p "running system" /; else copy_raw $p "other system slot" ""; fi
done
for p in 2 3; do
	node "$T$p"
	e2fsck -fy "$DEV/$T$p" >"$WORK/fsck$p.log" 2>&1
	rc=$?
	[ $rc -le 1 ] || die "the copy of partition $p has errors (see $WORK/fsck$p.log)."
done

say "Making the new data partition..."
node "${T}4"
mkfs.ext4 -q -F -L data -U "$uuid" "$DEV/${T}4" || die "could not format partition 4."
node "${T}4"
mount -t ext4 "$DEV/${T}4" "$WORK/mnt" || die "could not mount partition 4."
mounted=1
say "Copying your settings and files..."
cp -a "$DATA/." "$WORK/mnt/" || die "copying the files failed."
sync
sums() { (cd "$1" && find . -xdev -path ./lost+found -prune -o -type f -exec sha256sum {} + | sort -k 2); }
sums "$DATA" >"$WORK/source.sums"
sums "$WORK/mnt" >"$WORK/copy.sums"
if cmp -s "$WORK/source.sums" "$WORK/copy.sums"; then
	say "  verified: $(wc -l <"$WORK/copy.sums") files match"
else
	say "  These files differ (normal only for files that change while running):"
	diff "$WORK/source.sums" "$WORK/copy.sums" | sed -n 's/^[-+<>] *[0-9a-f]\{64\}  */    /p' | sort -u
fi
umount "$WORK/mnt" || die "could not unmount partition 4."
mounted=
e2fsck -fn "$DEV/${T}4" >"$WORK/fsck4.log" 2>&1 || die "the new data partition has errors (see $WORK/fsck4.log)."
sync
say "Done. You can unplug the reader."
say "To use the copy: shut the Pi down, then put the new card in the SD slot."
