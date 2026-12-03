#!/usr/bin/env python3
"""python3 sd-clone/tests/pi_clone_test.py

Runs pi-clone.sh on made-up disks: real sfdisk, dd, cmp, mkfs, e2fsck on files; mount and friends are stubs."""
import os, re, shutil, subprocess, tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MB = 2048  # sectors
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails += 1
        print(extra)


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


STUBS = {
    "pidof": "#!/bin/sh\n[ -f $T/upgrading ]\n",
    # like mdev -s: put back any missing partition entry
    "mdev": """#!/bin/sh
for f in $T/real/*; do [ -f $f ] && [ ! -e $T/dev/${f##*/} ] && ln $f $T/dev/${f##*/}; done
exit 0
""",
    # with "vanish" set, late events remove the entries while the script waits (what happened on the Pi)
    "sleep": """#!/bin/sh
[ -f $T/vanish ] && rm -f $T/dev/sda[1-4]
exit 0
""",
    "blkid": '#!/bin/sh\ncase "$2" in UUID) echo 11111111-2222-3333-4444-555555555555;; LABEL) echo data;; esac\n',
    # re-read the table: make a file and a size entry for each partition
    "blockdev": """#!/bin/sh
d=$2; n=${d##*/}
/sbin/sfdisk -d $d | sed -n 's/^[^ ]*\\([1-4]\\) : start= *\\([0-9]*\\), size= *\\([0-9]*\\).*/\\1 \\2 \\3/p' |
while read p start size; do
  mkdir -p $T/real; truncate -s $((size * 512)) $T/real/$n$p; ln -f $T/real/$n$p $d$p
  mkdir -p $T/sys/class/block/$n$p; echo $size >$T/sys/class/block/$n$p/size
done
""",
    # mounting the new data partition just shows an empty directory; unmounting saves what was copied
    "mount": """#!/bin/sh
echo "mount $*" >>$T/calls
case "$*" in
  "-o remount,ro /") [ ! -f $T/rootbusy ] ;;
  *) exit 0 ;;
esac
""",
    "umount": '#!/bin/sh\necho "umount $*" >>$T/calls\nrm -rf $T/saved; cp -a $1 $T/saved; rm -rf $1/* \n',
}


def setup(target_mb=96, usb=True, mounts_extra="", pending="false"):
    t = tempfile.mkdtemp()
    dev, sys_ = t + "/dev", t + "/sys"
    os.makedirs(dev)
    for name, text in STUBS.items():
        write(f"{t}/bin/{name}", text.replace("$T", t), 0o755)
    src = f"{dev}/mmcblk0"
    subprocess.run(["truncate", "-s", "64M", src], check=True)
    parts = [(MB, 4 * MB, "c"), (5 * MB, 8 * MB, "83"), (13 * MB, 8 * MB, "83"), (21 * MB, 43 * MB, "83")]
    script = "label: dos\nlabel-id: 0x1234abcd\nunit: sectors\n\n" + "".join(
        f"start={s}, size={n}, type={k}\n" for s, n, k in parts)
    subprocess.run(["/sbin/sfdisk", "-q", src], input=script, text=True, check=True)
    for i, (s, n, k) in enumerate(parts, 1):
        p = f"{src}p{i}"
        subprocess.run(["truncate", "-s", str(n * 512), p], check=True)
        if i == 1:
            with open(p, "r+b") as f:
                f.write(b"boot files" * 1000)
        elif i < 4:
            subprocess.run(["/sbin/mkfs.ext4", "-q", "-F", p], check=True)
        write(f"{sys_}/class/block/mmcblk0p{i}/size", f"{n}\n")
    # sfdisk names partitions of a file "mmcblk0p1" only when the name ends in a digit, as here
    subprocess.run(["truncate", "-s", f"{target_mb}M", f"{dev}/sda"], check=True)
    real = f"{t}/devices/{'usb2' if usb else 'ata1'}/sda"
    write(f"{real}/size", f"{target_mb * MB}\n")
    write(f"{real}/queue/logical_block_size", "512\n")
    write(f"{real}/device/model", "Test Reader   \n")
    os.makedirs(f"{sys_}/block")
    os.symlink(real, f"{sys_}/block/sda")
    write(f"{t}/boot/slot.conf", f"ACTIVE_SLOT=A\nPENDING={pending}\n")
    write(f"{t}/data/etc/mmdvmhost/MMDVM.ini", "Callsign=N0AAA\n")
    write(f"{t}/data/home/pi-star/my file.txt", "hello\n")
    os.symlink("nowhere", f"{t}/data/home/pi-star/link")
    write(f"{t}/mounts", f"/dev/root / ext4 rw,relatime 0 0\nx {t}/boot vfat rw,noatime 0 0\n" + mounts_extra.replace("DEV", dev))
    write(f"{t}/cmdline", f"console=tty1 root=/dev/mmcblk0p2 rootwait\n")
    write(f"{t}/swaps", "")
    env = dict(os.environ, PC_NOROOT="1", PC_DEV=dev, PC_SYS=sys_, PC_MOUNTS=f"{t}/mounts", PC_SWAPS=f"{t}/swaps",
               PC_BOOT=f"{t}/boot", PC_DATA=f"{t}/data", PC_WORK=f"{t}/work", PC_CMDLINE=f"{t}/cmdline", PC_EXTRA="2048")
    # the script puts the system directories first, so point it at the stubs instead
    body = open(f"{HERE}/pi-clone.sh").read().replace("PATH=/usr/sbin", f"PATH={t}/bin:/usr/sbin", 1)
    write(f"{t}/pi-clone.sh", body)
    return t, env


def run(t, env, args, answer=""):
    r = subprocess.run(["sh", f"{t}/pi-clone.sh", *args], env=env, input=answer, text=True, capture_output=True)
    return r.returncode, r.stdout + r.stderr


def untouched(t):
    with open(f"{t}/dev/sda", "rb") as f:
        return not any(f.read(1 << 20))


t, env = setup()
rc, out = run(t, env, [])
check("lists the USB disk", rc == 0 and "  sda   0.1 GB   Test Reader\n" in out, out)
rc, out = run(t, env, ["--list"])
check("list for the installer", rc == 0 and out == "sda|0.1 GB   Test Reader\n", repr(out))
t, env = setup(usb=False)
rc, out = run(t, env, [])
check("says when there is no USB disk", rc == 0 and "none found" in out, out)
rc, out = run(t, env, ["--list"])
check("empty list for the installer", rc == 0 and out == "", repr(out))

for label, kw, args, answer, want in [
    ("refuses the Pi's own card", {}, ["mmcblk0"], "", "whole disk"),
    ("refuses a partition", {}, ["sda1"], "", "whole disk"),
    ("refuses a missing disk", {}, ["sdb"], "", "no disk"),
    ("refuses a non-USB disk", {"usb": False}, ["sda"], "erase sda\n", "not a USB"),
    ("refuses a mounted disk", {"mounts_extra": "DEV/sda1 /mnt vfat rw 0 0\n"}, ["sda"], "erase sda\n", "in use"),
    ("refuses with an update pending", {"pending": "true"}, ["sda"], "erase sda\n", "update is waiting"),
    ("refuses a small card", {"target_mb": 16}, ["sda"], "erase sda\n", "too small"),
    ("plain yes is not enough", {}, ["sda"], "yes\n", "not confirmed"),
]:
    t, env = setup(**kw)
    rc, out = run(t, env, args, answer)
    check(label, rc != 0 and want in out and untouched(t), out)

for busy in (False, True):
    tag = " (root busy)" if busy else ""
    t, env = setup()
    if busy:
        write(f"{t}/rootbusy", "")
    rc, out = run(t, env, ["sda"], "erase sda\n")
    check("clone finishes" + tag, rc == 0 and "Done." in out, out)
    if rc:
        continue
    tab = subprocess.run(["/sbin/sfdisk", "-d", f"{t}/dev/sda"], capture_output=True, text=True).stdout
    check("same disk ID" + tag, "label-id: 0x1234abcd" in tab, tab)
    m = re.search(r"sda4 : start= *(\d+), size= *(\d+)", tab)
    check("partition 4 fills the bigger card" + tag, m and int(m[1]) + int(m[2]) == 96 * MB, tab)
    same = all(open(f"{t}/dev/mmcblk0p{i}", "rb").read() == open(f"{t}/dev/sda{i}", "rb").read() for i in (1,))
    check("boot partition identical" + tag, same)
    check("files copied" + tag, open(f"{t}/saved/home/pi-star/my file.txt").read() == "hello\n"
          and os.readlink(f"{t}/saved/home/pi-star/link") == "nowhere" and "2 files match" in out, out)
    calls = open(f"{t}/calls").read()
    check("read-only mounts put back" + tag, calls.count("remount,ro") == 2
          and calls.count("remount,rw") == (1 if busy else 2), calls)
    check("busy root is reported" + tag, ("was busy" in out) == busy, out)

# entries vanishing after repartitioning, and again after the first copy
for label, stub in (("entries vanish after repartitioning", None),
                    ("entry vanishes during a copy", '#!/bin/sh\n/bin/dd "$@" || exit 1\nrm -f T/dev/sda[1-4]\n')):
    t, env = setup()
    if stub:
        write(f"{t}/bin/dd", stub.replace("T/", t + "/"), 0o755)
    else:
        write(f"{t}/vanish", "")
    rc, out = run(t, env, ["sda"], "erase sda\n")
    check(label, rc == 0 and "Done." in out, out)
    check(label + ": data reached the card", open(f"{t}/dev/mmcblk0p1", "rb").read() == open(f"{t}/real/sda1", "rb").read())

t, env = setup()
write(f"{t}/bin/cp", "#!/bin/sh\nexit 1\n", 0o755)
rc, out = run(t, env, ["sda"], "erase sda\n")
calls = open(f"{t}/calls").read()
check("a failed file copy is an error and unmounts", rc != 0 and "Done." not in out and "umount" in calls, out + calls)

print(f"{fails} failure(s)")
raise SystemExit(1 if fails else 0)
