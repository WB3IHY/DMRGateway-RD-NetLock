#!/usr/bin/env python3
"""nxflash.sh with everything around it faked: no screen, packages or services are touched."""
import os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'nxflash.sh')
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def stub(path, body):
    with open(path, 'w') as f:
        f.write('#!/bin/sh\n' + body + '\n')
    os.chmod(path, 0o755)


SERVICES = ('pistar-watchdog.timer pistar-watchdog.service mmdvmhost.timer cron.service mmdvmhost.service '
            'nextiondriver.service').split()
INI4 = '[Nextion]\nPort=/dev/ttyNextionDriver\n\n[NextionDriver]\nSendUserDataMask=1\nPort=%s\nLogLevel=2\n'


def run(answer='y', upload='exit 0', name='NX4832K035.tft', size=200000, port=None, busy=False,
        opts=(), mark=False, loader=True, os4=False, card_ro=False, ini=None, screen='NX4832K035'):
    d = tempfile.mkdtemp()
    os.mkdir(d + '/bin')
    os.mkdir(d + '/app')
    open(d + '/app/nxflash.sh', 'w').write(open(SCRIPT).read())
    open(d + '/app/nextion.py', 'w').write('')
    display = subprocess.Popen(['sleep', '60'])
    stub(d + '/bin/id', 'echo 0')
    stub(d + '/bin/pidof', '[ -d /proc/%d ] && echo %d' % (display.pid, display.pid))
    stub(d + '/bin/apk', 'echo "apk $*" >>%s/calls' % d)
    stub(d + '/bin/rc', 'echo "rc $*" >>%s/calls' % d)
    # the "upload": note the display's state, the job's mode and the arguments, then end as told
    stub(d + '/bin/py', 'grep "^State" /proc/%d/status >%s/during; test -x %s/job && echo jobon >>%s/during\n'
         'echo "$*" >%s/args; sleep 2; echo "Downloading, 100.0%%..."; %s' % (display.pid, d, d, d, d, upload))
    # nxload: with no words it says how it is used, as the real one does
    if loader:
        stub(d + '/app/nxload', '[ $# = 0 ] && { echo "ERROR: use: nxload FILE.tft PORT"; exit 1; }\n'
             '[ "$3" = ASK ] && { %s exit 1; }\n'
             'grep "^State" /proc/%d/status >%s/during; test -x %s/job && echo jobon >>%s/during\n'
             'echo "nxload $*" >%s/args; echo "Sending 200000 bytes"; sleep 2; %s' % ('echo "Screen: %s_011R at 115200 bauds";' % screen if screen else 'echo "ERROR: no screen answered";',
                display.pid, d, d, d, d, upload))
    # the card the marker is on; "read-only" is a folder nothing can be made in, which the fake mount opens
    os.mkdir(d + '/card')
    if mark:
        open(d + '/card/nxflash.failed', 'w').close()
    if card_ro:
        os.chmod(d + '/card', 0o555)
    stub(d + '/bin/mount', 'echo "mount $2" >>%s/calls; case $2 in *rw) chmod 755 %s/card ;; *) chmod 555 %s/card ;; esac'
         % (d, d, d))
    # Pi-Star 4's services: active while their file is in up/
    os.mkdir(d + '/up')
    for s in SERVICES:
        open(d + '/up/' + s, 'w').close()
    stub(d + '/bin/systemctl', 'for a; do s=$a; done\ncase $1 in is-active) [ -f %s/up/$s ] ;; '
         'stop) echo "stop $s" >>%s/calls; rm %s/up/$s ;; start) echo "start $s" >>%s/calls; : >%s/up/$s ;; esac'
         % (d, d, d, d, d))
    stub(d + '/job', ':')
    stub(d + '/bin/reboot', 'test -x %s/job && echo "reboot after-restore" >>%s/calls' % (d, d))
    open(d + '/port', 'w').close()
    holder = None
    if busy:
        holder = subprocess.Popen(['sleep', '60'], stdin=open(d + '/port'))
    text = ('[General]\nDisplay=Nextion\n[Nextion]\nPort=%s\nSpeed=115200\n[OLED]\nType=3\n' % (port or d + '/port'))
    if ini:
        text = ini % (port or d + '/port')
    open(d + '/ini', 'w').write(text)
    open(d + '/' + name, 'wb').write(b'x' * size)
    env = dict(os.environ, PATH=d + '/bin:' + os.environ['PATH'], NXF_INI=d + '/ini', NXF_JOB=d + '/job',
               NXF_APK=d + '/bin/apk', NXF_REBOOT=d + '/bin/reboot', NXF_RC=d + '/bin/rc', NXF_PY=d + '/bin/py', NXF_LOG=d + '/log',
               NXF_LOCK=d + '/lock', NXF_EVERY='1', NXF_OS='4' if os4 else '5', NXF_SYSTEMCTL=d + '/bin/systemctl',
               NXF_MOUNT=d + '/bin/mount', NXF_ROOT=d + '/card', NXF_MARK=d + '/card/nxflash.failed')
    words = list(opts) + ([] if '--probe' in opts else [d + '/' + name])
    p = subprocess.run(['sh', d + '/app/nxflash.sh'] + words, input=answer + '\n', env=env,
                       capture_output=True, text=True, timeout=60)
    time.sleep(0.3)
    read = lambda f: open(d + '/' + f).read() if os.path.exists(d + '/' + f) else ''
    r = {'rc': p.returncode, 'out': p.stdout + p.stderr, 'calls': read('calls'), 'during': read('during'),
         'args': read('args'), 'display_alive': display.poll() is None, 'job_on': os.access(d + '/job', os.X_OK),
         'lock': os.path.exists(d + '/lock'), 'dir': d, 'mark': os.path.exists(d + '/card/nxflash.failed'), 'up': sorted(os.listdir(d + '/up')),
         'ro': not os.access(d + '/card', os.W_OK)}
    for proc in (display, holder):
        if proc and proc.poll() is None:
            proc.kill()
    return r


STEPS = lambda r: [c.split()[0] + ' ' + c.split()[-1] for c in r['calls'].splitlines()]
r = run()
d = r['dir']
check('success: exit 0, no marker', (r['rc'], r['mark']), (0, False))
check('arguments to nxload', r['args'].split(), ['nxload', d + '/NX4832K035.tft', d + '/port', 'NX4832K035'])
check('during: display frozen, job off', ('T (stopped)' in r['during'], 'jobon' in r['during']), (True, False))
check('after: display ended for a fresh start, job on, lock gone', (r['display_alive'], r['job_on'], r['lock']),
      (False, True, False))
check('listener stopped and started, no Python', STEPS(r), ['rc status', 'rc stop', 'rc start', 'reboot after-restore'])
r = run(upload='exit 1')
check('failure: no restart', 'reboot' in r['calls'], False)
check('failure: exit, said so, all put back, marker left',
      (r['rc'], 'did NOT finish' in r['out'], r['job_on'], 'rc nextion-screen start' in r['calls'], r['lock'], r['mark']),
      (1, True, True, True, False, True))
r = run(mark=True)
check('after a failed load: 115200, marker removed when it works', (r['args'].split()[-2:], r['mark']),
      (['--baud', '115200'], False))
r = run(mark=True, upload='exit 1')
check('failing again: marker stays', r['mark'], True)
r = run(opts=['--nextion-py'])
d = r['dir']
check('old loader when asked: arguments', r['args'].split()[1:], [d + '/app/nextion.py', d + '/NX4832K035.tft', d + '/port', 'NX4832K035'])
check('old loader: Python added and removed', STEPS(r),
      ['apk update', 'apk py3-pyserial', 'rc status', 'rc stop', 'rc start', 'apk .nxflash', 'reboot after-restore'])
r = run(opts=['--probe'])
check('probe: only the port', r['args'].split(), ['nxload', '--probe', r['dir'] + '/port'])
check('probe: display frozen meanwhile, all put back, no restart',
      (r['rc'], 'T (stopped)' in r['during'], 'jobon' in r['during'], r['job_on'], STEPS(r), r['mark']),
      (0, True, False, True, ['rc status', 'rc stop', 'rc start'], False))
r = run(loader=False)
check('no nxload: nothing touched', (r['rc'], 'nxload must be' in r['out'], r['calls'], r['display_alive']),
      (1, True, '', True))
for label, kw, words in [('answer no', {'answer': 'n'}, 'nothing was changed'),
                         ('no answer', {'answer': ''}, 'nothing was changed'),
                         ('not a .tft', {'name': 'a.zip'}, 'not a .tft'),
                         ('too small', {'size': 100}, 'too small'),
                         ('screen on the modem', {'port': 'modem'}, 'no screen on a serial port')]:
    r = run(**kw)
    check('refused, nothing touched: ' + label, (r['rc'], words in r['out'], r['calls'], r['args'], r['display_alive']),
          (1, True, '', '', True))
r = run(busy=True)
check('port held by another: nothing sent, all put back',
      (r['rc'], 'still has' in r['out'], r['args'], r['job_on'], 'rc nextion-screen start' in r['calls']),
      (1, True, '', True, True))
STOPS = ['stop ' + s for s in SERVICES]
STARTS = ['start ' + s for s in reversed(SERVICES)]
four = dict(os4=True, ini=INI4)
r = run(**four)
calls = r['calls'].splitlines()
check('Pi-Star 4: works, screen port from [NextionDriver]', (r['rc'], r['args'].split()[2]), (0, r['dir'] + '/port'))
check('Pi-Star 4: all stopped in order, then only the restart', (calls[:6], calls[6:], r['up']),
      (STOPS, ['reboot after-restore'], []))
r = run(upload='exit 1', **four)
check('Pi-Star 4 failure: all started again, marker, no restart',
      (r['rc'], r['calls'].splitlines(), r['up'], r['mark'], 'mount' in r['calls']),
      (1, STOPS + STARTS, sorted(SERVICES), True, False))
r = run(upload='exit 1', card_ro=True, **four)
check('read-only card, failure: marker written, card read-only again', (r['mark'], r['ro'], r['up']),
      (True, True, sorted(SERVICES)))
check('read-only card: opened and closed once',
      [c for c in r['calls'].splitlines() if 'mount' in c], ['mount remount,rw', 'mount remount,ro'])
r = run(mark=True, card_ro=True, **four)
check('read-only card, good load: 115200, marker removed, read-only again',
      (r['args'].split()[-2:], r['mark'], r['ro']), (['--baud', '115200'], False, True))
r = run(opts=['--probe'], **four)
check('Pi-Star 4 probe: stopped and started again, no restart',
      (r['rc'], r['calls'].splitlines(), r['up']), (0, STOPS + STARTS, sorted(SERVICES)))
r = run(busy=True, **four)
check('Pi-Star 4 port held by another: nothing sent, all started again', (r['rc'], r['args'], r['up']),
      (1, '', sorted(SERVICES)))
r = run(opts=['--nextion-py'], **four)
check('Pi-Star 4 old loader: nothing installed', ('apk' in r['calls'], 'nextion.py' in r['args']), (False, True))
r = run(answer='n', **four)
check('Pi-Star 4 answer no: nothing stopped', (r['calls'], r['up']), ('', sorted(SERVICES)))
r = run(name='NX3224K024.tft', screen='NX3224K024')
check('2.4 inch: model from the screen', (r['rc'], r['args'].split()[-1]), (0, 'NX3224K024'))
r = run(screen='NX3224K024')
check('file for another screen: both named, nothing sent, all put back',
      (r['rc'], 'for a NX4832K035, the screen is a NX3224K024' in r['out'], r['args'], r['job_on'],
       'rc nextion-screen start' in r['calls'], r['mark']), (1, True, '', True, True, False))
r = run(name='a.tft')
check('file name without a model: refused, the line to type given',
      (r['rc'], 'sudo NXF_MODEL=NX4832K035 sh %s/app/nxflash.sh %s/a.tft' % (r['dir'], r['dir']) in r['out'], r['args']),
      (1, True, ''))
r = run(screen='')
check('screen silent: nothing sent', (r['rc'], 'did not answer' in r['out'], r['args']), (1, True, ''))
r = run(screen='', opts=['--nextion-py'])
check('screen silent to nxload: old loader still tries', (r['rc'], r['args'].split()[-1]), (0, 'NX4832K035'))
r = run(upload='exit 1')
d = r['dir']
line = '    sudo sh %s/app/nxflash.sh %%s%s/NX4832K035.tft\n' % (d, d)
check('failure: both lines to type, with full paths', (line % '' in r['out'], line % '--nextion-py ' in r['out']),
      (True, True))
r = run(upload='exit 1', opts=['--nextion-py'])
check('old loader failure: no new loader suggested',
      ('--nextion-py ' + r['dir'] in r['out'], 'microSD' in r['out'], 'slower loader' in r['out']), (True, True, False))
print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
