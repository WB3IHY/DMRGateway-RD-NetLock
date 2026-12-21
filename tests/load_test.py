#!/usr/bin/env python3
"""install/netlock-setup.sh screen-load and screen-probe, with the loader and the hotspot faked.

    python3 tests/load_test.py          (BusyBox sh as on Pi-Star 5, dash as on Pi-Star 4; nothing is loaded, mounted or rebooted)
"""
import os, subprocess, sys, tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BODY = open(ROOT + '/install/netlock-setup.sh').read().replace('\nmain "$@"\n', '\n')
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def run(call, keys='', pi4=False, pi5=True, ro=False, designs=(), loader_rc=0):
    d = tempfile.mkdtemp()
    for sub in ('src/nextion-screen', 'home', 'designs', 'bin', 'work'):
        os.makedirs(d + '/' + sub)
    # the pretend download: a loader that notes what it was asked
    open(d + '/src/nextion-screen/nxflash.sh', 'w').write('echo "$0 $*" >>%s/calls\nexit %d\n' % (d, loader_rc))
    open(d + '/src/nextion-screen/nxload', 'w').write('binary')
    open(d + '/src/nextion-screen/nextion.py', 'w').write('python')
    for name, size in designs:
        open(d + '/designs/' + name, 'wb').write(b'x' * size)
    if pi5 and not pi4:
        open(d + '/os-release', 'w').close()
    if pi4:
        open(d + '/pistar-release', 'w').close()
    with open(d + '/bin/mount', 'w') as f:
        f.write('#!/bin/sh\necho "mount $2" >>%s/calls\ncase $2 in *rw) chmod 755 %s/home ;; *) chmod 555 %s/home ;; esac\n'
                % (d, d, d))
    os.chmod(d + '/bin/mount', 0o755)
    if ro:
        os.chmod(d + '/home', 0o555)
    setup = ('\nid() { echo 0; }\n'     # BusyBox's own id would be used before one on PATH
             'OSREL=%s/os-release PS4REL=%s/pistar-release HOME_DIR=%s/home/netlock WORK=%s/work '
             'TFT_DIRS=%s/designs NL_SRC=%s/src\n' % (d, d, d, d, d, d))
    env = dict(os.environ, PATH=d + '/bin:' + os.environ['PATH'], NL_MOUNT=d + '/bin/mount', NL_ROOT=d + '/home',
               NL_UI='text')
    p = subprocess.run(SHELL + ['-c', BODY + setup + call.replace('@', d)], input=keys, env=env, cwd=d,
                       capture_output=True, text=True, timeout=60)
    calls = open(d + '/calls').read().replace(d, '@').splitlines() if os.path.exists(d + '/calls') else []
    have = sorted(os.listdir(d + '/home/nxflash')) if os.path.isdir(d + '/home/nxflash') else []
    return {'rc': p.returncode, 'out': (p.stdout + p.stderr).replace(d, '@'), 'calls': calls, 'have': have,
            'ro': not os.access(d + '/home', os.W_OK), 'dir': d}


LOADED = 'sh @/home/nxflash/nxflash.sh'
FILES = ['nextion.py', 'nxflash.sh', 'nxload']
BIG = 200000
ran = lambda r: [c.split(' ', 1)[0].rsplit('/', 1)[-1] + ' ' + c.split(' ', 1)[1] if 'nxflash' in c else c
                 for c in r['calls']]

for SHELL in (['busybox', 'sh'], ['dash']):
    print('-- ' + SHELL[0])
    r = run('screen_load @/designs/a.tft', designs=[('a.tft', BIG)])
    check('a named design: loader copied and run', (r['rc'], ran(r), r['have']), (0, ['nxflash.sh @/designs/a.tft'], FILES))
    r = run('screen_load designs/a.tft', designs=[('a.tft', BIG)])
    check('a relative name is made whole', ran(r), ['nxflash.sh @/designs/a.tft'])
    r = run('screen_load', keys='2\n', designs=[('a.tft', BIG), ('b c.tft', BIG), ('small.tft', 10)])
    check('chosen from the list, spaces kept', ran(r), ['nxflash.sh @/designs/b c.tft'])
    check('a file too small to be a design is not listed', 'small.tft' in r['out'], False)
    r = run('screen_load', keys='t\n@/designs/small.tft\n'.replace('@', '/nowhere'))
    check('a typed name that is not there: nothing changed', (r['rc'], r['calls'], r['have'], 'no file' in r['out']),
          (1, [], [], True))
    r = run('screen_load', keys='')
    check('no answer: nothing changed', (r['rc'] != 0, r['calls'], r['have']), (True, [], []))
    r = run('screen_load @/designs/a.tft', designs=[('a.tft', BIG)], loader_rc=1)
    check('a load that failed is reported', (r['rc'], 'was not loaded' in r['out']), (1, True))
    r = run('screen_probe')
    check('speed test', (r['rc'], ran(r)), (0, ['nxflash.sh --probe']))
    r = run('screen_load @/designs/a.tft', designs=[('a.tft', BIG)], pi4=True, ro=True)
    check('Pi-Star 4, read-only card: opened for the copy, closed before the load',
          (r['rc'], ran(r), r['ro'], r['have']),
          (0, ['mount remount,rw', 'mount remount,ro', 'nxflash.sh @/designs/a.tft'], True, FILES))
    r = run('screen_load @/designs/a.tft', designs=[('a.tft', BIG)], pi4=True)
    check('Pi-Star 4, writable card: left as it is', ran(r), ['nxflash.sh @/designs/a.tft'])
    r = run('screen_probe', pi5=False)
    check('neither Pi-Star: refused', (r['rc'], r['calls'], 'not Pi-Star' in r['out']), (1, [], True))
    r = run('menu', keys='2\n\nq\n', pi4=True)
    check('Pi-Star 4 menu: only the screen loader', (r['rc'], ran(r), 'Restore' in r['out']), (0, ['nxflash.sh --probe'], False))
print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
