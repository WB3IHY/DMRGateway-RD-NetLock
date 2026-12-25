#!/usr/bin/env python3
"""Test the screen support part of install/netlock-setup.sh with stand-ins, in plain text mode.

    python3 tests/nxsetup_test.py [shell]
"""
import os, subprocess, sys, tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
BODY = open(SCRIPT).read().replace('\nmain "$@"\n', '\n')
BODY = BODY.replace('/sbin/apk', 'apk').replace('/etc/pistar-os-release', '$T/release')
SHELL = sys.argv[1] if len(sys.argv) > 1 else 'sh'
failures = 0

STUBS = r'''
HOME_DIR=$T/home; BIN=$T/bin; SCREEN_DIR=$T/screen; DISPLAYINI=$T/display.ini
NL_SRC=$T/src; NL_UI=text
id() { echo 0; }
sleep() { :; }
version_of() { cat "$T/version"; }
apk() { echo "apk $*" >>"$T/did"; }
make() { echo make >>"$T/did"; [ ! -f "$T/nobuild" ] && : >nxlistener; }
pidof() { [ -f "$T/screen/nxscreen.sh" ] && echo 42; }
chgrp() { echo "chgrp $1 $2" >>"$T/did"; }
'''
# stands in for nxscreen.sh: notes how it was called, and "installs" itself
NXSCREEN = '''echo "nxscreen $1 $2" >>"$T/did"
[ "$1" = install ] && [ -f "$2/nxlistener" ] && mkdir -p "$T/screen" && cp "$0" "$T/screen/nxscreen.sh"
[ "$1" = remove ] && rm -rf "$T/screen"
exit 0
'''


def check(label, ok, detail=''):
    global failures
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       ' + str(detail)[-2000:]))


def setup(layout='3', version='20261028-RD'):
    d = tempfile.mkdtemp()
    os.makedirs(d + '/src/nextion-screen')
    for name, text in (('release', ''), ('version', version), ('did', ''), ('display.ini', 'ScreenLayout=%s\n' % layout),
                       ('src/nextion-screen/Makefile', ''), ('src/nextion-screen/nxscreen.sh', NXSCREEN),
                       ('src/nextion-screen/nxflash.sh', 'flash'), ('src/nextion-screen/nxload', 'load'),
                       ('src/nextion-screen/nextion.py', 'py')):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    return d


def run(d, call, typed=''):
    p = subprocess.run([SHELL, '-c', BODY + STUBS + call], env=dict(os.environ, T=d), input=typed,
                       capture_output=True, text=True, timeout=60)
    return p.returncode, p.stderr, open(d + '/did').read()


d = setup()
rc, err, did = run(d, 'main screen', 'y\n')
check('install: builds and runs the screen installer', rc == 0 and 'make\n' in did and
      'nxscreen install %s/home/screen-build' % d in did and 'Done.' in err, err + did)
check('install: screen loader put where flash5.sh looks', os.path.isdir(d + '/nxflash') and
      sorted(os.listdir(d + '/nxflash')) == ['nextion.py', 'nxflash.sh', 'nxload'], err)
check('install: compiler removed again', 'apk del .netlock-build' in did, did)
check('install: build folder tidied', not os.path.exists(d + '/home/screen-build'))
up = d + '/netlock-update.sh'
check('install: leaves the updater, and says how to use it', os.path.exists(up) and 'netlock-update.sh' in err and
      'choose Update' in err, err)


def update(args, served):
    """Run the updater with a stand-in wget that serves the text given, or fails for None."""
    stub = d + '/stub'
    os.makedirs(stub, exist_ok=True)
    if served is not None:
        open(d + '/served', 'w').write(served)
    with open(stub + '/wget', 'w') as f:
        f.write('#!/bin/sh\n' + ('exit 1\n' if served is None else 'echo "$3" >%s/url; cp %s/served "$3"; echo "$4" >%s/url\n' % (d, d, d)))
    os.chmod(stub + '/wget', 0o755)
    return subprocess.run([SHELL, up] + args, env=dict(os.environ, PATH=stub + ':' + os.environ['PATH']),
                          capture_output=True, text=True, timeout=60)


FAKE = '#!/bin/sh\nmain() { echo "ran $1"; }\nmain "$@"\n'
p = update([], FAKE)
check('updater: with no word, fetches and opens the menu', p.returncode == 0 and p.stdout == 'ran menu\n', p.stdout + p.stderr)
check('updater: fetches from the published branch', open(d + '/url').read().strip() ==
      'https://raw.githubusercontent.com/WB3IHY/DMRGateway-RD-NetLock/network-lock/install/netlock-setup.sh', open(d + '/url').read())
p = update(['screen'], FAKE)
check('updater: passes the word given', p.stdout == 'ran screen\n', p.stdout + p.stderr)
for label, served in (('no network', None), ('cut-off download', FAKE[:25]), ('a web error page', '<html>no</html>\n')):
    p = update([], served)
    check('updater, %s: says so, runs nothing, keeps the old copy' % label, p.returncode == 1 and p.stdout == '' and
          'Nothing was changed' in p.stderr and 'sh netlock-setup.sh menu' in p.stderr and
          open(d + '/netlock-setup.sh').read() == FAKE and not os.path.exists(d + '/netlock-setup.sh.new'), p.stdout + p.stderr)
check('install: gateway present, no warning', 'will not show the' not in err, err)
rc, err, did = run(d, 'main screen-remove', 'y\n')
check('remove', rc == 0 and 'nxscreen remove' in did and not os.path.exists(d + '/screen'), err + did)
rc, err, did = run(d, 'main screen-remove', 'y\n')
check('remove when not installed: says so', rc != 0 and 'not installed' in err, err)

d = setup(version='20261028')
rc, err, did = run(d, 'main screen', 'n\n')
check('stock gateway: warned, and "no" changes nothing', rc != 0 and 'will not show the' in err and did == '', err + did)

d = setup(layout='0')
rc, err, did = run(d, 'main screen', 'y\n')
check('wrong screen layout: refused, nothing done', rc != 0 and 'nothing was changed' in err and did == '', err + did)

d = setup()
open(d + '/nxflash', 'w').close()              # something in the way of the folder
rc, err, did = run(d, 'main screen', 'y\n')
check('loader cannot be copied: says so, not "Done"', rc != 0 and 'flash5.sh will not find it' in err and
      'Done.' not in err, err)

d = setup()
open(d + '/nobuild', 'w').close()
rc, err, did = run(d, 'main menu', '6\n1\ny\n\nB\nQ\n')
check('menu, build fails: says so', 'the build failed' in err, err)
check('menu, build fails: installer never run', 'nxscreen' not in did, did)
check('menu, build fails: compiler removed, back to the menu', 'apk del .netlock-build' in did and rc == 0,
      (rc, err, did))

d = setup()
rc, err, did = run(d, 'main menu', '6\n1\ny\n\n2\n\nB\nQ\n')
check('menu: install then status', rc == 0 and 'nxscreen install' in did and 'nxscreen status' in did, err + did)
rc, err, did = run(setup(), 'main menu', '6\n2\n')
check('menu: input ends, menu leaves', rc == 0, (rc, err))

d = setup()
os.makedirs(d + '/gw/sub')
for name in ('a.cpp', 'Makefile', 'sub/b.h'):
    open(d + '/gw/' + name, 'w').write(name)
_, first, _ = run(d, 'source_id "$T/gw" >&2')
os.makedirs(d + '/gw/nextion-screen')
open(d + '/gw/nextion-screen/nxlistener.cpp', 'w').write('x')
open(d + '/gw/nextion-screen/Makefile', 'w').write('x')
_, second, _ = run(d, 'source_id "$T/gw" >&2')
check('screen code does not count as a gateway change', len(first) > 40 and first == second, (first, second))
open(d + '/gw/sub/b.h', 'w').write('changed')
_, third, _ = run(d, 'source_id "$T/gw" >&2')
check('gateway code still counts', third != first, (first, third))


# TGIF's page colors: downloaded once, switched off by renaming, never overwritten
THEMES = '[MMDVM]\r\nTheme=4\r\n[Theme0]\r\nCB1=1\r\n'
WGET = 'wget() { echo "wget $4" >>"$T/did"; [ -f "$T/served" ] && cp "$T/served" "$3"; }\n'


def colors(d, how, served=THEMES):
    if served is None:
        if os.path.exists(d + '/served'):
            os.remove(d + '/served')
    else:
        with open(d + '/served', 'w', newline='') as f:
            f.write(served)
    open(d + '/did', 'w').close()
    return run(d, WGET + 'main colors-' + how)


def read(path):
    return open(path, newline='').read() if os.path.exists(path) else None


d = setup()
themes = d + '/TGIFSpot/ColorThemes.ini'
rc, err, did = colors(d, 'on')
check('colors: refused without screen support', rc != 0 and 'nothing was' in err and 'wget' not in did and
      not os.path.exists(d + '/TGIFSpot'), err + did)
os.makedirs(d + '/screen')
with open(d + '/screen/nxlistener', 'w') as f:
    f.write('an earlier listener')
rc, err, did = colors(d, 'on')
check('colors: refused with an earlier listener', rc != 0 and 'too old' in err and 'wget' not in did, err + did)
with open(d + '/screen/nxlistener', 'w') as f:
    f.write('\0Screen colors from %s\0')
for label, served in (('no download', None), ('a download that is not the file', '<html>404</html>\n')):
    rc, err, did = colors(d, 'on', served)
    check('colors: %s changes nothing' % label, rc != 0 and 'nothing was changed' in err and not os.path.exists(themes), err)
rc, err, did = colors(d, 'on')
check('colors on: the file is fetched from TGIF', rc == 0 and read(themes) == THEMES and
      'TGIF-Network/NX4832K035-P5/master/ColorThemes.ini' in did, err + did)
check('colors on: everyone may read it, the listener\'s group may write it',
      os.stat(themes).st_mode & 0o777 == 0o664 and 'chgrp 65534 ' + themes in did, (oct(os.stat(themes).st_mode), did))
with open(themes, 'w') as f:
    f.write('my own')
rc, err, did = colors(d, 'on')
check('colors on again: a file already there is left alone', rc == 0 and read(themes) == 'my own' and 'wget' not in did, err)
rc, err, did = colors(d, 'off')
check('colors off: the file is set aside', rc == 0 and read(themes) is None and read(themes + '.off') == 'my own', err)
rc, err, did = colors(d, 'off')
check('colors off twice: nothing to change', rc == 0 and 'not on' in err, err)
rc, err, did = colors(d, 'on', None)
check('colors back on: the same file, no download', rc == 0 and read(themes) == 'my own' and 'wget' not in did, err + did)

# Installing over colors that are already on: the file must end up writable for the listener
with open(themes, 'w') as f:
    f.write('my own')
os.chmod(themes, 0o644)
if os.path.exists(d + '/did'):
    os.remove(d + '/did')
rc, err, did = run(d, 'main screen', 'y\n')
check('screen update with colors on: the listener\'s group may write the file, its text untouched',
      rc == 0 and os.stat(themes).st_mode & 0o777 == 0o664 and 'chgrp 65534 ' + themes in did and read(themes) == 'my own',
      (rc, oct(os.stat(themes).st_mode), err, did))

# Update and reinstall never put our gateway on a hotspot that did not have it
GATEWAY = 'reinstall_gateway() { echo gateway >>"$T/did"; }; preflight() { :; }\n'


def hotspot(version='20261028', screen=False, **files):
    d = setup(version=version)
    os.makedirs(d + '/home')
    if screen:
        os.makedirs(d + '/screen')
        open(d + '/screen/nxscreen.sh', 'w').write(NXSCREEN)
    for name, text in files.items():
        open(d + '/home/' + name.replace('_', '.'), 'w').write(text)
    return d


def did_what(did):
    return ('gateway\n' in did, 'nxscreen install' in did)


for label, kw, want in (
        ('screen only', dict(screen=True), (False, True)),
        ('screen only, after a screen build left files', dict(screen=True, build_log=''), (False, True)),
        ('gateway only, after a Pi-Star update', dict(gateway='ours\n'), (True, False)),
        ('gateway from an earlier release', dict(built_stamp='x'), (True, False)),
        ('both', dict(screen=True, gateway='ours\n'), (True, True)),
        ('gateway running', dict(version='20261028-RD'), (True, False)),
        ('gateway put back to stock, screen kept', dict(screen=True, gateway='stock\n', built_stamp='x'), (False, True))):
    d = hotspot(**kw)
    rc, err, did = run(d, GATEWAY + 'main update', 'y\n')
    check('update, %s' % label, rc == 0 and did_what(did) == want, (rc, err, did))
    check('update, %s: says first what it will do' % label,
          ("NetLock's gateway" in err.split('Update now?')[0], 'screen support' in err.split('Update now?')[0]) == want, err)
d = hotspot(screen=True, gateway='ours\n')
rc, err, did = run(d, GATEWAY + 'main update', 'n\n')
check('update: "no" changes nothing', rc != 0 and did == '', err + did)
d = hotspot()
rc, err, did = run(d, GATEWAY + 'main update', 'y\n')
check('update with nothing installed: says so', rc != 0 and 'nothing was changed' in err and did == '', err + did)
d = hotspot(screen=True)
rc, err, did = run(d, GATEWAY + 'main reinstall')
check('reinstall on a screen-only hotspot (an earlier updater): refused', rc != 0 and 'never been installed' in err and
      'update.sh screen' in err and did == '', err + did)
for label, kw in (('after Restore', dict(gateway='stock\n')), ('after an update', dict(built_stamp='x'))):
    d = hotspot(**kw)
    rc, err, did = run(d, GATEWAY + 'main reinstall')
    check('reinstall asked for %s: done' % label, rc == 0 and 'gateway' in did, err + did)
d = hotspot(screen=True)
open(d + '/netlock-update.sh', 'w').write('exec sh netlock-setup.sh "${1:-reinstall}"\n')
rc, err, did = run(d, GATEWAY + 'main menu', 'Q\n')
check('menu: an earlier updater is replaced', '${1:-menu}' in open(d + '/netlock-update.sh').read(), err)
check('menu: shows the screen support', 'Screen support installed' in err, err)
d = hotspot(screen=True)
rc, err, did = run(d, GATEWAY + 'main menu', '3\ny\n\nQ\n')
check('menu, Update on a screen-only hotspot: the screen alone', rc == 0 and did_what(did) == (False, True), err + did)
with open(d + '/screen/nxlistener', 'w') as f:
    f.write('Screen colors from')
open(d + '/served', 'w', newline='').write(THEMES)
rc, err, did = run(d, WGET + 'main menu', '6\n4\n\nB\nQ\n')
check('menu: colors turned on without typing a command', os.path.exists(d + '/TGIFSpot/ColorThemes.ini') and
      'turn on' in err and 'turn off' in err, err + did)

# the SD card copy
TOOL = '''[ "$1" = --list ] && { cat "$T/disks"; exit 0; }
read -r a; echo "clone $1 [$a] $(umask)" >>"$T/did"; [ ! -f "$T/nocopy" ]
'''


def clone_setup(disks):
    d = setup()
    os.makedirs(d + '/src/sd-clone')
    for name, text in (('src/sd-clone/pi-clone.sh', TOOL), ('disks', disks)):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    return d


TWO = 'sda|31.3 GB   STORAGE DEVICE\nsdb|8.0 GB   Other Reader\n'
d = clone_setup(TWO)
rc, err, did = run(d, 'main clone', '2\nerase sdb\n')
check('clone: both cards offered with their descriptions', 'STORAGE DEVICE' in err and 'Other Reader' in err, err)
check('clone: the chosen card goes to the tool, its own question still asked',
      rc == 0 and 'clone sdb [erase sdb] 0022' in did, (rc, err, did))
d = clone_setup(TWO)
rc, err, did = run(d, 'main clone', 'B\n')
check('clone: Back changes nothing', rc != 0 and 'Nothing was changed' in err and 'clone' not in did, err + did)
d = clone_setup('')
rc, err, did = run(d, 'main clone')
check('clone: no card, says so', rc != 0 and 'no card found' in err and did == '', err + did)
d = clone_setup(TWO)
open(d + '/nocopy', 'w').close()
rc, err, did = run(d, 'main menu', '7\n1\nerase sda\n\nQ\n')
check('clone from the menu: failure reported, back to the menu',
      rc == 0 and 'was not copied' in err and 'clone sda [erase sda]' in did, (rc, err, did))

# blocking TG 9998: only the one setting changes, other numbers in the list stay
def blocked(general, how):
    d = setup()
    ini = '[General]\nId=1\n' + general + 'StartNet=0\n[DMR Network 1]\nNetDropID=5\n'
    open(d + '/gw.ini', 'w').write(ini)
    rc, err, did = run(d, 'set_blocked $T/gw.ini $T/new.ini %s; is_blocked $T/new.ini && echo yes >&2 || echo no >&2' % how)
    return ini, open(d + '/new.ini').read(), err.strip()


old, new, said = blocked('', 'block')
check('block 9998: one line added under [General]', new == old.replace('[General]\n', '[General]\nNetDropID=9998\n') and said == 'yes', new + said)
_, back, said = blocked('NetDropID=9998\n', 'allow')
check('allow 9998: the line removed, nothing else', back == old and said == 'no', back + said)
_, new, said = blocked('NetDropID=777, 9998\n', 'allow')
check('allow 9998: other numbers kept', '\nNetDropID=777\n' in new and said == 'no', new + said)
_, new, said = blocked('NetDropID=99980\n', 'block')
check('block 9998: a longer number is not mistaken for it', '\nNetDropID=99980,9998\n' in new and said == 'yes', new + said)
for how, version, word in (('block-9998', '20261028', 'stock gateway'), ('block-9998', '20261028-RD', 'earlier build')):
    d = setup(version=version)
    open(d + '/gw.ini', 'w').write('[General]\n')
    open(d + '/bin', 'w').write('old')
    rc, err, did = run(d, 'INI=$T/gw.ini; preflight() { :; }; main ' + how)
    check('block with %s: refused, nothing changed' % word, rc != 0 and word in err and open(d + '/gw.ini').read() == '[General]\n', err)

# Pi-Star 4 has no pistar-os-release: its own color file must be left where it is
for how in ('colors-off', 'colors-on'):
    d = setup()
    os.remove(d + '/release')
    os.makedirs(d + '/TGIFSpot')
    open(d + '/TGIFSpot/ColorThemes.ini', 'w').write('mine')
    rc, err, did = run(d, 'HOME_DIR=$T/netlock; main ' + how)
    check('%s without Pi-Star OS: refused, color file untouched' % how, rc != 0 and 'not Pi-Star OS' in err and
          os.listdir(d + '/TGIFSpot') == ['ColorThemes.ini'], err)

print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
