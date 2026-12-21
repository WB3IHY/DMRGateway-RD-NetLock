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


def run(answer='y', upload='exit 0', name='a.tft', size=200000, port=None, busy=False,
        opts=(), mark=False, loader=True):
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
             'grep "^State" /proc/%d/status >%s/during; test -x %s/job && echo jobon >>%s/during\n'
             'echo "nxload $*" >%s/args; echo "Sending 200000 bytes"; sleep 2; %s' % (display.pid, d, d, d, d, upload))
    if mark:
        open(d + '/app/nxflash.failed', 'w').close()
    stub(d + '/job', ':')
    stub(d + '/bin/reboot', 'test -x %s/job && echo "reboot after-restore" >>%s/calls' % (d, d))
    open(d + '/port', 'w').close()
    holder = None
    if busy:
        holder = subprocess.Popen(['sleep', '60'], stdin=open(d + '/port'))
    open(d + '/ini', 'w').write('[General]\nDisplay=Nextion\n[Nextion]\nPort=%s\nSpeed=115200\n[OLED]\nType=3\n'
                                % (port or d + '/port'))
    open(d + '/' + name, 'wb').write(b'x' * size)
    env = dict(os.environ, PATH=d + '/bin:' + os.environ['PATH'], NXF_INI=d + '/ini', NXF_JOB=d + '/job',
               NXF_APK=d + '/bin/apk', NXF_REBOOT=d + '/bin/reboot', NXF_RC=d + '/bin/rc', NXF_PY=d + '/bin/py', NXF_LOG=d + '/log',
               NXF_LOCK=d + '/lock', NXF_EVERY='1')
    words = list(opts) + ([] if '--probe' in opts else [d + '/' + name])
    p = subprocess.run(['sh', d + '/app/nxflash.sh'] + words, input=answer + '\n', env=env,
                       capture_output=True, text=True, timeout=60)
    time.sleep(0.3)
    read = lambda f: open(d + '/' + f).read() if os.path.exists(d + '/' + f) else ''
    r = {'rc': p.returncode, 'out': p.stdout + p.stderr, 'calls': read('calls'), 'during': read('during'),
         'args': read('args'), 'display_alive': display.poll() is None, 'job_on': os.access(d + '/job', os.X_OK),
         'lock': os.path.exists(d + '/lock'), 'dir': d, 'mark': os.path.exists(d + '/app/nxflash.failed')}
    for proc in (display, holder):
        if proc and proc.poll() is None:
            proc.kill()
    return r


STEPS = lambda r: [c.split()[0] + ' ' + c.split()[-1] for c in r['calls'].splitlines()]
r = run()
d = r['dir']
check('success: exit 0, no marker', (r['rc'], r['mark']), (0, False))
check('arguments to nxload', r['args'].split(), ['nxload', d + '/a.tft', d + '/port', 'NX4832K035'])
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
check('old loader when asked: arguments', r['args'].split()[1:], [d + '/app/nextion.py', d + '/a.tft', d + '/port', 'NX4832K035'])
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
print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
