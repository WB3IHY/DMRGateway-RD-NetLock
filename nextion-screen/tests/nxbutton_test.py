#!/usr/bin/env python3
"""nxbutton.sh with a stand-in for nxflash.sh: nothing is loaded."""
import os, subprocess, sys, tempfile, time

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'nxbutton.sh')
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def read(path):
    return open(path).read() if os.path.exists(path) else None


def run(flash='exit 0', size=200000, locked=False):
    d = tempfile.mkdtemp()
    with open(d + '/flash.sh', 'w') as f:
        f.write('read -r a; echo "$a $1" >%s/got\n%s\n' % (d, flash))
    if size is not None:
        with open(d + '/a.tft', 'wb') as f:
            f.write(b'x' * size)
    if locked:
        os.mkdir(d + '/lock')
    env = dict(os.environ, NXB_FILE=d + '/a.tft', NXB_FLASH=d + '/flash.sh', NXB_LOG=d + '/log',
               NXB_LOCK=d + '/lock', NXB_RESULT=d + '/result')
    p = subprocess.run(['sh', SCRIPT], env=env, stdout=subprocess.PIPE, universal_newlines=True, timeout=20)
    time.sleep(1.0)
    return d, p.stdout.strip()


d, out = run()
check('starts the loader with yes and the file', (out, read(d + '/got')), ('started', 'y %s/a.tft\n' % d))
check('a good load leaves no error', read(d + '/result'), None)
d, out = run(size=None)
check('no screen file', (out, read(d + '/got')), ('ERROR: no screen file. Press GIT Copy first', None))
d, out = run(size=10)
check('a short file', (out, read(d + '/got')), ('ERROR: screen file incomplete. Press GIT Copy', None))
d, out = run(locked=True)
check('a load already running', (out, read(d + '/got')), ('ERROR: a load is already running', None))
d, out = run(flash='printf "Load it now? (y/n) [n]: "; echo "ERROR: no screen port /dev/ttyUSB0"; exit 1')
check("the loader's reason is kept for the screen", (out, read(d + '/result')), ('started', 'ERROR: no screen port /dev/ttyUSB0\n'))
d, out = run(flash='exit 1')
check('a failure with no reason', read(d + '/result'), 'ERROR: the load failed. Switch off and on\n')
print('\n%d failure(s)' % failures)
sys.exit(failures != 0)
