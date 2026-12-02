#!/usr/bin/env python3
"""Test nxwatch.sh with a temporary directory and stand-ins for the display program and the listener.

    python3 tests/nxwatch_test.py [shell]
"""
import os, signal, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def write(path, body, mode=0o644):
    with open(path, 'w') as f:
        f.write(body)
    os.chmod(path, mode)


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ''


def main(shell):
    t = tempfile.mkdtemp()
    os.mkdir(t + '/bin')
    stock, ini, log = t + '/DMRIds.dat', t + '/display.ini', t + '/log'
    ours = 'DMRIdFile=%s/user.csv' % t
    write(t + '/nxlistener', '#!/bin/sh\necho $$ >>%s/started\nexec sleep 60\n' % t, 0o755)
    # "pidof MMDVM-Display" answers with a process we can watch; nothing else is reported running
    write(t + '/bin/pidof', '#!/bin/sh\n[ "$1" = MMDVM-Display ] && cat %s/display.pid\n' % t, 0o755)

    # the stand-in for the list download only notes that it was asked
    write(t + '/fetch', 'echo "$1" >>%s/fetched\n' % t)

    def display():
        p = subprocess.Popen(['sleep', '60'])
        write(t + '/display.pid', str(p.pid))
        return p

    env = dict(os.environ, NX_DIR=t, NX_INI=ini, NX_STOCK=stock, NX_LOG=log, NX_USER='', NX_EVERY='1', NX_FETCH=t + '/fetch',
               PATH=t + '/bin:' + os.environ['PATH'])
    other = '[A]\nDMRIdFile=/somewhere/else\nKeep=1\n'
    write(ini, '[A]\n# DMRIdFile=DMRIds.dat\nDMRIdFile=%s\nKeep=1\n' % stock)
    shown = display()
    watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
    try:
        time.sleep(2.5)
        check('no user list: setting untouched', 'DMRIdFile=%s\n' % stock in read(ini), True)
        check('no user list: display left running', shown.poll(), None)
        check('no user list: said once', read(log).count('no usable user list'), 1)
        check('listener started once', len(read(t + '/started').split()), 1)
        check('no list: asked for once, not again at once', read(t + '/fetched').split(), [t + '/user.csv'])
        write(t + '/user.csv', 'RADIO_ID,CALLSIGN,FIRST_NAME,LAST_NAME,CITY,STATE,COUNTRY\n')
        time.sleep(2.5)
        check('setting changed, nothing else', read(ini), '[A]\n# DMRIdFile=DMRIds.dat\n%s\nKeep=1\n' % ours)
        check('display restarted', shown.poll(), -signal.SIGTERM)
        shown = display()
        time.sleep(2.5)
        check('already ours: display left running', shown.poll(), None)
        write(ini, 'DMRIdFile=%s\n' % stock)
        time.sleep(2.5)
        check('reverted by Pi-Star: changed again', read(ini), ours + '\n')
        check('reverted by Pi-Star: display restarted', shown.poll(), -signal.SIGTERM)
        shown = display()
        write(ini, other)
        time.sleep(2.5)
        check("someone else's value: left alone", read(ini), other)
        check("someone else's value: display left running", shown.poll(), None)
        watch.terminate()
        watch.wait(3)
        os.remove(t + '/fetched')
        write(t + '/list.checked', '')
        env['NX_RETRY'] = '0'
        os.remove(t + '/started')
        watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
        time.sleep(2.5)
        check('list checked just now: no download', read(t + '/fetched'), '')
        old = time.time() - 40 * 3600
        os.utime(t + '/list.checked', (old, old))
        time.sleep(2.5)
        check('list 40 hours old: downloaded', t + '/user.csv' in read(t + '/fetched'), True)
        first = int(read(t + '/started').split()[0])
        os.kill(first, signal.SIGKILL)
        time.sleep(2.5)
        pids = read(t + '/started').split()
        check('dead listener started again', len(pids), 2)
        watch.terminate()
        check('watcher stops promptly', watch.wait(3), 0)
        time.sleep(0.5)
        check('listener stopped with it', os.path.exists('/proc/%s' % pids[-1]), False)
    finally:
        if watch.poll() is None:
            watch.kill()
        shown.kill()
    print('--- log ---')
    print(read(log))
    print('%d failure(s)' % failures)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'sh'))
