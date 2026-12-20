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
    write(t + '/nxlistener', '#!/bin/sh\necho $$ >>%s/started\necho "$*" >>%s/args\nexec sleep 60\n' % (t, t), 0o755)
    # "pidof MMDVM-Display" answers with a process we can watch; nothing else is reported running
    write(t + '/bin/pidof', '#!/bin/sh\n[ "$1" = MMDVM-Display ] && cat %s/display.pid\n' % t, 0o755)

    # the stand-in for the list download only notes that it was asked
    write(t + '/fetch', 'echo "$1" >>%s/fetched\n' % t)

    def display():
        p = subprocess.Popen(['sleep', '60'])
        write(t + '/display.pid', str(p.pid))
        return p

    env = dict(os.environ, NX_DIR=t, NX_INI=ini, NX_STOCK=stock, NX_LOG=log, NX_USER='', NX_EVERY='1', NX_SETTLE='0', NX_FETCH=t + '/fetch',
               NX_GATEWAY=t + '/gateway.ini', NX_RULE=t + '/rule',
               PATH=t + '/bin:' + os.environ['PATH'])
    write(t + '/nxrules.sh', read(HERE + '/../nxrules.sh'))
    write(t + '/bin/visudo', '#!/bin/sh\nexit 0\n', 0o755)
    other = '[A]\nDMRIdFile=/somewhere/else\nKeep=1\n'
    write(ini, '[A]\n# DMRIdFile=DMRIds.dat\nDMRIdFile=%s\nKeep=1\n' % stock)
    shown = display()
    watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
    try:
        time.sleep(2.5)
        check('no user list: setting untouched', 'DMRIdFile=%s\n' % stock in read(ini), True)
        check('no user list: display left running', shown.poll(), None)
        check('the sudo rule is written at start', (read(t + '/rule').count('NOPASSWD'), t + '/nxapply.sh apply *' in read(t + '/rule'),
              oct(os.stat(t + '/rule').st_mode & 0o777)), (10, True, '0o440'))
        check('the profiles file is made, for owner and listener',
              (read(t + '/wifiprofiles.ini'), oct(os.stat(t + '/wifiprofiles.ini').st_mode & 0o777)), ('', '0o660'))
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
        env['NX_SETTLE'] = '6'
        write(ini, 'DMRIdFile=%s\n' % stock)
        shown = display()
        watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
        time.sleep(2.5)
        check('a display just started is left alone, setting and all', (shown.poll(), read(ini)), (None, 'DMRIdFile=%s\n' % stock))
        time.sleep(6)
        check('and dealt with once it has settled', (shown.poll(), read(ini)), (-signal.SIGTERM, ours + '\n'))
        watch.terminate()
        watch.wait(3)
        env['NX_SETTLE'] = '0'
        os.remove(t + '/fetched')
        write(t + '/wifiprofiles.ini', '[Profile0]\nssid=Mine\n', 0o644)
        write(t + '/list.checked', '')
        env['NX_RETRY'] = '0'
        os.remove(t + '/started')
        watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
        time.sleep(2.5)
        check('a profiles file already there: contents kept, mode set', (read(t + '/wifiprofiles.ini'), oct(os.stat(t + '/wifiprofiles.ini').st_mode & 0o777)),
              ('[Profile0]\nssid=Mine\n', '0o660'))
        check('list checked just now: no download', read(t + '/fetched'), '')
        old = time.time() - 40 * 3600
        os.utime(t + '/list.checked', (old, old))
        time.sleep(2.5)
        check('list 40 hours old: downloaded', t + '/user.csv' in read(t + '/fetched'), True)
        check('no [Nextion] port in the ini: listener started without one', read(t + '/args').split('\n')[-2], '-c %s/user.csv' % t)
        # /dev/null and /dev/zero stand for the screen's serial port: character devices
        sections = '[Log]\nMQTTLevel=2\n[TFT Surenoo]\nPort=/dev/full\n[Nextion]\n# Port=modem\nPort=%s\nSpeed=115200\n[OLED]\nPort=/dev/full\n'
        write(ini, sections % '/dev/null')
        time.sleep(2.5)
        check("screen's port appears: started again with it", read(t + '/args').split('\n')[-2], '-c %s/user.csv ' % t + '-s /dev/null')
        n = len(read(t + '/started').split())
        time.sleep(2.5)
        check('same port: left running', len(read(t + '/started').split()), n)
        write(ini, sections % 'modem')
        time.sleep(2.5)
        check('screen on the modem: no port', read(t + '/args').split('\n')[-2], '-c %s/user.csv' % t)
        write(ini, sections.replace('MQTTLevel=2', 'MQTTLevel=0') % '/dev/zero')
        time.sleep(2.5)
        check('display logging off: said once', read(log).count('a stuck screen will not be freed') >= 1 and read(log).count('MQTTLevel=0'), 1)
        # the TGIF network's ID, for "Release TG"; the passwords around it stay where they are
        net = '[DMR Network %d]\r\nEnabled=%d\r\nName=x\r\nId=%s\r\nAddress=%s\r\nPassword=secret\r\n'
        gateway = '[General]\nId=1111111\n[DMR Network 1]\nEnabled=1\nId=222222222\nAddress=3103.master.example\n'
        write(t + '/gateway.ini', gateway + net % (2, 0, '333333333', 'tgif.network') + net % (3, 1, '123456789', 'tgif.network') +
              '[XLX Network]\nEnabled=1\nId=444444444\n')
        write(ini, sections % '/dev/null')
        time.sleep(3.5)
        check('TGIF network: its ID is passed on', read(t + '/args').split('\n')[-2], '-c %s/user.csv ' % t + '-s /dev/null -r 123456789')
        n = len(read(t + '/started').split())
        time.sleep(2.5)
        check('unchanged: left running', len(read(t + '/started').split()), n)
        write(t + '/gateway.ini', gateway + net % (3, 0, '123456789', 'tgif.network'))
        time.sleep(2.5)
        check('TGIF network switched off: no ID', read(t + '/args').split('\n')[-2], '-c %s/user.csv ' % t + '-s /dev/null')
        write(t + '/gateway.ini', gateway + '[DMR Network 5]\nAddress=TGIF.network\nId=987654321\nEnabled=1\n')
        time.sleep(2.5)
        check('last section, any order', read(t + '/args').split('\n')[-2], '-c %s/user.csv ' % t + '-s /dev/null -r 987654321')
        check('no password in the log', 'secret' in read(log), False)
        os.remove(t + '/started')
        write(t + '/nxlistener', read(t + '/nxlistener'), 0o755)
        write(ini, sections % '/dev/zero')                  # a change, so that it starts once more
        time.sleep(2.5)
        first = int(read(t + '/started').split()[-1])
        os.kill(first, signal.SIGKILL)
        time.sleep(2.5)
        pids = read(t + '/started').split()
        check('dead listener started again', len(pids) >= 2 and pids[-1] != str(first), True)
        watch.terminate()
        check('watcher stops promptly', watch.wait(3), 0)
        time.sleep(0.5)
        check('listener stopped with it', os.path.exists('/proc/%s' % pids[-1]), False)
        # gitcopy.sh takes the profiles file's group and mode: given back while running, and never made anew
        import pwd
        env['NX_USER'] = pwd.getpwuid(os.getuid()).pw_name
        watch = subprocess.Popen([shell, HERE + '/../nxwatch.sh'], env=env)
        time.sleep(2.5)
        os.chmod(t + '/wifiprofiles.ini', 0o600)
        time.sleep(2.5)
        check('profiles file changed while running: mode given back', oct(os.stat(t + '/wifiprofiles.ini').st_mode & 0o777), '0o660')
        os.remove(t + '/wifiprofiles.ini')
        time.sleep(2.5)
        check('profiles file gone while running: not made', os.path.exists(t + '/wifiprofiles.ini'), False)
        watch.terminate()
        watch.wait(3)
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
