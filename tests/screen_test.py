#!/usr/bin/env python3
"""Drive the dialog screens of install/netlock-setup.sh on a pretend 80x24 terminal.

    python3 tests/screen_test.py          (BusyBox sh and the dialog package)
"""
import fcntl, os, pty, select, struct, sys, tempfile, termios, time
from setup_test_data import DASH, HOST

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
BODY = open(SCRIPT).read().replace('\nmain "$@"\n', '\n')
failures = 0


def check(label, ok, detail=''):
    global failures
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       ' + str(detail)[-1500:]))


def drive(call, keys, ini=DASH):
    """Run the shell code on a terminal, sending one key each time the screen settles."""
    d = tempfile.mkdtemp()
    for name, text in (('gw.ini', ini), ('host.ini', HOST)):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    os.makedirs(d + '/work')
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(TERM='xterm', T=d)
        os.execvp('sh', ['sh', '-c', BODY + '\nUI=dialog; WORK=$T/work; HOME_DIR=$T/none\n' + call])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
    keys, screens, now, status = list(keys), [], b'', None
    end = time.time() + 120
    while time.time() < end:
        if select.select([fd], [], [], 2.5)[0]:
            try:
                data = os.read(fd, 65536)
            except OSError:
                data = b''
            if not data:
                break
            now += data
        elif keys:
            screens.append(now.decode(errors='replace'))
            now = b''
            os.write(fd, keys.pop(0))
        else:
            os.kill(pid, 9)
            break
    screens.append(now.decode(errors='replace'))
    status = os.waitpid(pid, 0)[1]
    new = d + '/work/new.ini'
    return status, screens, open(new).read() if os.path.exists(new) else ''


ENTER, ESC = b'\r', b'\x1b'
CONFIGURE = 'configure "$T/gw.ini" "$T/host.ini" "$WORK/new.ini"'

# mode, writer, 3 numbers, number and name for the unnamed one, raw, start
status, screens, new = drive(CONFIGURE + '\nui_yesno "Build and install?" "$(cat "$WORK/summary")" y', [ENTER] * 10)
text = ''.join(screens)
check('accepting every default finishes', status == 0 and 'StartNet=BrandMeister' in new, text[-800:])
check('the mode and rule screens appear', 'Numbering mode' in text and 'Rewrite rules' in text, text[:800])
check('the summary screen fits and shows an example', 'e.g.' in screens[-2] + screens[-1], screens[-2][-900:])

status, screens, new = drive(CONFIGURE, [ENTER, ESC])
check('Esc stops and writes nothing', status != 0 and not new and 'Nothing was changed' in ''.join(screens),
      ''.join(screens)[-500:])

for topic in '1234':
    status, screens, new = drive('ui_show "Help" "$(help_text %s)"; echo SHOWN' % topic, [ENTER])
    shown = ''.join(screens)
    check('help topic %s fits on one screen' % topic, status == 0 and 'SHOWN' in shown and '%' not in screens[0],
          screens[0][-600:])
status, screens, new = drive('help_menu; echo BACK', [b'b', ENTER])
check('the help menu goes back', status == 0 and 'BACK' in ''.join(screens), ''.join(screens)[-600:])

status, screens, new = drive('status() { echo "Installed: test"; }; id() { echo 0; }; setup_screens() { :; }; '
                             'menu; echo LEFT', [b'q', ENTER])
check('the main menu shows and Quit leaves', status == 0 and 'LEFT' in ''.join(screens) and
      'Update: after' in ''.join(screens), ''.join(screens)[-600:])

print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
